"""Download HY-MT2-1.8B GGUF (Q4_K_M) into models/llm/ via Hugging Face API."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
import urllib.request

ROOT = Path(__file__).resolve().parent.parent
LLM_DIR = ROOT / "models" / "llm"

DEFAULT_REPO = "tencent/Hy-MT2-1.8B-GGUF"
DEFAULT_QUANT = "Q4_K_M"


def _list_repo_gguf_files(repo: str) -> list[str]:
    api_url = f"https://huggingface.co/api/models/{repo}/tree/main"
    req = urllib.request.Request(api_url, headers={"User-Agent": "subtitle_app/1.0"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    if not isinstance(data, list):
        return []
    return [
        str(item["path"])
        for item in data
        if isinstance(item, dict) and str(item.get("path", "")).lower().endswith(".gguf")
    ]


def _pick_gguf(files: list[str], quant: str) -> str | None:
    q_low = quant.lower()
    for f in files:
        if q_low in f.lower():
            return f
    return files[0] if files else None


def _download(url: str, dest: Path) -> None:
    if dest.exists() and dest.stat().st_size > 0:
        print(f"[跳过] 已存在: {dest}")
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    print(f"[下载] {url}\n   -> {dest}", flush=True)

    def _progress(block_num: int, block_size: int, total_size: int) -> None:
        if total_size <= 0:
            return
        done = min(total_size, block_num * block_size)
        pct = done * 100.0 / total_size
        if block_num % 200 == 0 or done >= total_size:
            mb_done = done / (1024 * 1024)
            mb_total = total_size / (1024 * 1024)
            print(f"\r进度: {pct:5.1f}% ({mb_done:.1f}/{mb_total:.1f} MB)", end="", flush=True)

    urllib.request.urlretrieve(url, tmp, reporthook=_progress)
    print()
    tmp.replace(dest)
    print(f"[完成] {dest}", flush=True)


def main() -> int:
    parser = argparse.ArgumentParser(description="Download local GGUF translation model (default: HY-MT2-1.8B Q4_K_M)")
    parser.add_argument("--repo", default=DEFAULT_REPO, help="Hugging Face repo ID")
    parser.add_argument("--quant", default=DEFAULT_QUANT, help="Quantization keyword (e.g. Q4_K_M, Q8_0)")
    args = parser.parse_args()

    print(f"[查询] 正在读取 {args.repo} 文件列表...")
    try:
        files = _list_repo_gguf_files(args.repo)
    except Exception as exc:
        print(f"[失败] 无法访问 Hugging Face API: {exc}", file=sys.stderr)
        print("提示：也可以手动下载 .gguf 文件放到 models/llm/ 目录，然后在软件里直接选择。", file=sys.stderr)
        return 1

    picked = _pick_gguf(files, args.quant)
    if not picked:
        print(f"[失败] 仓库 {args.repo} 中未找到 .gguf 文件。", file=sys.stderr)
        return 1

    url = f"https://huggingface.co/{args.repo}/resolve/main/{picked}"
    dest = LLM_DIR / Path(picked).name
    _download(url, dest)
    print(f"\n模型已就绪：{dest}")
    print("请在 subtitle_app 的「API 设置 → 本地轻量模型」中选择该文件并点击「启动本地模型」。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
