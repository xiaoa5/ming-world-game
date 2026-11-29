"""Lightweight Ollama /api/generate client."""

from __future__ import annotations

import json
import socket
import urllib.error
import urllib.request
from typing import Any

from .errors import format_provider_network_error
from .json_utils import extract_json_object
from .provider import LLMMessage, LLMResponse
from .text_utils import strip_reasoning_blocks


class OllamaClient:
    """Local/self-hosted Ollama client using non-streaming generation."""

    provider_name = "ollama"

    def __init__(self, *, model: str, base_url: str, timeout_s: float = 30.0) -> None:
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.timeout_s = timeout_s

    @property
    def generate_url(self) -> str:
        return f"{self.base_url}/api/generate"

    def _split_messages(self, messages: list[LLMMessage]) -> tuple[str, str]:
        system_parts = [message.content for message in messages if message.role == "system"]
        prompt_parts = [
            f"{message.role}: {message.content}" for message in messages if message.role != "system"
        ]
        return "\n\n".join(system_parts), "\n\n".join(prompt_parts)

    def generate_text(
        self,
        messages: list[LLMMessage],
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> LLMResponse:
        system, prompt = self._split_messages(messages)
        options: dict[str, Any] = {}
        if temperature is not None:
            options["temperature"] = temperature
        if max_tokens is not None:
            options["num_predict"] = max_tokens
        payload: dict[str, Any] = {
            "model": self.model,
            "prompt": prompt,
            "system": system,
            "stream": False,
        }
        if options:
            payload["options"] = options

        request = urllib.request.Request(
            self.generate_url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout_s) as response:
                raw_body = response.read().decode("utf-8")
        except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, socket.timeout) as exc:
            if isinstance(exc, urllib.error.HTTPError):
                error = f"HTTP Error {exc.code}: {exc.reason} at {self.generate_url}"
            else:
                error = format_provider_network_error(
                    provider="ollama",
                    endpoint_url=self.generate_url,
                    exc=exc,
                )
            return LLMResponse(text="", provider="ollama", model=self.model, error=error)
        try:
            raw = json.loads(raw_body)
            text = str(raw.get("response", ""))
        except json.JSONDecodeError as exc:
            return LLMResponse(
                text="",
                provider="ollama",
                model=self.model,
                raw={"body": raw_body},
                error=f"invalid provider response: {exc}",
            )
        return LLMResponse(text=text, provider="ollama", model=self.model, raw=raw)

    def generate_json(
        self,
        messages: list[LLMMessage],
        *,
        schema: dict[str, Any] | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> tuple[dict[str, Any] | None, LLMResponse]:
        prompt_messages = [*messages, LLMMessage(role="user", content="Return one valid JSON object only. No markdown.")]
        response = self.generate_text(prompt_messages, temperature=temperature, max_tokens=max_tokens)
        if response.error:
            return None, response
        parsed = extract_json_object(strip_reasoning_blocks(response.text))
        if parsed is not None:
            return parsed, response
        retry_messages = [
            *messages,
            LLMMessage(role="user", content="Return exactly one valid JSON object only; no markdown."),
        ]
        retry = self.generate_text(retry_messages, temperature=temperature, max_tokens=max_tokens)
        if retry.error:
            return None, retry
        parsed = extract_json_object(strip_reasoning_blocks(retry.text))
        if parsed is not None:
            return parsed, retry
        retry.error = "LLM returned invalid JSON after retry"
        return None, retry
