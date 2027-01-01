"""Sliding-window conversation context for consistent subtitle translation."""

from __future__ import annotations

from collections import deque


class TranslationContext:
    """Keeps the last N (source, translated) pairs to preserve pronouns & tone."""

    def __init__(self, max_pairs: int = 3) -> None:
        self._pairs: deque[tuple[str, str]] = deque(maxlen=max(0, max_pairs))

    def snapshot(self) -> list[tuple[str, str]]:
        return list(self._pairs)

    def add(self, source: str, translated: str) -> None:
        src = source.strip()
        dst = translated.strip()
        if src and dst:
            self._pairs.append((src, dst))

    def clear(self) -> None:
        self._pairs.clear()
