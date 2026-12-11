from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
ENV_PATH = PROJECT_ROOT / ".env"
PREFS_PATH = Path(os.getenv("LOCALAPPDATA", str(PROJECT_ROOT))) / "stealth-meeting-ai-prefs.json"

load_dotenv(ENV_PATH, override=True)


def _env_bool(key: str, default: bool) -> bool:
    val = os.getenv(key)
    if val is None:
        return default
    return val.strip().lower() in {"1", "true", "yes", "on"}


def load_ui_prefs() -> dict[str, object]:
    try:
        if PREFS_PATH.exists():
            data = json.loads(PREFS_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
    except Exception:
        pass
    return {}


def save_ui_prefs(updates: dict[str, object]) -> None:
    try:
        prefs = load_ui_prefs()
        prefs.update(updates)
        PREFS_PATH.parent.mkdir(parents=True, exist_ok=True)
        PREFS_PATH.write_text(json.dumps(prefs, indent=2), encoding="utf-8")
    except Exception:
        pass


@dataclass
class Settings:
    openrouter_api_key: str = field(
        default_factory=lambda: os.getenv("OPENROUTER_API_KEY", "").strip()
    )
    openrouter_model: str = field(
        default_factory=lambda: os.getenv(
            "OPENROUTER_MODEL", "nvidia/nemotron-3.5-lightning:free"
        ).strip()
    )
    openrouter_fallback_models: list[str] = field(
        default_factory=lambda: [
            m.strip()
            for m in os.getenv(
                "OPENROUTER_FALLBACK_MODELS",
                "nvidia/nemotron-3-ultra-550b-a55b:free,google/gemma-4-31b-it:free,google/gemma-4-26b-a4b-it:free,baidu/ernie-5.5-flash-preview:free,openrouter/free",
            ).split(",")
            if m.strip()
        ]
    )

    groq_api_key: str = field(
        default_factory=lambda: os.getenv("GROQ_API_KEY", "").strip()
    )
    groq_stt_model: str = field(
        default_factory=lambda: os.getenv("GROQ_STT_MODEL", "whisper-large-v3-turbo").strip()
    )
    groq_llm_models: list[str] = field(
        default_factory=lambda: [
            m.strip()
            for m in os.getenv(
                "GROQ_LLM_MODELS",
                "openai/gpt-oss-120b,qwen/qwen3.8-27b,openai/gpt-oss-20b",
            ).split(",")
            if m.strip()
        ]
    )
    stt_language: str = field(
        default_factory=lambda: os.getenv("STT_LANGUAGE", "en").strip()
    )

    serper_api_key: str = field(
        default_factory=lambda: os.getenv("SERPER_API_KEY", "").strip()
    )
    tavily_api_key: str = field(
        default_factory=lambda: os.getenv("TAVILY_API_KEY", "").strip()
    )
    enable_web_search: bool = field(
        default_factory=lambda: _env_bool("ENABLE_WEB_SEARCH", True)
    )

    mongodb_uri: str = field(
        default_factory=lambda: os.getenv("MONGODB_URI", "").strip()
    )
    mongodb_db_name: str = field(
        default_factory=lambda: os.getenv("MONGODB_DB_NAME", "stealth_meeting_ai").strip()
    )
    enable_rag_memory: bool = field(
        default_factory=lambda: _env_bool("ENABLE_RAG_MEMORY", True)
    )

    candidate_role: str = field(
        default_factory=lambda: os.getenv(
            "CANDIDATE_ROLE",
            "Senior Full-Stack (MERN, Next.js, TypeScript, Node.js, Docker, PostgreSQL, MongoDB), Frontend & AI Engineer",
        ).strip()
    )
    answer_language: str = field(
        default_factory=lambda: os.getenv("ANSWER_LANGUAGE", "English").strip()
    )
    default_dsa_language: str = field(
        default_factory=lambda: os.getenv("DEFAULT_DSA_LANGUAGE", "C++").strip()
    )
    default_ui_mode: str = field(
        default_factory=lambda: os.getenv("DEFAULT_UI_MODE", "dsa").strip().lower()
    )
    chat_context_ttl_minutes: int = field(
        default_factory=lambda: int(os.getenv("CHAT_CONTEXT_TTL_MINUTES", "45"))
    )

    silence_threshold_sec: float = field(
        default_factory=lambda: float(os.getenv("SILENCE_THRESHOLD_SEC", "1.55"))
    )
    voice_rms_threshold: float = field(
        default_factory=lambda: float(os.getenv("VOICE_RMS_THRESHOLD", "0.0035"))
    )
    min_speech_duration_sec: float = field(
        default_factory=lambda: float(os.getenv("MIN_SPEECH_DURATION_SEC", "0.9"))
    )
    max_speech_duration_sec: float = field(
        default_factory=lambda: float(os.getenv("MAX_SPEECH_DURATION_SEC", "18.0"))
    )
    min_words_for_auto_answer: int = field(
        default_factory=lambda: int(os.getenv("MIN_WORDS_FOR_AUTO_ANSWER", "5"))
    )
    auto_answer_enabled: bool = field(
        default_factory=lambda: _env_bool("AUTO_ANSWER_ENABLED", False)
    )

    enable_web_companion: bool = field(
        default_factory=lambda: _env_bool("ENABLE_WEB_COMPANION", True)
    )
    web_companion_port: int = field(
        default_factory=lambda: int(os.getenv("WEB_COMPANION_PORT", "8765"))
    )

    @property
    def has_valid_openrouter_key(self) -> bool:
        return bool(
            self.openrouter_api_key
            and "your-openrouter-key" not in self.openrouter_api_key
        )

    @property
    def has_valid_groq_key(self) -> bool:
        return bool(
            self.groq_api_key and "your-free-groq-key" not in self.groq_api_key
        )

    @property
    def has_valid_mongodb_uri(self) -> bool:
        return bool(
            self.mongodb_uri
            and self.mongodb_uri.startswith(("mongodb://", "mongodb+srv://"))
            and "<password>" not in self.mongodb_uri
            and "your-mongodb-uri" not in self.mongodb_uri
        )


def save_env_variable(key: str, value: str) -> None:
    """Safely updates or appends a single key=value pair in `.env` without touching other keys."""
    clean_val = value.strip()
    lines: list[str] = []
    if ENV_PATH.exists():
        lines = ENV_PATH.read_text(encoding="utf-8").splitlines()

    updated = False
    new_lines: list[str] = []
    for ln in lines:
        stripped = ln.strip()
        if not stripped.startswith("#") and "=" in stripped:
            k = stripped.split("=", 1)[0].strip()
            if k == key:
                new_lines.append(f"{key}={clean_val}")
                updated = True
                continue
        new_lines.append(ln)

    if not updated:
        if new_lines and new_lines[-1].strip():
            new_lines.append("")
        new_lines.append(f"{key}={clean_val}")

    ENV_PATH.write_text("\n".join(new_lines) + "\n", encoding="utf-8")
    os.environ[key] = clean_val


def load_settings() -> Settings:
    load_dotenv(ENV_PATH, override=True)
    return Settings()
