"""Opt-in LLM provider smoke helpers.

These helpers are intentionally small and provider-neutral. They do not mutate
game state and they do not trust model-generated claims about provider/model
identity; callers should use the metadata returned by the configured client.
"""

from __future__ import annotations

from typing import Any

from .provider import LLMClient, LLMMessage

TEXT_SMOKE_TAG = "MWE_VLLM_OK"
JSON_SMOKE_TAG = "MWE_JSON_OK"


def run_text_smoke(client: LLMClient) -> dict[str, Any]:
    """Ask the provider for a deterministic text tag."""

    response = client.generate_text(
        [
            LLMMessage(role="system", content=f"Return exactly: {TEXT_SMOKE_TAG}"),
            LLMMessage(role="user", content="provider text smoke"),
        ],
        temperature=0,
        max_tokens=32,
    )
    text = response.text or ""
    return {
        "ok": response.error is None and TEXT_SMOKE_TAG in text,
        "expected": TEXT_SMOKE_TAG,
        "text": text,
        "provider": response.provider,
        "model": response.model,
        "error": response.error,
    }


def run_json_smoke(client: LLMClient) -> dict[str, Any]:
    """Ask the provider for a parseable JSON smoke payload."""

    data, response = client.generate_json(
        [
            LLMMessage(
                role="system",
                content=f'Return JSON only: {{"ok": true, "tag": "{JSON_SMOKE_TAG}"}}',
            ),
            LLMMessage(role="user", content="provider JSON smoke"),
        ],
        temperature=0,
        max_tokens=128,
    )
    json_parse_ok = isinstance(data, dict)
    return {
        "ok": response.error is None
        and json_parse_ok
        and data.get("ok") is True
        and data.get("tag") == JSON_SMOKE_TAG,
        "json_parse_ok": json_parse_ok,
        "data": data if json_parse_ok else None,
        "raw_text": response.text or "",
        "provider": response.provider,
        "model": response.model,
        "error": response.error,
    }


__all__ = [
    "JSON_SMOKE_TAG",
    "TEXT_SMOKE_TAG",
    "run_json_smoke",
    "run_text_smoke",
]
