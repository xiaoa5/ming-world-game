"""Environment-driven LLM configuration.

Groq is the default LLM-first preset, but missing API keys disable remote
clients instead of falling back to network calls. Tests and offline development
can still select the mock provider explicitly.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Mapping

DEFAULT_PROVIDER = "groq"
DEFAULT_GROQ_MODEL = "qwen/qwen3-32b"
DEFAULT_GROQ_BASE_URL = "https://api.groq.com/openai/v1"
DEFAULT_OLLAMA_BASE_URL = "http://localhost:11434"
DEFAULT_TEMPERATURE = 0.4
DEFAULT_TIMEOUT_S = 30.0
DEFAULT_MAX_OUTPUT_TOKENS = 1200


@dataclass(frozen=True)
class LLMConfig:
    provider: str
    model: str
    base_url: str
    api_key: str | None = field(repr=False)
    temperature: float
    timeout_s: float
    max_output_tokens: int
    cache_enabled: bool


def _get(env: Mapping[str, str], key: str, default: str = "") -> str:
    value = env.get(key, default)
    return value.strip() if isinstance(value, str) else default


def _float_env(env: Mapping[str, str], key: str, default: float) -> float:
    try:
        return float(_get(env, key, str(default)))
    except ValueError:
        return default


def _int_env(env: Mapping[str, str], key: str, default: int) -> int:
    try:
        return int(_get(env, key, str(default)))
    except ValueError:
        return default


def _bool_env(env: Mapping[str, str], key: str, default: bool) -> bool:
    raw = _get(env, key, "")
    if raw == "":
        return default
    return raw.lower() in {"1", "true", "yes", "on"}


def load_llm_config(env: Mapping[str, str] | None = None) -> LLMConfig:
    """Load config from a mapping, defaulting to ``os.environ`` when omitted."""

    if env is None:
        import os

        env = os.environ

    provider = _get(env, "MWE_LLM_PROVIDER", DEFAULT_PROVIDER).lower() or DEFAULT_PROVIDER
    temperature = _float_env(env, "MWE_LLM_TEMPERATURE", DEFAULT_TEMPERATURE)
    timeout_s = _float_env(env, "MWE_LLM_TIMEOUT_S", DEFAULT_TIMEOUT_S)
    max_tokens = _int_env(env, "MWE_LLM_MAX_OUTPUT_TOKENS", DEFAULT_MAX_OUTPUT_TOKENS)
    cache_enabled = _bool_env(env, "MWE_LLM_CACHE", False)

    if provider == "groq":
        return LLMConfig(
            provider=provider,
            model=_get(env, "MWE_LLM_MODEL", DEFAULT_GROQ_MODEL) or DEFAULT_GROQ_MODEL,
            base_url=_get(env, "MWE_LLM_BASE_URL", DEFAULT_GROQ_BASE_URL) or DEFAULT_GROQ_BASE_URL,
            api_key=_get(env, "MWE_LLM_API_KEY") or _get(env, "GROQ_API_KEY") or None,
            temperature=temperature,
            timeout_s=timeout_s,
            max_output_tokens=max_tokens,
            cache_enabled=cache_enabled,
        )

    if provider == "openai_compatible":
        return LLMConfig(
            provider=provider,
            model=_get(env, "MWE_LLM_MODEL"),
            base_url=_get(env, "MWE_LLM_BASE_URL"),
            api_key=_get(env, "MWE_LLM_API_KEY") or None,
            temperature=temperature,
            timeout_s=timeout_s,
            max_output_tokens=max_tokens,
            cache_enabled=cache_enabled,
        )

    if provider == "ollama":
        return LLMConfig(
            provider=provider,
            model=_get(env, "MWE_LLM_MODEL"),
            base_url=(
                _get(env, "MWE_LLM_BASE_URL")
                or _get(env, "OLLAMA_HOST")
                or DEFAULT_OLLAMA_BASE_URL
            ),
            api_key=None,
            temperature=temperature,
            timeout_s=timeout_s,
            max_output_tokens=max_tokens,
            cache_enabled=cache_enabled,
        )

    return LLMConfig(
        provider="mock" if provider in {"", "mock"} else provider,
        model=_get(env, "MWE_LLM_MODEL", "mock") or "mock",
        base_url=_get(env, "MWE_LLM_BASE_URL"),
        api_key=_get(env, "MWE_LLM_API_KEY") or None,
        temperature=temperature,
        timeout_s=timeout_s,
        max_output_tokens=max_tokens,
        cache_enabled=cache_enabled,
    )
