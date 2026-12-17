from __future__ import annotations

import re
import threading
import time
from dataclasses import dataclass, field

DSA_LANGUAGES: list[str] = [
    "JavaScript",
    "TypeScript",
    "React/TS",
    "Go",
    "Python",
    "C++",
    "Java",
    "PHP",
]

DSA_APPROACHES: list[str] = [
    "Optimal (Best)",
    "Brute → Optimal",
    "Fast Code + Dry Run",
]

EXPLAIN_STYLES: list[str] = [
    "English",
    "Hinglish",
]

CODE_FENCE_RE = re.compile(r"```([a-zA-Z0-9_+#\-]*)\n(.*?)```", re.DOTALL)


@dataclass
class ChatTurn:
    question: str
    answer: str = ""
    matched_badge: str = ""
    language: str = "C++"
    approach: str = "Optimal (Best)"
    model_info: str = ""
    timestamp: float = field(default_factory=time.monotonic)


@dataclass
class ChatSession:
    session_id: int
    title: str
    mode: str = "dsa"  # "dsa" | "interview"
    turns: list[ChatTurn] = field(default_factory=list)
    active_problem_badge: str = ""
    grounding_cache: str = ""
    original_problem_text: str = ""
    last_active_ts: float = field(default_factory=time.monotonic)


class ChatSessionManager:
    """
    Thread-safe multi-chat session store with Time-Aware Pinned Reference Memory:
      - Continuing in the SAME chat within `context_ttl_sec` (default 45 mins) keeps
        100% reference to the Original Problem, Full Active Code Solution, Dry Run,
        and prior answers so cross-questioning ("Why O(n)?", "What if duplicates?",
        "Use Stack instead", "What if Redis fails?") never loses context!
      - Clicking `+ New Chat` starts an isolated fresh session immediately.
    """

    def __init__(
        self,
        initial_mode: str = "dsa",
        context_ttl_minutes: int = 45,
    ) -> None:
        self._lock = threading.RLock()
        self._counter = 0
        self._context_ttl_sec = max(300.0, float(context_ttl_minutes) * 60.0)
        self._sessions: list[ChatSession] = []
        self._active_id: int = 0
        self.create_session(mode=initial_mode)

    @property
    def active_id(self) -> int:
        with self._lock:
            return self._active_id

    @property
    def context_ttl_sec(self) -> float:
        return self._context_ttl_sec

    def get_active_session(self) -> ChatSession:
        with self._lock:
            for s in self._sessions:
                if s.session_id == self._active_id:
                    return s
            return self._sessions[0]

    def get_session(self, session_id: int) -> ChatSession | None:
        with self._lock:
            for s in self._sessions:
                if s.session_id == session_id:
                    return s
            return None

    def get_active_memory_status(self) -> tuple[bool, int, int, str]:
        """
        Returns `(has_live_reference, completed_turns, minutes_left, short_ref_title)`
        for displaying the live Context Memory indicator in the UI.
        """
        with self._lock:
            sess = self.get_active_session()
            completed = [t for t in sess.turns if t.answer.strip()]
            if not completed:
                return False, 0, 0, ""
            age_sec = max(0.0, time.monotonic() - sess.last_active_ts)
            if age_sec > self._context_ttl_sec:
                return False, len(completed), 0, sess.title
            mins_left = max(1, int(round((self._context_ttl_sec - age_sec) / 60.0)))
            ref_label = sess.active_problem_badge or sess.title
            return True, len(completed), mins_left, ref_label

    def list_sessions_summary(self) -> list[dict[str, object]]:
        with self._lock:
            now = time.monotonic()
            return [
                {
                    "id": s.session_id,
                    "title": s.title,
                    "mode": s.mode,
                    "turn_count": len(s.turns),
                    "active": s.session_id == self._active_id,
                    "badge": s.active_problem_badge,
                    "memory_live": bool(
                        s.turns
                        and any(t.answer.strip() for t in s.turns)
                        and (now - s.last_active_ts) <= self._context_ttl_sec
                    ),
                }
                for s in self._sessions
            ]

    def create_session(self, mode: str = "dsa") -> ChatSession:
        with self._lock:
            self._counter += 1
            sess = ChatSession(
                session_id=self._counter,
                title=f"Chat {self._counter}",
                mode=mode if mode in {"dsa", "interview"} else "dsa",
            )
            self._sessions.append(sess)
            self._active_id = sess.session_id
            return sess

    def switch_session(self, session_id: int) -> ChatSession:
        with self._lock:
            for s in self._sessions:
                if s.session_id == session_id:
                    self._active_id = session_id
                    return s
            return self.get_active_session()

    def close_session(self, session_id: int) -> ChatSession:
        with self._lock:
            idx = next(
                (i for i, s in enumerate(self._sessions) if s.session_id == session_id),
                -1,
            )
            if idx == -1:
                return self.get_active_session()

            current_mode = self._sessions[idx].mode
            if len(self._sessions) == 1:
                self._sessions.pop(0)
                return self.create_session(mode=current_mode)

            was_active = self._sessions[idx].session_id == self._active_id
            self._sessions.pop(idx)
            if was_active:
                new_idx = min(idx, len(self._sessions) - 1)
                self._active_id = self._sessions[new_idx].session_id
            return self.get_active_session()

    def clear_active_session(self) -> ChatSession:
        with self._lock:
            sess = self.get_active_session()
            sess.turns.clear()
            sess.active_problem_badge = ""
            sess.grounding_cache = ""
            sess.original_problem_text = ""
            sess.title = f"Chat {sess.session_id}"
            sess.last_active_ts = time.monotonic()
            return sess

    def set_active_mode(self, mode: str) -> None:
        with self._lock:
            sess = self.get_active_session()
            if mode in {"dsa", "interview"}:
                sess.mode = mode

    @staticmethod
    def _derive_short_title(question: str, badge: str = "") -> str:
        if badge:
            cleaned = re.sub(r"\s*\((?:Easy|Medium|Hard)\)\s*$", "", badge).replace(":", "")
            return cleaned[:24].strip()

        first_line = ""
        for ln in question.splitlines():
            t = ln.strip().lstrip("#*-• ")
            if t and t.lower() not in {"solved", "easy", "medium", "hard", "description"}:
                first_line = t
                break
        if not first_line:
            first_line = question.strip()
        first_line = re.sub(r"\s+", " ", first_line)
        if len(first_line) > 22:
            return first_line[:21].rstrip() + "…"
        return first_line or "Chat"

    def _build_pinned_history_unlocked(self, sess: ChatSession) -> list[tuple[str, str]]:
        """
        Builds time-aware multi-turn history for cross-questioning:
          - Only includes context if the session was active within `_context_ttl_sec` (default 45 mins).
          - ALWAYS pins Turn 0 (the root problem + full initial solution) AND the latest
            turn containing a code block + the last 4 cross-question turns so even after
            many follow-ups, the AI never loses the problem statement, code, or dry run!
        """
        now = time.monotonic()
        if not sess.turns or (now - sess.last_active_ts) > self._context_ttl_sec:
            return []

        completed = [
            (idx, t)
            for idx, t in enumerate(sess.turns)
            if t.answer.strip() and (now - t.timestamp) <= self._context_ttl_sec
        ]
        if not completed:
            return []

        selected_indices: set[int] = set()
        if sess.mode == "dsa":
            # In DSA coding mode, pin Turn 0 (root problem) + latest code block + last 3 turns
            selected_indices.add(completed[0][0])
            for idx, t in reversed(completed):
                if "```" in t.answer:
                    selected_indices.add(idx)
                    break
            for idx, _ in completed[-3:]:
                selected_indices.add(idx)
        else:
            # In Spoken Interview mode, ONLY keep the last 2 turns so cross-questions have immediate
            # context while topic changes in the same chat NEVER drag Turn 0 / old topics back in!
            for idx, _ in completed[-2:]:
                selected_indices.add(idx)

        ordered = [(t.question, t.answer) for idx, t in completed if idx in selected_indices]
        return ordered

    def start_turn(
        self,
        *,
        question: str,
        language: str,
        approach: str,
        replace_problem_anchor: bool = False,
    ) -> tuple[int, int, list[tuple[str, str]], str, str]:
        """
        Appends a new turn to the active session and refreshes its active reference timer.
        Returns `(session_id, turn_index, pinned_prior_history, cached_grounding, original_problem)`.
        """
        with self._lock:
            sess = self.get_active_session()
            now = time.monotonic()
            expired = bool(sess.turns) and (now - sess.last_active_ts) > self._context_ttl_sec

            if expired:
                # Previous topic expired after long idle -> treat this turn as fresh anchor
                prior_history: list[tuple[str, str]] = []
                sess.grounding_cache = ""
                sess.active_problem_badge = ""
                sess.original_problem_text = question
            else:
                prior_history = self._build_pinned_history_unlocked(sess)
                if not sess.turns or replace_problem_anchor:
                    sess.original_problem_text = question
                    if replace_problem_anchor:
                        sess.grounding_cache = ""
                        sess.active_problem_badge = ""

            if not sess.turns:
                sess.title = self._derive_short_title(question, sess.active_problem_badge)

            sess.last_active_ts = now
            turn = ChatTurn(
                question=question,
                answer="",
                matched_badge=sess.active_problem_badge,
                language=language,
                approach=approach,
                timestamp=now,
            )
            sess.turns.append(turn)
            return (
                sess.session_id,
                len(sess.turns) - 1,
                prior_history,
                sess.grounding_cache,
                sess.original_problem_text,
            )

    def update_turn_grounding(
        self,
        session_id: int,
        turn_idx: int,
        *,
        matched_badge: str = "",
        grounding_context: str = "",
        model_info: str = "",
    ) -> None:
        with self._lock:
            sess = self.get_session(session_id)
            if sess is None or not (0 <= turn_idx < len(sess.turns)):
                return
            turn = sess.turns[turn_idx]
            sess.last_active_ts = time.monotonic()
            if matched_badge:
                turn.matched_badge = matched_badge
                sess.active_problem_badge = matched_badge
                if turn_idx == 0:
                    sess.title = self._derive_short_title(turn.question, matched_badge)
            if grounding_context:
                sess.grounding_cache = grounding_context
            if model_info:
                turn.model_info = model_info

    def append_turn_delta(self, session_id: int, turn_idx: int, delta: str) -> None:
        with self._lock:
            sess = self.get_session(session_id)
            if sess is None or not (0 <= turn_idx < len(sess.turns)):
                return
            sess.turns[turn_idx].answer += delta
            sess.last_active_ts = time.monotonic()

    def set_turn_error(self, session_id: int, turn_idx: int, error_md: str) -> None:
        with self._lock:
            sess = self.get_session(session_id)
            if sess is None or not (0 <= turn_idx < len(sess.turns)):
                return
            if not sess.turns[turn_idx].answer.strip():
                sess.turns[turn_idx].answer = error_md
            else:
                sess.turns[turn_idx].answer += f"\n\n{error_md}"

    def extract_latest_code(self, session_id: int | None = None) -> tuple[str, str]:
        """
        Returns `(lang_label, code_text)` from the most recent code block in the session.
        """
        with self._lock:
            sess = (
                self.get_session(session_id)
                if session_id is not None
                else self.get_active_session()
            )
            if sess is None:
                return "", ""
            for turn in reversed(sess.turns):
                matches = CODE_FENCE_RE.findall(turn.answer)
                if matches:
                    best_lang, best_code = max(matches, key=lambda m: len(m[1].strip()))
                    return (best_lang or turn.language), best_code.strip()
            return "", ""
