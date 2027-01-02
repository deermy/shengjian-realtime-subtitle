"""Core data contracts aligned 1:1 with future Rust serde structs."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Literal
import json
import os


def write_json_atomic(path: Path, data: dict[str, Any]) -> None:
    """Atomically write JSON config via temp file + os.replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)

LangCode = Literal["auto", "zh", "zh-TW", "ja", "en", "ko", "yue", "fr", "de", "es", "ru"]
SubtitleStatus = Literal["draft", "translating", "final", "error"]


@dataclass
class SegmentEvent:
    """Output of VAD + ASR stage."""

    utt_id: int
    is_final: bool
    src_lang: LangCode
    text: str
    timestamp_ms: int
    duration_ms: int = 0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class SubtitleEvent:
    """Output of translation stage pushed to UI."""

    utt_id: int
    is_final: bool
    src_lang: LangCode
    text: str
    timestamp_ms: int
    dst_lang: LangCode = "zh"
    translated: str = ""
    status: SubtitleStatus = "draft"
    latency_ms: int = 0
    error: str = ""
    duration_ms: int = 0

    @classmethod
    def from_segment(
        cls,
        seg: SegmentEvent,
        dst_lang: LangCode,
        translated: str = "",
        status: SubtitleStatus = "draft",
        latency_ms: int = 0,
        error: str = "",
    ) -> "SubtitleEvent":
        return cls(
            utt_id=seg.utt_id,
            is_final=seg.is_final,
            src_lang=seg.src_lang,
            text=seg.text,
            timestamp_ms=seg.timestamp_ms,
            dst_lang=dst_lang,
            translated=translated,
            status=status,
            latency_ms=latency_ms,
            error=error,
            duration_ms=seg.duration_ms,
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class AppProfile:
    """Per-application / per-scene preset loaded from config/profiles/*.json."""

    id: str
    name: str
    process_match: list[str] = field(default_factory=list)
    src_lang: LangCode = "auto"
    dst_lang: LangCode = "zh"
    translator_mode: Literal["api", "local"] = "api"
    system_prompt: str = (
        "你是实时字幕翻译助手。请将输入自然简洁地翻译为目标语言，不要解释，只输出译文。"
    )
    glossary: dict[str, str] = field(default_factory=dict)
    subtitle_style: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_file(cls, path: Path) -> "AppProfile":
        data = json.loads(path.read_text(encoding="utf-8"))
        return cls(
            id=data["id"],
            name=data["name"],
            process_match=list(data.get("process_match", [])),
            src_lang=data.get("src_lang", "auto"),
            dst_lang=data.get("dst_lang", "zh"),
            translator_mode=data.get("translator_mode", "api"),
            system_prompt=data.get("system_prompt", ""),
            glossary=dict(data.get("glossary", {})),
            subtitle_style=dict(data.get("subtitle_style", {})),
        )


def load_json_config(path: Path) -> dict[str, Any]:
    """Load global app config JSON (supports optional app_config.local.json override)."""
    base = json.loads(path.read_text(encoding="utf-8"))
    local_path = path.with_name("app_config.local.json")
    if local_path.exists():
        try:
            override = json.loads(local_path.read_text(encoding="utf-8"))
            if isinstance(override, dict):
                for k, v in override.items():
                    if isinstance(v, dict) and isinstance(base.get(k), dict):
                        base[k].update(v)
                    else:
                        base[k] = v
        except Exception:
            pass
    return base


def load_profiles(profiles_dir: Path) -> dict[str, AppProfile]:
    """Load all valid profile presets from config/profiles/, skipping malformed files."""
    profiles: dict[str, AppProfile] = {}
    if not profiles_dir.exists():
        return profiles
    for file in sorted(profiles_dir.glob("*.json")):
        try:
            profile = AppProfile.from_file(file)
            profiles[profile.id] = profile
        except Exception:
            continue
    return profiles
