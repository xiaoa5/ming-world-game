"""LLM provider status helpers for debug UI."""

from __future__ import annotations

from dataclasses import dataclass

from .config import LLMConfig
from .provider import LLMClient, LLMMessage, LLMResponse


@dataclass(frozen=True)
class LLMStatus:
    provider: str
    model: str
    base_url: str
    available: bool
    reason: str


def llm_status(config: LLMConfig) -> LLMStatus:
    """Return static availability without pinging remote providers."""

    if config.provider == "mock":
        return LLMStatus(config.provider, config.model, config.base_url, True, "mock provider; no network")
    if config.provider == "groq":
        if not config.api_key:
            return LLMStatus(config.provider, config.model, config.base_url, False, "GROQ_API_KEY missing")
        return LLMStatus(config.provider, config.model, config.base_url, True, "configured; not pinged")
    if config.provider == "openai_compatible":
        available = bool(config.base_url and config.model)
        reason = "configured; not pinged" if available else "MWE_LLM_BASE_URL and MWE_LLM_MODEL required"
        return LLMStatus(config.provider, config.model, config.base_url, available, reason)
    if config.provider == "ollama":
        available = bool(config.base_url and config.model)
        reason = "configured; not pinged" if available else "MWE_LLM_MODEL required"
        return LLMStatus(config.provider, config.model, config.base_url, available, reason)
    return LLMStatus(config.provider, config.model, config.base_url, False, "unknown provider")


def format_llm_status_rows(status: LLMStatus) -> dict[str, str]:
    """Format status rows for Debug UI and tests without importing Streamlit."""

    return {
        "provider": status.provider,
        "model": status.model or "—",
        "base_url": status.base_url or "—",
        "available": "yes" if status.available else "no",
        "reason": status.reason,
    }


def manual_smoke_test(client: LLMClient, prompt: str = "请用一句中文回复：LLM 已连接。") -> LLMResponse:
    """Run only when a user explicitly clicks a smoke-test button."""

    return client.generate_text([LLMMessage(role="user", content=prompt)])
