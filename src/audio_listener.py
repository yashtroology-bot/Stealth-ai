from __future__ import annotations

import collections
import io
import os
import sys
import threading
import time
import wave
from typing import Callable

os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
import numpy as np

try:
    import pyaudiowpatch as pyaudio
except ImportError:  # pragma: no cover
    pyaudio = None  # type: ignore

TARGET_SAMPLE_RATE = 16000
MANUAL_CHUNK_ROTATE_SEC = 55.0  # Captures full 1-55s spoken questions in 1 seamless WAV call!


def _get_active_render_guids() -> str:
    if sys.platform != "win32":
        return ""
    try:
        import winreg

        base = r"SOFTWARE\Microsoft\Windows\CurrentVersion\MMDevices\Audio\Render"
        active: list[str] = []
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, base) as root:
            count = winreg.QueryInfoKey(root)[0]
            for i in range(count):
                guid = winreg.EnumKey(root, i)
                try:
                    with winreg.OpenKey(root, guid) as dev_key:
                        state, _ = winreg.QueryValueEx(dev_key, "DeviceState")
                        if state == 1:
                            active.append(guid)
                except OSError:
                    pass
        active.sort()
        return "|".join(active)
    except Exception:
        return ""


class SpeakerLoopbackListener:
    """
    Dual-Mode Speaker/Earphone Loopback Listener (Zero Microphone Access):
      1. MANUAL RECORD MODE (Default — Full Control):
         Ignores all background chatter until user triggers `start_manual_recording()`.
         Records the ENTIRE question without cutting off on pauses, then returns all
         audio cleanly when `stop_manual_recording()` is called!
      2. AUTO MODE (Hands-Free):
         Waits for full-question silence (`1.55s`) before emitting a speech segment.
    """

    def __init__(
        self,
        *,
        auto_mode: bool = False,
        silence_threshold_sec: float = 1.55,
        voice_rms_threshold: float = 0.0035,
        min_speech_sec: float = 0.9,
        max_speech_sec: float = 18.0,
        on_speech_segment: Callable[[bytes, float], None],
        on_status: Callable[[str], None] | None = None,
        on_level: Callable[[float, bool], None] | None = None,
    ) -> None:
        self.silence_threshold_sec = silence_threshold_sec
        self.voice_rms_threshold = voice_rms_threshold
        self.min_speech_sec = min_speech_sec
        self.max_speech_sec = max_speech_sec
        self.on_speech_segment = on_speech_segment
        self.on_status = on_status
        self.on_level = on_level

        self._running = False
        self._auto_mode = auto_mode
        self._lock = threading.Lock()

        # Auto-mode buffers
        self._preroll: collections.deque[np.ndarray] = collections.deque(maxlen=8)
        self._active_chunks: list[np.ndarray] = []
        self._active_samples: int = 0
        self._is_speaking = False
        self._last_voice_ts = 0.0

        # Manual push-to-listen buffers (captures entire multi-sentence questions!)
        self._manual_recording = False
        self._manual_start_ts = 0.0
        self._manual_completed_wavs: list[tuple[bytes, float]] = []
        self._manual_current_chunks: list[np.ndarray] = []
        self._manual_current_samples: int = 0

        self._active_dev_idx: int | None = None
        self._active_dev_ts: float = 0.0

        self._capture_thread: threading.Thread | None = None
        self._watchdog_thread: threading.Thread | None = None

    @property
    def auto_mode(self) -> bool:
        return self._auto_mode

    @property
    def is_manual_recording(self) -> bool:
        with self._lock:
            return self._manual_recording

    @property
    def manual_elapsed_sec(self) -> float:
        with self._lock:
            if not self._manual_recording:
                return 0.0
            return max(0.0, time.monotonic() - self._manual_start_ts)

    def set_auto_mode(self, enabled: bool) -> None:
        with self._lock:
            self._auto_mode = enabled
            self._reset_auto_buffer_unlocked()

    def start_manual_recording(self) -> None:
        """Start capturing the full interviewer question continuously (ignores pauses)."""
        with self._lock:
            self._reset_auto_buffer_unlocked()
            self._manual_completed_wavs.clear()
            self._manual_current_chunks.clear()
            self._manual_current_samples = 0
            # Include last ~0.4s preroll in case user clicked right after first word!
            for pre in self._preroll:
                self._manual_current_chunks.append(pre)
                self._manual_current_samples += pre.size
            self._preroll.clear()
            self._manual_start_ts = time.monotonic()
            self._manual_recording = True

    def stop_manual_recording(self) -> list[tuple[bytes, float]]:
        """Stop manual recording and return list of `(wav_bytes, duration_sec)` chunks."""
        with self._lock:
            if not self._manual_recording:
                return []
            self._manual_recording = False
            if self._manual_current_chunks and self._manual_current_samples >= int(
                0.25 * TARGET_SAMPLE_RATE
            ):
                wav_item = self._encode_chunks_to_wav(self._manual_current_chunks)
                self._manual_completed_wavs.append(wav_item)
            self._manual_current_chunks.clear()
            self._manual_current_samples = 0
            result = list(self._manual_completed_wavs)
            self._manual_completed_wavs.clear()
            return result

    def cancel_manual_recording(self) -> None:
        with self._lock:
            self._manual_recording = False
            self._manual_completed_wavs.clear()
            self._manual_current_chunks.clear()
            self._manual_current_samples = 0

    def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._capture_thread = threading.Thread(
            target=self._capture_loop, name="WASAPILoopbackThread", daemon=True
        )
        self._watchdog_thread = threading.Thread(
            target=self._silence_watchdog_loop, name="SilenceWatchdogThread", daemon=True
        )
        self._capture_thread.start()
        self._watchdog_thread.start()

    def stop(self) -> None:
        self._running = False

    def flush_auto_now(self) -> None:
        wav_payload: tuple[bytes, float] | None = None
        with self._lock:
            if self._active_chunks and self._active_samples >= int(0.35 * TARGET_SAMPLE_RATE):
                wav_payload = self._finalize_auto_segment_unlocked()
        if wav_payload is not None:
            self.on_speech_segment(*wav_payload)

    def _emit_status(self, msg: str) -> None:
        if self.on_status:
            try:
                self.on_status(msg)
            except Exception:
                pass

    def _find_default_loopback_device(self, p: "pyaudio.PyAudio") -> dict:
        all_lbs = self._find_all_loopback_devices(p)
        if not all_lbs:
            raise RuntimeError("No Windows WASAPI speaker/earphone loopback device found.")
        return all_lbs[0]

    def _find_all_loopback_devices(self, p: "pyaudio.PyAudio") -> list[dict]:
        wasapi_info = p.get_host_api_info_by_type(pyaudio.paWASAPI)
        default_output = p.get_device_info_by_index(wasapi_info["defaultOutputDevice"])
        default_name = default_output.get("name", "")

        loopbacks = list(p.get_loopback_device_info_generator())
        loopbacks.sort(
            key=lambda d: 0 if default_name and default_name in d.get("name", "") else 1
        )
        return loopbacks

    @staticmethod
    def _to_mono_16k(raw_bytes: bytes, channels: int, src_rate: int) -> np.ndarray:
        pcm = np.frombuffer(raw_bytes, dtype=np.int16).astype(np.float32) / 32768.0
        if channels > 1:
            usable = (pcm.size // channels) * channels
            pcm = pcm[:usable].reshape(-1, channels).mean(axis=1)

        if src_rate != TARGET_SAMPLE_RATE and pcm.size > 1:
            target_len = max(1, int(round(pcm.size * TARGET_SAMPLE_RATE / src_rate)))
            x_old = np.linspace(0.0, 1.0, num=pcm.size, endpoint=False)
            x_new = np.linspace(0.0, 1.0, num=target_len, endpoint=False)
            pcm = np.interp(x_new, x_old, pcm).astype(np.float32)

        return pcm

    @staticmethod
    def _encode_chunks_to_wav(chunks: list[np.ndarray]) -> tuple[bytes, float]:
        full_audio = np.concatenate(chunks)
        duration_sec = full_audio.size / float(TARGET_SAMPLE_RATE)

        peak = float(np.max(np.abs(full_audio))) if full_audio.size else 0.0
        if 0.0004 < peak < 0.35:
            gain = min(18.0, 0.72 / peak)
            full_audio = full_audio * gain

        pcm16 = np.clip(full_audio * 32767.0, -32768, 32767).astype(np.int16)
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(TARGET_SAMPLE_RATE)
            wf.writeframes(pcm16.tobytes())

        return buf.getvalue(), duration_sec

    def _reset_auto_buffer_unlocked(self) -> None:
        self._active_chunks.clear()
        self._active_samples = 0
        self._is_speaking = False

    def _finalize_auto_segment_unlocked(self) -> tuple[bytes, float]:
        wav_item = self._encode_chunks_to_wav(self._active_chunks)
        self._reset_auto_buffer_unlocked()
        return wav_item

    def _handle_audio_frame(self, dev_idx: int, mono_16k: np.ndarray) -> None:
        if mono_16k.size == 0:
            return

        rms = float(np.sqrt(np.mean(np.square(mono_16k))))
        now = time.monotonic()
        ready_segment: tuple[bytes, float] | None = None

        with self._lock:
            has_voice = rms >= self.voice_rms_threshold

            if has_voice:
                self._active_dev_idx = dev_idx
                self._active_dev_ts = now
            elif (
                self._active_dev_idx is not None
                and dev_idx != self._active_dev_idx
                and (now - self._active_dev_ts) < 2.0
            ):
                return

            # ---- PATH 1: MANUAL FULL-QUESTION RECORDING ----
            if self._manual_recording:
                self._manual_current_chunks.append(mono_16k)
                self._manual_current_samples += mono_16k.size
                if (
                    self._manual_current_samples / float(TARGET_SAMPLE_RATE)
                ) >= MANUAL_CHUNK_ROTATE_SEC:
                    wav_item = self._encode_chunks_to_wav(self._manual_current_chunks)
                    self._manual_completed_wavs.append(wav_item)
                    self._manual_current_chunks.clear()
                    self._manual_current_samples = 0
                speaking_state = has_voice

            # ---- PATH 2: STANDBY IN MANUAL MODE (Keep tiny 0.4s preroll only) ----
            elif not self._auto_mode:
                self._preroll.append(mono_16k)
                speaking_state = False

            # ---- PATH 3: AUTO HANDS-FREE MODE ----
            else:
                if has_voice:
                    if not self._is_speaking:
                        self._is_speaking = True
                        for pre in self._preroll:
                            self._active_chunks.append(pre)
                            self._active_samples += pre.size
                        self._preroll.clear()

                    self._last_voice_ts = now
                    self._active_chunks.append(mono_16k)
                    self._active_samples += mono_16k.size

                    cur_dur = self._active_samples / float(TARGET_SAMPLE_RATE)
                    if cur_dur >= self.max_speech_sec:
                        ready_segment = self._finalize_auto_segment_unlocked()
                else:
                    if self._is_speaking:
                        self._active_chunks.append(mono_16k)
                        self._active_samples += mono_16k.size

                        cur_dur = self._active_samples / float(TARGET_SAMPLE_RATE)
                        silence_gap = now - self._last_voice_ts
                        effective_threshold = (
                            0.45 if cur_dur >= 12.0 else self.silence_threshold_sec
                        )

                        if silence_gap >= effective_threshold:
                            if cur_dur >= self.min_speech_sec:
                                ready_segment = self._finalize_auto_segment_unlocked()
                            else:
                                self._reset_auto_buffer_unlocked()
                    else:
                        self._preroll.append(mono_16k)

                speaking_state = self._is_speaking

        if self.on_level:
            try:
                self.on_level(rms, speaking_state)
            except Exception:
                pass

        if ready_segment is not None:
            self.on_speech_segment(*ready_segment)

    def _silence_watchdog_loop(self) -> None:
        """
        1. In AUTO mode: flushes speech segment when speaker hardware goes silent.
        2. In MANUAL RECORD mode: pads silent frames if Windows pauses WASAPI callbacks
           during a brief pause so timing stays natural.
        """
        while self._running:
            time.sleep(0.10)
            ready_segment: tuple[bytes, float] | None = None
            stopped_speaking = False

            with self._lock:
                if self._auto_mode and not self._manual_recording and self._is_speaking:
                    now = time.monotonic()
                    if (now - self._last_voice_ts) >= self.silence_threshold_sec:
                        dur = self._active_samples / float(TARGET_SAMPLE_RATE)
                        stopped_speaking = True
                        if dur >= self.min_speech_sec:
                            ready_segment = self._finalize_auto_segment_unlocked()
                        else:
                            self._reset_auto_buffer_unlocked()

            if stopped_speaking and self.on_level:
                try:
                    self.on_level(0.0, False)
                except Exception:
                    pass

            if ready_segment is not None:
                self.on_speech_segment(*ready_segment)

    def _capture_loop(self) -> None:
        if pyaudio is None:
            self._emit_status("ERROR: PyAudioWPatch missing.")
            return

        while self._running:
            p = None
            streams: list = []
            try:
                sig_at_open = _get_active_render_guids()
                p = pyaudio.PyAudio()
                loopbacks = self._find_all_loopback_devices(p)
                if not loopbacks:
                    raise RuntimeError("No speaker/earphone loopback devices found")

                opened_names: list[str] = []
                for lb in loopbacks:
                    dev_idx = int(lb["index"])
                    channels = max(1, int(lb.get("maxInputChannels", 2)))
                    src_rate = int(lb.get("defaultSampleRate", 48000))
                    chunk_frames = max(256, int(src_rate * 0.06))

                    def _make_cb(idx: int, ch: int, sr: int):
                        def _cb(in_data, frame_count, time_info, status):
                            if in_data and self._running:
                                mono = self._to_mono_16k(in_data, ch, sr)
                                self._handle_audio_frame(idx, mono)
                            return (None, pyaudio.paContinue)

                        return _cb

                    try:
                        st = p.open(
                            format=pyaudio.paInt16,
                            channels=channels,
                            rate=src_rate,
                            frames_per_buffer=chunk_frames,
                            input=True,
                            input_device_index=dev_idx,
                            stream_callback=_make_cb(dev_idx, channels, src_rate),
                        )
                        st.start_stream()
                        streams.append(st)
                        short_name = (
                            lb.get("name", "Audio")
                            .replace(" [Loopback]", "")
                            .replace("(Realtek(R) Audio)", "")
                            .strip()
                        )
                        opened_names.append(short_name)
                    except Exception:
                        continue

                if not streams:
                    raise RuntimeError("Could not open any WASAPI loopback stream")

                self._emit_status(f"Ready ({' + '.join(opened_names[:2])})")

                while self._running and any(s.is_active() for s in streams):
                    time.sleep(1.5)
                    if _get_active_render_guids() != sig_at_open:
                        self._emit_status("Switching audio output device...")
                        break

            except Exception as exc:
                self._emit_status(f"Audio reconnecting ({exc})...")
                time.sleep(1.5)
            finally:
                for st in streams:
                    try:
                        st.stop_stream()
                        st.close()
                    except Exception:
                        pass
                try:
                    if p is not None:
                        p.terminate()
                except Exception:
                    pass
