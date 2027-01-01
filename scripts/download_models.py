"""Download Silero VAD and quantized SenseVoiceSmall INT8 ONNX models into models/."""

from __future__ import annotations

from pathlib import Path
import urllib.request

ROOT = Path(__file__).resolve().parent.parent
MODELS_DIR = ROOT / "models"

SILERO_URL = (
    "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/silero_vad.onnx"
)
HF_BASE = (
    "https://huggingface.co/csukuangfj/"
    "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17/resolve/main"
)


def _download(url: str, dest: Path) -> None:
    if dest.exists() and dest.stat().st_size > 0:
        print(f"[跳过] 已存在: {dest}")
        return
    print(f"[下载] {url} -> {dest}", flush=True)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    urllib.request.urlretrieve(url, tmp)
    if not tmp.exists() or tmp.stat().st_size == 0:
        raise RuntimeError(f"下载结果为空: {url}")
    tmp.replace(dest)
    print(f"[完成] {dest}", flush=True)


def main() -> None:
    MODELS_DIR.mkdir(parents=True, exist_ok=True)

    # 1. Silero VAD (~630 KB)
    _download(SILERO_URL, MODELS_DIR / "silero_vad.onnx")

    # 2. SenseVoiceSmall INT8 (~228 MB, 4x smaller than full tar.bz2)
    sv_dir = MODELS_DIR / "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17"
    _download(f"{HF_BASE}/tokens.txt", sv_dir / "tokens.txt")
    _download(f"{HF_BASE}/model.int8.onnx", sv_dir / "model.int8.onnx")

    print("[全部完成] 现在可以运行: python main.py")


if __name__ == "__main__":
    main()
