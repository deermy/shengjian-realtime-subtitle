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

        # Fallback energy-based VAD state (+ 240ms pre-roll buffer to avoid clipping short onsets)
        self._speaking = False
        self._silence_samples = 0
        self._speech_chunks: list[np.ndarray] = []
        self._speech_samples = 0
        self._preroll_chunks: list[np.ndarray] = []
        self._preroll_samples = 0
        self._max_preroll_samples = int(sample_rate * 0.24)
        self._energy_threshold = 0.012
        self._min_silence_samples = int(sample_rate * self.min_silence_sec)
        self._min_speech_samples = int(sample_rate * self.min_speech_sec)
        self._max_speech_samples = int(sample_rate * self.max_speech_sec)
        self._hard_max_samples = int(sample_rate * self.max_speech_sec * 1.35)

    def _find_soft_cut_index(self, samples: np.ndarray) -> int | None:
        """Return sample index of the quietest micro-pause in the last 800ms, or hard-cap index."""
        if samples.size < self._max_speech_samples:
            return None
        tail_n = min(samples.size, int(self.sample_rate * 0.8))
        win = int(self.sample_rate * 0.06)
        step = max(1, win // 3)
        if tail_n < win or win <= 0:
            return samples.size if samples.size >= self._hard_max_samples else None

        base = samples.size - tail_n
        tail = samples[base:]
        overall_rms = float(np.sqrt(np.mean(samples * samples)))
        best_rms = float("inf")
        best_center = base + tail_n
        for start in range(0, tail.size - win + 1, step):
            chunk = tail[start : start + win]
            rms = float(np.sqrt(np.mean(chunk * chunk)))
            if rms < best_rms:
                best_rms = rms
                best_center = base + start + win // 2

        if overall_rms <= 1e-5 or best_rms < max(0.025, overall_rms * 0.40):
            return best_center
        if samples.size >= self._hard_max_samples:
            return best_center
        return None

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
            # 这里在末尾 800ms 找能量谷底精准切割，并把谷底后的尾音重新喂回 VAD，避免劈断单词。
            if not segments:
                try:
                    if self._vad.is_speech_detected():
                        cur = np.asarray(self._vad.current_segment.samples, dtype=np.float32)
                        cut_idx = self._find_soft_cut_index(cur)
                        if cut_idx is not None and cut_idx >= self._min_speech_samples:
                            head = cur[:cut_idx].copy()
                            tail = cur[cut_idx:].copy()
                            segments.append(head)
                            self._vad.reset()
                            if tail.size > 0:
                                self._vad.accept_waveform(tail)
                except Exception:
                    pass
            return segments

        # Energy fallback with pre-roll
        rms = float(np.sqrt(np.mean(frame * frame))) if frame.size else 0.0
        is_voice = rms >= self._energy_threshold
        segments = []

        if is_voice:
            if not self._speaking and self._preroll_chunks:
                self._speech_chunks.extend(self._preroll_chunks)
                self._speech_samples += self._preroll_samples
                self._preroll_chunks.clear()
                self._preroll_samples = 0
            self._speaking = True
            self._silence_samples = 0
            self._speech_chunks.append(frame.copy())
            self._speech_samples += frame.size
            if self._speech_samples >= self._max_speech_samples:
                joined = np.concatenate(self._speech_chunks)
                cut_idx = self._find_soft_cut_index(joined)
                if cut_idx is not None and cut_idx >= self._min_speech_samples:
                    segments.append(joined[:cut_idx].copy())
                    tail = joined[cut_idx:].copy()
                    self._reset_energy()
                    if tail.size > 0:
                        self._speaking = True
                        self._speech_chunks.append(tail)
                        self._speech_samples = tail.size
        elif self._speaking:
            self._speech_chunks.append(frame.copy())
            self._speech_samples += frame.size
            self._silence_samples += frame.size
            if self._silence_samples >= self._min_silence_samples:
                if self._speech_samples >= self._min_speech_samples:
                    segments.append(np.concatenate(self._speech_chunks))
                self._reset_energy()
        else:
            # Keep rolling pre-roll buffer when idle
            self._preroll_chunks.append(frame.copy())
            self._preroll_samples += frame.size
            while self._preroll_chunks and self._preroll_samples > self._max_preroll_samples:
                dropped = self._preroll_chunks.pop(0)
                self._preroll_samples -= dropped.size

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
