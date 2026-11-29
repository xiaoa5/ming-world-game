"""Provider-neutral LLM interfaces for the LLM-first route.

Safety boundary: an LLM is never the world judge. Clients in this package only
produce text or JSON drafts; they must not mutate world state or execute player
actions. Future gameplay proposals must pass deterministic validators before
becoming PlayerAction objects.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol


@dataclass(frozen=True)
class LLMMessage:
    """A minimal chat message shared by all supported providers."""

    role: str
    content: str


@dataclass
class LLMResponse:
    """Provider response wrapper that keeps UI callers from handling exceptions."""

    text: str
    provider: str
    model: str
    raw: dict[str, Any] | None = None
    usage: dict[str, Any] | None = None
    error: str | None = None


class LLMClient(Protocol):
    """Small protocol used by advisors, smoke tests, and future agent layers."""

    provider_name: str
    model: str

    def generate_text(
        self,
        messages: list[LLMMessage],
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> LLMResponse:
        """Generate plain text without mutating game state."""

    def generate_json(
        self,
        messages: list[LLMMessage],
        *,
        schema: dict[str, Any] | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> tuple[dict[str, Any] | None, LLMResponse]:
        """Generate one JSON object; returns ``None`` instead of raising on failure."""
