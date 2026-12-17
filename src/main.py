from __future__ import annotations

import concurrent.futures
import shutil
import sys
import threading

from pathlib import Path
from PyQt6.QtWidgets import QApplication

from src.ai_brain import OpenRouterBrain
from src.audio_listener import SpeakerLoopbackListener
from src.config import (
    ENV_PATH,
    PROJECT_ROOT,
    Settings,
    load_settings,
    load_ui_prefs,
    save_env_variable,
    save_ui_prefs,
)
from src.rag_memory import MongoHybridRagEngine
from src.screen_solver import ScreenVisionAnalyzer
from src.search_service import LiveSearchService
from src.session_store import ChatSessionManager, DSA_LANGUAGES, EXPLAIN_STYLES
from src.stealth_overlay import StealthOverlayWindow, UiBridge
from src.transcriber import InterviewTranscriber
from src.web_companion import CompanionWebServer


def ensure_env_file() -> None:
    example = PROJECT_ROOT / ".env.example"
    if not ENV_PATH.exists() and example.exists():
        shutil.copyfile(example, ENV_PATH)


class MeetingAssistantCoordinator:
    """
    Coordinates:
      1. Dedicated DSA & LeetCode Master Panel (Language selection, Approach progression,
         Google + LeetCode Editorial grounding, Step-by-Step -> Code -> Dry Run -> Complexity)
      2. Multi-Chat Sessions (`＋ New Chat`, tab switching, per-chat follow-up memory)
      3. Manual Push-to-Listen (`🎙 Listen` -> `⏹ Stop & Answer`) & Hands-Free AUTO Voice Mode
    """

    def __init__(
        self,
        settings: Settings,
        bridge: UiBridge,
        companion: CompanionWebServer | None,
        initial_ui_mode: str = "dsa",
        initial_language: str = "C++",
        initial_explain_style: str = "English",
        initial_custom_context: str = "",
    ) -> None:
        self.settings = settings
        self.bridge = bridge
        self.companion = companion

        self.ui_mode = initial_ui_mode if initial_ui_mode in {"dsa", "interview"} else "dsa"
        self.auto_answer = settings.auto_answer_enabled
        self.web_search_all = True  # Live Google/Web search ON by default so every tech question gets exact Google-grounded answers!
        self.sessions = ChatSessionManager(
            initial_mode=self.ui_mode,
            context_ttl_minutes=settings.chat_context_ttl_minutes,
        )

        self._executor = concurrent.futures.ThreadPoolExecutor(
            max_workers=4, thread_name_prefix="AssistantWorker"
        )
        self._stream_lock = threading.Lock()
        self._current_cancel: threading.Event | None = None
        self._last_speaking_ui = False

        self.transcriber = InterviewTranscriber(
            groq_api_key=settings.groq_api_key,
            model=settings.groq_stt_model,
            language=settings.stt_language,
            min_words_for_auto_answer=settings.min_words_for_auto_answer,
        )
        self.search_service = LiveSearchService(
            enabled=settings.enable_web_search,
            serper_api_key=settings.serper_api_key,
            tavily_api_key=settings.tavily_api_key,
        )
        self.rag = MongoHybridRagEngine(
            enabled=settings.enable_rag_memory,
            mongodb_uri=settings.mongodb_uri,
            db_name=settings.mongodb_db_name,
        )
        self.screen_analyzer = ScreenVisionAnalyzer(
            openrouter_api_key=settings.openrouter_api_key,
        )
        self.brain = OpenRouterBrain(
            api_key=settings.openrouter_api_key,
            groq_api_key=settings.groq_api_key,
            primary_model=settings.openrouter_model,
            fallback_models=settings.openrouter_fallback_models,
            groq_models=settings.groq_llm_models,
            candidate_role=settings.candidate_role,
            answer_language=settings.answer_language,
            default_dsa_language=initial_language,
        )
        self.brain.explain_style = (
            initial_explain_style if initial_explain_style in EXPLAIN_STYLES else "English"
        )
        self.brain.custom_user_context = initial_custom_context.strip()

        self.audio = SpeakerLoopbackListener(
            auto_mode=self.auto_answer,
            silence_threshold_sec=settings.silence_threshold_sec,
            voice_rms_threshold=settings.voice_rms_threshold,
            min_speech_sec=settings.min_speech_duration_sec,
            max_speech_sec=settings.max_speech_duration_sec,
            on_speech_segment=self._on_auto_speech_segment,
            on_status=self._on_audio_status,
            on_level=self._on_audio_level,
        )

    def start(self) -> None:
        missing_notes: list[str] = []
        if not self.settings.has_valid_openrouter_key and not self.settings.has_valid_groq_key:
            missing_notes.append(
                "- **API Key missing:** Paste `OPENROUTER_API_KEY` or `GROQ_API_KEY` in `.env`."
            )
        elif not self.settings.has_valid_groq_key:
            missing_notes.append(
                "- **GROQ_API_KEY optional/recommended:** Add a free key from `https://console.groq.com/keys` in `.env` for live voice transcription & ultra-fast 120B DSA boost."
            )

        if missing_notes and not self.settings.has_valid_openrouter_key and not self.settings.has_valid_groq_key:
            msg = "## ⚠️ Setup Keys in `.env`\n" + "\n".join(missing_notes)
            self.bridge.answer_error.emit(msg)
            if self.companion:
                self.companion.update(status="Keys needed in .env", answer=msg)

        self.audio.start()
        self._executor.submit(self._startup_rag_check)

    def _startup_rag_check(self) -> None:
        # Auto-ingest resume.pdf / resume.txt / resume.md from project root if present & no resume indexed yet
        stats = self.rag.get_stats()
        if int(stats.get("resume_chunks") or 0) == 0:
            for fname in ("resume.pdf", "Resume.pdf", "resume.txt", "resume.md"):
                candidate = PROJECT_ROOT / fname
                if candidate.exists():
                    try:
                        cnt = self.rag.ingest_resume_file(candidate)
                        if cnt > 0:
                            self.bridge.status_changed.emit(
                                f"📄 Auto-indexed {fname} ({cnt} Resume chunks ready!)"
                            )
                            break
                    except Exception:
                        pass
        # Wait briefly if MongoDB background connect was launched
        if self.settings.has_valid_mongodb_uri:
            for _ in range(12):
                if self.rag.is_mongo_connected:
                    break
                threading.Event().wait(0.35)
            if self.rag.is_mongo_connected and not self.brain.custom_user_context:
                cloud_ctx = self.rag.fetch_cloud_custom_context()
                if cloud_ctx:
                    self.brain.custom_user_context = cloud_ctx
        self._emit_rag_badge()

    def _emit_rag_badge(self) -> None:
        self.bridge.rag_badge_changed.emit(
            self.rag.get_short_badge(), self.rag.is_mongo_connected
        )

    def stop(self) -> None:
        if self._current_cancel is not None:
            self._current_cancel.set()
        self.audio.stop()
        if self.companion:
            self.companion.stop()
        self._executor.shutdown(wait=False, cancel_futures=True)

    def _on_audio_status(self, msg: str) -> None:
        if not self.audio.is_manual_recording:
            self.bridge.status_changed.emit(msg)
        if self.companion:
            self.companion.update(status=msg)

    def _on_audio_level(self, rms: float, is_speaking: bool) -> None:
        if is_speaking != self._last_speaking_ui:
            self._last_speaking_ui = is_speaking
            self.bridge.speaking_changed.emit(is_speaking, rms)

    # ---- Multi-Chat & DSA Configuration Actions ----

    def create_new_chat(self) -> None:
        if self._current_cancel is not None:
            self._current_cancel.set()
        if self.audio.is_manual_recording:
            self.audio.cancel_manual_recording()
            self.bridge.recording_state_changed.emit(False)

        self.transcriber.clear_context()
        sess = self.sessions.create_session(mode=self.ui_mode)
        self.bridge.sessions_updated.emit()
        self.bridge.status_changed.emit(
            f"Opened {sess.title} ({self.brain.dsa_language}) — Paste/Copy problem or click [🎙 Listen]!"
        )
        if self.companion:
            self.companion.update(
                badge=f"NEW CHAT ({self.brain.dsa_language})",
                question="New Chat Ready",
                answer="Copy any DSA problem (Ctrl+Shift+V) or start listening!",
            )

    def switch_chat(self, session_id: int) -> None:
        sess = self.sessions.switch_session(session_id)
        self.bridge.sessions_updated.emit()
        self.bridge.status_changed.emit(f"Switched to {sess.title}")
        if self.companion and sess.turns:
            last = sess.turns[-1]
            self.companion.update(
                badge=sess.active_problem_badge or "READY",
                question=last.question,
                answer=last.answer,
            )

    def close_chat(self, session_id: int) -> None:
        if session_id == self.sessions.active_id and self._current_cancel is not None:
            self._current_cancel.set()
        sess = self.sessions.close_session(session_id)
        self.bridge.sessions_updated.emit()
        self.bridge.status_changed.emit(f"Active: {sess.title}")

    def set_ui_mode(self, mode: str) -> None:
        if mode not in {"dsa", "interview"}:
            return
        self.ui_mode = mode
        self.sessions.set_active_mode(mode)
        save_ui_prefs({"ui_mode": mode})
        label = "DSA & LeetCode Solver Panel" if mode == "dsa" else "Spoken Interview Copilot"
        self.bridge.status_changed.emit(f"Mode: {label}")

    def set_dsa_language(self, language: str) -> None:
        if language not in DSA_LANGUAGES:
            return
        self.brain.dsa_language = language
        save_ui_prefs({"dsa_language": language})
        self.bridge.status_changed.emit(f"DSA Language selected: {language}")

    def resolve_active_in_language(self, language: str) -> None:
        self.set_dsa_language(language)
        sess = self.sessions.get_active_session()
        if not sess.original_problem_text.strip():
            self.bridge.status_changed.emit(
                f"Language set to {language} — Paste or copy a problem to solve!"
            )
            return

        prompt = (
            f"Solve the problem completely in **{language}** with Step-by-Step Algorithm, "
            f"Optimal {language} Code, Step-by-Step Dry Run, and Time & Space Complexity:\n\n"
            f"{sess.original_problem_text}"
        )
        self.bridge.question_updated.emit(f"[Re-solve in {language}] {sess.title}")
        self._executor.submit(
            self._generate_answer_for_text,
            prompt,
            "",
            True,  # refresh language-matched editorial code
        )

    def set_dsa_approach(self, approach: str) -> None:
        self.brain.dsa_approach = approach
        self.bridge.status_changed.emit(f"DSA Approach Mode: {approach}")

    def toggle_web_search_mode(self) -> bool:
        self.web_search_all = not self.web_search_all
        label = (
            "🌐 Web: ALL (Searches Google on every question)"
            if self.web_search_all
            else "⚡ Web: FAST (Sub-second answers; auto-searches latest topics only)"
        )
        self.bridge.status_changed.emit(label)
        return self.web_search_all

    def set_explain_style(self, style: str) -> None:
        if style in EXPLAIN_STYLES:
            self.brain.explain_style = style
            save_ui_prefs({"explain_style": style})
            self.bridge.status_changed.emit(f"Explanation Style: {style}")

    def set_custom_user_context(self, context_text: str) -> None:
        cleaned = context_text.strip()
        self.brain.custom_user_context = cleaned
        save_ui_prefs({"custom_user_context": cleaned})
        self.rag.sync_custom_context_to_cloud(cleaned)
        if cleaned:
            preview = cleaned.replace("\n", " ")[:48]
            self.bridge.status_changed.emit(f"📌 Custom Context Active: {preview}...")
        else:
            self.bridge.status_changed.emit("📌 Custom Context cleared.")

    def connect_mongodb_uri(self, uri: str) -> None:
        clean_uri = uri.strip()
        if not clean_uri:
            return
        self.bridge.status_changed.emit("Connecting to MongoDB & syncing RAG memory...")

        def _worker() -> None:
            ok, msg = self.rag.connect_mongodb(clean_uri, self.settings.mongodb_db_name)
            if ok:
                try:
                    save_env_variable("MONGODB_URI", clean_uri)
                except Exception:
                    pass
                if self.brain.custom_user_context:
                    self.rag.sync_custom_context_to_cloud(self.brain.custom_user_context)
            self._emit_rag_badge()
            self.bridge.status_changed.emit(msg)

        self._executor.submit(_worker)

    def ingest_resume_input(self, raw_text_or_path: str) -> None:
        cleaned = raw_text_or_path.strip().strip('"').strip("'")
        if not cleaned:
            return

        def _worker() -> None:
            try:
                maybe_path = Path(cleaned)
                if len(cleaned) < 260 and "\n" not in cleaned and maybe_path.exists():
                    count = self.rag.ingest_resume_file(maybe_path)
                else:
                    count = self.rag.ingest_resume_text(cleaned)
                self._emit_rag_badge()
                if count > 0:
                    sync_tag = " + Synced to MongoDB!" if self.rag.is_mongo_connected else " (Local Hot RAM ready!)"
                    self.bridge.status_changed.emit(
                        f"📄 Resume Indexed ({count} semantic chunks){sync_tag}"
                    )
                else:
                    self.bridge.status_changed.emit("Could not extract text from Resume input.")
            except Exception as exc:
                self.bridge.status_changed.emit(f"Resume import error: {exc}")

        self._executor.submit(_worker)

    def ingest_kb_doc_input(self, raw_text_or_path: str) -> None:
        cleaned = raw_text_or_path.strip().strip('"').strip("'")
        if not cleaned:
            return

        def _worker() -> None:
            try:
                maybe_path = Path(cleaned)
                if len(cleaned) < 260 and "\n" not in cleaned and maybe_path.exists():
                    count = self.rag.ingest_knowledge_doc_file(maybe_path)
                else:
                    count = self.rag.ingest_knowledge_doc_text(cleaned, doc_label="Project Q&A")
                self._emit_rag_badge()
                if count > 0:
                    sync_tag = " + Synced to MongoDB!" if self.rag.is_mongo_connected else " (Local Hot RAM ready!)"
                    self.bridge.status_changed.emit(
                        f"📚 Indexed Q&A/Project Doc ({count} chunks — Resume safe!){sync_tag}"
                    )
                else:
                    self.bridge.status_changed.emit("Could not extract text from Q&A/Project input.")
            except Exception as exc:
                self.bridge.status_changed.emit(f"Q&A/Doc import error: {exc}")

        self._executor.submit(_worker)

    def add_rag_task_or_note(self, note_text: str) -> None:
        ch = self.rag.add_task_or_note(note_text)
        if ch is not None:
            self._emit_rag_badge()
            sync_tag = " (Synced to MongoDB)" if self.rag.is_mongo_connected else ""
            self.bridge.status_changed.emit(f"📌 Saved Meeting Task / Memory{sync_tag}!")

    def preview_rag_memory(self) -> None:
        md = "## 🧠 MongoDB & Hybrid RAG Memory Overview\n\n" + self.rag.get_resume_preview_markdown()
        self.bridge.answer_error.emit(md)
        self.bridge.status_changed.emit("Showing indexed Resume & Meeting RAG memory.")

    def clear_resume_memory(self) -> None:
        self.rag.clear_category("resume")
        self._emit_rag_badge()
        self.bridge.status_changed.emit("Cleared indexed Resume chunks.")

    # ---- Primary Voice & Text Actions ----

    def handle_primary_action(self) -> None:
        if self.audio.is_manual_recording:
            wav_segments = self.audio.stop_manual_recording()
            self.bridge.recording_state_changed.emit(False)
            if not wav_segments:
                self.bridge.status_changed.emit("Too short / no audio heard — try again.")
                return
            self._executor.submit(self._process_manual_recording, wav_segments)
            return

        if not self.auto_answer:
            if self._current_cancel is not None:
                self._current_cancel.set()
            self.audio.start_manual_recording()
            self.bridge.recording_state_changed.emit(True)
            self.bridge.status_changed.emit(
                "Listening to FULL question... Click [⏹ Stop & Answer] when finished!"
            )
            self.bridge.question_updated.emit(
                "Recording interviewer's voice... (pauses won't cut off)"
            )
            if self.companion:
                self.companion.update(
                    badge="LISTENING",
                    question="Recording full question...",
                )
        else:
            self.audio.flush_auto_now()
            self._executor.submit(self._answer_from_latest_context)

    def cancel_manual_listen(self) -> None:
        if self.audio.is_manual_recording:
            self.audio.cancel_manual_recording()
            self.bridge.recording_state_changed.emit(False)
            self.bridge.status_changed.emit("Recording discarded — Standby")
            self.bridge.question_updated.emit("Discarded. Click [🎙 Listen] for next question.")

    def toggle_auto_mode(self) -> None:
        if self.audio.is_manual_recording:
            self.audio.cancel_manual_recording()
            self.bridge.recording_state_changed.emit(False)

        self.auto_answer = not self.auto_answer
        self.audio.set_auto_mode(self.auto_answer)
        self.bridge.auto_mode_changed.emit(self.auto_answer)
        if self.auto_answer:
            self.bridge.status_changed.emit("AUTO Mode ON — Listening automatically")
        else:
            self.bridge.status_changed.emit(
                "MANUAL Mode — Click [🎙 Listen] or press Ctrl+Shift+Space"
            )

    def cycle_interview_track(self) -> None:
        new_track = self.brain.cycle_track()
        self.bridge.track_changed.emit(new_track)
        self.bridge.status_changed.emit(f"Interview Role Focus: {new_track}")

    def submit_pasted_or_typed_question(self, raw_text: str) -> None:
        cleaned = raw_text.strip()
        if not cleaned:
            return
        if self.audio.is_manual_recording:
            self.audio.cancel_manual_recording()
            self.bridge.recording_state_changed.emit(False)

        self.transcriber.record_turn(cleaned)
        self.bridge.question_updated.emit(cleaned)
        if self.companion:
            self.companion.update(question=cleaned)
        self._executor.submit(self._generate_answer_for_text, cleaned, "", False)

    def submit_screen_capture(
        self,
        jpeg_bytes: bytes,
        png_bytes: bytes = b"",
        user_note: str = "",
    ) -> None:
        if not jpeg_bytes and not png_bytes:
            self.bridge.status_changed.emit("Screen capture was empty — try again!")
            return
        if self.audio.is_manual_recording:
            self.audio.cancel_manual_recording()
            self.bridge.recording_state_changed.emit(False)

        note_clean = user_note.strip()
        preview_q = f"📸 Analyzing open screen... ({note_clean})" if note_clean else "📸 Analyzing open screen for question..."
        self.bridge.question_updated.emit(preview_q)
        self.bridge.answer_started.emit("📸 Reading open screen (Vision AI + OCR)...")
        self._executor.submit(self._process_screen_capture, jpeg_bytes, png_bytes, note_clean)

    def _process_screen_capture(
        self,
        jpeg_bytes: bytes,
        png_bytes: bytes,
        user_note: str,
    ) -> None:
        try:
            res = self.screen_analyzer.analyze_screen(
                jpeg_bytes=jpeg_bytes,
                png_bytes=png_bytes,
                user_note=user_note,
                preferred_language=self.brain.dsa_language,
            )
        except Exception as exc:
            self.bridge.status_changed.emit("Screen Solve failed")
            self.bridge.answer_error.emit(f"**Screen Solve Error:** {exc}")
            return

        extracted = res.extracted_text.strip()
        if not extracted and not user_note:
            self.bridge.status_changed.emit("No readable text found on screen")
            self.bridge.answer_error.emit(
                "**Screen Solve:** Could not detect any readable question or code on the open screen."
            )
            return

        q_type = (res.question_type or "INTERVIEW").upper()
        title = res.title.strip() or "Screen Question"
        parts = [f"[Screen {q_type}: {title}]"]
        if extracted:
            parts.append(extracted)
        if user_note:
            parts.append(f"[My Note / Extra Context]: {user_note}")
        question_text = "\n\n".join(parts)

        self.transcriber.record_turn(question_text)
        self.bridge.question_updated.emit(question_text)
        if self.companion:
            self.companion.update(question=question_text)

        force_dsa_override: bool | None = None
        if q_type == "CODING":
            force_dsa_override = True
        elif q_type in {"MCQ", "INTERVIEW", "ERROR"}:
            force_dsa_override = False

        self._generate_answer_for_text(
            question_text,
            "",
            force_fresh_dsa_search=(q_type == "CODING"),
            force_dsa_override=force_dsa_override,
        )

    def clear_all(self) -> None:
        if self._current_cancel is not None:
            self._current_cancel.set()
        if self.audio.is_manual_recording:
            self.audio.cancel_manual_recording()
            self.bridge.recording_state_changed.emit(False)
        self.transcriber.clear_context()
        self.sessions.clear_active_session()
        self.bridge.sessions_updated.emit()
        self.bridge.question_updated.emit("Cleared — Ready for next question.")
        self.bridge.status_changed.emit("Current chat cleared.")
        if self.companion:
            self.companion.update(badge="READY", question="Waiting...", answer="Chat cleared.")

    # ---- Worker Pipelines ----

    def _process_manual_recording(self, wav_segments: list[tuple[bytes, float]]) -> None:
        total_dur = sum(d for _, d in wav_segments)
        self.bridge.status_changed.emit(f"Transcribing full question ({total_dur:.1f}s)...")
        parts: list[str] = []
        try:
            for wav_bytes, _ in wav_segments:
                piece = self.transcriber.transcribe_wav(wav_bytes)
                if piece:
                    parts.append(piece)
        except Exception as exc:
            self.bridge.status_changed.emit("Transcription error")
            self.bridge.answer_error.emit(f"**STT Error:** {exc}")
            return

        full_question = " ".join(parts).strip()
        if not full_question:
            self.bridge.status_changed.emit("No clear speech detected in recording.")
            self.bridge.question_updated.emit(
                "No speech heard — make sure call/video audio is playing in your earphones."
            )
            return

        _, earlier_ctx = self.transcriber.get_recent_context()
        self.transcriber.record_turn(full_question)
        self.bridge.question_updated.emit(full_question)
        if self.companion:
            self.companion.update(question=full_question)

        self._generate_answer_for_text(full_question, earlier_ctx, False)

    def _on_auto_speech_segment(self, wav_bytes: bytes, duration_sec: float) -> None:
        self._executor.submit(self._process_auto_segment, wav_bytes, duration_sec)

    def _process_auto_segment(self, wav_bytes: bytes, duration_sec: float) -> None:
        try:
            self.bridge.status_changed.emit(f"Transcribing ({duration_sec:.1f}s)...")
            text = self.transcriber.transcribe_wav(wav_bytes)
        except Exception as exc:
            self.bridge.status_changed.emit("Transcription error")
            self.bridge.answer_error.emit(f"**STT Error:** {exc}")
            return

        if not text:
            self.bridge.status_changed.emit("AUTO Listening...")
            return

        self.transcriber.record_turn(text)
        self.bridge.question_updated.emit(text)
        if self.companion:
            self.companion.update(question=text)

        if self.auto_answer and self.transcriber.should_auto_answer(text):
            self._answer_from_latest_context()
        else:
            self.bridge.status_changed.emit("Ignored filler (Press Ctrl+Shift+Space to answer)")

    def _answer_from_latest_context(self) -> None:
        latest_q, earlier_ctx = self.transcriber.get_recent_context()
        if not latest_q:
            self.bridge.status_changed.emit("Nothing recorded yet — press Ctrl+Shift+Space!")
            return
        self._generate_answer_for_text(latest_q, earlier_ctx, False)

    def _generate_answer_for_text(
        self,
        question_text: str,
        earlier_ctx: str,
        force_fresh_dsa_search: bool = False,
        force_dsa_override: bool | None = None,
    ) -> None:
        with self._stream_lock:
            if self._current_cancel is not None:
                self._current_cancel.set()
            cancel_event = threading.Event()
            self._current_cancel = cancel_event

        selected_lang = self.brain.dsa_language
        selected_approach = self.brain.dsa_approach
        selected_explain = self.brain.explain_style
        current_ui_mode = self.ui_mode

        is_new_problem = (
            force_fresh_dsa_search
            or self.search_service.is_new_standalone_problem(question_text)
        )

        session_id, turn_idx, prior_history, cached_grounding, orig_problem = (
            self.sessions.start_turn(
                question=question_text,
                language=selected_lang,
                approach=selected_approach if current_ui_mode == "dsa" else self.brain.active_track,
                replace_problem_anchor=is_new_problem and not force_fresh_dsa_search,
            )
        )

        is_dsa = (
            force_dsa_override
            if force_dsa_override is not None
            else ((current_ui_mode == "dsa") or self.brain.is_coding_prompt(question_text))
        )
        if is_dsa:
            is_cross_question = bool(prior_history) and not is_new_problem
        else:
            is_cross_question = bool(prior_history) and self.brain.is_spoken_cross_question(
                question_text, prior_history[-1] if prior_history else None
            )

        self.bridge.answer_started.emit(
            f"Answering Cross-Question using Chat Reference ({selected_lang})..."
            if (is_cross_question and is_dsa)
            else (
                "Answering Interview Follow-Up with Context..."
                if is_cross_question
                else (
                    f"Searching Google & LeetCode ({selected_lang})..."
                    if is_dsa
                    else "Searching & generating senior answer..."
                )
            )
        )
        if self.companion:
            self.companion.update(
                badge=f"SOLVING ({selected_lang})" if is_dsa else "THINKING",
                question=question_text,
                answer="Searching Google & Official LeetCode Optimal Solutions...",
            )

        # Fast <3ms Hot-RAM Hybrid RAG lookup (Resume, Projects, Meeting Tasks & Past Q&As)
        rag_res = self.rag.retrieve_relevant_context(question_text, is_dsa=is_dsa)
        rag_ctx = rag_res.formatted_context
        rag_badge = rag_res.badge_label

        search_ctx = ""
        search_provider = ""
        matched_problem_badge = ""

        if self.settings.enable_web_search:
            if is_dsa:
                if (
                    cached_grounding
                    and not force_fresh_dsa_search
                    and self.search_service.is_ContextualFollowup(
                        question_text, bool(prior_history)
                    )
                ):
                    search_ctx = cached_grounding
                    search_provider = "Cached LeetCode Context"
                else:
                    target_query_text = orig_problem if force_fresh_dsa_search and orig_problem else question_text
                    dsa_grounding = self.search_service.search_dsa_grounding(
                        target_query_text,
                        coding_language=selected_lang,
                        has_chat_history=bool(prior_history) and not force_fresh_dsa_search,
                    )
                    search_ctx = dsa_grounding.context_for_llm or cached_grounding
                    search_provider = dsa_grounding.provider
                    matched_problem_badge = dsa_grounding.badge_text
                    if dsa_grounding.badge_text or search_ctx:
                        self.sessions.update_turn_grounding(
                            session_id,
                            turn_idx,
                            matched_badge=dsa_grounding.badge_text,
                            grounding_context=search_ctx,
                        )
                        if session_id == self.sessions.active_id:
                            self.bridge.sessions_updated.emit()
            elif (
                len(question_text) < 360
                and not rag_res.kb_strong_match
                and not self.brain.is_logistics_only(question_text)
            ):
                need_web = (
                    self.web_search_all
                    or self.search_service.should_search_fast_interview(question_text)
                )
                if need_web:
                    search_ctx, search_provider = self.search_service.search_formatted(question_text)

        if cancel_event.is_set():
            return

        full_text_parts: list[str] = []

        def _on_model(model_tag: str) -> None:
            extras = [x for x in (search_provider, rag_badge) if x]
            src_tag = (" + " + " + ".join(extras)) if extras else ""
            info_str = f"{model_tag}{src_tag}"
            self.sessions.update_turn_grounding(
                session_id, turn_idx, model_info=info_str
            )
            status_str = f"Streaming ({info_str})"
            if session_id == self.sessions.active_id:
                self.bridge.status_changed.emit(status_str)
            if self.companion:
                self.companion.update(status=status_str, badge=f"{selected_lang} LIVE" if is_dsa else "LIVE")

        def _on_delta(delta: str) -> None:
            full_text_parts.append(delta)
            self.sessions.append_turn_delta(session_id, turn_idx, delta)
            if session_id == self.sessions.active_id:
                self.bridge.answer_delta.emit(delta)
            if self.companion:
                self.companion.update(answer="".join(full_text_parts))

        try:
            final_answer = self.brain.stream_answer(
                latest_question=question_text,
                earlier_context=earlier_ctx,
                search_context=search_ctx,
                rag_context=rag_ctx,
                chat_history=prior_history,
                ui_mode="dsa" if is_dsa else current_ui_mode,
                coding_language=selected_lang,
                approach_style=selected_approach,
                explain_style=selected_explain,
                force_coding_mode=is_dsa,
                cancel_event=cancel_event,
                on_delta=_on_delta,
                on_model_used=_on_model,
            )
            if not cancel_event.is_set():
                if final_answer.strip() and not is_cross_question:
                    self.rag.record_qa_turn_async(
                        question=question_text,
                        answer=final_answer,
                        mode="dsa" if is_dsa else "interview",
                        matched_badge=matched_problem_badge,
                    )
                    self._emit_rag_badge()
                if session_id == self.sessions.active_id:
                    self.bridge.answer_finished.emit()
                    self.bridge.sessions_updated.emit()
                    done_msg = (
                        f"Solved in {selected_lang}! (Ask cross-questions anytime in this chat, or click [＋ New Chat])"
                        if is_dsa
                        else (
                            "AUTO Listening (Context Active)..."
                            if self.auto_answer
                            else "Ready — Ask follow-up via [🎙 Listen] / [⌨ Paste] or click [＋ New Chat]"
                        )
                    )
                    self.bridge.status_changed.emit(done_msg)
                    if self.companion:
                        self.companion.update(status=done_msg, badge="READY")
        except Exception as exc:
            if not cancel_event.is_set():
                err_md = f"**AI Error:** {exc}"
                self.sessions.set_turn_error(session_id, turn_idx, err_md)
                if session_id == self.sessions.active_id:
                    self.bridge.answer_error.emit(err_md)
                    self.bridge.status_changed.emit("Error — try again")
                if self.companion:
                    self.companion.update(badge="ERROR", answer=err_md)


def main() -> int:
    ensure_env_file()
    settings = load_settings()
    prefs = load_ui_prefs()

    initial_mode = str(prefs.get("ui_mode") or settings.default_ui_mode or "dsa").lower()
    if initial_mode not in {"dsa", "interview"}:
        initial_mode = "dsa"

    initial_lang = str(prefs.get("dsa_language") or settings.default_dsa_language or "C++")
    if initial_lang not in DSA_LANGUAGES:
        initial_lang = "C++"

    initial_explain = str(prefs.get("explain_style") or "English")
    if initial_explain not in EXPLAIN_STYLES:
        initial_explain = "English"

    initial_custom_ctx = str(prefs.get("custom_user_context") or "").strip()

    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)

    companion: CompanionWebServer | None = None
    companion_url: str | None = None
    if settings.enable_web_companion:
        companion = CompanionWebServer(port=settings.web_companion_port)
        companion_url = companion.start()

    bridge = UiBridge()
    coordinator = MeetingAssistantCoordinator(
        settings=settings,
        bridge=bridge,
        companion=companion,
        initial_ui_mode=initial_mode,
        initial_language=initial_lang,
        initial_explain_style=initial_explain,
        initial_custom_context=initial_custom_ctx,
    )

    def _quit_cleanly() -> None:
        coordinator.stop()
        hud.unregister_global_hotkeys()
        app.quit()

    hud = StealthOverlayWindow(
        on_primary_action=coordinator.handle_primary_action,
        on_cancel_listen=coordinator.cancel_manual_listen,
        on_submit_text=coordinator.submit_pasted_or_typed_question,
        on_screen_solve=coordinator.submit_screen_capture,
        on_toggle_auto=coordinator.toggle_auto_mode,
        on_cycle_track=coordinator.cycle_interview_track,
        on_clear=coordinator.clear_all,
        on_quit=_quit_cleanly,
        on_new_chat=coordinator.create_new_chat,
        on_switch_chat=coordinator.switch_chat,
        on_close_chat=coordinator.close_chat,
        on_change_ui_mode=coordinator.set_ui_mode,
        on_change_language=coordinator.set_dsa_language,
        on_resolve_in_language=coordinator.resolve_active_in_language,
        on_change_approach=coordinator.set_dsa_approach,
        on_change_explain_style=coordinator.set_explain_style,
        on_toggle_web_mode=coordinator.toggle_web_search_mode,
        on_set_custom_context=coordinator.set_custom_user_context,
        on_connect_mongodb=coordinator.connect_mongodb_uri,
        on_ingest_resume=coordinator.ingest_resume_input,
        on_ingest_kb_doc=coordinator.ingest_kb_doc_input,
        on_add_rag_note=coordinator.add_rag_task_or_note,
        on_preview_rag=coordinator.preview_rag_memory,
        on_clear_resume=coordinator.clear_resume_memory,
        on_copy_code=coordinator.sessions.extract_latest_code,
        get_active_session=coordinator.sessions.get_active_session,
        get_sessions_summary=coordinator.sessions.list_sessions_summary,
        get_memory_status=coordinator.sessions.get_active_memory_status,
        get_record_seconds=lambda: coordinator.audio.manual_elapsed_sec,
        companion_url=companion_url,
        initial_ui_mode=initial_mode,
        initial_language=initial_lang,
        initial_explain_style=initial_explain,
        initial_custom_context=initial_custom_ctx,
        initial_mongodb_uri=settings.mongodb_uri,
        initial_rag_badge=coordinator.rag.get_short_badge(),
    )

    bridge.status_changed.connect(hud.set_status)
    bridge.speaking_changed.connect(hud.set_speaking_indicator)
    bridge.recording_state_changed.connect(hud.set_recording_state)
    bridge.question_updated.connect(hud.set_question)
    bridge.answer_started.connect(hud.begin_answer)
    bridge.answer_delta.connect(hud.append_answer_delta)
    bridge.answer_finished.connect(hud.finish_answer)
    bridge.answer_error.connect(hud.show_error_or_setup)
    bridge.auto_mode_changed.connect(hud.set_auto_mode)
    bridge.track_changed.connect(hud.set_track_badge)
    bridge.sessions_updated.connect(hud.refresh_sessions_bar)
    bridge.problem_badge_changed.connect(hud.set_problem_badge)
    bridge.rag_badge_changed.connect(hud.set_rag_badge)

    hud.set_auto_mode(settings.auto_answer_enabled)
    hud.refresh_sessions_bar()
    hud.show()
    hud.apply_win32_stealth()
    hud.register_global_hotkeys(app)

    coordinator.start()

    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
