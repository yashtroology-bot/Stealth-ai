from __future__ import annotations

import base64
import json
import os
import re
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

import httpx
from PyQt6.QtCore import QBuffer, QIODevice, Qt
from PyQt6.QtGui import QGuiApplication, QImage

VISION_MODELS_DEFAULT: list[str] = [
    "nvidia/nemotron-3.5-super-vl:free",
    "meta/muse-ember-1.1:free",
    "google/gemma-4-31b-it:free",
    "google/gemma-4-26b-a4b-it:free",
    "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free",
]


@dataclass
class ScreenAnalysisResult:
    question_type: str  # "CODING" | "MCQ" | "ERROR" | "INTERVIEW"
    title: str
    extracted_text: str
    vision_model_used: str = ""


def capture_clean_screen_images(target_widget=None) -> tuple[bytes, bytes]:
    """
    Captures the active desktop screen via Qt `grabWindow(0)`.
    On Windows 10/11, windows configured with `WDA_EXCLUDEFROMCAPTURE` (including our
    Stealth Panel) are automatically excluded at the OS compositor level — capturing
    ONLY the open browser/IDE/question underneath with zero flicker!

    Returns `(jpeg_bytes_for_vision, png_bytes_for_ocr_fallback)`.
    """
    screen = None
    if target_widget is not None:
        try:
            screen = QGuiApplication.screenAt(target_widget.frameGeometry().center())
        except Exception:
            screen = None
    if screen is None:
        screen = QGuiApplication.primaryScreen()
    if screen is None:
        raise RuntimeError("No active display screen detected.")

    pixmap = screen.grabWindow(0)
    if pixmap.isNull():
        raise RuntimeError("Screen capture returned empty image.")

    img: QImage = pixmap.toImage()
    # Keep high legibility for small code editor fonts while capping huge 4K monitors
    if img.width() > 1680:
        img = img.scaledToWidth(1680, Qt.TransformationMode.SmoothTransformation)

    jpg_buf = QBuffer()
    jpg_buf.open(QIODevice.OpenModeFlag.WriteOnly)
    img.save(jpg_buf, "JPEG", 84)
    jpeg_bytes = bytes(jpg_buf.data())

    png_buf = QBuffer()
    png_buf.open(QIODevice.OpenModeFlag.WriteOnly)
    img.save(png_buf, "PNG")
    png_bytes = bytes(png_buf.data())

    return jpeg_bytes, png_bytes


class ScreenVisionAnalyzer:
    """
    Reads an open screen capture (LeetCode, HackerRank, OneCompiler, MCQ, Error Log,
    or Interview Prompt) using:
      1. Free OpenRouter Multimodal Vision models (understands layout + code + diagrams)
      2. Automatic zero-key Windows 10/11 WinRT OCR (`Windows.Media.Ocr`) fallback
    """

    def __init__(self, *, openrouter_api_key: str = "") -> None:
        self.openrouter_api_key = openrouter_api_key.strip()
        try:
            self._http = httpx.Client(
                timeout=httpx.Timeout(24.0, connect=5.0),
                transport=httpx.HTTPTransport(local_address="0.0.0.0"),
            )
        except Exception:
            self._http = httpx.Client(timeout=httpx.Timeout(24.0, connect=5.0))

    @property
    def has_openrouter(self) -> bool:
        return bool(
            self.openrouter_api_key and "your-openrouter-key" not in self.openrouter_api_key
        )

    def analyze_screen(
        self,
        *,
        jpeg_bytes: bytes,
        png_bytes: bytes = b"",
        user_note: str = "",
        preferred_language: str = "Python",
    ) -> ScreenAnalysisResult:
        if self.has_openrouter and jpeg_bytes:
            res = self._analyze_via_openrouter_vision(
                jpeg_bytes=jpeg_bytes,
                user_note=user_note,
                preferred_language=preferred_language,
            )
            if res is not None:
                return res

        # Offline / Rate-limit fallback: Built-in Windows WinRT OCR
        if png_bytes:
            ocr_text = self._windows_winrt_ocr(png_bytes)
            if ocr_text.strip():
                q_type = self._guess_type_from_text(ocr_text)
                first_line = ocr_text.strip().splitlines()[0][:80]
                return ScreenAnalysisResult(
                    question_type=q_type,
                    title=first_line,
                    extracted_text=ocr_text.strip(),
                    vision_model_used="Windows-OCR",
                )

        raise RuntimeError(
            "Could not extract any question from the current screen. "
            "Make sure the question/code window is visible behind the Stealth Panel."
        )

    def _analyze_via_openrouter_vision(
        self,
        *,
        jpeg_bytes: bytes,
        user_note: str,
        preferred_language: str,
    ) -> ScreenAnalysisResult | None:
        b64 = base64.b64encode(jpeg_bytes).decode("ascii")
        note_hint = (
            f"\nUser also asked/noted: {user_note.strip()}"
            if user_note.strip()
            else ""
        )

        prompt = (
            "You are looking at the user's open desktop screen during a coding assessment or interview.\n"
            "Inspect the main active window (browser problem, code editor, MCQ quiz, terminal error, or chat prompt) "
            "and extract the EXACT question/problem shown — ignoring irrelevant browser tabs, ads, or sidebars.\n"
            f"Preferred coding language if starter code is generic: {preferred_language}.{note_hint}\n\n"
            "Respond in this EXACT structured format:\n"
            "TYPE: <one of: CODING | MCQ | ERROR | INTERVIEW>\n"
            "TITLE: <short problem/question title, e.g. '42. Trapping Rain Water' or 'React UseEffect Bug'>\n"
            "CONTENT:\n"
            "<Verbatim problem statement, examples, constraints, MCQ options (A/B/C/D), error traceback, "
            "or starter function/class signature visible on screen. Keep code blocks clean.>"
        )

        headers = {
            "Authorization": f"Bearer {self.openrouter_api_key}",
            "Content-Type": "application/json",
            "HTTP-Referer": "http://localhost:8765",
            "X-Title": "Stealth-Screen-Solver",
        }

        for model in VISION_MODELS_DEFAULT:
            try:
                payload = {
                    "model": model,
                    "messages": [
                        {
                            "role": "user",
                            "content": [
                                {"type": "text", "text": prompt},
                                {
                                    "type": "image_url",
                                    "image_url": {"url": f"data:image/jpeg;base64,{b64}"},
                                },
                            ],
                        }
                    ],
                    "max_tokens": 1100,
                    "temperature": 0.1,
                }
                resp = self._http.post(
                    "https://openrouter.ai/api/v1/chat/completions",
                    headers=headers,
                    json=payload,
                )
                if resp.status_code in {400, 404, 408, 429, 500, 502, 503, 504}:
                    continue
                if resp.status_code in {401, 402, 403}:
                    break
                resp.raise_for_status()
                raw_content = (
                    ((resp.json().get("choices") or [{}])[0].get("message") or {}).get("content")
                    or ""
                ).strip()
                if not raw_content:
                    continue
                parsed = self._parse_vision_output(raw_content, model)
                if parsed.extracted_text:
                    return parsed
            except Exception:
                continue
        return None

    @classmethod
    def _parse_vision_output(cls, raw_text: str, model: str) -> ScreenAnalysisResult:
        # Strip <think>...</think> if emitted by reasoning vision model
        cleaned = re.sub(r"<think>.*?</think>", "", raw_text, flags=re.DOTALL).strip()

        q_type = ""
        title = ""
        content = cleaned

        m_type = re.search(r"^\s*TYPE\s*:\s*(CODING|MCQ|ERROR|INTERVIEW)\b", cleaned, re.I | re.M)
        if m_type:
            q_type = m_type.group(1).upper()

        m_title = re.search(r"^\s*TITLE\s*:\s*(.+)$", cleaned, re.I | re.M)
        if m_title:
            title = m_title.group(1).strip()

        m_content = re.search(r"^\s*CONTENT\s*:\s*\n?([\s\S]+)$", cleaned, re.I | re.M)
        if m_content:
            content = m_content.group(1).strip()

        if not q_type:
            q_type = cls._guess_type_from_text(content)
        if not title:
            title = content.splitlines()[0].strip()[:75] if content.splitlines() else "Screen Capture"

        return ScreenAnalysisResult(
            question_type=q_type,
            title=title,
            extracted_text=content.strip(),
            vision_model_used=model.split("/")[-1],
        )

    @staticmethod
    def _guess_type_from_text(text: str) -> str:
        low = text.lower()
        if any(k in low for k in ("traceback", "exception", "typeerror", "syntaxerror", "error:")):
            return "ERROR"
        if re.search(r"(?:^|\n)\s*[A-D][).:]\s+\S+", text):
            return "MCQ"
        if any(
            k in low
            for k in (
                "class solution",
                "def ",
                "function ",
                "leetcode",
                "example 1:",
                "constraints:",
                "return ",
                "input:",
            )
        ):
            return "CODING"
        return "INTERVIEW"

    @staticmethod
    def _windows_winrt_ocr(png_bytes: bytes) -> str:
        if os.name != "nt" or not png_bytes:
            return ""
        tmp_path = ""
        try:
            with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tf:
                tf.write(png_bytes)
                tmp_path = tf.name

            ps_script = (
                "Add-Type -AssemblyName System.Runtime.WindowsRuntime\n"
                "$null = [Windows.Storage.StorageFile, Windows.Storage, ContentType=WindowsRuntime]\n"
                "$null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics.Imaging, ContentType=WindowsRuntime]\n"
                "$null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType=WindowsRuntime]\n"
                "$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | "
                "Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and "
                "$_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]\n"
                "function Await($WinRtTask, $ResultType) {\n"
                "  $netTask = $asTaskGeneric.MakeGenericMethod($ResultType).Invoke($null, @($WinRtTask))\n"
                "  $netTask.Wait(-1) | Out-Null\n"
                "  $netTask.Result\n"
                "}\n"
                f"$file = Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync('{tmp_path}')) ([Windows.Storage.StorageFile])\n"
                "$stream = Await ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])\n"
                "$decoder = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])\n"
                "$bmp = Await ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])\n"
                "$ocr = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()\n"
                "$res = Await ($ocr.RecognizeAsync($bmp)) ([Windows.Media.Ocr.OcrResult])\n"
                "Write-Output $res.Text\n"
            )
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            out = subprocess.run(
                ["powershell", "-NoProfile", "-Command", ps_script],
                capture_output=True,
                text=True,
                timeout=8,
                creationflags=flags,
            )
            return (out.stdout or "").strip()
        except Exception:
            return ""
        finally:
            if tmp_path:
                try:
                    Path(tmp_path).unlink(missing_ok=True)
                except Exception:
                    pass
