"""OpenAI-compatible chat completions client.

This includes Groq and self-hosted vLLM/OpenAI-compatible servers. The client
intentionally avoids provider-specific fields such as logprobs, logit_bias,
top_logprobs, messages[].name, or n>1.
"""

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

_JSON_SUFFIX = "Return one valid JSON object only. No markdown."
_JSON_RETRY_SUFFIX = (
    "Your previous response was not valid JSON. Return exactly one valid JSON object only, "
    "with double-quoted keys and no markdown or commentary."
)
_USER_AGENT = "ming-world-engine/llm-client"


class OpenAICompatibleClient:
    """Minimal /chat/completions client using only the Python standard library."""

    def __init__(
        self,
        *,
        provider_name: str,
        model: str,
        base_url: str,
        api_key: str | None = None,
        timeout_s: float = 30.0,
    ) -> None:
        self.provider_name = provider_name
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.timeout_s = timeout_s

    @property
    def chat_completions_url(self) -> str:
        return f"{self.base_url}/chat/completions"

    def _request(self, payload: dict[str, Any]) -> LLMResponse:
        body = json.dumps(payload).encode("utf-8")
        headers = {
            "Accept": "application/json",
            "Content-Type": "application/json",
            "User-Agent": _USER_AGENT,
        }
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        request = urllib.request.Request(
            self.chat_completions_url,
            data=body,
            headers=headers,
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout_s) as response:
                raw_body = response.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            try:
                error_body = exc.read().decode("utf-8", errors="replace").strip()
            except Exception:
                error_body = ""
            detail = f"HTTP Error {exc.code}: {exc.reason} at {self.chat_completions_url}"
            if error_body:
                detail = f"{detail}: {error_body[:800]}"
            return LLMResponse(
                text="",
                provider=self.provider_name,
                model=self.model,
                raw={"body": error_body} if error_body else None,
                error=detail,
            )
        except (urllib.error.URLError, TimeoutError, socket.timeout) as exc:
            return LLMResponse(
                text="",
                provider=self.provider_name,
                model=self.model,
                error=format_provider_network_error(
                    provider=self.provider_name,
                    endpoint_url=self.chat_completions_url,
                    exc=exc,
                ),
            )

        try:
            raw = json.loads(raw_body)
            text = str(raw["choices"][0]["message"]["content"])
        except (json.JSONDecodeError, KeyError, IndexError, TypeError) as exc:
            return LLMResponse(
                text="",
                provider=self.provider_name,
                model=self.model,
                raw={"body": raw_body},
                error=f"invalid provider response: {exc}",
            )
        usage = raw.get("usage") if isinstance(raw, dict) else None
        return LLMResponse(text=text, provider=self.provider_name, model=self.model, raw=raw, usage=usage)

    def generate_text(
        self,
        messages: list[LLMMessage],
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> LLMResponse:
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": [{"role": message.role, "content": message.content} for message in messages],
        }
        if temperature is not None:
            payload["temperature"] = temperature
        if max_tokens is not None:
            payload["max_tokens"] = max_tokens
        return self._request(payload)

    def generate_json(
        self,
        messages: list[LLMMessage],
        *,
        schema: dict[str, Any] | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> tuple[dict[str, Any] | None, LLMResponse]:
        del schema
        constrained = [*messages, LLMMessage(role="user", content=_JSON_SUFFIX)]
        response = self.generate_text(constrained, temperature=temperature, max_tokens=max_tokens)
        if response.error:
            return None, response
        parsed = extract_json_object(strip_reasoning_blocks(response.text))
        if parsed is not None:
            return parsed, response

        retry_messages = [*messages, LLMMessage(role="user", content=_JSON_RETRY_SUFFIX)]
        retry = self.generate_text(retry_messages, temperature=temperature, max_tokens=max_tokens)
        if retry.error:
            return None, retry
        parsed = extract_json_object(strip_reasoning_blocks(retry.text))
        if parsed is not None:
            return parsed, retry
        retry.error = "LLM returned invalid JSON after retry"
        return None, retry
