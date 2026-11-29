"""Deterministic offline LLM client used by tests and explicit offline runs."""

from __future__ import annotations

from typing import Any

from .provider import LLMMessage, LLMResponse

DEFAULT_MOCK_TEXT = "【mock】臣以为当先看财政、辽东与流寇三端。"
DEFAULT_MOCK_JSON: dict[str, Any] = {"summary": "mock", "proposals": []}


class MockLLMClient:
    """A no-network deterministic provider.

    Tests can select this provider explicitly; it never calls the network.
    """

    provider_name = "mock"

    def __init__(
        self,
        model: str = "mock",
        canned_text: str | None = None,
        canned_json: dict[str, Any] | None = None,
    ) -> None:
        self.model = model
        self.canned_text = canned_text
        self.canned_json = canned_json

    def generate_text(
        self,
        messages: list[LLMMessage],
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> LLMResponse:
        del messages, temperature, max_tokens
        return LLMResponse(text=self.canned_text or DEFAULT_MOCK_TEXT, provider="mock", model=self.model)

    def generate_json(
        self,
        messages: list[LLMMessage],
        *,
        schema: dict[str, Any] | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> tuple[dict[str, Any] | None, LLMResponse]:
        del messages, schema, temperature, max_tokens
        data = dict(self.canned_json or DEFAULT_MOCK_JSON)
        response = LLMResponse(text="", provider="mock", model=self.model, raw={"json": data})
        return data, response


class DisabledLLMClient:
    """Client returned for unavailable opt-in providers so the UI does not crash."""

    provider_name = "disabled"

    def __init__(self, provider: str, model: str, reason: str) -> None:
        self.requested_provider = provider
        self.model = model
        self.reason = reason

    def generate_text(
        self,
        messages: list[LLMMessage],
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> LLMResponse:
        del messages, temperature, max_tokens
        return LLMResponse(
            text="",
            provider=self.requested_provider,
            model=self.model,
            error=self.reason,
        )

    def generate_json(
        self,
        messages: list[LLMMessage],
        *,
        schema: dict[str, Any] | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> tuple[dict[str, Any] | None, LLMResponse]:
        del schema
        return None, self.generate_text(messages, temperature=temperature, max_tokens=max_tokens)
