"""Abstract translator interface."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable
from src.core.events import AppProfile


class Translator(ABC):
    """Unified translation interface for OpenCode Go, Ollama, llama-server, or APIs."""

    @abstractmethod
    def translate(
        self,
        text: str,
        profile: AppProfile,
        context_pairs: list[tuple[str, str]] | None = None,
        on_delta: Callable[[str], None] | None = None,
    ) -> str:
        """Translate a single utterance using profile settings and recent context."""

    def health_check(self) -> tuple[bool, str]:
        return True, "ok"
