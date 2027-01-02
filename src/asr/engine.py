"""SenseVoiceSmall ASR wrapper via sherpa-onnx (ONNX reused in Phase 2 Rust)."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
import re
import numpy as np

from src.core.events import LangCode

_TAG_RE = re.compile(r"<\|[^|]+\|>")
_PUNCT_STRIP_RE = re.compile(r"[\s。．.！!？?，,、；;：:\"'“”‘’（）()\[\]【】—–\-…~·]+")
_HAS_MEANINGFUL_RE = re.compile(r"[\w\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af]")
_HALLUCINATION_PATTERNS = (
    "谢谢观看",
    "感谢观看",
    "感谢收看",
    "字幕由",
    "字幕提供",
    "ご視聴ありがとう",
    "チャンネル登録",
    "thank you for watching",
    "thanks for watching",
    "subtitles by",
)


def _clean_text(text: str) -> str:
    cleaned = _TAG_RE.sub("", text).strip()
    return cleaned


def _is_noise_or_hallucination(text: str) -> bool:
    if not text:
        return True
    if not _HAS_MEANINGFUL_RE.search(text):
        return True
    norm = _PUNCT_STRIP_RE.sub("", text).lower()
    if not norm:
        return True
    for pat in _HALLUCINATION_PATTERNS:
        pat_norm = _PUNCT_STRIP_RE.sub("", pat).lower()
        if pat_norm and pat_norm in norm and len(norm) <= len(pat_norm) + 4:
            return True
    return False


def _normalize_audio(
    samples: np.ndarray,
    target_rms: float = 0.10,
    max_gain: float = 6.0,
    min_rms: float = 0.008,
) -> np.ndarray:
    """Gently normalize speech loudness while avoiding amplification of pure noise."""
    if samples.size == 0:
        return samples
    work = samples.astype(np.float32, copy=False)
    rms = float(np.sqrt(np.mean(work * work)))
    if rms < min_rms:
        return work
    gain = min(max_gain, target_rms / rms)
    if 0.85 <= gain <= 1.15:
        return work
    return np.clip(work * gain, -0.98, 0.98).astype(np.float32)


class SenseVoiceEngine:
    """Offline SenseVoiceSmall recognizer running on segmented utterances."""

    def __init__(
        self,
        model_dir: str | Path,
        sample_rate: int = 16000,
        num_threads: int = 4,
        provider: str = "cpu",
        use_itn: bool = True,
        reuse_auto: bool = True,
        on_status: Callable[[str], None] | None = None,
    ) -> None:
        self.sample_rate = sample_rate
        self.model_dir = Path(model_dir)
        self.num_threads = num_threads
        self.provider = provider
        self.use_itn = use_itn
        self.reuse_auto = reuse_auto
        self._on_status = on_status
        self._recognizer = None
        self._loaded_lang: str | None = None

    @property
    def is_ready(self) -> bool:
        model_file = self._find_model_file()
        tokens_file = self.model_dir / "tokens.txt"
        return model_file is not None and tokens_file.exists()

    def _find_model_file(self) -> Path | None:
        for name in ("model.int8.onnx", "model.onnx"):
            candidate = self.model_dir / name
            if candidate.exists():
                return candidate
        return None

    def _ensure_loaded(self, language: LangCode) -> bool:
        target = "auto" if (self.reuse_auto or language == "auto") else language
        if self._recognizer is not None and self._loaded_lang == target:
            return True

        model_file = self._find_model_file()
        tokens_file = self.model_dir / "tokens.txt"
        if model_file is None or not tokens_file.exists():
            if self._on_status:
                self._on_status(
                    f"未找到 SenseVoice 模型 ({self.model_dir})，请先运行: python scripts/download_models.py"
                )
            return False

        import sherpa_onnx

        self._recognizer = sherpa_onnx.OfflineRecognizer.from_sense_voice(
            model=str(model_file),
            tokens=str(tokens_file),
            num_threads=self.num_threads,
            provider=self.provider,
            language=target,
            use_itn=self.use_itn,
        )
        self._loaded_lang = target
        if self._on_status:
            self._on_status(f"ASR 已加载: {model_file.name} (lang={target}, provider={self.provider})")
        return True

    def transcribe(self, samples: np.ndarray, language: LangCode = "auto") -> str:
        if samples.size == 0 or not self._ensure_loaded(language):
            return ""
        stream = self._recognizer.create_stream()
        norm = _normalize_audio(samples)
        stream.accept_waveform(self.sample_rate, norm)
        self._recognizer.decode_stream(stream)
        text = _clean_text(stream.result.text)
        if _is_noise_or_hallucination(text):
            return ""
        return text
