"""Silero VAD segmenter via sherpa-onnx with energy-based fallback."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
import numpy as np


class SpeechSegmenter:
    """Buffers 16kHz float32 frames and emits complete speech utterances."""

    def __init__(
        self,
        model_path: str | Path,
        sample_rate: int = 16000,
        threshold: float = 0.45,
        min_silence_ms: int = 550,
        min_speech_ms: int = 250,
        max_speech_sec: float = 6.5,
        on_status: Callable[[str], None] | None = None,
    ) -> None:
        self.sample_rate = sample_rate
        self.threshold = threshold
        self.min_silence_sec = min_silence_ms / 1000.0
        self.min_speech_sec = min_speech_ms / 1000.0
        self.max_speech_sec = max_speech_sec
        self._vad = None

        model_file = Path(model_path)
        if model_file.exists():
            try:
                import sherpa_onnx

                config = sherpa_onnx.VadModelConfig()
                config.silero_vad.model = str(model_file)
                config.silero_vad.threshold = threshold
                config.silero_vad.min_silence_duration = self.min_silence_sec
                config.silero_vad.min_speech_duration = self.min_speech_sec
                config.silero_vad.max_speech_duration = max_speech_sec
                config.sample_rate = sample_rate
                config.num_threads = 1
                self._vad = sherpa_onnx.VoiceActivityDetector(config, buffer_size_in_seconds=30)
                if on_status:
                    on_status(f"VAD 已加载: {model_file.name}")
            except Exception as exc:
                if on_status:
                    on_status(f"Silero VAD 加载失败，回退能量检测: {exc}")
        elif on_status:
            on_status(f"未找到 {model_file}，临时使用能量检测 VAD")

        # Fallback energy-based VAD state
        self._speaking = False
        self._silence_samples = 0
        self._speech_chunks: list[np.ndarray] = []
        self._speech_samples = 0
        self._energy_threshold = 0.012
        self._min_silence_samples = int(sample_rate * self.min_silence_sec)
        self._min_speech_samples = int(sample_rate * self.min_speech_sec)
        self._max_speech_samples = int(sample_rate * self.max_speech_sec)
        self._hard_max_samples = int(sample_rate * self.max_speech_sec * 1.35)

    def _should_force_cut(self, samples: np.ndarray) -> bool:
        """Cut continuous speech softly at a tail micro-pause, or hard-cap at 1.35x max_speech_sec."""
        if samples.size < self._max_speech_samples:
            return False
        if samples.size >= self._hard_max_samples:
            return True
        # Check last 600ms for a brief energy dip (80ms window)
        tail_n = min(samples.size, int(self.sample_rate * 0.6))
        win = int(self.sample_rate * 0.08)
        if tail_n < win or win <= 0:
            return False
        overall_rms = float(np.sqrt(np.mean(samples * samples)))
        if overall_rms <= 1e-5:
            return True
        tail = samples[-tail_n:]
        step = win // 2
        for start in range(0, tail.size - win + 1, step):
            chunk = tail[start : start + win]
            rms = float(np.sqrt(np.mean(chunk * chunk)))
            if rms < max(0.02, overall_rms * 0.35):
                return True
        return False

    def push(self, frame: np.ndarray) -> list[np.ndarray]:
        if self._vad is not None:
            self._vad.accept_waveform(frame)
            segments: list[np.ndarray] = []
            while not self._vad.empty():
                samples = np.asarray(self._vad.front.samples, dtype=np.float32)
                self._vad.pop()
                if samples.size >= self._min_speech_samples:
                    segments.append(samples)
            # sherpa-onnx 的 max_speech_duration 在连续语音/背景音下可能延迟很久才切分，
            # 这里补一层软切分 + 硬上限保护，避免长播客攒出整屏大段字幕。
            if not segments:
                try:
                    if self._vad.is_speech_detected():
                        cur = np.asarray(self._vad.current_segment.samples, dtype=np.float32)
                        if self._should_force_cut(cur):
                            self._vad.flush()
                            while not self._vad.empty():
                                s = np.asarray(self._vad.front.samples, dtype=np.float32)
                                self._vad.pop()
                                if s.size >= self._min_speech_samples:
                                    segments.append(s)
                            self._vad.reset()
                except Exception:
                    pass
            return segments

        # Energy fallback
        rms = float(np.sqrt(np.mean(frame * frame))) if frame.size else 0.0
        is_voice = rms >= self._energy_threshold
        segments = []

        if is_voice:
            self._speaking = True
            self._silence_samples = 0
            self._speech_chunks.append(frame.copy())
            self._speech_samples += frame.size
            if self._speech_samples >= self._max_speech_samples:
                segments.append(np.concatenate(self._speech_chunks))
                self._reset_energy()
        elif self._speaking:
            self._speech_chunks.append(frame.copy())
            self._speech_samples += frame.size
            self._silence_samples += frame.size
            if self._silence_samples >= self._min_silence_samples:
                if self._speech_samples >= self._min_speech_samples:
                    segments.append(np.concatenate(self._speech_chunks))
                self._reset_energy()

        return segments

    def get_partial(self, min_ms: int = 600) -> np.ndarray | None:
        """Return currently active speech buffer for low-latency draft subtitles."""
        min_samples = int(self.sample_rate * min_ms / 1000)
        if self._vad is not None:
            try:
                if not self._vad.is_speech_detected():
                    return None
                seg = self._vad.current_segment
                samples = np.asarray(seg.samples, dtype=np.float32).copy()
                if samples.size >= min_samples:
                    return samples
            except Exception:
                return None
            return None

        if self._speaking and self._speech_chunks and self._speech_samples >= min_samples:
            return np.concatenate(self._speech_chunks).astype(np.float32)
        return None

    def flush(self) -> list[np.ndarray]:
        if self._vad is not None:
            self._vad.flush()
            segments: list[np.ndarray] = []
            while not self._vad.empty():
                samples = np.asarray(self._vad.front.samples, dtype=np.float32)
                self._vad.pop()
                if samples.size >= self._min_speech_samples:
                    segments.append(samples)
            return segments

        if self._speech_chunks and self._speech_samples >= self._min_speech_samples:
            seg = np.concatenate(self._speech_chunks)
            self._reset_energy()
            return [seg]
        self._reset_energy()
        return []

    def _reset_energy(self) -> None:
        self._speaking = False
        self._silence_samples = 0
        self._speech_chunks.clear()
        self._speech_samples = 0
