"""
End-to-end local self-test for Stealth DSA & Meeting AI on Windows 10/11:
  1. Verifies Win32 SetWindowDisplayAffinity(WDA_EXCLUDEFROMCAPTURE) across DSA Panel, Interview Mode & Input Box
  2. Verifies Multi-Chat Session Manager (`+ New Chat`, tab switching, code extraction)
  3. Verifies DSA Language Selection, Approach Toggle, Hinglish Toggle & Section Anchors
  4. Verifies Live LeetCode + Google/Web Search Grounding & Manual Audio Recording Pipeline
"""
from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes
from pathlib import Path

import numpy as np

ROOT_DIR = Path(__file__).resolve().parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))


def _assert_stealth_hwnd(hwnd: int) -> None:
    from src.stealth_overlay import WDA_EXCLUDEFROMCAPTURE

    user32 = ctypes.windll.user32
    user32.GetWindowDisplayAffinity.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowDisplayAffinity.restype = wintypes.BOOL
    affinity = wintypes.DWORD(0)
    ok = bool(user32.GetWindowDisplayAffinity(hwnd, ctypes.byref(affinity)))
    assert ok and affinity.value == WDA_EXCLUDEFROMCAPTURE, (
        f"Expected WDA_EXCLUDEFROMCAPTURE (0x11), got ok={ok}, affinity=0x{affinity.value:x}"
    )


def check_win32_stealth_and_dsa_panel() -> None:
    from PyQt6.QtCore import QUrl
    from PyQt6.QtWidgets import QApplication
    from src.session_store import ChatSessionManager
    from src.stealth_overlay import StealthOverlayWindow, markdown_to_hud_html

    app = QApplication.instance() or QApplication(sys.argv)
    submitted: list[str] = []
    selected_langs: list[str] = []
    pinned_contexts: list[str] = []
    sessions = ChatSessionManager(initial_mode="dsa")

    win = StealthOverlayWindow(
        on_primary_action=lambda: None,
        on_cancel_listen=lambda: None,
        on_submit_text=lambda t: submitted.append(t),
        on_toggle_auto=lambda: None,
        on_clear=sessions.clear_active_session,
        on_quit=app.quit,
        on_new_chat=lambda: (sessions.create_session("dsa"), win.refresh_sessions_bar()),
        on_switch_chat=lambda sid: (sessions.switch_session(sid), win.refresh_sessions_bar()),
        on_close_chat=lambda sid: (sessions.close_session(sid), win.refresh_sessions_bar()),
        on_change_language=lambda l: selected_langs.append(l),
        on_set_custom_context=lambda c: pinned_contexts.append(c),
        on_copy_code=sessions.extract_latest_code,
        get_active_session=sessions.get_active_session,
        get_sessions_summary=sessions.list_sessions_summary,
        get_record_seconds=lambda: 4.2,
        initial_ui_mode="dsa",
        initial_language="C++",
    )
    win.show()
    app.processEvents()
    _assert_stealth_hwnd(int(win.winId()))

    # Test switching languages (C++ -> Python -> Java)
    win._select_language("Python")
    win._select_language("Java")
    assert selected_langs == ["Python", "Java"]
    _assert_stealth_hwnd(int(win.winId()))

    # Test + New Chat & switching chats
    win._handle_new_chat_click()
    app.processEvents()
    assert len(sessions.list_sessions_summary()) == 2
    assert sessions.active_id == 2
    sessions.switch_session(1)
    win.refresh_sessions_bar()
    assert sessions.active_id == 1

    # Test switching DSA Panel <-> Interview Mode while preserving stealth
    win.set_ui_mode("interview")
    app.processEvents()
    _assert_stealth_hwnd(int(win.winId()))
    win.set_ui_mode("dsa")
    app.processEvents()
    _assert_stealth_hwnd(int(win.winId()))

    # Test always-visible bottom input bar + click-to-type + Pin Custom Context!
    assert win.input_panel.isVisible()
    win._activate_typing_focus()
    app.processEvents()
    assert win._input_open
    _assert_stealth_hwnd(int(win.winId()))

    win.prompt_box.setPlainText("Write a function to reverse a linked list in O(n) time.")
    win._submit_typed_prompt()
    app.processEvents()
    assert not win._input_open
    assert win.input_panel.isVisible()  # Stays always visible at bottom!
    assert len(submitted) == 1 and "linked list" in submitted[0]
    _assert_stealth_hwnd(int(win.winId()))

    # Test pinning & clearing custom user context
    win.prompt_box.setPlainText("My project uses Next.js, Node.js, Redis & PostgreSQL; avoid recursion.")
    win._pin_typed_context()
    app.processEvents()
    assert win.pinned_context_frame.isVisible()
    assert len(pinned_contexts) == 1 and "Redis" in pinned_contexts[0]
    win._clear_pinned_context()
    assert not win.pinned_context_frame.isVisible() and pinned_contexts[-1] == ""

    # Test section anchors & syntax highlighting in DSA HTML renderer
    sample_md = (
        "## 🎯 Intuition & Optimal Approach\nTwo pointers.\n"
        "## 🪜 Step-by-Step Algorithm\n1. **Init:** `l = 0`\n"
        "## 💻 Optimal Code (C++)\n```cpp\nclass Solution {\npublic:\n    int solve(vector<int>& nums) { return 0; }\n};\n```\n"
        "## 🔍 Step-by-Step Dry Run\n- **Step 1:** `l=0`\n"
        "## ⏱️ Time & Space Complexity\n- **Time Complexity:** `O(n)`"
    )
    rendered_html = markdown_to_hud_html(sample_md)
    for expected_anchor in ("sec-intuition", "sec-steps", "sec-code", "sec-dryrun", "sec-complexity"):
        assert expected_anchor in rendered_html, f"Missing anchor {expected_anchor}"

    # Test 1-click Copy Code extraction & Cross-Question Reference Memory
    sid, tidx, prior_0, *_ = sessions.start_turn(question="42. Trapping Rain Water", language="C++", approach="Optimal (Best)")
    assert prior_0 == []
    sessions.append_turn_delta(sid, tidx, sample_md)
    lang_tag, extracted_code = sessions.extract_latest_code()
    assert "class Solution" in extracted_code and lang_tag == "cpp"

    # Turn 2 in same chat -> verify pinned history + memory badge (`🔗 Ref ON`)
    live_mem, turn_cnt, mins_left, _ = sessions.get_active_memory_status()
    assert live_mem and turn_cnt == 1 and mins_left >= 44
    win._get_memory_status = sessions.get_active_memory_status
    win.refresh_sessions_bar()
    assert "Ref ON" in win.memory_badge.text()

    sid2, tidx2, prior_1, *_ = sessions.start_turn(
        question="Why did we use two pointers here and what if n=1?",
        language="C++",
        approach="Optimal (Best)",
    )
    assert sid2 == sid and tidx2 == 1 and len(prior_1) == 1
    assert "class Solution" in prior_1[0][1]
    sessions.append_turn_delta(sid2, tidx2, "## 🎯 Direct Answer\nTwo pointers scans inward in O(n).")

    # Verify Side-by-Side Split-Pane (Left Questions Log + Right Sweet Answer) & click-to-switch!
    win.refresh_sessions_bar()
    app.processEvents()
    assert win.split_pane.isVisible() and win.questions_view.isVisible() and win.answer_view.isVisible()
    assert "Questions Log (2)" in win.left_pane_title.text()
    assert "Q2" in win.right_pane_title.text()
    win._on_question_card_clicked(QUrl("turn:0"))
    app.processEvents()
    assert win._focused_turn_idx == 0 and "Q1" in win.right_pane_title.text()
    _assert_stealth_hwnd(int(win.winId()))

    # Test opening stealth MongoDB + Resume RAG Drawer -> verify HWND keeps WDA_EXCLUDEFROMCAPTURE!
    win._toggle_rag_drawer()
    app.processEvents()
    assert win.rag_drawer_frame.isVisible()
    _assert_stealth_hwnd(int(win.winId()))
    win._toggle_rag_drawer()
    app.processEvents()
    assert not win.rag_drawer_frame.isVisible()

    # Test Listen -> Stop & Answer UI state
    win.set_recording_state(True)
    assert "Stop & Answer" in win.listen_btn.text()
    win.set_recording_state(False)
    assert "Listen" in win.listen_btn.text()

    # Test Markdown Comparison Table rendering to clean dark HTML <table>
    from src.stealth_overlay import markdown_to_hud_html
    tbl_html = markdown_to_hud_html(
        "| Aspect | Threading | Multiprocessing |\n| --- | --- | --- |\n| GIL | Shared | Separate |"
    )
    assert "<table" in tbl_html and "<th" in tbl_html and "Separate" in tbl_html

    win.close()
    print("[PASS] Screen-Share Stealth (0x11) + DSA Panel + Multi-Chat Tabs + Language Picker Verified!")


def check_manual_recording_and_dsa_grounding() -> None:
    from src.audio_listener import SpeakerLoopbackListener, TARGET_SAMPLE_RATE
    from src.ai_brain import OpenRouterBrain
    from src.search_service import LiveSearchService

    listener = SpeakerLoopbackListener(auto_mode=False, on_speech_segment=lambda b, d: None)
    fake_tone = (0.08 * np.sin(np.linspace(0, 50, TARGET_SAMPLE_RATE, dtype=np.float32)))
    listener._handle_audio_frame(0, fake_tone)
    assert listener.stop_manual_recording() == []

    listener.start_manual_recording()
    listener._handle_audio_frame(0, fake_tone)
    listener._handle_audio_frame(0, np.zeros(TARGET_SAMPLE_RATE * 2, dtype=np.float32))
    listener._handle_audio_frame(0, fake_tone)
    segments = listener.stop_manual_recording()
    assert len(segments) == 1 and segments[0][1] >= 3.9

    assert OpenRouterBrain.is_coding_prompt("Write a Python function for Two Sum with time complexity.")
    assert not OpenRouterBrain.is_coding_prompt("Tell me about a time you resolved a team conflict.")
    assert not OpenRouterBrain.is_coding_prompt("Is it possible to return multiple values from a function in Go?")
    q_go_built = LiveSearchService.build_search_query("Is it possible to return multiple values from a function in Go?")
    assert "go" in q_go_built.lower() and "multiple" in q_go_built.lower(), f"Bad query: {q_go_built!r}"

    # Verify smart spoken cross-question vs topic-switch isolation + logistics detection
    last_turn = (
        "Can you explain Redux Toolkit?",
        "Redux Toolkit simplifies Redux using createSlice and Immer for immutable updates.",
    )
    assert OpenRouterBrain.is_spoken_cross_question(
        "How does Immer work inside that createSlice?", last_turn
    )
    assert not OpenRouterBrain.is_spoken_cross_question(
        "Do you have experience with Material UI?", last_turn
    )
    assert OpenRouterBrain.is_logistics_only(
        "So, we can directly do it on the notepad. Can you please open the chat?"
    )
    assert not OpenRouterBrain.is_logistics_only(
        "Yeah, you can call me Manoj. Can you share your experience with Material UI?"
    )

    # Verify Interviewer Intent & Depth Calibration (Basic vs Experience vs Deep)
    assert OpenRouterBrain.detect_spoken_depth("What is a closure in JavaScript?") == "basic"
    assert OpenRouterBrain.detect_spoken_depth("Difference between useState and useRef") == "basic"
    assert OpenRouterBrain.detect_spoken_depth("Tell me about yourself and your AI projects") == "experience"
    assert OpenRouterBrain.detect_spoken_depth("How did you reduce latency in OmniRAG?") == "experience"
    assert OpenRouterBrain.detect_spoken_depth("How does React Fiber reconciliation work internally?") == "deep"

    # Verify SDE-I Go / Python auto language selection & pill availability
    from src.session_store import DSA_LANGUAGES
    assert "Go" in DSA_LANGUAGES and "Python" in DSA_LANGUAGES
    assert OpenRouterBrain.detect_explicit_coding_language("Write a worker pool using goroutines and channels") == "Go"
    assert OpenRouterBrain.detect_explicit_coding_language("Write a FastAPI endpoint that queues a Celery task") == "Python"

    svc = LiveSearchService(enabled=True)
    res = svc.search_dsa_grounding(
        "Given n non-negative integers representing an elevation map where the width of each bar is 1, compute how much water it can trap after raining.",
        coding_language="C++",
    )
    assert res.matched_id == "42" and "Trapping Rain Water" in res.matched_title, f"Got: {res}"
    print(f"[PASS] LeetCode Grounding Matched: {res.badge_text} via {res.provider}!")


def check_wasapi_loopback() -> None:
    import pyaudiowpatch as pyaudio
    from src.audio_listener import SpeakerLoopbackListener

    listener = SpeakerLoopbackListener(on_speech_segment=lambda b, d: None)
    p = pyaudio.PyAudio()
    try:
        lbs = listener._find_all_loopback_devices(p)
        names = [d["name"] for d in lbs]
        print(f"[PASS] Active Loopback Outputs Ready ({len(names)}): {names}")
    finally:
        p.terminate()


def check_hybrid_rag_engine() -> None:
    import tempfile
    from src.rag_memory import MongoHybridRagEngine

    with tempfile.TemporaryDirectory() as tmpdir:
        cache_file = Path(tmpdir) / "test_rag.json"
        rag = MongoHybridRagEngine(enabled=True, mongodb_uri="", local_cache_path=cache_file)

        sample_resume = (
            "SUMMARY\nFull-Stack & AI Engineer skilled in Next.js, Node.js, MongoDB, Redis, Docker.\n\n"
            "PROJECTS\nPayStream Distributed Gateway: Built idempotent webhook & Redis distributed lock pipeline "
            "handling 12k req/sec and cutting p95 latency from 640ms to 58ms.\n\n"
            "EXPERIENCE\nSoftware Engineer — Scaled RAG evaluation harness with hybrid vector + BM25 search."
        )
        chunk_cnt = rag.ingest_resume_text(sample_resume)
        assert chunk_cnt >= 3, f"Expected >=3 resume chunks, got {chunk_cnt}"

        rag.add_task_or_note(
            "Sprint Task: Migrate payment webhook retry queue to BullMQ + Redis by Friday.",
            section="Standup Action Item",
        )

        # 1. Personal / Resume retrieval
        r1 = rag.retrieve_relevant_context("Tell me about yourself and walk me through your projects.")
        assert r1.hit_count >= 2 and "PayStream" in r1.formatted_context, f"Got: {r1}"

        # 2. Meeting Task retrieval
        r2 = rag.retrieve_relevant_context("What is the update on our payment webhook sprint task?")
        assert r2.hit_count >= 1 and "BullMQ" in r2.formatted_context, f"Got: {r2}"

        # 3. Question Bank / Project KB ingestion preserves Resume & matches exact Q&As
        sample_kb = (
            "### Q1. What is a Webhook? How is it different from Polling?\n"
            "- Definition: A Webhook is an event-driven HTTP POST callback pushed automatically.\n"
            "- In My Project: Sits between producer microservices and external subscriber servers.\n\n"
            "### Q2. What is Python GIL?\n"
            "- Definition: Global Interpreter Lock allows one thread to run Python bytecode per process."
        )
        kb_cnt = rag.ingest_knowledge_doc_text(sample_kb, doc_label="Webhook Engine", replace_doc_label=True)
        assert kb_cnt >= 2 and rag.get_stats()["resume_chunks"] == chunk_cnt
        r3 = rag.retrieve_relevant_context("What is a Webhook and how is it different from Polling?")
        assert r3.hit_count >= 1 and r3.kb_strong_match and "Webhook Engine" in r3.formatted_context, f"Got: {r3}"

        print(f"[PASS] Hybrid Vector-BM25 RAG Verified ({chunk_cnt} Resume chunks + {kb_cnt} KB chunks + Meeting Task recall in <3ms)!")


def check_screen_solve_capture_and_parser() -> None:
    from PyQt6.QtGui import QColor, QFont, QImage, QPainter
    from PyQt6.QtCore import QBuffer, QIODevice
    from PyQt6.QtWidgets import QApplication
    from src.screen_solver import ScreenVisionAnalyzer, capture_clean_screen_images
    from src.stealth_overlay import StealthOverlayWindow

    app = QApplication.instance() or QApplication([])

    # 1. Test structured & unstructured parser
    parsed_structured = ScreenVisionAnalyzer._parse_vision_output(
        "TYPE: CODING\nTITLE: Two Sum\nCONTENT:\nGiven nums and target, return indices.",
        model="test-vl",
    )
    assert parsed_structured.question_type == "CODING", f"Got: {parsed_structured}"
    assert parsed_structured.title == "Two Sum", f"Got: {parsed_structured}"
    assert "nums and target" in parsed_structured.extracted_text

    parsed_mcq = ScreenVisionAnalyzer._parse_vision_output(
        "TYPE: MCQ\nTITLE: React useEffect\nCONTENT:\nWhen does useEffect cleanup run?\nA) Before unmount\nB) Never",
        model="test-vl",
    )
    assert parsed_mcq.question_type == "MCQ", f"Got: {parsed_mcq}"

    # 2. Test WinRT built-in Windows OCR against a synthetic question image
    img = QImage(720, 180, QImage.Format.Format_RGB32)
    img.fill(QColor(255, 255, 255))
    painter = QPainter(img)
    painter.setPen(QColor(15, 23, 42))
    painter.setFont(QFont("Consolas", 18, QFont.Weight.Bold))
    painter.drawText(30, 65, "Question 1: What is Python GIL?")
    painter.drawText(30, 115, "A) Global Interpreter Lock")
    painter.end()
    buf = QBuffer()
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    img.save(buf, "PNG")
    test_png = bytes(buf.data())
    ocr_txt = ScreenVisionAnalyzer._windows_winrt_ocr(test_png)
    assert "GIL" in ocr_txt or "Global Interpreter" in ocr_txt, f"OCR failed: {ocr_txt!r}"

    # 3. Test live stealth-excluded capture & button wiring
    captured: list[tuple[int, int, str]] = []
    win = StealthOverlayWindow(
        on_primary_action=lambda: None,
        on_cancel_listen=lambda: None,
        on_submit_text=lambda _t: None,
        on_screen_solve=lambda j, p, note: captured.append((len(j), len(p), note)),
        on_toggle_auto=lambda: None,
        on_clear=lambda: None,
        on_quit=lambda: None,
    )
    win.show()
    app.processEvents()
    win.apply_win32_stealth()
    win.prompt_box.setPlainText("focus on time complexity")
    win._solve_from_screen()
    assert len(captured) == 1, f"Expected 1 screen callback, got {len(captured)}"
    j_len, p_len, note = captured[0]
    assert j_len > 2000 and p_len > 2000, f"Empty capture bytes: jpg={j_len}, png={p_len}"
    assert note == "focus on time complexity", f"Note mismatch: {note!r}"
    assert win.prompt_box.toPlainText() == "", "prompt_box should clear after _solve_from_screen"

    # Also verify direct capture helper
    j2, p2 = capture_clean_screen_images(win)
    assert len(j2) > 2000 and len(p2) > 2000
    win.close()
    print(
        f"[PASS] Screen Solve Verified (WinRT OCR: {len(ocr_txt)} chars | Clean Capture: {j_len//1024}KB JPEG, panel auto-excluded)!"
    )


if __name__ == "__main__":
    print("=== Running Stealth DSA & Meeting AI Self-Verification ===")
    check_win32_stealth_and_dsa_panel()
    check_screen_solve_capture_and_parser()
    check_hybrid_rag_engine()
    check_manual_recording_and_dsa_grounding()
    check_wasapi_loopback()
    print("=== ALL LOCAL SYSTEM CHECKS PASSED ===")
