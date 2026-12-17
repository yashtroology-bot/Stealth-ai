from __future__ import annotations

import ctypes
import html
import os
import re
import sys
import threading
from ctypes import wintypes
from typing import Callable

from PyQt6.QtCore import QObject, QPoint, QSize, Qt, QTimer, QUrl, pyqtSignal
from PyQt6.QtGui import QFont, QGuiApplication, QKeyEvent, QMouseEvent
from PyQt6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSplitter,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from src.screen_solver import capture_clean_screen_images
from src.session_store import ChatSession, DSA_APPROACHES, DSA_LANGUAGES, EXPLAIN_STYLES

# Win32 Constants for Screen-Share Stealth & Window Styles
WDA_EXCLUDEFROMCAPTURE = 0x00000011
GWL_EXSTYLE = -20
WS_EX_LAYERED = 0x00080000
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000

WM_HOTKEY = 0x0312
WM_QUIT = 0x0012
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_NOREPEAT = 0x4000

VK_SPACE = 0x20
VK_UP = 0x26
VK_DOWN = 0x28
VK_LEFT = 0x25
VK_RIGHT = 0x27
VK_D = 0x44
VK_G = 0x47
VK_H = 0x48
VK_I = 0x49
VK_N = 0x4E
VK_Q = 0x51
VK_S = 0x53
VK_V = 0x56

HOTKEY_LISTEN_OR_ANSWER = 101
HOTKEY_TOGGLE_HIDE = 102
HOTKEY_SCROLL_UP = 103
HOTKEY_SCROLL_DOWN = 104
HOTKEY_OPACITY_DOWN = 105
HOTKEY_OPACITY_UP = 106
HOTKEY_TOGGLE_GHOST = 107
HOTKEY_QUIT_CTRL = 108
HOTKEY_QUIT_ALT = 109
HOTKEY_CLIPBOARD_SOLVE = 110
HOTKEY_NEW_CHAT = 111
HOTKEY_TOGGLE_DSA_MODE = 112
HOTKEY_FOCUS_INPUT = 113
HOTKEY_SCREEN_SOLVE = 114


def _setup_win32_apis():
    if sys.platform != "win32":
        return None, None
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32

    user32.SetWindowDisplayAffinity.argtypes = [wintypes.HWND, wintypes.DWORD]
    user32.SetWindowDisplayAffinity.restype = wintypes.BOOL

    ptr_type = ctypes.c_ssize_t
    user32.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.GetWindowLongPtrW.restype = ptr_type

    user32.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ptr_type]
    user32.SetWindowLongPtrW.restype = ptr_type

    user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    user32.SetForegroundWindow.restype = wintypes.BOOL

    user32.RegisterHotKey.argtypes = [
        wintypes.HWND,
        ctypes.c_int,
        wintypes.UINT,
        wintypes.UINT,
    ]
    user32.RegisterHotKey.restype = wintypes.BOOL

    user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.UnregisterHotKey.restype = wintypes.BOOL

    user32.GetMessageW.argtypes = [
        ctypes.POINTER(wintypes.MSG),
        wintypes.HWND,
        wintypes.UINT,
        wintypes.UINT,
    ]
    user32.GetMessageW.restype = wintypes.BOOL

    user32.PostThreadMessageW.argtypes = [
        wintypes.DWORD,
        wintypes.UINT,
        wintypes.WPARAM,
        wintypes.LPARAM,
    ]
    user32.PostThreadMessageW.restype = wintypes.BOOL

    kernel32.GetCurrentThreadId.argtypes = []
    kernel32.GetCurrentThreadId.restype = wintypes.DWORD
    return user32, kernel32


USER32, KERNEL32 = _setup_win32_apis()


class GlobalHotkeyThread(QObject):
    hotkey_pressed = pyqtSignal(int)

    def __init__(self) -> None:
        super().__init__()
        self._thread_id: int | None = None
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if USER32 is None or self._thread is not None:
            return
        self._thread = threading.Thread(
            target=self._run_loop, name="Win32HotkeyPump", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        if USER32 is not None and self._thread_id is not None:
            USER32.PostThreadMessageW(self._thread_id, WM_QUIT, 0, 0)

    def _run_loop(self) -> None:
        assert USER32 is not None and KERNEL32 is not None
        self._thread_id = int(KERNEL32.GetCurrentThreadId())

        bindings = [
            (HOTKEY_LISTEN_OR_ANSWER, MOD_CONTROL | MOD_SHIFT | MOD_NOREPEAT, VK_SPACE),
            (HOTKEY_CLIPBOARD_SOLVE, MOD_CONTROL | MOD_SHIFT | MOD_NOREPEAT, VK_V),
            (HOTKEY_SCREEN_SOLVE, MOD_CONTROL | MOD_SHIFT | MOD_NOREPEAT, VK_S),
            (HOTKEY_NEW_CHAT, MOD_CONTROL | MOD_SHIFT | MOD_NOREPEAT, VK_N),
            (HOTKEY_TOGGLE_DSA_MODE, MOD_CONTROL | MOD_SHIFT | MOD_NOREPEAT, VK_D),
            (HOTKEY_FOCUS_INPUT, MOD_CONTROL | MOD_SHIFT | MOD_NOREPEAT, VK_I),
            (HOTKEY_TOGGLE_HIDE, MOD_CONTROL | MOD_SHIFT | MOD_NOREPEAT, VK_H),
            (HOTKEY_SCROLL_UP, MOD_CONTROL | MOD_SHIFT | MOD_NOREPEAT, VK_UP),
            (HOTKEY_SCROLL_DOWN, MOD_CONTROL | MOD_SHIFT | MOD_NOREPEAT, VK_DOWN),
            (HOTKEY_OPACITY_DOWN, MOD_CONTROL | MOD_SHIFT | MOD_NOREPEAT, VK_LEFT),
            (HOTKEY_OPACITY_UP, MOD_CONTROL | MOD_SHIFT | MOD_NOREPEAT, VK_RIGHT),
            (HOTKEY_TOGGLE_GHOST, MOD_CONTROL | MOD_SHIFT | MOD_NOREPEAT, VK_G),
            (HOTKEY_QUIT_CTRL, MOD_CONTROL | MOD_SHIFT | MOD_NOREPEAT, VK_Q),
            (HOTKEY_QUIT_ALT, MOD_ALT | MOD_NOREPEAT, VK_Q),
        ]

        registered: list[int] = []
        for hk_id, mods, vk in bindings:
            if USER32.RegisterHotKey(None, hk_id, mods, vk):
                registered.append(hk_id)

        msg = wintypes.MSG()
        try:
            while USER32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == WM_HOTKEY:
                    self.hotkey_pressed.emit(int(msg.wParam))
        finally:
            for hk_id in registered:
                USER32.UnregisterHotKey(None, hk_id)


class UiBridge(QObject):
    status_changed = pyqtSignal(str)
    speaking_changed = pyqtSignal(bool, float)
    recording_state_changed = pyqtSignal(bool)
    question_updated = pyqtSignal(str)
    answer_started = pyqtSignal(str)
    answer_delta = pyqtSignal(str)
    answer_finished = pyqtSignal()
    answer_error = pyqtSignal(str)
    auto_mode_changed = pyqtSignal(bool)
    track_changed = pyqtSignal(str)
    sessions_updated = pyqtSignal()
    problem_badge_changed = pyqtSignal(str)
    rag_badge_changed = pyqtSignal(str, bool)


class FocusLineEdit(QLineEdit):
    """Single-line stealth input that enables Win32 keyboard focus when clicked."""

    clicked_to_focus = pyqtSignal()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked_to_focus.emit()
        super().mousePressEvent(event)


class PromptTextBox(QPlainTextEdit):
    """
    User-friendly click-to-type input box:
      - Clicking anywhere inside automatically activates typing focus on the stealth window
      - `Enter` or `Ctrl+Enter` submits (`Shift+Enter` inserts a newline!)
      - `Escape` releases typing focus back to non-activating stealth mode
    """

    submitted = pyqtSignal()
    clicked_to_focus = pyqtSignal()
    escaped_focus = pyqtSignal()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked_to_focus.emit()
        super().mousePressEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.escaped_focus.emit()
            event.accept()
            return
        if event.key() in {Qt.Key.Key_Return, Qt.Key.Key_Enter}:
            mods = event.modifiers()
            # Shift+Enter -> insert newline; plain Enter or Ctrl+Enter -> Send!
            if not (mods & Qt.KeyboardModifier.ShiftModifier):
                self.submitted.emit()
                event.accept()
                return
        super().keyPressEvent(event)


# Lightweight regex syntax highlighter for dark-theme code blocks inside QTextBrowser
_SYNTAX_KEYWORDS = re.compile(
    r"\b("
    r"class|struct|public|private|protected|return|if|else|for|while|do|switch|case|break|continue|"
    r"def|elif|import|from|in|not|and|or|is|None|True|False|lambda|yield|pass|with|as|try|except|"
    r"int|long|double|float|bool|boolean|char|void|auto|const|static|final|new|null|nullptr|true|false|"
    r"vector|string|String|unordered_map|unordered_set|map|set|priority_queue|queue|stack|deque|pair|"
    r"List|ArrayList|HashMap|HashSet|ArrayDeque|PriorityQueue|Map|Set|Optional|"
    r"function|let|var|interface|type|number|func|range|make|append|go|defer"
    r")\b"
)
_SYNTAX_NUMBERS = re.compile(r"\b(\d+)\b")


def _highlight_code_html(raw_code: str) -> str:
    """Clean single-pass dark syntax highlighter safe for HTML-escaped code lines."""
    out_lines: list[str] = []
    for raw_ln in raw_code.splitlines():
        escaped = html.escape(raw_ln)
        stripped = escaped.lstrip()
        # Whole-line comments
        if stripped.startswith("//") or stripped.startswith("#"):
            out_lines.append(f"<span style='color:#64748b;font-style:italic;'>{escaped}</span>")
            continue

        # Split inline `//` comment safely outside URLs
        comment_part = ""
        code_part = escaped
        if " //" in escaped:
            idx = escaped.index(" //")
            code_part = escaped[:idx]
            comment_part = f"<span style='color:#64748b;font-style:italic;'>{escaped[idx:]}</span>"
        elif "  #" in escaped:
            idx = escaped.index("  #")
            code_part = escaped[:idx]
            comment_part = f"<span style='color:#64748b;font-style:italic;'>{escaped[idx:]}</span>"

        # Highlight numbers then keywords without colliding with span attributes
        tokens: list[str] = []

        def _stash_kw(m: re.Match) -> str:
            w = m.group(1)
            color = (
                "#c084fc"
                if w
                in {
                    "class",
                    "def",
                    "return",
                    "if",
                    "else",
                    "elif",
                    "for",
                    "while",
                    "break",
                    "continue",
                    "func",
                    "function",
                    "public",
                    "private",
                    "new",
                    "in",
                    "range",
                }
                else "#38bdf8"
            )
            idx_tok = len(tokens)
            tokens.append(f"<span style='color:{color};font-weight:bold;'>{w}</span>")
            return f"@@KW{idx_tok}@@"

        code_part = _SYNTAX_KEYWORDS.sub(_stash_kw, code_part)
        code_part = _SYNTAX_NUMBERS.sub(r"<span style='color:#fbbf24;'>\1</span>", code_part)
        for idx_tok, tok_html in enumerate(tokens):
            code_part = code_part.replace(f"@@KW{idx_tok}@@", tok_html)

        out_lines.append(code_part + comment_part)
    return "\n".join(out_lines)


def _detect_section_anchor(heading_text: str) -> tuple[str, str, str]:
    """Returns `(anchor_name, border_color, bg_color)` for DSA & Interview section headings."""
    low = re.sub(r"[\u2010-\u2015]", "-", heading_text.lower())
    if "what to say" in low or "speak in interview" in low or "quick spoken" in low or "direct answer" in low:
        return "sec-intuition", "#34d399", "rgba(6, 95, 70, 0.52)"
    if "comparison" in low or "difference" in low or "table" in low:
        return "sec-steps", "#38bdf8", "rgba(12, 74, 110, 0.44)"
    if "key points" in low or "definition" in low:
        return "sec-steps", "#38bdf8", "rgba(12, 74, 110, 0.44)"
    if "hinglish" in low:
        return "sec-hinglish", "#f59e0b", "rgba(120, 53, 15, 0.44)"
    if "intuition" in low or "approach" in low or "problem" in low:
        return "sec-intuition", "#10b981", "rgba(6, 78, 59, 0.42)"
    if "step-by-step algorithm" in low or ("step" in low and "dry" not in low):
        return "sec-steps", "#38bdf8", "rgba(12, 74, 110, 0.42)"
    if "code" in low or "solution" in low or "implementation" in low:
        return "sec-code", "#a855f7", "rgba(76, 29, 149, 0.40)"
    if "dry run" in low or "trace" in low or "walkthrough" in low:
        return "sec-dryrun", "#f59e0b", "rgba(120, 53, 15, 0.40)"
    if "complexity" in low or "edge" in low:
        return "sec-complexity", "#14b8a6", "rgba(19, 78, 74, 0.42)"
    return "", "#38bdf8", "rgba(30, 41, 59, 0.55)"


def markdown_to_hud_html(md_text: str, font_size_px: int = 14) -> str:
    if not md_text.strip():
        return "<span style='color:#94a3b8;'>Waiting for question...</span>"

    code_font_px = max(11, font_size_px - 1)
    code_blocks: list[str] = []

    def _stash_code(match: re.Match) -> str:
        lang_tag = (match.group(1) or "code").strip().upper()
        raw_code = match.group(2).strip("\r\n")
        highlighted = _highlight_code_html(raw_code)
        idx = len(code_blocks)
        code_blocks.append(
            f"<div style='margin:8px 0;border:1px solid #334155;border-radius:8px;background:#020617;'>"
            f"<div style='background:#0f172a;padding:4px 10px;border-bottom:1px solid #1e293b;"
            f"font-size:11px;font-weight:bold;color:#7dd3fc;font-family:Consolas,monospace;'>"
            f"💻 {html.escape(lang_tag)} — Optimal Implementation (Click [📋 Copy Code] above to copy)</div>"
            f"<pre style='margin:0;padding:10px 12px;font-family:Consolas,\"Cascadia Code\",monospace;"
            f"font-size:{code_font_px}px;line-height:1.45;color:#e2e8f0;white-space:pre-wrap;'>{highlighted}</pre>"
            f"</div>"
        )
        return f"@@CODEBLOCK_{idx}@@"

    working = re.sub(r"```([a-zA-Z0-9_+#\-]*)\n?(.*?)```", _stash_code, md_text, flags=re.DOTALL)
    escaped = html.escape(working)

    escaped = re.sub(
        r"\*\*(.+?)\*\*",
        r"<b style='color:#fde047;'>\1</b>",
        escaped,
    )
    escaped = re.sub(
        r"`([^`\n]+)`",
        r"<code style='background:#1e293b;color:#7dd3fc;padding:1px 5px;border-radius:4px;font-family:Consolas,monospace;'>\1</code>",
        escaped,
    )

    lines = escaped.splitlines()
    html_lines: list[str] = []
    i = 0
    n_lines = len(lines)
    while i < n_lines:
        line = lines[i]
        stripped = line.strip()
        if not stripped:
            html_lines.append("<div style='height:6px;'></div>")
            i += 1
            continue

        # Markdown Tables (`| Col A | Col B |` + `| --- | --- |`)
        if (
            stripped.startswith("|")
            and stripped.endswith("|")
            and i + 1 < n_lines
            and re.match(r"^\|\s*:?-{2,}", lines[i + 1].strip())
        ):
            headers = [c.strip() for c in stripped.strip("|").split("|")]
            table_rows: list[list[str]] = []
            i += 2  # skip header + separator line
            while i < n_lines:
                row_s = lines[i].strip()
                if not (row_s.startswith("|") and row_s.endswith("|")):
                    break
                cells = [c.strip() for c in row_s.strip("|").split("|")]
                table_rows.append(cells)
                i += 1

            tbl = [
                f"<table width='100%' cellspacing='0' cellpadding='6' "
                f"style='margin:8px 0;border-collapse:collapse;border:1px solid #334155;"
                f"background:#020617;font-size:{max(12, font_size_px - 1)}px;'>"
            ]
            tbl.append("<tr style='background:#0f172a;'>")
            for h_cell in headers:
                tbl.append(
                    f"<th align='left' style='border:1px solid #334155;padding:6px 9px;"
                    f"color:#7dd3fc;font-weight:bold;'>{h_cell}</th>"
                )
            tbl.append("</tr>")
            for r_idx, row_cells in enumerate(table_rows):
                bg_row = "#0b1120" if r_idx % 2 == 0 else "#020617"
                tbl.append(f"<tr style='background:{bg_row};'>")
                for c_idx in range(len(headers)):
                    val = row_cells[c_idx] if c_idx < len(row_cells) else ""
                    txt_col = "#fde047" if c_idx == 0 else "#e2e8f0"
                    fw = "bold" if c_idx == 0 else "normal"
                    tbl.append(
                        f"<td style='border:1px solid #1e293b;padding:5px 9px;"
                        f"color:{txt_col};font-weight:{fw};'>{val}</td>"
                    )
                tbl.append("</tr>")
            tbl.append("</table>")
            html_lines.append("".join(tbl))
            continue

        # Markdown Headings (`## ...`, `### ...`)
        if stripped.startswith("##"):
            h_txt = stripped.lstrip("#").strip()
            anchor, border_col, bg_col = _detect_section_anchor(h_txt)
            anchor_tag = f"<a name='{anchor}'></a>" if anchor else ""
            html_lines.append(
                f"{anchor_tag}"
                f"<div style='margin:11px 0 5px 0;padding:5px 10px;background:{bg_col};"
                f"border-left:4px solid {border_col};border-radius:5px;"
                f"font-size:{font_size_px + 1}px;font-weight:bold;color:#f8fafc;'>"
                f"{h_txt}</div>"
            )
            i += 1
            continue

        # Numbered Steps (`1. ...`, `2. ...`)
        num_m = re.match(r"^(\d+)\.\s+(.*)$", stripped)
        if num_m:
            step_no, content = num_m.group(1), num_m.group(2)
            html_lines.append(
                f"<div style='margin:4px 0 4px 4px;'>"
                f"<span style='background:#0369a1;color:#f0f9ff;font-weight:bold;"
                f"padding:1px 6px;border-radius:999px;font-size:{font_size_px - 2}px;'>{step_no}</span> "
                f"{content}</div>"
            )
            i += 1
            continue

        # Indented Sub-bullets (e.g., Dry Run trace steps)
        leading_spaces = len(line) - len(line.lstrip(" "))
        if stripped.startswith(("- ", "* ", "• ")):
            content = stripped[2:].strip()
            indent_px = 18 if leading_spaces >= 2 else 6
            bullet_char = "↳" if leading_spaces >= 2 else "▸"
            bullet_col = "#fbbf24" if leading_spaces >= 2 else "#38bdf8"
            html_lines.append(
                f"<div style='margin:3px 0 3px {indent_px}px;'>"
                f"<span style='color:{bullet_col};font-weight:bold;'>{bullet_char} </span>{content}</div>"
            )
        else:
            html_lines.append(f"<div style='margin:3px 0;'>{stripped}</div>")
        i += 1

    final_html = "".join(html_lines)
    for idx, block_html in enumerate(code_blocks):
        final_html = final_html.replace(f"@@CODEBLOCK_{idx}@@", block_html)

    return (
        f"<div style='font-size:{font_size_px}px;line-height:1.58;color:#f8fafc;'>"
        f"{final_html}</div>"
    )


def render_questions_log_html(
    session: ChatSession | None,
    *,
    focused_turn_index: int | None = None,
    font_size_px: int = 13,
    is_recording: bool = False,
    is_streaming: bool = False,
) -> str:
    """Renders the Left Pane scrollable clickable Questions & Follow-ups timeline."""
    cards: list[str] = []
    if session is None or not session.turns:
        if is_recording:
            return (
                "<div style='padding:10px;border:1px solid #ef4444;background:rgba(127,29,29,0.45);"
                "border-radius:8px;color:#fef08a;font-size:13px;'>"
                "<b>🎙 Listening to interviewer...</b><br/>"
                "<span style='color:#cbd5e1;font-size:12px;'>Press Ctrl+Shift+Space when they finish speaking.</span>"
                "</div>"
            )
        return (
            "<div style='padding:10px;color:#94a3b8;font-size:13px;line-height:1.5;'>"
            "<b style='color:#bae6fd;'>Questions will appear here</b><br/><br/>"
            "• Press <code style='background:#1e293b;color:#7dd3fc;padding:1px 4px;'>Ctrl+Shift+Space</code> when interviewer starts speaking<br/>"
            "• Or paste/type below & press <code style='background:#1e293b;color:#7dd3fc;padding:1px 4px;'>Enter</code><br/>"
            "• Click any question here anytime to view its answer on the right!"
            "</div>"
        )

    total = len(session.turns)
    active_idx = (
        max(0, min(total - 1, focused_turn_index))
        if focused_turn_index is not None
        else (total - 1)
    )

    q_font = max(11, font_size_px - 2)
    for idx, turn in enumerate(session.turns):
        is_sel = idx == active_idx
        is_last = idx == total - 1

        border_col = "#38bdf8" if is_sel else "#334155"
        bg_col = "rgba(14, 116, 144, 0.34)" if is_sel else "rgba(15, 23, 42, 0.85)"
        title_col = "#fde047" if is_sel else "#7dd3fc"
        txt_col = "#f8fafc" if is_sel else "#cbd5e1"

        q_clean = html.escape(turn.question.strip().replace("\n", " "))
        if len(q_clean) > 220:
            q_clean = q_clean[:217] + "..."

        if is_last and is_streaming and not turn.answer.strip():
            state_badge = "<span style='color:#38bdf8;font-size:11px;font-weight:bold;'>⚡ Generating...</span>"
        elif turn.matched_badge:
            state_badge = f"<span style='color:#fde68a;font-size:11px;'>🏆 {html.escape(turn.matched_badge[:20])}</span>"
        elif idx > 0:
            state_badge = "<span style='color:#6ee7b7;font-size:11px;'>✓ Answered</span>"
        else:
            state_badge = "<span style='color:#6ee7b7;font-size:11px;'>✓ Main</span>"

        cards.append(
            f"<div style='margin:0 0 7px 0;padding:7px 9px;background:{bg_col};"
            f"border:1px solid {border_col};border-left:4px solid {border_col};border-radius:7px;'>"
            f"<a href='turn:{idx}' style='text-decoration:none;'>"
            f"<div style='margin-bottom:3px;'>"
            f"<span style='color:{title_col};font-weight:bold;font-size:12px;'>Q{idx + 1}</span> "
            f"&nbsp;{state_badge}"
            f"</div>"
            f"<div style='color:{txt_col};font-size:{q_font}px;line-height:1.42;'>{q_clean}</div>"
            f"</a></div>"
        )

    if is_recording:
        cards.append(
            "<div style='margin:4px 0;padding:7px 9px;border:1px solid #ef4444;"
            "background:rgba(127,29,29,0.45);border-radius:7px;color:#fef08a;font-size:12px;'>"
            "<b>🎙 Recording next question...</b></div>"
        )

    return "".join(cards)


def render_session_html(
    session: ChatSession | None,
    *,
    ui_mode: str,
    selected_lang: str,
    selected_approach: str,
    explain_style: str,
    font_size_px: int = 15,
    streaming_placeholder: bool = False,
    focused_turn_index: int | None = None,
) -> str:
    if session is None or not session.turns:
        if ui_mode == "dsa":
            welcome_md = (
                "## ✨ Sweet & Optimal DSA Workspace Ready\n"
                f"- **Language:** `{selected_lang}`  |  **Approach:** `{selected_approach}`  |  **Style:** `{explain_style}`\n"
                "1. **Left Side:** Shows your pasted problems & follow-up questions.\n"
                "2. **Right Side:** Streams clean **Intuition → Steps → Optimal Code → Dry Run → Complexity**.\n"
                "3. **1-Second Solve:** Copy any problem (`Ctrl+C`) and press **`Ctrl+Shift+V`** (or type below!)."
            )
        else:
            welcome_md = (
                "## ✨ Sweet & Clear Answer Panel Ready\n"
                "- **Left Side (`🎙️ Questions Log`):** Captures every question & cross-question in this chat.\n"
                "- **Right Side (`✨ Sweet & Best Answer`):** Shows the clean, simple words to speak right away!\n"
                "- **How to Start:** Press **`Ctrl + Shift + Space`** when the interviewer starts talking → press again when they stop!"
            )
        return markdown_to_hud_html(welcome_md, font_size_px=font_size_px)

    blocks: list[str] = []
    total = len(session.turns)

    target_idx = (
        max(0, min(total - 1, focused_turn_index))
        if focused_turn_index is not None
        else (total - 1)
    )
    idx = target_idx
    turn = session.turns[idx]
    is_last = idx == total - 1

    q_preview = html.escape(turn.question.strip().replace("\n", " "))
    if len(q_preview) > 130:
        q_preview = q_preview[:127] + "..."

    meta_pills: list[str] = []
    if turn.matched_badge:
        meta_pills.append(
            f"<span style='background:#78350f;color:#fde68a;padding:1px 7px;border-radius:999px;"
            f"font-size:11px;font-weight:bold;'>🏆 {html.escape(turn.matched_badge)}</span>"
        )
    if ui_mode == "dsa":
        meta_pills.append(
            f"<span style='background:#0c4a6e;color:#bae6fd;padding:1px 7px;border-radius:999px;"
            f"font-size:11px;'>{html.escape(turn.language)} • {html.escape(turn.approach)}</span>"
        )
    if turn.model_info:
        meta_pills.append(
            f"<span style='color:#64748b;font-size:11px;'>⚡ {html.escape(turn.model_info)}</span>"
        )

    pills_html = " ".join(meta_pills)
    q_strip = (
        f"<div style='margin:0 0 6px 0;padding:4px 8px;background:rgba(15,23,42,0.75);"
        f"border-bottom:1px solid #1e293b;border-radius:5px;font-size:12px;color:#94a3b8;'>"
        f"<b style='color:#38bdf8;'>Q{idx + 1}:</b> {q_preview} &nbsp;{pills_html}"
        f"</div>"
    )

    if not turn.answer.strip() and is_last and streaming_placeholder:
        wait_msg = (
            "🔍 Matching LeetCode Solution → Generating Intuition, Steps, Code & Dry Run..."
            if ui_mode == "dsa"
            else "⚡ Preparing sweet, easy-to-speak answer..."
        )
        ans_html = (
            f"<div style='padding:12px;color:#38bdf8;font-size:14px;font-weight:bold;'>{wait_msg}</div>"
        )
    else:
        ans_html = markdown_to_hud_html(turn.answer, font_size_px=font_size_px)

    blocks.append(q_strip + ans_html)
    return "".join(blocks)


class StealthOverlayWindow(QWidget):
    """
    100% Screen-Share Invisible (`WDA_EXCLUDEFROMCAPTURE`) Workspace featuring:
      - Dedicated `🧩 DSA Panel` & `🎙 Interview` modes (`Ctrl+Shift+D`)
      - Multi-Chat Sessions with `＋ New Chat` (`Ctrl+Shift+N`) & switchable chat tabs
      - 1-Click DSA Language Pills (`C++`, `Python`, `Java`, `JS`, `TS`, `Go`) + Re-solve in Language
      - Approach Selector (`Optimal (Best)` / `Brute → Optimal` / `Fast Code + Dry Run`)
      - Comfort Controls: `English` / `Hinglish` explanation, Font Zoom (`A-`/`A+`), Section Jumpers,
        1-Click `📋 Copy Code`, Wide/Normal Toggle, and Corner Drag-Resize!
    """

    DSA_DEFAULT_WIDTH = 1040
    DSA_DEFAULT_HEIGHT = 690
    DSA_WIDE_WIDTH = 1200
    DSA_WIDE_HEIGHT = 790

    INTERVIEW_WIDTH = 960
    INTERVIEW_HEIGHT = 485

    INPUT_EXTRA_HEIGHT = 54
    COLLAPSED_HEIGHT = 46
    MIN_PANEL_WIDTH = 680
    MIN_PANEL_HEIGHT = 290

    def __init__(
        self,
        *,
        on_primary_action: Callable[[], None],
        on_cancel_listen: Callable[[], None],
        on_submit_text: Callable[[str], None],
        on_screen_solve: Callable[[bytes, bytes, str], None] | None = None,
        on_toggle_auto: Callable[[], None],
        on_cycle_track: Callable[[], None] | None = None,
        on_clear: Callable[[], None],
        on_quit: Callable[[], None],
        on_new_chat: Callable[[], None] | None = None,
        on_switch_chat: Callable[[int], None] | None = None,
        on_close_chat: Callable[[int], None] | None = None,
        on_change_ui_mode: Callable[[str], None] | None = None,
        on_change_language: Callable[[str], None] | None = None,
        on_resolve_in_language: Callable[[str], None] | None = None,
        on_change_approach: Callable[[str], None] | None = None,
        on_change_explain_style: Callable[[str], None] | None = None,
        on_toggle_web_mode: Callable[[], bool] | None = None,
        on_change_custom_context: Callable[[str], None] | None = None,
        on_set_custom_context: Callable[[str], None] | None = None,
        on_connect_mongodb: Callable[[str], None] | None = None,
        on_ingest_resume: Callable[[str], None] | None = None,
        on_ingest_kb_doc: Callable[[str], None] | None = None,
        on_add_rag_note: Callable[[str], None] | None = None,
        on_preview_rag: Callable[[], None] | None = None,
        on_clear_resume: Callable[[], None] | None = None,
        on_copy_code: Callable[[], tuple[str, str]] | None = None,
        get_active_session: Callable[[], ChatSession | None] | None = None,
        get_sessions_summary: Callable[[], list[dict[str, object]]] | None = None,
        get_memory_status: Callable[[], tuple[bool, int, int, str]] | None = None,
        get_record_seconds: Callable[[], float] | None = None,
        companion_url: str | None = None,
        initial_ui_mode: str = "dsa",
        initial_language: str = "C++",
        initial_explain_style: str = "English",
        initial_custom_context: str = "",
        initial_mongodb_uri: str = "",
        initial_rag_badge: str = "🧠 Local RAG",
    ) -> None:
        super().__init__(None)
        self._on_primary_action = on_primary_action
        self._on_cancel_listen = on_cancel_listen
        self._on_submit_text = on_submit_text
        self._on_screen_solve = on_screen_solve
        self._on_toggle_auto = on_toggle_auto
        self._on_cycle_track = on_cycle_track or (lambda: None)
        self._on_clear = on_clear
        self._on_quit = on_quit

        self._on_new_chat = on_new_chat or (lambda: None)
        self._on_switch_chat = on_switch_chat or (lambda _sid: None)
        self._on_close_chat = on_close_chat or (lambda _sid: None)
        self._on_change_ui_mode = on_change_ui_mode or (lambda _m: None)
        self._on_change_language = on_change_language or (lambda _l: None)
        self._on_resolve_in_language = on_resolve_in_language or (lambda _l: None)
        self._on_change_approach = on_change_approach or (lambda _a: None)
        self._on_change_explain_style = on_change_explain_style or (lambda _s: None)
        self._on_toggle_web_mode = on_toggle_web_mode
        self._web_all_mode = True
        self._on_change_custom_context = (
            on_set_custom_context or on_change_custom_context or (lambda _c: None)
        )
        self._on_connect_mongodb = on_connect_mongodb or (lambda _u: None)
        self._on_ingest_resume = on_ingest_resume or (lambda _r: None)
        self._on_ingest_kb_doc = on_ingest_kb_doc or (lambda _k: None)
        self._on_add_rag_note = on_add_rag_note or (lambda _n: None)
        self._on_preview_rag = on_preview_rag or (lambda: None)
        self._on_clear_resume = on_clear_resume or (lambda: None)
        self._on_copy_code = on_copy_code
        self._get_active_session = get_active_session
        self._get_sessions_summary = get_sessions_summary
        self._get_memory_status = get_memory_status
        self._get_record_seconds = get_record_seconds
        self._companion_url = companion_url

        self._ui_mode = initial_ui_mode if initial_ui_mode in {"dsa", "interview"} else "dsa"
        self._selected_lang = initial_language if initial_language in DSA_LANGUAGES else "C++"
        self._selected_approach = DSA_APPROACHES[0]
        self._explain_style = initial_explain_style if initial_explain_style in EXPLAIN_STYLES else "English"

        self._user_opacity = 0.95
        self._font_size_px = 15
        self._focused_turn_idx: int | None = None
        self._wide_expanded = False
        self._custom_size: QSize | None = None
        self._hidden_by_user = False
        self._collapsed = False
        self._input_open = False  # True while keyboard typing focus is active
        self._input_tall = False
        self._rag_drawer_open = False
        self._initial_mongodb_uri = initial_mongodb_uri.strip()
        self._initial_rag_badge = initial_rag_badge
        self._pinned_context = initial_custom_context.strip()
        self._ghost_clickthrough = False
        self._stealth_verified = False
        self._auto_enabled = False
        self._is_recording_manual = False
        self._is_streaming = False
        self._raw_answer = ""
        self._last_q_html = ""

        self._drag_offset: QPoint | None = None
        self._resizing = False
        self._resize_start_global: QPoint | None = None
        self._resize_start_size: QSize | None = None

        self._lang_buttons: dict[str, QPushButton] = {}

        self._hotkey_worker = GlobalHotkeyThread()
        self._hotkey_worker.hotkey_pressed.connect(self._handle_hotkey_id)

        self._rec_timer = QTimer(self)
        self._rec_timer.setInterval(250)
        self._rec_timer.timeout.connect(self._refresh_recording_timer)

        # Smooth 45ms render throttle so fast streaming never causes UI jank
        self._render_timer = QTimer(self)
        self._render_timer.setSingleShot(True)
        self._render_timer.setInterval(45)
        self._render_timer.timeout.connect(self._flush_viewport_render)

        # Refresh live reference-memory countdown badge every 30s
        self._mem_timer = QTimer(self)
        self._mem_timer.setInterval(30000)
        self._mem_timer.timeout.connect(self._refresh_memory_badge)
        self._mem_timer.start()

        self._init_window_flags(allow_keyboard_focus=False)
        self._build_ui()
        self._apply_mode_visibility_and_size(recenter=True)

    def _init_window_flags(self, allow_keyboard_focus: bool) -> None:
        flags = (
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        if not allow_keyboard_focus:
            flags |= Qt.WindowType.WindowDoesNotAcceptFocus
        self.setWindowFlags(flags)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, not allow_keyboard_focus)
        self.setWindowOpacity(self._user_opacity)

    @staticmethod
    def _make_btn(label: str, style: str, tooltip: str = "") -> QPushButton:
        btn = QPushButton(label)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        btn.setFont(QFont("Segoe UI", 8, QFont.Weight.Bold))
        btn.setStyleSheet(style)
        if tooltip:
            btn.setToolTip(tooltip)
        return btn

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        self.card = QFrame(self)
        self.card.setObjectName("hudCard")
        self.card.setStyleSheet(
            """
            QFrame#hudCard {
                background-color: rgba(8, 12, 22, 242);
                border: 1px solid rgba(56, 189, 248, 130);
                border-radius: 12px;
            }
            """
        )
        card_layout = QVBoxLayout(self.card)
        card_layout.setContentsMargins(12, 8, 12, 6)
        card_layout.setSpacing(6)

        btn_base = (
            "QPushButton { padding:4px 9px; border-radius:6px; border:1px solid rgba(148,163,184,75); }"
            "QPushButton:hover { border:1px solid #38bdf8; }"
        )

        # ====================================================================
        # ROW 1: Top Stealth Header + Mode Switcher + Voice/Clip/Window Actions
        # ====================================================================
        header = QHBoxLayout()
        header.setSpacing(5)

        self.stealth_badge = QLabel("● STEALTH ON")
        self.stealth_badge.setFont(QFont("Segoe UI", 8, QFont.Weight.Bold))
        self.stealth_badge.setStyleSheet(
            "color:#6ee7b7; background:rgba(6,78,59,215); padding:3px 8px; border-radius:8px;"
        )

        self.dsa_mode_btn = self._make_btn(
            "🧩 DSA Panel",
            btn_base,
            "Switch to spacious DSA & LeetCode Solver Panel (Ctrl+Shift+D)",
        )
        self.dsa_mode_btn.clicked.connect(lambda: self.set_ui_mode("dsa", notify=True))

        self.interview_mode_btn = self._make_btn(
            "🎙 Interview",
            btn_base,
            "Switch to compact Spoken Interview HUD (Ctrl+Shift+D)",
        )
        self.interview_mode_btn.clicked.connect(lambda: self.set_ui_mode("interview", notify=True))

        self.problem_badge_label = QLabel("")
        self.problem_badge_label.setVisible(False)
        self.problem_badge_label.setFont(QFont("Segoe UI", 8, QFont.Weight.Bold))
        self.problem_badge_label.setStyleSheet(
            "color:#fde68a; background:rgba(120,53,15,215); border:1px solid rgba(251,191,36,120); "
            "padding:2px 8px; border-radius:8px;"
        )

        self.status_label = QLabel("Ready — Copy problem & press Ctrl+Shift+V or click [🎙 Listen]")
        self.status_label.setFont(QFont("Segoe UI", 8))
        self.status_label.setStyleSheet("color:#cbd5e1;")

        self.listen_btn = self._make_btn(
            "🎙 Listen",
            btn_base + "QPushButton { background:rgba(5,150,105,225); color:#ecfdf5; }",
            "Start listening to full spoken question -> click again to Stop & Answer (Ctrl+Shift+Space)",
        )
        self.listen_btn.clicked.connect(self._on_primary_action)

        self.cancel_rec_btn = self._make_btn(
            "Drop",
            btn_base + "QPushButton { background:rgba(71,85,105,215); color:#f1f5f9; }",
            "Discard current recording without answering",
        )
        self.cancel_rec_btn.setVisible(False)
        self.cancel_rec_btn.clicked.connect(self._on_cancel_listen)

        self.clip_btn = self._make_btn(
            "📋 Clip Solve",
            btn_base + "QPushButton { background:rgba(109,40,217,225); color:#f5f3ff; }",
            "Solve copied LeetCode/DSA problem or snippet immediately (Ctrl+Shift+V)",
        )
        self.clip_btn.clicked.connect(self._solve_from_clipboard)

        self.screen_btn = self._make_btn(
            "📸 Screen",
            btn_base + "QPushButton { background:rgba(2,132,199,225); color:#f0f9ff; }",
            "Capture & solve question/problem/MCQ visible on open screen (Ctrl+Shift+S)",
        )
        self.screen_btn.clicked.connect(self._solve_from_screen)

        self.zoom_out_btn = self._make_btn(
            "A-",
            btn_base + "QPushButton { background:rgba(30,41,59,200); color:#cbd5e1; padding:4px 6px; }",
            "Decrease text & code font size",
        )
        self.zoom_out_btn.clicked.connect(lambda: self._adjust_font_size(-1))

        self.zoom_in_btn = self._make_btn(
            "A+",
            btn_base + "QPushButton { background:rgba(30,41,59,200); color:#cbd5e1; padding:4px 6px; }",
            "Increase text & code font size",
        )
        self.zoom_in_btn.clicked.connect(lambda: self._adjust_font_size(+1))

        self.expand_btn = self._make_btn(
            "⤢",
            btn_base + "QPushButton { background:rgba(30,41,59,210); color:#bae6fd; min-width:22px; }",
            "Toggle Wide / Standard panel size (or drag bottom-right corner ◢)",
        )
        self.expand_btn.clicked.connect(self._toggle_wide_size)

        self.collapse_btn = self._make_btn(
            "—",
            btn_base + "QPushButton { background:rgba(30,41,59,210); color:#e2e8f0; min-width:20px; }",
            "Minimize / Expand panel",
        )
        self.collapse_btn.clicked.connect(self._toggle_collapse)

        self.close_btn = self._make_btn(
            "✕",
            "QPushButton { background:rgba(185,28,28,230); color:#ffffff; padding:4px 8px; "
            "border-radius:6px; border:1px solid rgba(248,113,113,120); min-width:20px; }"
            "QPushButton:hover { background:rgba(220,38,38,255); }",
            "Close & Quit (Ctrl+Shift+Q / Alt+Q)",
        )
        self.close_btn.clicked.connect(self._quit_immediately)

        header.addWidget(self.stealth_badge)
        header.addWidget(self.dsa_mode_btn)
        header.addWidget(self.interview_mode_btn)
        header.addWidget(self.problem_badge_label)
        header.addWidget(self.status_label, stretch=1)
        header.addWidget(self.listen_btn)
        header.addWidget(self.cancel_rec_btn)
        header.addWidget(self.clip_btn)
        header.addWidget(self.screen_btn)
        header.addWidget(self.zoom_out_btn)
        header.addWidget(self.zoom_in_btn)
        header.addWidget(self.expand_btn)
        header.addWidget(self.collapse_btn)
        header.addWidget(self.close_btn)
        card_layout.addLayout(header)

        # ====================================================================
        # ROW 2: Multi-Chat Session Bar (`＋ New Chat` + Switchable Chat Tabs)
        # ====================================================================
        self.chat_bar_frame = QFrame(self.card)
        self.chat_bar_frame.setStyleSheet(
            "QFrame { background:rgba(15,23,42,195); border:1px solid rgba(51,65,85,110); border-radius:8px; }"
        )
        chat_bar = QHBoxLayout(self.chat_bar_frame)
        chat_bar.setContentsMargins(6, 4, 6, 4)
        chat_bar.setSpacing(6)

        self.new_chat_btn = self._make_btn(
            "＋ New Chat",
            "QPushButton { background:rgba(2,132,199,235); color:#ffffff; padding:4px 11px; "
            "border-radius:6px; border:1px solid rgba(125,211,252,150); }"
            "QPushButton:hover { background:rgba(3,105,161,255); }",
            "Start a brand new clean chat for the next DSA problem or topic (Ctrl+Shift+N)",
        )
        self.new_chat_btn.clicked.connect(self._handle_new_chat_click)

        self.tabs_scroll = QScrollArea(self.chat_bar_frame)
        self.tabs_scroll.setWidgetResizable(True)
        self.tabs_scroll.setFixedHeight(30)
        self.tabs_scroll.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.tabs_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.tabs_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.tabs_scroll.setStyleSheet("QScrollArea { background:transparent; border:none; }")

        self.tabs_container = QWidget()
        self.tabs_container.setStyleSheet("background:transparent;")
        self.tabs_layout = QHBoxLayout(self.tabs_container)
        self.tabs_layout.setContentsMargins(0, 0, 0, 0)
        self.tabs_layout.setSpacing(4)
        self.tabs_layout.addStretch(1)
        self.tabs_scroll.setWidget(self.tabs_container)

        self.prev_turn_btn = self._make_btn(
            "◀",
            btn_base + "QPushButton { background:rgba(30,41,59,200); color:#cbd5e1; padding:3px 7px; }",
            "View previous answer in this chat",
        )
        self.prev_turn_btn.clicked.connect(lambda: self._step_turn(-1))

        self.turn_counter_lbl = QLabel("0/0")
        self.turn_counter_lbl.setFont(QFont("Segoe UI", 8, QFont.Weight.Bold))
        self.turn_counter_lbl.setStyleSheet("color:#94a3b8; padding:0 3px; border:none; background:transparent;")

        self.next_turn_btn = self._make_btn(
            "▶",
            btn_base + "QPushButton { background:rgba(30,41,59,200); color:#cbd5e1; padding:3px 7px; }",
            "View next / latest answer in this chat",
        )
        self.next_turn_btn.clicked.connect(lambda: self._step_turn(+1))

        self.iv_explain_btn = self._make_btn(
            f"🗣 {self._explain_style}",
            btn_base + "QPushButton { background:rgba(88,28,135,205); color:#f3e8ff; }",
            "Toggle English only vs English + Quick Hinglish meaning!",
        )
        self.iv_explain_btn.clicked.connect(self._toggle_explain_style)

        self.web_btn = self._make_btn(
            "🌐 Web: ALL",
            btn_base + "QPushButton { background:rgba(3,105,161,225); color:#e0f2fe; }",
            "ON: Searches Google/Web on every technical question (~1.2s). Click to switch to FAST zero-search mode!",
        )
        self.web_btn.clicked.connect(self._handle_toggle_web_mode)

        self.memory_badge = QLabel("○ Fresh Chat")
        self.memory_badge.setFont(QFont("Segoe UI", 8, QFont.Weight.Bold))
        self.memory_badge.setToolTip(
            "Shows whether active chat memory is linked for cross-questions (stays active for 45 mins)"
        )
        self.memory_badge.setStyleSheet(
            "color:#94a3b8; background:rgba(30,41,59,190); padding:2px 8px; border-radius:8px; border:1px solid rgba(71,85,105,120);"
        )

        self.rag_btn = self._make_btn(
            self._initial_rag_badge,
            btn_base + "QPushButton { background:rgba(30,58,138,215); color:#dbeafe; }",
            "Open MongoDB + Resume & Meeting Task RAG Manager (100% Screen-Share Invisible)",
        )
        self.rag_btn.clicked.connect(self._toggle_rag_drawer)

        self.track_btn = self._make_btn(
            "Role: ALL 3",
            btn_base + "QPushButton { background:rgba(15,118,110,205); color:#ccfbf1; }",
            "Switch Interview Role Focus: ALL 3 -> MERN/FS -> AI ENG -> FRONTEND",
        )
        self.track_btn.clicked.connect(self._on_cycle_track)

        self.mode_btn = self._make_btn(
            "MANUAL",
            btn_base + "QPushButton { background:rgba(154,52,18,195); color:#fed7aa; }",
            "Switch between MANUAL push-to-listen and AUTO hands-free voice mode",
        )
        self.mode_btn.clicked.connect(self._on_toggle_auto)

        self.clear_btn = self._make_btn(
            "Clear Chat",
            btn_base + "QPushButton { background:rgba(30,41,59,200); color:#cbd5e1; }",
            "Clear messages in the current chat tab",
        )
        self.clear_btn.clicked.connect(self._on_clear)

        chat_bar.addWidget(self.new_chat_btn)
        chat_bar.addWidget(self.tabs_scroll, stretch=1)
        chat_bar.addWidget(self.prev_turn_btn)
        chat_bar.addWidget(self.turn_counter_lbl)
        chat_bar.addWidget(self.next_turn_btn)
        chat_bar.addWidget(self.iv_explain_btn)
        chat_bar.addWidget(self.web_btn)
        chat_bar.addWidget(self.memory_badge)
        chat_bar.addWidget(self.rag_btn)
        chat_bar.addWidget(self.track_btn)
        chat_bar.addWidget(self.mode_btn)
        chat_bar.addWidget(self.clear_btn)
        card_layout.addWidget(self.chat_bar_frame)

        # ====================================================================
        # ROW 2B: Collapsible MongoDB Atlas + Resume & Meeting Task RAG Drawer
        # ====================================================================
        self.rag_drawer_frame = QFrame(self.card)
        self.rag_drawer_frame.setVisible(False)
        self.rag_drawer_frame.setStyleSheet(
            "QFrame { background:rgba(15,23,42,238); border:1px solid rgba(52,211,153,125); border-radius:8px; }"
        )
        rag_lay = QVBoxLayout(self.rag_drawer_frame)
        rag_lay.setContentsMargins(8, 6, 8, 6)
        rag_lay.setSpacing(5)

        mongo_row = QHBoxLayout()
        mongo_row.setSpacing(6)
        mongo_lbl = QLabel("🗄 MongoDB URI:")
        mongo_lbl.setFont(QFont("Segoe UI", 8, QFont.Weight.Bold))
        mongo_lbl.setStyleSheet("color:#6ee7b7; border:none; background:transparent;")

        self.mongo_uri_input = FocusLineEdit(self.rag_drawer_frame)
        self.mongo_uri_input.setPlaceholderText(
            "Paste MongoDB Atlas URI (mongodb+srv://user:pass@cluster.mongodb.net/...) to sync Resume & Chats across PCs"
        )
        if self._initial_mongodb_uri:
            self.mongo_uri_input.setText(self._initial_mongodb_uri)
        self.mongo_uri_input.setEchoMode(QLineEdit.EchoMode.PasswordEchoOnEdit)
        self.mongo_uri_input.setStyleSheet(
            "QLineEdit { background:#020617; color:#e2e8f0; border:1px solid #334155; "
            "border-radius:5px; padding:3px 7px; font-family:Consolas,monospace; font-size:11px; }"
        )
        self.mongo_uri_input.clicked_to_focus.connect(lambda: self._focus_widget_for_typing(self.mongo_uri_input))

        connect_mongo_btn = self._make_btn(
            "🔗 Connect & Save",
            btn_base + "QPushButton { background:rgba(5,150,105,230); color:#ffffff; }",
            "Save MONGODB_URI to .env, connect to MongoDB Atlas, and sync all RAG memory!",
        )
        connect_mongo_btn.clicked.connect(self._handle_connect_mongodb)

        close_rag_btn = self._make_btn(
            "Hide ▲",
            btn_base + "QPushButton { background:rgba(30,41,59,210); color:#94a3b8; }",
            "Close RAG Manager drawer",
        )
        close_rag_btn.clicked.connect(self._toggle_rag_drawer)

        mongo_row.addWidget(mongo_lbl)
        mongo_row.addWidget(self.mongo_uri_input, stretch=1)
        mongo_row.addWidget(connect_mongo_btn)
        mongo_row.addWidget(close_rag_btn)
        rag_lay.addLayout(mongo_row)

        resume_row = QHBoxLayout()
        resume_row.setSpacing(6)

        self.rag_text_box = PromptTextBox(self.rag_drawer_frame)
        self.rag_text_box.setPlaceholderText(
            "📄 Paste your FULL Resume text here (or file path like C:\\Users\\...\\resume.pdf) & click [Index Resume], "
            "OR type an ongoing Meeting Task / Project Note & click [Save Task]..."
        )
        self.rag_text_box.setFixedHeight(78)
        self.rag_text_box.setStyleSheet(
            "QPlainTextEdit { background:#020617; color:#f8fafc; border:1px solid #334155; "
            "border-radius:6px; padding:4px 7px; font-family:Consolas,'Segoe UI',monospace; font-size:11px; }"
        )
        self.rag_text_box.clicked_to_focus.connect(lambda: self._focus_widget_for_typing(self.rag_text_box))

        rag_btns_col = QVBoxLayout()
        rag_btns_col.setSpacing(4)

        r_top = QHBoxLayout()
        r_top.setSpacing(4)
        idx_resume_btn = self._make_btn(
            "📄 Index Resume",
            btn_base + "QPushButton { background:rgba(2,132,199,235); color:#ffffff; }",
            "Chunk, vectorize & save Resume (text or .pdf/.txt path) into Hot RAM + MongoDB!",
        )
        idx_resume_btn.clicked.connect(lambda: self._submit_rag_text_action(self._on_ingest_resume, "Paste Resume text or .pdf/.txt path first!"))

        idx_kb_btn = self._make_btn(
            "📚 Index Q&A/PDF",
            btn_base + "QPushButton { background:rgba(5,150,105,235); color:#ffffff; }",
            "Index Question Bank / Project Deep-Dive (text or .pdf/.txt path) WITHOUT replacing your Resume!",
        )
        idx_kb_btn.clicked.connect(lambda: self._submit_rag_text_action(self._on_ingest_kb_doc, "Paste Question Bank / Project Doc or .pdf/.txt path first!"))

        add_task_btn = self._make_btn(
            "📌 Save Task/Note",
            btn_base + "QPushButton { background:rgba(109,40,217,225); color:#f5f3ff; }",
            "Save meeting action item, sprint task, or project note to MongoDB RAG!",
        )
        add_task_btn.clicked.connect(lambda: self._submit_rag_text_action(self._on_add_rag_note, "Type a meeting task or note in the RAG box first!"))
        r_top.addWidget(idx_resume_btn)
        r_top.addWidget(idx_kb_btn)
        r_top.addWidget(add_task_btn)

        r_bot = QHBoxLayout()
        r_bot.setSpacing(4)
        paste_rag_btn = self._make_btn(
            "Paste Clip",
            btn_base + "QPushButton { background:rgba(51,65,85,215); color:#e2e8f0; }",
            "Paste clipboard into Resume/Task box",
        )
        paste_rag_btn.clicked.connect(self._paste_into_rag_box)

        preview_rag_btn = self._make_btn(
            "👁 View Memory",
            btn_base + "QPushButton { background:rgba(15,118,110,215); color:#ccfbf1; }",
            "Preview indexed Resume chunks, saved Tasks, and MongoDB sync status",
        )
        preview_rag_btn.clicked.connect(self._on_preview_rag)

        clr_resume_btn = self._make_btn(
            "🗑 Reset Resume",
            btn_base + "QPushButton { background:rgba(127,29,29,205); color:#fecaca; }",
            "Delete indexed resume chunks",
        )
        clr_resume_btn.clicked.connect(self._on_clear_resume)

        r_bot.addWidget(paste_rag_btn)
        r_bot.addWidget(preview_rag_btn)
        r_bot.addWidget(clr_resume_btn)

        rag_btns_col.addLayout(r_top)
        rag_btns_col.addLayout(r_bot)

        resume_row.addWidget(self.rag_text_box, stretch=1)
        resume_row.addLayout(rag_btns_col)
        rag_lay.addLayout(resume_row)
        card_layout.addWidget(self.rag_drawer_frame)

        # ====================================================================
        # ROW 3: Dedicated DSA Controls (Language Pills, Approach, Explain, Copy Code)
        # ====================================================================
        self.dsa_toolbar_frame = QFrame(self.card)
        self.dsa_toolbar_frame.setStyleSheet(
            "QFrame { background:rgba(15,23,42,225); border:1px solid rgba(56,189,248,95); border-radius:8px; }"
        )
        dsa_bar = QHBoxLayout(self.dsa_toolbar_frame)
        dsa_bar.setContentsMargins(8, 5, 8, 5)
        dsa_bar.setSpacing(5)

        lang_lbl = QLabel("Code:")
        lang_lbl.setFont(QFont("Segoe UI", 8, QFont.Weight.Bold))
        lang_lbl.setStyleSheet("color:#94a3b8; border:none; background:transparent;")
        dsa_bar.addWidget(lang_lbl)

        short_labels = {
            "JavaScript": "JS",
            "TypeScript": "TS",
            "React/TS": "React/TS",
            "PHP": "PHP",
            "C++": "C++",
            "Python": "Python",
            "Java": "Java",
            "Go": "Go",
        }
        for lang in DSA_LANGUAGES:
            b = self._make_btn(
                short_labels.get(lang, lang),
                btn_base,
                f"Solve DSA problems in {lang}",
            )
            b.clicked.connect(lambda _checked=False, chosen=lang: self._select_language(chosen))
            self._lang_buttons[lang] = b
            dsa_bar.addWidget(b)

        self.resolve_lang_btn = self._make_btn(
            f"🔄 In {self._selected_lang}",
            btn_base + "QPushButton { background:rgba(30,58,138,210); color:#bae6fd; }",
            "Re-solve the active chat's DSA problem in the currently selected language!",
        )
        self.resolve_lang_btn.clicked.connect(
            lambda: self._on_resolve_in_language(self._selected_lang)
        )
        dsa_bar.addWidget(self.resolve_lang_btn)

        dsa_bar.addSpacing(4)

        self.approach_btn = self._make_btn(
            f"⚡ {self._selected_approach}",
            btn_base + "QPushButton { background:rgba(6,95,70,210); color:#d1fae5; }",
            "Click to cycle DSA Approach detail: Optimal (Best) -> Brute → Optimal -> Fast Code + Dry Run",
        )
        self.approach_btn.clicked.connect(self._cycle_approach)
        dsa_bar.addWidget(self.approach_btn)

        self.explain_btn = self._make_btn(
            f"🗣 {self._explain_style}",
            btn_base + "QPushButton { background:rgba(88,28,135,200); color:#f3e8ff; }",
            "Toggle explanation language between crisp English and easy-to-understand Hinglish!",
        )
        self.explain_btn.clicked.connect(self._toggle_explain_style)
        dsa_bar.addWidget(self.explain_btn)

        dsa_bar.addStretch(1)

        self.input_toggle_btn = self._make_btn(
            "⌨ Type / Context",
            btn_base + "QPushButton { background:rgba(30,58,138,225); color:#dbeafe; }",
            "Focus bottom input box to type your own context, question, or problem (Ctrl+Shift+I)",
        )
        self.input_toggle_btn.clicked.connect(self._toggle_input_panel)
        dsa_bar.addWidget(self.input_toggle_btn)

        self.copy_code_btn = self._make_btn(
            "📋 Copy Code",
            "QPushButton { background:rgba(13,148,136,230); color:#ffffff; padding:4px 10px; "
            "border-radius:6px; border:1px solid rgba(94,234,212,140); }"
            "QPushButton:hover { background:rgba(15,118,110,255); }",
            "Copy ONLY the clean optimal solution code block from the current answer!",
        )
        self.copy_code_btn.clicked.connect(self._copy_solution_code)
        dsa_bar.addWidget(self.copy_code_btn)

        card_layout.addWidget(self.dsa_toolbar_frame)

        # Compact Interview-only bar for Paste/Type when DSA toolbar is hidden
        self.interview_subbar = QFrame(self.card)
        self.interview_subbar.setStyleSheet("QFrame { background:transparent; border:none; }")
        iv_layout = QHBoxLayout(self.interview_subbar)
        iv_layout.setContentsMargins(0, 0, 0, 0)
        iv_layout.setSpacing(6)

        self.question_label = QLabel(
            "Q: Click [🎙 Listen] (Ctrl+Shift+Space) for voice or switch to [🧩 DSA Panel] for LeetCode!"
        )
        self.question_label.setWordWrap(True)
        self.question_label.setMaximumHeight(40)
        self.question_label.setFont(QFont("Segoe UI", 9, QFont.Weight.DemiBold))
        self.question_label.setStyleSheet(
            "color:#7dd3fc; background:rgba(15,23,42,200); "
            "border-left:3px solid #38bdf8; padding:4px 8px; border-radius:4px;"
        )
        self.iv_input_btn = self._make_btn(
            "⌨ Paste/Type",
            btn_base + "QPushButton { background:rgba(30,58,138,215); color:#dbeafe; }",
            "Open box to paste code or type custom question",
        )
        self.iv_input_btn.clicked.connect(self._toggle_input_panel)

        iv_layout.addWidget(self.question_label, stretch=1)
        iv_layout.addWidget(self.iv_input_btn)
        card_layout.addWidget(self.interview_subbar)

        # ====================================================================
        # ROW 4: Quick Section Jumpers & 1-Click Smart Follow-Up Chips (DSA Mode)
        # ====================================================================
        self.jump_bar_frame = QFrame(self.card)
        self.jump_bar_frame.setStyleSheet("QFrame { background:transparent; border:none; }")
        jump_bar = QHBoxLayout(self.jump_bar_frame)
        jump_bar.setContentsMargins(2, 0, 2, 0)
        jump_bar.setSpacing(4)

        jump_lbl = QLabel("Jump:")
        jump_lbl.setFont(QFont("Segoe UI", 8))
        jump_lbl.setStyleSheet("color:#64748b;")
        jump_bar.addWidget(jump_lbl)

        chip_style = (
            "QPushButton { background:rgba(15,23,42,210); color:#94a3b8; padding:2px 8px; "
            "border-radius:999px; border:1px solid rgba(51,65,85,140); font-size:11px; }"
            "QPushButton:hover { color:#f8fafc; border:1px solid #38bdf8; background:rgba(30,41,59,235); }"
        )
        for title, anchor in [
            ("🎯 Intuition", "sec-intuition"),
            ("🪜 Steps", "sec-steps"),
            ("💻 Code", "sec-code"),
            ("🔍 Dry Run", "sec-dryrun"),
            ("⏱ Complexity", "sec-complexity"),
            ("⬆ Top", "__top__"),
        ]:
            jb = self._make_btn(title, chip_style, f"Jump directly to {title}")
            jb.clicked.connect(lambda _c=False, a=anchor: self._jump_to_section(a))
            jump_bar.addWidget(jb)

        jump_bar.addStretch(1)

        fu_lbl = QLabel("Quick Ask:")
        fu_lbl.setFont(QFont("Segoe UI", 8))
        fu_lbl.setStyleSheet("color:#64748b;")
        jump_bar.addWidget(fu_lbl)

        followup_style = (
            "QPushButton { background:rgba(30,41,59,215); color:#bae6fd; padding:2px 8px; "
            "border-radius:999px; border:1px solid rgba(56,189,248,90); font-size:11px; }"
            "QPushButton:hover { background:rgba(2,132,199,210); color:#ffffff; }"
        )
        quick_followups = [
            (
                "🪜 Brute→Optimal",
                "Explain the complete progression from Brute Force -> Better -> Optimal approach for this problem with Time & Space complexity of each.",
            ),
            (
                "🔍 Deeper Dry Run",
                "Give a super detailed line-by-line dry run on 2 test cases (1 normal case + 1 tricky edge case) showing every variable value.",
            ),
            (
                "🗣 What to Speak",
                "Give me the exact natural script to speak out loud to the interviewer while explaining my intuition and coding this solution.",
            ),
        ]
        for label_txt, prompt_txt in quick_followups:
            fb = self._make_btn(label_txt, followup_style, prompt_txt)
            fb.clicked.connect(lambda _c=False, p=prompt_txt: self._submit_quick_followup(p))
            jump_bar.addWidget(fb)

        card_layout.addWidget(self.jump_bar_frame)

        # ====================================================================
        # ROW 6: Side-by-Side Split-Pane Workspace
        #   LEFT  = Scrollable Questions & Chat History Log (click any Q!)
        #   RIGHT = Sweet, Clear, Easy-to-Speak Best Answer Viewport
        # ====================================================================
        self.split_pane = QSplitter(Qt.Orientation.Horizontal, self.card)
        self.split_pane.setChildrenCollapsible(False)
        self.split_pane.setHandleWidth(6)
        self.split_pane.setStyleSheet(
            """
            QSplitter::handle {
                background: rgba(51, 65, 85, 110);
                border-radius: 3px;
                margin: 4px 2px;
            }
            QSplitter::handle:hover {
                background: rgba(56, 189, 248, 200);
            }
            """
        )

        # ---- LEFT PANE: Interview Questions Log ----
        left_pane = QFrame(self.split_pane)
        left_pane.setStyleSheet(
            "QFrame { background: rgba(10, 15, 28, 210); border: 1px solid rgba(51, 65, 85, 130); border-radius: 8px; }"
        )
        left_lay = QVBoxLayout(left_pane)
        left_lay.setContentsMargins(6, 5, 6, 6)
        left_lay.setSpacing(4)

        left_hdr = QHBoxLayout()
        left_hdr.setSpacing(4)
        self.left_pane_title = QLabel("🎙️ Questions Log (0)")
        self.left_pane_title.setFont(QFont("Segoe UI", 8, QFont.Weight.Bold))
        self.left_pane_title.setStyleSheet("color:#7dd3fc; border:none; background:transparent;")
        left_hint = QLabel("Click Q to view")
        left_hint.setFont(QFont("Segoe UI", 7))
        left_hint.setStyleSheet("color:#64748b; border:none; background:transparent;")
        left_hdr.addWidget(self.left_pane_title)
        left_hdr.addStretch(1)
        left_hdr.addWidget(left_hint)
        left_lay.addLayout(left_hdr)

        self.questions_view = QTextBrowser(left_pane)
        self.questions_view.setOpenLinks(False)
        self.questions_view.setOpenExternalLinks(False)
        self.questions_view.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.questions_view.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.questions_view.anchorClicked.connect(self._on_question_card_clicked)
        self.questions_view.setStyleSheet(
            """
            QTextBrowser {
                background: transparent;
                border: none;
                padding: 2px;
                color: #e2e8f0;
            }
            QScrollBar:vertical {
                background: rgba(15, 23, 42, 90); width: 6px; margin: 2px; border-radius: 3px;
            }
            QScrollBar::handle:vertical {
                background: rgba(100, 116, 139, 155); border-radius: 3px; min-height: 24px;
            }
            QScrollBar::handle:vertical:hover {
                background: rgba(56, 189, 248, 210);
            }
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0px; }
            """
        )
        left_lay.addWidget(self.questions_view, stretch=1)

        # ---- RIGHT PANE: Sweet & Best Answer ----
        right_pane = QFrame(self.split_pane)
        right_pane.setStyleSheet(
            "QFrame { background: rgba(11, 17, 32, 215); border: 1px solid rgba(56, 189, 248, 110); border-radius: 8px; }"
        )
        right_lay = QVBoxLayout(right_pane)
        right_lay.setContentsMargins(7, 5, 7, 6)
        right_lay.setSpacing(4)

        right_hdr = QHBoxLayout()
        right_hdr.setSpacing(5)
        self.right_pane_title = QLabel("✨ Sweet & Best Answer")
        self.right_pane_title.setFont(QFont("Segoe UI", 8, QFont.Weight.Bold))
        self.right_pane_title.setStyleSheet("color:#6ee7b7; border:none; background:transparent;")

        self.copy_answer_btn = self._make_btn(
            "📋 Copy Ans",
            "QPushButton { background:rgba(30,41,59,200); color:#cbd5e1; padding:2px 7px; "
            "border-radius:5px; border:1px solid rgba(100,116,139,100); font-size:10px; }"
            "QPushButton:hover { border:1px solid #38bdf8; color:#ffffff; }",
            "Copy the current answer text to clipboard",
        )
        self.copy_answer_btn.clicked.connect(self._copy_active_answer)

        right_hdr.addWidget(self.right_pane_title)
        right_hdr.addStretch(1)
        right_hdr.addWidget(self.copy_answer_btn)
        right_lay.addLayout(right_hdr)

        self.answer_view = QTextBrowser(right_pane)
        self.answer_view.setOpenExternalLinks(False)
        self.answer_view.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.answer_view.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.answer_view.setStyleSheet(
            """
            QTextBrowser {
                background: transparent;
                border: none;
                padding: 2px 4px;
                color: #f8fafc;
            }
            QScrollBar:vertical {
                background: rgba(15, 23, 42, 120); width: 8px; margin: 2px; border-radius: 4px;
            }
            QScrollBar::handle:vertical {
                background: rgba(100, 116, 139, 165); border-radius: 4px; min-height: 28px;
            }
            QScrollBar::handle:vertical:hover {
                background: rgba(56, 189, 248, 210);
            }
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0px; }
            """
        )
        right_lay.addWidget(self.answer_view, stretch=1)

        self.split_pane.addWidget(left_pane)
        self.split_pane.addWidget(right_pane)
        self.split_pane.setStretchFactor(0, 34)
        self.split_pane.setStretchFactor(1, 66)
        self.split_pane.setSizes([310, 630])

        card_layout.addWidget(self.split_pane, stretch=1)

        # ====================================================================
        # ROW 6B: Active Pinned Custom Context Banner (Visible when user pins context)
        # ====================================================================
        self.pinned_context_frame = QFrame(self.card)
        self.pinned_context_frame.setVisible(False)
        self.pinned_context_frame.setStyleSheet(
            "QFrame { background:rgba(67,20,7,210); border:1px solid rgba(251,146,60,140); border-radius:7px; }"
        )
        pc_layout = QHBoxLayout(self.pinned_context_frame)
        pc_layout.setContentsMargins(8, 3, 6, 3)
        pc_layout.setSpacing(6)

        self.pinned_context_label = QLabel("")
        self.pinned_context_label.setFont(QFont("Segoe UI", 8, QFont.Weight.DemiBold))
        self.pinned_context_label.setStyleSheet("color:#fed7aa; border:none; background:transparent;")

        edit_ctx_btn = self._make_btn(
            "✎ Edit",
            "QPushButton { background:rgba(124,45,18,210); color:#ffedd5; padding:2px 7px; "
            "border-radius:5px; border:1px solid rgba(251,146,60,110); }",
            "Edit your pinned custom context in the input box below",
        )
        edit_ctx_btn.clicked.connect(self._edit_pinned_context)

        clear_ctx_btn = self._make_btn(
            "✕",
            "QPushButton { background:rgba(127,29,29,210); color:#fecaca; padding:2px 6px; "
            "border-radius:5px; border:none; }",
            "Clear pinned custom context",
        )
        clear_ctx_btn.clicked.connect(self._clear_pinned_context)

        pc_layout.addWidget(self.pinned_context_label, stretch=1)
        pc_layout.addWidget(edit_ctx_btn)
        pc_layout.addWidget(clear_ctx_btn)
        card_layout.addWidget(self.pinned_context_frame)
        if self._pinned_context:
            preview = self._pinned_context.replace("\n", " ")[:92]
            self.pinned_context_label.setText(f"📌 My Context: {preview}")
            self.pinned_context_frame.setVisible(True)

        # ====================================================================
        # ROW 6C: Always-Visible Bottom Chat & Custom Context Input Bar
        # ====================================================================
        self.input_panel = QFrame(self.card)
        self.input_panel.setVisible(True)
        self.input_panel.setStyleSheet(
            "QFrame { background:rgba(15,23,42,235); border:1px solid rgba(56,189,248,110); border-radius:8px; }"
        )
        ip_layout = QHBoxLayout(self.input_panel)
        ip_layout.setContentsMargins(8, 5, 8, 5)
        ip_layout.setSpacing(6)

        self.prompt_box = PromptTextBox(self.input_panel)
        self.prompt_box.setPlaceholderText(
            "💬 Click here (or Ctrl+Shift+I) to type your own context, cross-question, or paste a problem... "
            "(Enter = Ask • Shift+Enter = New Line • 📌 Pin = Save Context)"
        )
        self.prompt_box.setFixedHeight(58)
        self.prompt_box.setStyleSheet(
            "QPlainTextEdit { background:#020617; color:#f8fafc; border:1px solid #334155; "
            "border-radius:6px; padding:5px 8px; font-family:Consolas,'Segoe UI',monospace; font-size:12px; }"
        )
        self.prompt_box.clicked_to_focus.connect(self._activate_typing_focus)
        self.prompt_box.submitted.connect(self._submit_typed_prompt)
        self.prompt_box.escaped_focus.connect(self._release_typing_focus)

        right_controls = QVBoxLayout()
        right_controls.setSpacing(4)

        top_action_row = QHBoxLayout()
        top_action_row.setSpacing(4)

        ask_now_btn = self._make_btn(
            "🚀 Send / Ask ↵",
            "QPushButton { background:rgba(2,132,199,240); color:#ffffff; padding:4px 10px; "
            "border-radius:6px; border:1px solid rgba(125,211,252,150); }"
            "QPushButton:hover { background:rgba(3,105,161,255); }",
            "Send typed question, cross-question, or instruction to AI (Enter / Ctrl+Enter)",
        )
        ask_now_btn.clicked.connect(self._submit_typed_prompt)

        send_with_clip_btn = self._make_btn(
            "📋 + Clip",
            btn_base + "QPushButton { background:rgba(109,40,217,215); color:#f5f3ff; }",
            "Combine your typed context/instruction WITH your current Clipboard (Ctrl+C) and solve!",
        )
        send_with_clip_btn.clicked.connect(self._submit_typed_with_clipboard)

        top_action_row.addWidget(ask_now_btn)
        top_action_row.addWidget(send_with_clip_btn)

        bottom_action_row = QHBoxLayout()
        bottom_action_row.setSpacing(4)

        pin_ctx_btn = self._make_btn(
            "📌 Pin Context",
            btn_base + "QPushButton { background:rgba(154,52,18,215); color:#ffedd5; }",
            "Save typed text as persistent background context (project details, resume, coding rules) for ALL answers!",
        )
        pin_ctx_btn.clicked.connect(self._pin_typed_context)

        paste_into_btn = self._make_btn(
            "Paste",
            btn_base + "QPushButton { background:rgba(51,65,85,220); color:#e2e8f0; padding:3px 7px; }",
            "Paste clipboard into text box",
        )
        paste_into_btn.clicked.connect(self._paste_clipboard_into_box)

        self.tall_box_btn = self._make_btn(
            "↕",
            btn_base + "QPushButton { background:rgba(30,41,59,215); color:#94a3b8; padding:3px 6px; }",
            "Expand / compact input box height for long problems",
        )
        self.tall_box_btn.clicked.connect(self._toggle_input_box_height)

        bottom_action_row.addWidget(pin_ctx_btn)
        bottom_action_row.addWidget(paste_into_btn)
        bottom_action_row.addWidget(self.tall_box_btn)

        right_controls.addLayout(top_action_row)
        right_controls.addLayout(bottom_action_row)

        ip_layout.addWidget(self.prompt_box, stretch=1)
        ip_layout.addLayout(right_controls)
        card_layout.addWidget(self.input_panel)

        # ====================================================================
        # ROW 7: Footer Shortcut Strip + Drag-Resize Grip (`◢`)
        # ====================================================================
        footer_row = QHBoxLayout()
        footer_row.setContentsMargins(2, 0, 2, 0)
        footer_row.setSpacing(6)

        footer_text = (
            "Ctrl+Shift+S: Screen Solve  |  Ctrl+Shift+V: Solve Clip  |  Ctrl+Shift+I: Type Context  |  "
            "Ctrl+Shift+N: New Chat  |  Ctrl+Shift+Space: Listen/Stop  |  Ctrl+Shift+Q: Quit"
        )
        if self._companion_url:
            footer_text += f"  |  Phone: {self._companion_url}"

        self.footer_label = QLabel(footer_text)
        self.footer_label.setFont(QFont("Segoe UI", 7))
        self.footer_label.setStyleSheet("color:#64748b;")

        self.resize_grip_label = QLabel("◢")
        self.resize_grip_label.setToolTip("Drag corner to resize panel freely")
        self.resize_grip_label.setFont(QFont("Segoe UI", 9, QFont.Weight.Bold))
        self.resize_grip_label.setStyleSheet("color:#475569; padding-left:4px;")
        self.resize_grip_label.setCursor(Qt.CursorShape.SizeFDiagCursor)

        footer_row.addWidget(self.footer_label, stretch=1)
        footer_row.addWidget(self.resize_grip_label)
        card_layout.addLayout(footer_row)

        outer.addWidget(self.card)

        self._refresh_mode_buttons_style()
        self._refresh_language_buttons_style()
        if self._pinned_context:
            preview = self._pinned_context.replace("\n", " ")
            if len(preview) > 95:
                preview = preview[:92] + "..."
            self.pinned_context_label.setText(f"📌 My Context: {preview}")
            self.pinned_context_frame.setVisible(True)
        self.refresh_sessions_bar()
        self._flush_viewport_render()

    # ---- Sizing, Positioning & Mode Switching ----

    def _target_dimensions(self) -> tuple[int, int]:
        screen = QGuiApplication.primaryScreen()
        max_w = (screen.availableGeometry().width() - 24) if screen else 1400
        max_h = (screen.availableGeometry().height() - 28) if screen else 860

        if self._collapsed:
            w = self._custom_size.width() if self._custom_size else (
                self.DSA_DEFAULT_WIDTH if self._ui_mode == "dsa" else self.INTERVIEW_WIDTH
            )
            return min(w, max_w), self.COLLAPSED_HEIGHT

        if self._custom_size is not None:
            base_w = self._custom_size.width()
            base_h = self._custom_size.height()
        elif self._ui_mode == "dsa":
            base_w = self.DSA_WIDE_WIDTH if self._wide_expanded else self.DSA_DEFAULT_WIDTH
            base_h = self.DSA_WIDE_HEIGHT if self._wide_expanded else self.DSA_DEFAULT_HEIGHT
        else:
            base_w = self.DSA_DEFAULT_WIDTH if self._wide_expanded else self.INTERVIEW_WIDTH
            base_h = (self.INTERVIEW_HEIGHT + 150) if self._wide_expanded else self.INTERVIEW_HEIGHT

        if self._input_tall:
            base_h += self.INPUT_EXTRA_HEIGHT
        if self._rag_drawer_open:
            base_h += 132

        return min(max(self.MIN_PANEL_WIDTH, base_w), max_w), min(max(self.MIN_PANEL_HEIGHT, base_h), max_h)

    def _position_top_center(self) -> None:
        screen = QGuiApplication.primaryScreen()
        if screen is None:
            self.move(180, 10)
            return
        geom = screen.availableGeometry()
        x = geom.x() + max(8, (geom.width() - self.width()) // 2)
        y = geom.y() + 8
        self.move(x, y)

    def _recompute_height(self) -> None:
        w, h = self._target_dimensions()
        self.setFixedSize(w, h)
        self.apply_win32_stealth()

    def _apply_mode_visibility_and_size(self, recenter: bool = False) -> None:
        is_dsa = self._ui_mode == "dsa"
        if not self._collapsed:
            self.chat_bar_frame.setVisible(True)
            self.rag_drawer_frame.setVisible(self._rag_drawer_open)
            self.dsa_toolbar_frame.setVisible(is_dsa)
            self.jump_bar_frame.setVisible(is_dsa)
            self.interview_subbar.setVisible(False)  # Question is shown cleanly inside the viewport card!
            self.track_btn.setVisible(not is_dsa)
            self.iv_explain_btn.setVisible(not is_dsa)
            self.split_pane.setVisible(True)
            self.pinned_context_frame.setVisible(bool(self._pinned_context))
            self.input_panel.setVisible(True)
            self.footer_label.setVisible(True)
            self.resize_grip_label.setVisible(True)

        w, h = self._target_dimensions()
        self.setFixedSize(w, h)
        if recenter:
            self._position_top_center()
        else:
            # Keep window inside screen horizontally when growing from Interview -> DSA
            screen = QGuiApplication.primaryScreen()
            if screen is not None:
                geom = screen.availableGeometry()
                nx = min(max(geom.x() + 4, self.x()), geom.right() - w - 4)
                ny = min(max(geom.y() + 4, self.y()), geom.bottom() - min(h, 120))
                self.move(nx, ny)
        self.apply_win32_stealth()
        self._flush_viewport_render()

    def set_ui_mode(self, mode: str, notify: bool = False) -> None:
        if mode not in {"dsa", "interview"}:
            return
        if self._collapsed:
            self._collapsed = False
            self.collapse_btn.setText("—")
        self._ui_mode = mode
        self._custom_size = None
        self._refresh_mode_buttons_style()
        self._apply_mode_visibility_and_size(recenter=False)
        if notify:
            self._on_change_ui_mode(mode)

    def _refresh_mode_buttons_style(self) -> None:
        active_dsa = (
            "QPushButton { background:rgba(2,132,199,240); color:#ffffff; padding:4px 10px; "
            "border-radius:6px; border:1px solid #7dd3fc; }"
        )
        active_iv = (
            "QPushButton { background:rgba(5,150,105,235); color:#ffffff; padding:4px 10px; "
            "border-radius:6px; border:1px solid #6ee7b7; }"
        )
        inactive = (
            "QPushButton { background:rgba(30,41,59,190); color:#94a3b8; padding:4px 10px; "
            "border-radius:6px; border:1px solid rgba(71,85,105,110); }"
            "QPushButton:hover { color:#e2e8f0; border:1px solid #38bdf8; }"
        )
        self.dsa_mode_btn.setStyleSheet(active_dsa if self._ui_mode == "dsa" else inactive)
        self.interview_mode_btn.setStyleSheet(
            active_iv if self._ui_mode == "interview" else inactive
        )

    def _refresh_language_buttons_style(self) -> None:
        active_style = (
            "QPushButton { background:rgba(2,132,199,240); color:#ffffff; padding:3px 9px; "
            "border-radius:6px; border:1px solid #7dd3fc; }"
        )
        inactive_style = (
            "QPushButton { background:rgba(30,41,59,200); color:#cbd5e1; padding:3px 9px; "
            "border-radius:6px; border:1px solid rgba(100,116,139,95); }"
            "QPushButton:hover { border:1px solid #38bdf8; color:#ffffff; }"
        )
        for lang, btn in self._lang_buttons.items():
            btn.setStyleSheet(active_style if lang == self._selected_lang else inactive_style)
        if hasattr(self, "resolve_lang_btn"):
            self.resolve_lang_btn.setText(f"🔄 In {self._selected_lang}")

    def _select_language(self, lang: str) -> None:
        if lang not in DSA_LANGUAGES:
            return
        self._selected_lang = lang
        self._refresh_language_buttons_style()
        self._on_change_language(lang)
        self._flush_viewport_render()

    def _cycle_approach(self) -> None:
        idx = (
            DSA_APPROACHES.index(self._selected_approach)
            if self._selected_approach in DSA_APPROACHES
            else 0
        )
        self._selected_approach = DSA_APPROACHES[(idx + 1) % len(DSA_APPROACHES)]
        self.approach_btn.setText(f"⚡ {self._selected_approach}")
        self._on_change_approach(self._selected_approach)
        self._flush_viewport_render()

    def _handle_toggle_web_mode(self) -> None:
        if self._on_toggle_web_mode is not None:
            self._web_all_mode = bool(self._on_toggle_web_mode())
        else:
            self._web_all_mode = not self._web_all_mode
        btn_base = (
            "QPushButton { padding:4px 9px; border-radius:6px; border:1px solid rgba(148,163,184,75); }"
            "QPushButton:hover { border:1px solid #38bdf8; }"
        )
        if self._web_all_mode:
            self.web_btn.setText("🌐 Web: ALL")
            self.web_btn.setStyleSheet(
                btn_base + "QPushButton { background:rgba(3,105,161,215); color:#e0f2fe; }"
            )
        else:
            self.web_btn.setText("⚡ Web: FAST")
            self.web_btn.setStyleSheet(
                btn_base + "QPushButton { background:rgba(6,78,59,215); color:#a7f3d0; }"
            )

    def _toggle_explain_style(self) -> None:
        self._explain_style = "Hinglish" if self._explain_style == "English" else "English"
        self.explain_btn.setText(f"🗣 {self._explain_style}")
        if hasattr(self, "iv_explain_btn"):
            self.iv_explain_btn.setText(f"🗣 {self._explain_style}")
        self._on_change_explain_style(self._explain_style)
        self._flush_viewport_render()

    def _on_question_card_clicked(self, url: QUrl) -> None:
        raw = url.toString()
        if raw.startswith("turn:"):
            try:
                idx = int(raw.split(":", 1)[1])
            except ValueError:
                return
            active_sess = self._get_active_session() if self._get_active_session else None
            if active_sess is None or not (0 <= idx < len(active_sess.turns)):
                return
            total = len(active_sess.turns)
            self._focused_turn_idx = None if idx == (total - 1) else idx
            self._flush_viewport_render()
            self.answer_view.verticalScrollBar().setValue(0)

    def _copy_active_answer(self) -> None:
        active_sess = self._get_active_session() if self._get_active_session else None
        text_to_copy = ""
        if active_sess and active_sess.turns:
            total = len(active_sess.turns)
            idx = (total - 1) if self._focused_turn_idx is None else min(total - 1, self._focused_turn_idx)
            text_to_copy = active_sess.turns[idx].answer.strip()
        elif self._raw_answer:
            text_to_copy = self._raw_answer.strip()
        if not text_to_copy:
            self.set_status("No answer in current turn yet!")
            return
        QApplication.clipboard().setText(text_to_copy)
        self.copy_answer_btn.setText("✓ Copied!")
        self.set_status("Copied active answer to clipboard!")
        QTimer.singleShot(1400, lambda: self.copy_answer_btn.setText("📋 Copy Ans"))

    def _step_turn(self, delta: int) -> None:
        active_sess = self._get_active_session() if self._get_active_session else None
        if active_sess is None or not active_sess.turns:
            return
        total = len(active_sess.turns)
        cur = (total - 1) if self._focused_turn_idx is None else self._focused_turn_idx
        nxt = max(0, min(total - 1, cur + delta))
        self._focused_turn_idx = None if nxt == (total - 1) else nxt
        self._update_turn_nav_labels()
        self._flush_viewport_render()
        self.answer_view.verticalScrollBar().setValue(0)

    def _update_turn_nav_labels(self) -> None:
        if not hasattr(self, "turn_counter_lbl"):
            return
        active_sess = self._get_active_session() if self._get_active_session else None
        total = len(active_sess.turns) if active_sess else 0
        if total == 0:
            self.turn_counter_lbl.setText("0/0")
            self.prev_turn_btn.setEnabled(False)
            self.next_turn_btn.setEnabled(False)
            return
        cur = (total - 1) if self._focused_turn_idx is None else min(total - 1, self._focused_turn_idx)
        self.turn_counter_lbl.setText(f"{cur + 1}/{total}")
        self.prev_turn_btn.setEnabled(cur > 0)
        self.next_turn_btn.setEnabled(cur < total - 1)

    def _adjust_font_size(self, delta: int) -> None:
        self._font_size_px = max(11, min(19, self._font_size_px + delta))
        self._flush_viewport_render()

    def _toggle_wide_size(self) -> None:
        self._custom_size = None
        self._wide_expanded = not self._wide_expanded
        self.expand_btn.setText("⤡" if self._wide_expanded else "⤢")
        self._apply_mode_visibility_and_size(recenter=False)

    # ---- Multi-Chat Session Tabs Bar ----

    def _handle_new_chat_click(self) -> None:
        if self._collapsed:
            self._toggle_collapse()
        self._on_new_chat()

    def refresh_sessions_bar(self) -> None:
        if not hasattr(self, "tabs_layout"):
            return
        while self.tabs_layout.count() > 0:
            item = self.tabs_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()

        summaries = self._get_sessions_summary() if self._get_sessions_summary else []
        if not summaries:
            summaries = [{"id": 1, "title": "Chat 1", "active": True, "turn_count": 0}]

        total_tabs = len(summaries)
        for idx, info in enumerate(summaries, start=1):
            sid = int(info["id"])  # type: ignore[arg-type]
            title = str(info.get("title") or f"Chat {idx}")
            is_active = bool(info.get("active"))

            pill = QFrame(self.tabs_container)
            if is_active:
                pill.setStyleSheet(
                    "QFrame { background:rgba(14,116,144,215); border:1px solid #38bdf8; border-radius:6px; }"
                )
            else:
                pill.setStyleSheet(
                    "QFrame { background:rgba(30,41,59,185); border:1px solid rgba(71,85,105,110); border-radius:6px; }"
                )
            p_lay = QHBoxLayout(pill)
            p_lay.setContentsMargins(6, 1, 4, 1)
            p_lay.setSpacing(3)

            tab_btn = QPushButton(f"💬 {title}")
            tab_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            tab_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            tab_btn.setFont(
                QFont("Segoe UI", 8, QFont.Weight.Bold if is_active else QFont.Weight.Normal)
            )
            tab_btn.setStyleSheet(
                f"QPushButton {{ background:transparent; border:none; padding:2px 3px; "
                f"color:{'#ffffff' if is_active else '#cbd5e1'}; }}"
                f"QPushButton:hover {{ color:#7dd3fc; }}"
            )
            tab_btn.clicked.connect(lambda _c=False, target=sid: self._on_switch_chat(target))
            p_lay.addWidget(tab_btn)

            if total_tabs > 1:
                close_tab_btn = QPushButton("×")
                close_tab_btn.setCursor(Qt.CursorShape.PointingHandCursor)
                close_tab_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
                close_tab_btn.setToolTip("Close this chat tab")
                close_tab_btn.setStyleSheet(
                    "QPushButton { background:transparent; border:none; color:#94a3b8; "
                    "font-weight:bold; font-size:12px; padding:0 3px; }"
                    "QPushButton:hover { color:#f87171; }"
                )
                close_tab_btn.clicked.connect(
                    lambda _c=False, target=sid: self._on_close_chat(target)
                )
                p_lay.addWidget(close_tab_btn)

            self.tabs_layout.addWidget(pill)

        self.tabs_layout.addStretch(1)

        # Update problem badge & context memory indicator from active session
        active_sess = self._get_active_session() if self._get_active_session else None
        badge = active_sess.active_problem_badge if active_sess else ""
        self.set_problem_badge(badge)
        self._refresh_memory_badge()
        self._flush_viewport_render()

    def _refresh_memory_badge(self) -> None:
        if not hasattr(self, "memory_badge"):
            return
        if self._get_memory_status is not None:
            live, turns, mins_left, ref_title = self._get_memory_status()
        else:
            active_sess = self._get_active_session() if self._get_active_session else None
            turns = len(active_sess.turns) if active_sess else 0
            live = turns > 0
            mins_left = 45
            ref_title = active_sess.title if active_sess else ""

        if live:
            t_word = "turn" if turns == 1 else "turns"
            self.memory_badge.setText(f"🔗 Ref ON ({turns} {t_word} • {mins_left}m)")
            self.memory_badge.setStyleSheet(
                "color:#6ee7b7; background:rgba(6,78,59,215); padding:2px 8px; "
                "border-radius:8px; border:1px solid rgba(52,211,153,130);"
            )
            self.memory_badge.setToolTip(
                f"Active Reference Linked to '{ref_title}' ({mins_left} mins remaining). "
                "Any spoken or typed cross-question in this chat remembers the problem, code & dry run!"
            )
            if hasattr(self, "prompt_box"):
                self.prompt_box.setPlaceholderText(
                    f"🔗 Cross-Question Reference ON ({ref_title})! Click to type follow-up / extra context "
                    "('Why O(n)?', 'Use Stack instead', 'My project uses Redis...') — Enter to Send!"
                )
        else:
            self.memory_badge.setText("○ Fresh Chat")
            self.memory_badge.setStyleSheet(
                "color:#94a3b8; background:rgba(30,41,59,190); padding:2px 8px; "
                "border-radius:8px; border:1px solid rgba(71,85,105,120);"
            )
            if hasattr(self, "prompt_box"):
                self.prompt_box.setPlaceholderText(
                    "💬 Click here (or Ctrl+Shift+I) to type your own context, question, or paste a problem... "
                    "(Enter = Ask • Shift+Enter = New Line • 📌 Pin = Save Context)"
                )

    def set_problem_badge(self, badge: str) -> None:
        if badge:
            self.problem_badge_label.setText(f"🏆 {badge}")
            self.problem_badge_label.setVisible(True)
        else:
            self.problem_badge_label.setText("")
            self.problem_badge_label.setVisible(False)

    # ---- Drag-to-move header & Corner Drag-to-Resize ----

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            pos = event.position().toPoint()
            # Bottom-right 24x24px corner -> free resize!
            if (
                not self._collapsed
                and pos.x() >= self.width() - 26
                and pos.y() >= self.height() - 26
            ):
                self._resizing = True
                self._resize_start_global = event.globalPosition().toPoint()
                base_h = self.height() - (self.INPUT_EXTRA_HEIGHT if self._input_tall else 0)
                self._resize_start_size = QSize(self.width(), base_h)
                event.accept()
                return

            if pos.y() <= 46:
                self._drag_offset = (
                    event.globalPosition().toPoint() - self.frameGeometry().topLeft()
                )
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if (
            self._resizing
            and self._resize_start_global is not None
            and self._resize_start_size is not None
            and (event.buttons() & Qt.MouseButton.LeftButton)
        ):
            delta = event.globalPosition().toPoint() - self._resize_start_global
            new_w = max(self.MIN_PANEL_WIDTH, self._resize_start_size.width() + delta.x())
            new_h = max(self.MIN_PANEL_HEIGHT, self._resize_start_size.height() + delta.y())
            self._custom_size = QSize(new_w, new_h)
            self._recompute_height()
            event.accept()
            return

        if self._drag_offset is not None and (event.buttons() & Qt.MouseButton.LeftButton):
            self.move(event.globalPosition().toPoint() - self._drag_offset)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        self._drag_offset = None
        self._resizing = False
        self._resize_start_global = None
        self._resize_start_size = None
        super().mouseReleaseEvent(event)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.apply_win32_stealth()

    def apply_win32_stealth(self) -> None:
        if USER32 is None:
            self.stealth_badge.setText("● DEV MODE")
            return

        hwnd = int(self.winId())
        ok = bool(USER32.SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE))

        ex_style = USER32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
        desired = ex_style | WS_EX_LAYERED | WS_EX_TOOLWINDOW

        if self._input_open:
            desired &= ~WS_EX_NOACTIVATE
        else:
            desired |= WS_EX_NOACTIVATE

        if self._ghost_clickthrough and not self._input_open:
            desired |= WS_EX_TRANSPARENT
        else:
            desired &= ~WS_EX_TRANSPARENT

        USER32.SetWindowLongPtrW(hwnd, GWL_EXSTYLE, desired)
        self._stealth_verified = ok
        self._refresh_stealth_badge()

    def _refresh_stealth_badge(self) -> None:
        if self._is_recording_manual:
            secs = int(self._get_record_seconds()) if self._get_record_seconds else 0
            self.stealth_badge.setText(f"● LISTENING ({secs:02d}s)")
            self.stealth_badge.setStyleSheet(
                "color:#fef08a; background:rgba(185,28,28,235); padding:3px 8px; border-radius:8px;"
            )
        elif self._stealth_verified:
            mode_txt = "GHOST ON" if self._ghost_clickthrough else "STEALTH ON"
            self.stealth_badge.setText(f"● {mode_txt}")
            self.stealth_badge.setStyleSheet(
                "color:#6ee7b7; background:rgba(6,78,59,215); padding:3px 8px; border-radius:8px;"
            )

    def register_global_hotkeys(self, app: QApplication) -> None:
        self._hotkey_worker.start()

    def unregister_global_hotkeys(self) -> None:
        self._hotkey_worker.stop()

    def _quit_immediately(self) -> None:
        try:
            self.unregister_global_hotkeys()
            self._on_quit()
        finally:
            os._exit(0)

    # ---- Clipboard, Input Box, Section Jump & Copy Code Handlers ----

    def _solve_from_clipboard(self) -> None:
        if self._hidden_by_user:
            self._toggle_visibility()
        if self._collapsed:
            self._toggle_collapse()

        clip_text = (QApplication.clipboard().text() or "").strip()
        if not clip_text:
            self.set_status("Clipboard is empty! Copy problem/code with Ctrl+C first.")
            return
        self._on_submit_text(clip_text)

    def _solve_from_screen(self) -> None:
        if self._hidden_by_user:
            self._toggle_visibility()
        if self._collapsed:
            self._toggle_collapse()

        if self._on_screen_solve is None:
            self.set_status("Screen Solve callback not wired.")
            return

        user_note = self.prompt_box.toPlainText().strip() if hasattr(self, "prompt_box") else ""
        if user_note:
            self.prompt_box.clear()
        self._release_typing_focus()

        self.set_status("📸 Capturing open screen...")
        jpeg_bytes, png_bytes = capture_clean_screen_images(self)
        if not jpeg_bytes and not png_bytes:
            self.set_status("Screen capture failed — check display permissions.")
            return
        self._on_screen_solve(jpeg_bytes, png_bytes, user_note)

    def _copy_solution_code(self) -> None:
        lang_tag = ""
        code_str = ""
        if self._on_copy_code is not None:
            lang_tag, code_str = self._on_copy_code()
        elif self._raw_answer:
            m = re.findall(r"```([a-zA-Z0-9_+#\-]*)\n(.*?)```", self._raw_answer, re.DOTALL)
            if m:
                lang_tag, code_str = max(m, key=lambda x: len(x[1].strip()))
                code_str = code_str.strip()

        if not code_str:
            self.set_status("No code block in current chat yet!")
            return

        QApplication.clipboard().setText(code_str)
        self.copy_code_btn.setText("✓ Copied!")
        self.set_status(f"Copied clean {lang_tag or self._selected_lang} code to clipboard!")
        QTimer.singleShot(1600, lambda: self.copy_code_btn.setText("📋 Copy Code"))

    def _jump_to_section(self, anchor: str) -> None:
        if anchor == "__top__":
            self.answer_view.verticalScrollBar().setValue(0)
            return
        self.answer_view.scrollToAnchor(anchor)

    def _submit_quick_followup(self, prompt_text: str) -> None:
        active_sess = self._get_active_session() if self._get_active_session else None
        if active_sess is not None and not active_sess.turns:
            self.set_status("Paste or solve a DSA problem first, then click Quick Ask!")
            return
        self._on_submit_text(prompt_text)

    def _focus_widget_for_typing(self, widget: QWidget) -> None:
        if self._collapsed:
            self._toggle_collapse()
        if not self._input_open:
            self._input_open = True
            saved_pos = self.pos()
            self._init_window_flags(allow_keyboard_focus=True)
            self.move(saved_pos)
            self.show()
            self.apply_win32_stealth()
        if USER32 is not None:
            USER32.SetForegroundWindow(int(self.winId()))
        self.activateWindow()
        widget.setFocus()

    def _toggle_rag_drawer(self) -> None:
        if self._collapsed:
            self._toggle_collapse()
        self._rag_drawer_open = not self._rag_drawer_open
        self.rag_drawer_frame.setVisible(self._rag_drawer_open)
        if not self._rag_drawer_open and self._input_open:
            self._release_typing_focus()
        self._recompute_height()

    def _paste_into_rag_box(self) -> None:
        clip_text = (QApplication.clipboard().text() or "").strip()
        if clip_text:
            self._focus_widget_for_typing(self.rag_text_box)
            self.rag_text_box.setPlainText(clip_text)

    def _handle_connect_mongodb(self) -> None:
        uri = self.mongo_uri_input.text().strip()
        if not uri:
            self.set_status("Paste your mongodb+srv://... URI first!")
            return
        self._release_typing_focus()
        self._on_connect_mongodb(uri)

    def _submit_rag_text_action(self, callback: Callable[[str], None], empty_msg: str) -> None:
        raw = self.rag_text_box.toPlainText().strip()
        if not raw:
            self.set_status(empty_msg)
            return
        self.rag_text_box.clear()
        self._release_typing_focus()
        callback(raw)

    def set_rag_badge(self, label: str, mongo_connected: bool) -> None:
        btn_base = (
            "QPushButton { padding:4px 9px; border-radius:6px; border:1px solid rgba(148,163,184,75); }"
            "QPushButton:hover { border:1px solid #38bdf8; }"
        )
        if mongo_connected:
            self.rag_btn.setStyleSheet(
                btn_base + "QPushButton { background:rgba(6,95,70,225); color:#a7f3d0; border:1px solid rgba(52,211,153,150); }"
            )
        else:
            self.rag_btn.setStyleSheet(
                btn_base + "QPushButton { background:rgba(30,58,138,215); color:#dbeafe; }"
            )
        self.rag_btn.setText(label)

    def _activate_typing_focus(self) -> None:
        """Enables keyboard typing in the always-visible bottom box while keeping 100% screen-share stealth."""
        if self._collapsed:
            self._toggle_collapse()
        if not self._input_open:
            self._input_open = True
            saved_pos = self.pos()
            self._init_window_flags(allow_keyboard_focus=True)
            self.move(saved_pos)
            self.show()
            self.apply_win32_stealth()
        self.prompt_box.setStyleSheet(
            "QPlainTextEdit { background:#020617; color:#f8fafc; border:1px solid #38bdf8; "
            "border-radius:6px; padding:5px 8px; font-family:Consolas,'Segoe UI',monospace; font-size:12px; }"
        )
        if USER32 is not None:
            USER32.SetForegroundWindow(int(self.winId()))
        self.activateWindow()
        self.prompt_box.setFocus()

    def _release_typing_focus(self) -> None:
        """Restores non-activating stealth mode while keeping the bottom input bar visible."""
        if not self._input_open:
            return
        self._input_open = False
        self.prompt_box.clearFocus()
        self.prompt_box.setStyleSheet(
            "QPlainTextEdit { background:#020617; color:#f8fafc; border:1px solid #334155; "
            "border-radius:6px; padding:5px 8px; font-family:Consolas,'Segoe UI',monospace; font-size:12px; }"
        )
        saved_pos = self.pos()
        self._init_window_flags(allow_keyboard_focus=False)
        self.move(saved_pos)
        self.show()
        self.apply_win32_stealth()

    def _toggle_input_panel(self) -> None:
        if self._collapsed:
            self._toggle_collapse()
        if self._input_open:
            self._release_typing_focus()
        else:
            self._activate_typing_focus()

    def _toggle_input_box_height(self) -> None:
        self._input_tall = not self._input_tall
        self.prompt_box.setFixedHeight(112 if self._input_tall else 58)
        self._recompute_height()

    def _paste_clipboard_into_box(self) -> None:
        clip_text = (QApplication.clipboard().text() or "").strip()
        if clip_text:
            self._activate_typing_focus()
            existing = self.prompt_box.toPlainText().strip()
            if existing:
                self.prompt_box.setPlainText(f"{existing}\n\n{clip_text}")
            else:
                self.prompt_box.setPlainText(clip_text)
            self.prompt_box.setFocus()

    def _submit_typed_prompt(self) -> None:
        text = self.prompt_box.toPlainText().strip()
        if not text:
            return
        self.prompt_box.clear()
        self._release_typing_focus()
        self._on_submit_text(text)

    def _submit_typed_with_clipboard(self) -> None:
        typed = self.prompt_box.toPlainText().strip()
        clip_text = (QApplication.clipboard().text() or "").strip()
        if not typed and not clip_text:
            self.set_status("Type instructions or copy text with Ctrl+C first!")
            return
        self.prompt_box.clear()
        self._release_typing_focus()
        if typed and clip_text:
            combined = (
                f"[My Custom Instruction / Context]: {typed}\n\n"
                f"[Copied Problem / Code]:\n{clip_text}"
            )
        else:
            combined = typed or clip_text
        self._on_submit_text(combined)

    def _pin_typed_context(self) -> None:
        typed = self.prompt_box.toPlainText().strip()
        if not typed:
            self.set_status("Type your custom context in the box first, then click [📌 Pin Context]!")
            return
        self._pinned_context = typed
        self.prompt_box.clear()
        self._release_typing_focus()
        preview = typed.replace("\n", " ")
        if len(preview) > 95:
            preview = preview[:92] + "..."
        self.pinned_context_label.setText(f"📌 My Context: {preview}")
        self.pinned_context_frame.setVisible(not self._collapsed)
        self._on_change_custom_context(typed)

    def _edit_pinned_context(self) -> None:
        if not self._pinned_context:
            return
        self._activate_typing_focus()
        self.prompt_box.setPlainText(self._pinned_context)
        self.prompt_box.setFocus()

    def _clear_pinned_context(self) -> None:
        self._pinned_context = ""
        self.pinned_context_label.setText("")
        self.pinned_context_frame.setVisible(False)
        self._on_change_custom_context("")

    def _toggle_collapse(self) -> None:
        self._collapsed = not self._collapsed
        if self._collapsed and self._input_open:
            self._release_typing_focus()

        is_dsa = self._ui_mode == "dsa"
        self.chat_bar_frame.setVisible(not self._collapsed)
        self.rag_drawer_frame.setVisible((not self._collapsed) and self._rag_drawer_open)
        self.dsa_toolbar_frame.setVisible((not self._collapsed) and is_dsa)
        self.jump_bar_frame.setVisible((not self._collapsed) and is_dsa)
        self.interview_subbar.setVisible(False)
        self.split_pane.setVisible(not self._collapsed)
        self.pinned_context_frame.setVisible((not self._collapsed) and bool(self._pinned_context))
        self.input_panel.setVisible(not self._collapsed)
        self.footer_label.setVisible(not self._collapsed)
        self.resize_grip_label.setVisible(not self._collapsed)
        self.collapse_btn.setText("+" if self._collapsed else "—")
        self._recompute_height()

    def _toggle_ghost_mode(self) -> None:
        self._ghost_clickthrough = not self._ghost_clickthrough
        self.apply_win32_stealth()

    def _handle_hotkey_id(self, hk_id: int) -> None:
        if hk_id == HOTKEY_LISTEN_OR_ANSWER:
            if self._hidden_by_user:
                self._toggle_visibility()
            if self._collapsed:
                self._toggle_collapse()
            self._on_primary_action()
        elif hk_id == HOTKEY_CLIPBOARD_SOLVE:
            self._solve_from_clipboard()
        elif hk_id == HOTKEY_SCREEN_SOLVE:
            self._solve_from_screen()
        elif hk_id == HOTKEY_NEW_CHAT:
            if self._hidden_by_user:
                self._toggle_visibility()
            self._handle_new_chat_click()
        elif hk_id == HOTKEY_TOGGLE_DSA_MODE:
            if self._hidden_by_user:
                self._toggle_visibility()
            next_mode = "interview" if self._ui_mode == "dsa" else "dsa"
            self.set_ui_mode(next_mode, notify=True)
        elif hk_id == HOTKEY_FOCUS_INPUT:
            if self._hidden_by_user:
                self._toggle_visibility()
            self._activate_typing_focus()
        elif hk_id == HOTKEY_TOGGLE_HIDE:
            self._toggle_visibility()
        elif hk_id == HOTKEY_SCROLL_UP:
            sb = self.answer_view.verticalScrollBar()
            sb.setValue(max(0, sb.value() - 75))
        elif hk_id == HOTKEY_SCROLL_DOWN:
            sb = self.answer_view.verticalScrollBar()
            sb.setValue(min(sb.maximum(), sb.value() + 75))
        elif hk_id == HOTKEY_OPACITY_DOWN:
            self._user_opacity = max(0.35, round(self._user_opacity - 0.1, 2))
            if not self._hidden_by_user:
                self.setWindowOpacity(self._user_opacity)
        elif hk_id == HOTKEY_OPACITY_UP:
            self._user_opacity = min(1.0, round(self._user_opacity + 0.1, 2))
            if not self._hidden_by_user:
                self.setWindowOpacity(self._user_opacity)
        elif hk_id == HOTKEY_TOGGLE_GHOST:
            self._toggle_ghost_mode()
        elif hk_id in {HOTKEY_QUIT_CTRL, HOTKEY_QUIT_ALT}:
            self._quit_immediately()

    def _toggle_visibility(self) -> None:
        self._hidden_by_user = not self._hidden_by_user
        self.setWindowOpacity(0.0 if self._hidden_by_user else self._user_opacity)

    # ---- Recording State & Streaming Viewport Slots ----

    def _refresh_recording_timer(self) -> None:
        if not self._is_recording_manual:
            self._rec_timer.stop()
            return
        secs = int(self._get_record_seconds()) if self._get_record_seconds else 0
        self.listen_btn.setText(f"⏹ Stop & Answer ({secs:02d}s)")
        self._refresh_stealth_badge()

    def set_recording_state(self, recording: bool) -> None:
        self._is_recording_manual = recording
        btn_base = (
            "QPushButton { padding:4px 9px; border-radius:6px; border:1px solid rgba(148,163,184,85); }"
            "QPushButton:hover { border:1px solid #ffffff; }"
        )
        self.cancel_rec_btn.setVisible(recording)
        if recording:
            self.listen_btn.setText("⏹ Stop & Answer (00s)")
            self.listen_btn.setStyleSheet(
                btn_base + "QPushButton { background:rgba(220,38,38,235); color:#ffffff; }"
            )
            self._rec_timer.start()
        else:
            self._rec_timer.stop()
            self._update_listen_button_for_mode()
        self._refresh_stealth_badge()
        self._flush_questions_pane(scroll_to_bottom=recording)

    def _update_listen_button_for_mode(self) -> None:
        btn_base = (
            "QPushButton { padding:4px 9px; border-radius:6px; border:1px solid rgba(148,163,184,75); }"
            "QPushButton:hover { border:1px solid #38bdf8; }"
        )
        if self._auto_enabled:
            self.listen_btn.setText("⚡ Answer Now")
            self.listen_btn.setStyleSheet(
                btn_base + "QPushButton { background:rgba(14,116,144,210); color:#e0f2fe; }"
            )
        else:
            self.listen_btn.setText("🎙 Listen")
            self.listen_btn.setStyleSheet(
                btn_base + "QPushButton { background:rgba(5,150,105,225); color:#ecfdf5; }"
            )

    def set_status(self, text: str) -> None:
        self.status_label.setText(text)

    def set_speaking_indicator(self, is_speaking: bool, rms: float) -> None:
        if self._is_recording_manual:
            return
        if is_speaking and self._auto_enabled:
            self.stealth_badge.setText("● HEARING QUESTION...")
            self.stealth_badge.setStyleSheet(
                "color:#fde047; background:rgba(113,63,18,215); padding:3px 8px; border-radius:8px;"
            )
        else:
            self._refresh_stealth_badge()

    def set_auto_mode(self, enabled: bool) -> None:
        self._auto_enabled = enabled
        btn_base = (
            "QPushButton { padding:4px 9px; border-radius:6px; border:1px solid rgba(148,163,184,75); }"
            "QPushButton:hover { border:1px solid #38bdf8; }"
        )
        if enabled:
            self.mode_btn.setText("AUTO: ON")
            self.mode_btn.setStyleSheet(
                btn_base + "QPushButton { background:rgba(3,105,161,195); color:#bae6fd; }"
            )
        else:
            self.mode_btn.setText("MANUAL")
            self.mode_btn.setStyleSheet(
                btn_base + "QPushButton { background:rgba(154,52,18,195); color:#fed7aa; }"
            )
        if not self._is_recording_manual:
            self._update_listen_button_for_mode()

    def set_track_badge(self, track: str) -> None:
        self.track_btn.setText(f"Role: {track}")

    def set_question(self, q: str) -> None:
        preview = q.strip().replace("\n", " ")
        if len(preview) > 175:
            preview = preview[:172] + "..."
        self.question_label.setText(f"Q: {preview}")

    def _flush_questions_pane(self, scroll_to_bottom: bool = False) -> None:
        if not hasattr(self, "questions_view"):
            return
        active_sess = self._get_active_session() if self._get_active_session else None
        total = len(active_sess.turns) if active_sess else 0
        self.left_pane_title.setText(f"🎙️ Questions Log ({total})")

        q_sb = self.questions_view.verticalScrollBar()
        saved_q_scroll = q_sb.value()
        q_html = render_questions_log_html(
            active_sess,
            focused_turn_index=self._focused_turn_idx,
            font_size_px=self._font_size_px,
            is_recording=self._is_recording_manual,
            is_streaming=self._is_streaming,
        )
        if q_html == self._last_q_html:
            return
        self._last_q_html = q_html
        self.questions_view.setHtml(q_html)
        if scroll_to_bottom or self._focused_turn_idx is None:
            q_sb.setValue(q_sb.maximum())
        else:
            q_sb.setValue(saved_q_scroll)

    def _flush_viewport_render(self) -> None:
        sb = self.answer_view.verticalScrollBar()
        saved_scroll = sb.value()
        self._update_turn_nav_labels()
        self._flush_questions_pane(scroll_to_bottom=False)

        active_sess = self._get_active_session() if self._get_active_session else None
        if active_sess is not None:
            total = len(active_sess.turns)
            if total > 0:
                cur = (total - 1) if self._focused_turn_idx is None else min(total - 1, self._focused_turn_idx)
                self.right_pane_title.setText(f"✨ Sweet & Best Answer (Q{cur + 1})")
            else:
                self.right_pane_title.setText("✨ Sweet & Best Answer")
            rendered = render_session_html(
                active_sess,
                ui_mode=self._ui_mode,
                selected_lang=self._selected_lang,
                selected_approach=self._selected_approach,
                explain_style=self._explain_style,
                font_size_px=self._font_size_px,
                streaming_placeholder=self._is_streaming,
                focused_turn_index=self._focused_turn_idx,
            )
        elif self._raw_answer:
            rendered = markdown_to_hud_html(self._raw_answer, font_size_px=self._font_size_px)
        else:
            self.right_pane_title.setText("✨ Sweet & Best Answer")
            rendered = render_session_html(
                None,
                ui_mode=self._ui_mode,
                selected_lang=self._selected_lang,
                selected_approach=self._selected_approach,
                explain_style=self._explain_style,
                font_size_px=self._font_size_px,
            )

        self.answer_view.setHtml(rendered)
        sb.setValue(saved_scroll)

    def begin_answer(self, header_note: str = "") -> None:
        self._raw_answer = ""
        self._is_streaming = True
        self._focused_turn_idx = None  # Always focus cleanly on the brand-new answer at scroll=0!
        if header_note:
            self.status_label.setText(header_note)
        self.answer_view.verticalScrollBar().setValue(0)
        self.refresh_sessions_bar()
        self.answer_view.verticalScrollBar().setValue(0)

    def append_answer_delta(self, delta: str) -> None:
        was_empty = len(self._raw_answer) == 0
        self._raw_answer += delta
        # Flush the very first streaming chunk immediately (0ms delay!) so user starts reading right away
        if was_empty:
            if self._render_timer.isActive():
                self._render_timer.stop()
            self._flush_viewport_render()
            return
        if not self._render_timer.isActive():
            self._render_timer.start()

    def finish_answer(self) -> None:
        self._is_streaming = False
        if self._render_timer.isActive():
            self._render_timer.stop()
        self._flush_viewport_render()

    def show_error_or_setup(self, msg: str) -> None:
        self._is_streaming = False
        self._raw_answer = msg
        active_sess = self._get_active_session() if self._get_active_session else None
        if active_sess is None or not active_sess.turns:
            self.answer_view.setHtml(markdown_to_hud_html(msg, font_size_px=self._font_size_px))
        else:
            self._flush_viewport_render()
