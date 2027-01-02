"""WASAPI Loopback audio capture returning 16kHz mono float32 frames."""

from __future__ import annotations

from collections.abc import Callable
import threading
import numpy as np


class _LinearResampler:
    """Anti-aliased resampler (cached windowed-sinc low-pass FIR + linear interp)."""

    def __init__(self, fir_taps: int = 25) -> None:
        self._fir_taps = fir_taps if fir_taps % 2 == 1 else fir_taps + 1
        self._grid_cache: dict[tuple[int, int, int], tuple[np.ndarray, np.ndarray]] = {}
        self._fir_cache: dict[tuple[int, int], np.ndarray] = {}

    def _get_fir(self, src_rate: int, dst_rate: int) -> np.ndarray:
        key = (src_rate, dst_rate)
        fir = self._fir_cache.get(key)
        if fir is None:
            # 截止频率略低于目标奈奎斯特频率（0.45 * dst_rate），抑制混叠噪声
            fc = 0.45 * (dst_rate / src_rate)
            half = (self._fir_taps - 1) / 2.0
            n = np.arange(self._fir_taps, dtype=np.float64) - half
            h = 2.0 * fc * np.sinc(2.0 * fc * n) * np.hamming(self._fir_taps)
            h /= np.sum(h)
            fir = h.astype(np.float32)
            if len(self._fir_cache) < 8:
                self._fir_cache[key] = fir
        return fir

    def resample(self, audio: np.ndarray, src_rate: int, dst_rate: int) -> np.ndarray:
        if src_rate == dst_rate or audio.size == 0:
            return audio
        work = audio.astype(np.float32, copy=False)
        if src_rate > dst_rate and work.size >= self._fir_taps:
            fir = self._get_fir(src_rate, dst_rate)
            pad = self._fir_taps // 2
            padded = np.pad(work, (pad, pad), mode="edge")
            work = np.convolve(padded, fir, mode="valid").astype(np.float32, copy=False)

        key = (work.size, src_rate, dst_rate)
        grid = self._grid_cache.get(key)
        if grid is None:
            new_len = max(1, int(round(work.size * (dst_rate / src_rate))))
            x_old = np.linspace(0.0, 1.0, num=work.size, endpoint=False, dtype=np.float64)
            x_new = np.linspace(0.0, 1.0, num=new_len, endpoint=False, dtype=np.float64)
            grid = (x_old, x_new)
            if len(self._grid_cache) < 8:
                self._grid_cache[key] = grid
        x_old, x_new = grid
        return np.interp(x_new, x_old, work).astype(np.float32)


class LoopbackCapture:
    """Captures Windows system output audio via WASAPI Loopback (pyaudiowpatch).

    Note: Phase 2 (Rust) will upgrade this interface to Windows Application
    Process Loopback (AUDIOCLIENT_PROCESS_LOOPBACK_PARAMS) using `target_pid`.
    """

    def __init__(
        self,
        on_frame: Callable[[np.ndarray], None],
        sample_rate: int = 16000,
        frame_ms: int = 30,
        device_index: int | None = None,
        on_status: Callable[[str], None] | None = None,
    ) -> None:
        self.on_frame = on_frame
        self.sample_rate = sample_rate
        self.frame_samples = int(sample_rate * frame_ms / 1000)
        self.device_index = device_index
        self.on_status = on_status

        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._resampler = _LinearResampler()
        self._ring = np.zeros(max(self.frame_samples * 16, 8192), dtype=np.float32)
        self._ring_start = 0
        self._ring_end = 0

    def _ring_append(self, samples: np.ndarray) -> None:
        n = samples.size
        if n == 0:
            return
        avail = self._ring_end - self._ring_start
        cap = self._ring.size
        if self._ring_end + n > cap:
            if avail + n <= cap:
                self._ring[:avail] = self._ring[self._ring_start : self._ring_end]
                self._ring_start = 0
                self._ring_end = avail
            else:
                new_cap = max(cap * 2, avail + n)
                new_buf = np.zeros(new_cap, dtype=np.float32)
                new_buf[:avail] = self._ring[self._ring_start : self._ring_end]
                self._ring = new_buf
                self._ring_start = 0
                self._ring_end = avail
        self._ring[self._ring_end : self._ring_end + n] = samples
        self._ring_end += n

    def _emit_status(self, msg: str) -> None:
        if self.on_status:
            self.on_status(msg)

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run, name="AudioCapture", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread:
            self._thread.join(timeout=2.0)
            self._thread = None

    def _run(self) -> None:
        try:
            import pyaudiowpatch as pyaudio
        except ImportError:
            self._emit_status("缺少 pyaudiowpatch，请先运行: pip install -r requirements.txt")
            return

        pa = None
        stream = None
        try:
            pa = pyaudio.PyAudio()
            if self.device_index is not None:
                device = pa.get_device_info_by_index(self.device_index)
            else:
                wasapi_info = pa.get_host_api_info_by_type(pyaudio.paWASAPI)
                default_speakers = pa.get_device_info_by_index(wasapi_info["defaultOutputDevice"])
                if default_speakers.get("isLoopbackDevice"):
                    device = default_speakers
                else:
                    device = None
                    for loopback in pa.get_loopback_device_info_generator():
                        if default_speakers["name"] in loopback["name"]:
                            device = loopback
                            break
                    if device is None:
                        device = next(pa.get_loopback_device_info_generator(), None)

            if device is None:
                self._emit_status("未找到 WASAPI Loopback 音频输出设备")
                return

            src_rate = int(device["defaultSampleRate"])
            channels = max(1, int(device["maxInputChannels"]))
            chunk_frames = max(256, int(src_rate * 0.03))

            self._emit_status(f"正在采集: {device['name']} ({src_rate}Hz, {channels}ch)")

            stream = pa.open(
                format=pyaudio.paFloat32,
                channels=channels,
                rate=src_rate,
                input=True,
                frames_per_buffer=chunk_frames,
                input_device_index=int(device["index"]),
            )

            while not self._stop_event.is_set():
                raw = stream.read(chunk_frames, exception_on_overflow=False)
                data = np.frombuffer(raw, dtype=np.float32)
                if channels > 1:
                    data = data.reshape(-1, channels).mean(axis=1)
                mono_16k = self._resampler.resample(data, src_rate, self.sample_rate)
                self._ring_append(mono_16k)

                while (self._ring_end - self._ring_start) >= self.frame_samples:
                    frame = self._ring[self._ring_start : self._ring_start + self.frame_samples].copy()
                    self._ring_start += self.frame_samples
                    self.on_frame(frame)
                if self._ring_start == self._ring_end:
                    self._ring_start = 0
                    self._ring_end = 0
        except Exception as exc:
            self._emit_status(f"音频采集异常: {exc}")
        finally:
            if stream is not None:
                try:
                    stream.stop_stream()
                    stream.close()
                except Exception:
                    pass
            if pa is not None:
                pa.terminate()
