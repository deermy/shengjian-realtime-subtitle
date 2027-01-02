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
    """Query latest ggml-org/llama.cpp releases for Windows x64 zip."""
    rels = _http_get_json("https://api.github.com/repos/ggml-org/llama.cpp/releases?per_page=10", timeout=15.0)
    if not isinstance(rels, list):
        raise RuntimeError("GitHub API 返回异常")
    needle = f"bin-win-{variant}-x64.zip"
    for rel in rels:
        for asset in rel.get("assets") or []:
            name = str(asset.get("name") or "")
            if name.lower().endswith(needle):
                return name, str(asset["browser_download_url"])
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
