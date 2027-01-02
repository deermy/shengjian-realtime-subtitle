"""On-demand downloader for llama-server (Vulkan x64) and curated GGUF models.

Uses only Python stdlib so the repo stays clean and never bundles third-party
binaries or model weights. Supports live progress callbacks and cancellation.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
import json
from pathlib import Path
import shutil
import threading
import time
import urllib.request
import zipfile

ProgressCallback = Callable[[int, int, str], None]


@dataclass(frozen=True)
class ModelPreset:
    id: str
    label: str
    quant: str
    modelscope_repo: str
    hf_repo: str
    preferred_filename: str = ""


MODEL_CATALOG: tuple[ModelPreset, ...] = (
    ModelPreset(
        id="hy-mt2-1.8b-q4",
        label="HY-MT2-1.8B · 1.06 GB（推荐 · 字幕专用）",
        quant="Q4_K_M",
        modelscope_repo="Tencent-Hunyuan/Hy-MT2-1.8B-GGUF",
        hf_repo="tencent/Hy-MT2-1.8B-GGUF",
        preferred_filename="Hy-MT2-1.8B-Q4_K_M.gguf",
    ),
    ModelPreset(
        id="qwen3-1.7b-q4",
        label="Qwen3-1.7B · ~1.1 GB（轻量通用）",
        quant="Q4_K_M",
        modelscope_repo="Qwen/Qwen3-1.7B-GGUF",
        hf_repo="Qwen/Qwen3-1.7B-GGUF",
    ),
    ModelPreset(
        id="translategemma-4b-q4",
        label="TranslateGemma-4B · ~2.5 GB（55 语种）",
        quant="Q4_K_M",
        modelscope_repo="google/translategemma-4b-it-GGUF",
        hf_repo="bartowski/google_translategemma-4b-it-GGUF",
    ),
)

_UA = "shengjian-realtime-subtitle/1.0"


def _http_get_json(url: str, timeout: float = 15.0):
    req = urllib.request.Request(url, headers={"User-Agent": _UA})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _stream_download(
    url: str,
    dest: Path,
    label: str,
    on_progress: ProgressCallback | None = None,
    cancel_event: threading.Event | None = None,
    timeout: float = 30.0,
) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_suffix(dest.suffix + ".part")
    existing = part.stat().st_size if part.exists() else 0

    headers = {"User-Agent": _UA}
    if existing > 0:
        headers["Range"] = f"bytes={existing}-"

    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status = getattr(resp, "status", 200)
            if status == 206 and existing > 0:
                content_range = resp.headers.get("Content-Range", "")
                total = int(content_range.split("/")[-1]) if "/" in content_range else 0
                mode = "ab"
                done = existing
            else:
                total = int(resp.headers.get("Content-Length") or 0)
                mode = "wb"
                done = 0

            last_report = 0.0
            with open(part, mode) as f:
                while True:
                    if cancel_event is not None and cancel_event.is_set():
                        raise RuntimeError("已取消下载")
                    chunk = resp.read(256 * 1024)
                    if not chunk:
                        break
                    f.write(chunk)
                    done += len(chunk)
                    if on_progress is not None:
                        now = time.monotonic()
                        is_done = total > 0 and done >= total
                        if is_done or (now - last_report) >= 0.09:
                            last_report = now
                            mb_d = done / (1024 * 1024)
                            if total > 0:
                                mb_t = total / (1024 * 1024)
                                on_progress(done, total, f"正在下载 {label}：{mb_d:.1f} / {mb_t:.1f} MB")
                            else:
                                on_progress(done, 0, f"正在下载 {label}：{mb_d:.1f} MB")
    except Exception:
        # 保留 .part 文件以便下次断点续传
        raise

    if not part.exists() or part.stat().st_size == 0:
        raise RuntimeError(f"下载文件为空：{label}")
    part.replace(dest)
    return dest


def _resolve_modelscope_gguf(repo: str, quant: str, preferred: str = "") -> tuple[str, str] | None:
    if not repo:
        return None
    api_url = f"https://modelscope.cn/api/v1/models/{repo}/repo/files"
    data = _http_get_json(api_url, timeout=12.0)
    files = (data.get("Data") or {}).get("Files") if isinstance(data, dict) else None
    if not isinstance(files, list):
        return None
    ggufs = [
        str(item.get("Path") or item.get("Name") or "")
        for item in files
        if isinstance(item, dict) and str(item.get("Name", "")).lower().endswith(".gguf")
    ]
    if not ggufs:
        return None
    picked = None
    if preferred and preferred in ggufs:
        picked = preferred
    else:
        q_low = quant.lower()
        picked = next((g for g in ggufs if q_low in g.lower()), ggufs[0])
    url = f"https://modelscope.cn/models/{repo}/resolve/master/{picked}"
    return Path(picked).name, url


def _resolve_hf_gguf(repo: str, quant: str, preferred: str = "") -> tuple[str, str] | None:
    if not repo:
        return None
    api_url = f"https://huggingface.co/api/models/{repo}/tree/main"
    data = _http_get_json(api_url, timeout=15.0)
    if not isinstance(data, list):
        return None
    ggufs = [
        str(item["path"])
        for item in data
        if isinstance(item, dict) and str(item.get("path", "")).lower().endswith(".gguf")
    ]
    if not ggufs:
        return None
    picked = None
    if preferred and preferred in ggufs:
        picked = preferred
    else:
        q_low = quant.lower()
        picked = next((g for g in ggufs if q_low in g.lower()), ggufs[0])
    url = f"https://huggingface.co/{repo}/resolve/main/{picked}"
    return Path(picked).name, url


def download_gguf_model(
    preset: ModelPreset,
    models_dir: Path,
    on_progress: ProgressCallback | None = None,
    cancel_event: threading.Event | None = None,
) -> Path:
    """Download a curated GGUF model (prefers ModelScope mirror, falls back to Hugging Face)."""
    models_dir.mkdir(parents=True, exist_ok=True)
    if preset.preferred_filename:
        existing_dest = models_dir / preset.preferred_filename
        if existing_dest.exists() and existing_dest.stat().st_size > 10 * 1024 * 1024:
            return existing_dest

    if on_progress:
        on_progress(0, 0, f"正在解析 {preset.label} 下载地址...")

    resolved: tuple[str, str] | None = None
    errors: list[str] = []
    for name, fn in (
        ("ModelScope", lambda: _resolve_modelscope_gguf(preset.modelscope_repo, preset.quant, preset.preferred_filename)),
        ("HuggingFace", lambda: _resolve_hf_gguf(preset.hf_repo, preset.quant, preset.preferred_filename)),
    ):
        try:
            resolved = fn()
            if resolved is not None:
                break
        except Exception as exc:
            errors.append(f"{name}: {exc}")

    if resolved is None:
        raise RuntimeError(f"未能找到可下载的 GGUF 文件（{'; '.join(errors) or '未知原因'}）")

    filename, url = resolved
    dest = models_dir / filename
    if dest.exists() and dest.stat().st_size > 10 * 1024 * 1024:
        return dest

    return _stream_download(url, dest, filename, on_progress=on_progress, cancel_event=cancel_event)


def _find_llama_release_zip(variant: str = "vulkan") -> tuple[str, str]:
    """Query latest ggml-org/llama.cpp releases for Windows x64 zip (with API-limit HTML fallback)."""
    import re

    needle = f"bin-win-{variant}-x64.zip"
    try:
        rels = _http_get_json("https://api.github.com/repos/ggml-org/llama.cpp/releases?per_page=10", timeout=15.0)
        if isinstance(rels, list):
            for rel in rels:
                for asset in rel.get("assets") or []:
                    name = str(asset.get("name") or "")
                    if name.lower().endswith(needle):
                        return name, str(asset["browser_download_url"])
    except Exception:
        pass

    # Fallback: GitHub releases HTML (no REST API rate limit)
    tags: list[str] = []
    req = urllib.request.Request(
        "https://github.com/ggml-org/llama.cpp/releases.atom",
        headers={"User-Agent": _UA},
    )
    with urllib.request.urlopen(req, timeout=15.0) as resp:
        atom = resp.read().decode("utf-8", errors="ignore")
    tags = re.findall(r"/releases/tag/([A-Za-z0-9._-]+)", atom)
    seen: set[str] = set()
    for tag in tags:
        if tag in seen:
            continue
        seen.add(tag)
        if len(seen) > 8:
            break
        exp_url = f"https://github.com/ggml-org/llama.cpp/releases/expanded_assets/{tag}"
        try:
            r2 = urllib.request.Request(exp_url, headers={"User-Agent": _UA})
            with urllib.request.urlopen(r2, timeout=12.0) as resp2:
                html = resp2.read().decode("utf-8", errors="ignore")
            m = re.search(
                rf'href="(/ggml-org/llama\.cpp/releases/download/[^"]*{re.escape(needle)})"',
                html,
                flags=re.IGNORECASE,
            )
            if m:
                dl_url = "https://github.com" + m.group(1)
                return Path(dl_url).name, dl_url
        except Exception:
            continue
    raise RuntimeError(f"未在最近发布中找到 Windows x64 ({variant}) 构建包")


def download_llama_server(
    bin_dir: Path,
    variant: str = "vulkan",
    on_progress: ProgressCallback | None = None,
    cancel_event: threading.Event | None = None,
) -> Path:
    """Download and extract llama-server.exe + DLLs into bin_dir."""
    bin_dir.mkdir(parents=True, exist_ok=True)
    if on_progress:
        on_progress(0, 0, "正在查询最新 llama.cpp Windows 发行版...")

    zip_name, url = _find_llama_release_zip(variant)
    zip_path = bin_dir / zip_name
    try:
        _stream_download(url, zip_path, zip_name, on_progress=on_progress, cancel_event=cancel_event)
        if on_progress:
            on_progress(1, 1, f"正在解压 {zip_name}...")
        with zipfile.ZipFile(zip_path, "r") as zf:
            for member in zf.namelist():
                if member.endswith("/"):
                    continue
                target = bin_dir / Path(member).name
                with zf.open(member) as src, open(target, "wb") as dst:
                    shutil.copyfileobj(src, dst)
    finally:
        if zip_path.exists():
            try:
                zip_path.unlink()
            except Exception:
                pass

    exe = bin_dir / "llama-server.exe"
    if not exe.exists():
        raise RuntimeError("解压完成但未找到 llama-server.exe")
    return exe


ASR_SILERO_URL = (
    "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/silero_vad.onnx"
)
ASR_SENSEVOICE_DIRNAME = "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17"
ASR_SENSEVOICE_BASES: tuple[str, ...] = (
    f"https://huggingface.co/csukuangfj/{ASR_SENSEVOICE_DIRNAME}/resolve/main",
    f"https://hf-mirror.com/csukuangfj/{ASR_SENSEVOICE_DIRNAME}/resolve/main",
)


def asr_models_status(models_dir: Path) -> tuple[bool, list[str]]:
    """Return (ready, missing_items) for Silero VAD and SenseVoiceSmall INT8."""
    sv_dir = models_dir / ASR_SENSEVOICE_DIRNAME
    checks = (
        ("silero_vad.onnx", models_dir / "silero_vad.onnx"),
        ("tokens.txt", sv_dir / "tokens.txt"),
        ("model.int8.onnx", sv_dir / "model.int8.onnx"),
    )
    missing = [name for name, path in checks if not (path.exists() and path.stat().st_size > 0)]
    return (len(missing) == 0), missing


def _download_with_mirrors(
    urls: tuple[str, ...],
    dest: Path,
    label: str,
    on_progress: ProgressCallback | None = None,
    cancel_event: threading.Event | None = None,
) -> Path:
    last_err: Exception | None = None
    for url in urls:
        if cancel_event is not None and cancel_event.is_set():
            raise RuntimeError("已取消下载")
        try:
            return _stream_download(url, dest, label, on_progress=on_progress, cancel_event=cancel_event)
        except Exception as exc:
            if cancel_event is not None and cancel_event.is_set():
                raise RuntimeError("已取消下载") from exc
            last_err = exc
    raise RuntimeError(f"下载失败（{label}）：{last_err or '未知原因'}")


def download_asr_models(
    models_dir: Path,
    on_progress: ProgressCallback | None = None,
    cancel_event: threading.Event | None = None,
) -> Path:
    """Download Silero VAD (~630 KB) and SenseVoiceSmall INT8 (~228 MB) into models_dir."""
    models_dir.mkdir(parents=True, exist_ok=True)
    sv_dir = models_dir / ASR_SENSEVOICE_DIRNAME

    vad_dest = models_dir / "silero_vad.onnx"
    if not (vad_dest.exists() and vad_dest.stat().st_size > 0):
        _stream_download(
            ASR_SILERO_URL,
            vad_dest,
            "silero_vad.onnx",
            on_progress=on_progress,
            cancel_event=cancel_event,
        )

    tokens_dest = sv_dir / "tokens.txt"
    if not (tokens_dest.exists() and tokens_dest.stat().st_size > 0):
        _download_with_mirrors(
            tuple(f"{base}/tokens.txt" for base in ASR_SENSEVOICE_BASES),
            tokens_dest,
            "tokens.txt",
            on_progress=on_progress,
            cancel_event=cancel_event,
        )

    model_dest = sv_dir / "model.int8.onnx"
    if not (model_dest.exists() and model_dest.stat().st_size > 0):
        _download_with_mirrors(
            tuple(f"{base}/model.int8.onnx" for base in ASR_SENSEVOICE_BASES),
            model_dest,
            "model.int8.onnx",
            on_progress=on_progress,
            cancel_event=cancel_event,
        )

    return sv_dir
