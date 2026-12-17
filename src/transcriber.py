from __future__ import annotations

import collections
import re
import threading
import time
from dataclasses import dataclass

import httpx

# Known Whisper silence/noise hallucinations to discard immediately
WHISPER_HALLUCINATIONS = {
    "thank you",
    "thank you.",
    "thanks for watching",
    "thanks for watching!",
    "thanks for watching.",
    "you",
    "bye",
    "bye.",
    "okay",
    "ok",
    "hmm",
    "uh",
    "um",
    "yeah",
    "yes",
    "right",
    "sure",
    "subtitles by amara.org",
    "thank you very much.",
}

# Conversational small-talk / mic checks that shouldn't waste OpenRouter answers
NON_QUESTION_CHECK_PATTERNS = (
    r"^can you hear me\??$",
    r"^am i audible\??$",
    r"^is my screen visible\??$",
    r"^can you see my screen\??$",
    r"^hello( there)?\??$",
    r"^hi( there)?\??$",
    r"^good (morning|afternoon|evening)\.?$",
    r"^(okay|ok|alright|got it|makes sense|sounds good|go ahead)\.?$",
)

QUESTION_HINT_WORDS = {
    "what",
    "why",
    "how",
    "when",
    "where",
    "which",
    "who",
    "explain",
    "describe",
    "tell",
    "walk",
    "design",
    "implement",
    "write",
    "difference",
    "compare",
    "optimize",
    "handle",
    "scale",
    "debug",
    "solve",
    "suppose",
    "imagine",
    "can",
    "could",
    "would",
    "should",
}


@dataclass
class TranscriptTurn:
    timestamp: float
    text: str


class InterviewTranscriber:
    """
    Converts interviewer audio segments into clean text via Groq's ultra-fast
    `whisper-large-v3-turbo` (~250-350ms, 8 hours/day FREE) and maintains a
    rolling 90-second context window for multi-sentence interview questions.
    """

    def __init__(
        self,
        *,
        groq_api_key: str,
        model: str = "whisper-large-v3-turbo",
        language: str = "en",
        min_words_for_auto_answer: int = 5,
    ) -> None:
        self.groq_api_key = groq_api_key
        self.model = model
        self.language = language
        self.min_words_for_auto_answer = min_words_for_auto_answer

        limits = httpx.Limits(
            max_keepalive_connections=4,
            max_connections=8,
            keepalive_expiry=20.0,
        )
        try:
            self._client = httpx.Client(
                timeout=httpx.Timeout(18.0, connect=4.5),
                limits=limits,
                transport=httpx.HTTPTransport(local_address="0.0.0.0"),
            )
        except Exception:
            self._client = httpx.Client(
                timeout=httpx.Timeout(18.0, connect=4.5),
                limits=limits,
            )
        self._lock = threading.Lock()
        self._turns: collections.deque[TranscriptTurn] = collections.deque(maxlen=8)

    def clear_context(self) -> None:
        with self._lock:
            self._turns.clear()

    def get_recent_context(self, max_age_sec: float = 95.0) -> tuple[str, str]:
        """
        Returns (latest_utterance, earlier_context_block).
        """
        now = time.monotonic()
        with self._lock:
            fresh = [t.text for t in self._turns if (now - t.timestamp) <= max_age_sec]

        if not fresh:
            return "", ""
        latest = fresh[-1]
        earlier = "\n".join(f"- {item}" for item in fresh[:-1])
        return latest, earlier

    def transcribe_wav(self, wav_bytes: bytes) -> str:
        if not self.groq_api_key or "your-free-groq-key" in self.groq_api_key:
            raise RuntimeError(
                "Missing GROQ_API_KEY in .env (Get free key in 30s at https://console.groq.com/keys)"
            )

        stt_vocab_hint = (
            "SDE-I Full Stack Engineer technical interview: Golang, Go, Echo framework, goroutines, "
            "channels, buffered channels, select statement, sync.WaitGroup, sync.Mutex, race condition, "
            "Python, FastAPI, Django, GIL Global Interpreter Lock, multi-threading, multiprocessing, "
            "Celery workers, Celery Beat, RabbitMQ, exchanges, routing keys, acknowledgment, dead letter queue, "
            "Redis, Redis Streams, Pub/Sub, TTL, cache invalidation, Svelte 5, runes, React.js, TypeScript, "
            "PostgreSQL, MongoDB, Docker, GitLab CI/CD, Linux Ubuntu, Prometheus, Grafana, REST APIs."
        )

        # Primary + independent Groq Whisper backup pool for zero-drop resilience
        candidate_models = [self.model]
        for backup in ("whisper-large-v3-turbo", "whisper-large-v3"):
            if backup not in candidate_models:
                candidate_models.append(backup)

        headers = {"Authorization": f"Bearer {self.groq_api_key}"}
        last_err = "Unknown STT error"

        for idx, stt_model in enumerate(candidate_models):
            for attempt in range(2):
                data: dict[str, str] = {
                    "model": stt_model,
                    "response_format": "json",
                    "temperature": "0",
                    "prompt": stt_vocab_hint,
                }
                if self.language:
                    data["language"] = self.language

                files = {"file": ("speech.wav", wav_bytes, "audio/wav")}
                try:
                    resp = self._client.post(
                        "https://api.groq.com/openai/v1/audio/transcriptions",
                        headers=headers,
                        data=data,
                        files=files,
                    )
                    if resp.status_code == 429:
                        last_err = f"{stt_model} rate-limited (429)"
                        time.sleep(0.55 if idx == 0 and attempt == 0 else 0.25)
                        break  # immediately switch to secondary Whisper model pool!
                    if resp.status_code in {500, 502, 503, 504}:
                        last_err = f"{stt_model} HTTP {resp.status_code}"
                        time.sleep(0.35)
                        continue
                    resp.raise_for_status()

                    text = (resp.json().get("text") or "").strip()
                    return self._clean_transcript(text)
                except (httpx.TransportError, httpx.TimeoutException) as net_exc:
                    last_err = f"Network blip ({net_exc})"
                    time.sleep(0.3)
                    continue
                except Exception as exc:
                    last_err = str(exc)
                    break

        raise RuntimeError(f"Voice transcription failed after failover: {last_err}")

    @staticmethod
    def _clean_transcript(text: str) -> str:
        cleaned = re.sub(r"\s+", " ", text).strip()
        if not cleaned:
            return ""
        if cleaned.lower().strip(".!?, ") in WHISPER_HALLUCINATIONS:
            return ""
        if cleaned.lower() in WHISPER_HALLUCINATIONS:
            return ""
        return cleaned

    def record_turn(self, text: str) -> None:
        if not text:
            return
        with self._lock:
            self._turns.append(TranscriptTurn(timestamp=time.monotonic(), text=text))

    def should_auto_answer(self, text: str) -> bool:
        """
        Filters out greetings/fillers so your 50/day free OpenRouter requests
        are spent ONLY on real interview questions.
        """
        if not text:
            return False

        lowered = text.lower().strip()
        for pat in NON_QUESTION_CHECK_PATTERNS:
            if re.match(pat, lowered):
                return False

        words = re.findall(r"[a-zA-Z0-9']+", lowered)
        if not words:
            return False

        # Short explicit question (e.g., "Why use Redis?" -> 3 words with '?' or hint word)
        if "?" in text and len(words) >= 3:
            return True

        if len(words) >= self.min_words_for_auto_answer:
            return True

        if len(words) >= 4 and any(w in QUESTION_HINT_WORDS for w in words[:3]):
            return True

        return False
