"""LLM provider harness for Ming World Engine.

LLM is never the world judge. This package only generates text/JSON drafts and
must not mutate world state. Groq is the default preset, but remote calls still
require an API key and explicit user action.
"""

from .config import LLMConfig, load_llm_config
from .mock_client import DisabledLLMClient, MockLLMClient
from .openai_compatible import OpenAICompatibleClient
from .ollama_client import OllamaClient
from .provider import LLMClient, LLMMessage, LLMResponse


def create_llm_client(config: LLMConfig) -> LLMClient:
    """Create a provider client without performing network calls."""

    if config.provider == "mock":
        return MockLLMClient(model=config.model or "mock")
    if config.provider == "groq":
        if not config.api_key:
            return DisabledLLMClient("groq", config.model, "GROQ_API_KEY missing")
        return OpenAICompatibleClient(
            provider_name="groq",
            model=config.model,
            base_url=config.base_url,
            api_key=config.api_key,
            timeout_s=config.timeout_s,
        )
    if config.provider == "openai_compatible":
        if not (config.base_url and config.model):
            return DisabledLLMClient(
                "openai_compatible",
                config.model,
                "MWE_LLM_BASE_URL and MWE_LLM_MODEL required",
            )
        return OpenAICompatibleClient(
            provider_name="openai_compatible",
            model=config.model,
            base_url=config.base_url,
            api_key=config.api_key,
            timeout_s=config.timeout_s,
        )
    if config.provider == "ollama":
        if not (config.base_url and config.model):
            return DisabledLLMClient("ollama", config.model, "MWE_LLM_MODEL required")
        return OllamaClient(model=config.model, base_url=config.base_url, timeout_s=config.timeout_s)
    return DisabledLLMClient(config.provider, config.model, "unknown provider")


__all__ = [
    "DisabledLLMClient",
    "LLMClient",
    "LLMConfig",
    "LLMMessage",
    "LLMResponse",
    "MockLLMClient",
    "OpenAICompatibleClient",
    "OllamaClient",
    "create_llm_client",
    "load_llm_config",
]
