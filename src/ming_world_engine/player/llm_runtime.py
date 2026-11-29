"""Session-only LLM runtime state for the formal Player host.

This module deliberately has no Streamlit dependency and never writes runtime
configuration into ``PlayerSession`` or the canonical world.  The public
projection is an explicit allowlist; provider secrets and raw provider data
remain reachable only through the private, in-memory runtime object.
"""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Callable, Mapping
from copy import deepcopy
from dataclasses import dataclass, field
import re
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from ming_world_engine.llm import LLMClient, LLMConfig, create_llm_client
from ming_world_engine.llm.text_utils import strip_reasoning_blocks


PLAYER_RUNTIME_SCHEMA = {"name": "mwe.player_runtime", "version": 1}
PLAYER_HOST_EVENT_SCHEMA = {"name": "mwe.player_host_event", "version": 1}
PLAYER_HOST_EVENT_RESULT_SCHEMA = {
    "name": "mwe.player_host_event_result",
    "version": 1,
}

DEFAULT_RUNTIME_TIMEOUT_S = 180
MIN_RUNTIME_TIMEOUT_S = 10
MAX_RUNTIME_TIMEOUT_S = 600
DEFAULT_RUNTIME_NONCE_LIMIT = 128
DEFAULT_OPPONENT_SUMMARY_LIMIT = 16
MAX_PUBLIC_MESSAGE_CHARS = 320
MAX_PUBLIC_ADVISOR_CHARS = 2_400
MAX_PUBLIC_CAMPAIGN_CHARS = 1_200

RUNTIME_PROVIDERS = frozenset({"deterministic", "openai_compatible"})
OPPONENT_MODES = frozenset({"deterministic", "llm"})
ADVISOR_MODES = frozenset({"off", "llm"})
CAMPAIGN_ASSISTANT_MODES = frozenset({"human", "llm_advice"})
OPPONENT_ACTIONS = frozenset({"move", "attack", "resupply", "recruit", "hold"})

_SETTINGS_FIELDS = frozenset(
    {
        "provider",
        "base_url",
        "model",
        "api_key",
        "timeout_s",
        "opponent_mode",
        "advisor_mode",
        "campaign_assistant",
    }
)
_MODEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/+-]{0,159}$")
_AUTHORIZATION_RE = re.compile(
    r"(?i)\b(?:authorization|proxy-authorization)\s*[:=]\s*[^\s,;]+"
)
_BEARER_RE = re.compile(r"(?i)\bbearer\s+[^\s,;]+")
_GENERIC_SECRET_RE = re.compile(
    r"(?i)\b(?:sk|api[_-]?key|token)[_-][A-Za-z0-9._-]{8,}"
)
_URL_RE = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE)


class RuntimeConfigurationError(ValueError):
    """A fixed-code configuration validation failure.

    The exception message is intentionally stable and contains no inbound
    values, so a host may classify it without echoing a secret-bearing payload.
    """

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.public_message = message


@dataclass(frozen=True, slots=True)
class RuntimeSettings:
    """Validated settings ready to become a private runtime configuration."""

    provider: str
    base_url: str
    model: str
    api_key: str | None = field(repr=False)
    timeout_s: int
    opponent_mode: str
    advisor_mode: str
    campaign_assistant: str


@dataclass(frozen=True, slots=True)
class RuntimeNonceRecord:
    """Bounded replay record containing only a fingerprint and public outcome."""

    fingerprint: str
    accepted: bool
    error_code: str | None
    message: str


@dataclass(slots=True)
class PlayerLLMRuntimeSession:
    """Private, process-memory-only state for one formal Player session."""

    provider: str = "deterministic"
    base_url: str = ""
    model: str = ""
    api_key: str | None = field(default=None, repr=False)
    timeout_s: int = DEFAULT_RUNTIME_TIMEOUT_S
    opponent_mode: str = "deterministic"
    advisor_mode: str = "off"
    campaign_assistant: str = "human"
    configured: bool = False
    connected: bool = False
    status: str = "offline"
    message: str = "确定性离线模式"
    advisor_answer: str = ""
    campaign_advice: str = ""
    config: LLMConfig | None = field(default=None, repr=False)
    client: LLMClient | None = field(default=None, repr=False)
    processed_nonces: OrderedDict[str, RuntimeNonceRecord] = field(
        default_factory=OrderedDict,
        repr=False,
    )
    nonce_limit: int = DEFAULT_RUNTIME_NONCE_LIMIT
    opponent_summary_limit: int = DEFAULT_OPPONENT_SUMMARY_LIMIT
    _opponent_result_summaries: list[dict[str, Any]] = field(
        default_factory=list,
        repr=False,
    )

    def __post_init__(self) -> None:
        if isinstance(self.nonce_limit, bool) or self.nonce_limit < 1:
            raise ValueError("nonce_limit must be >= 1")
        if (
            isinstance(self.opponent_summary_limit, bool)
            or self.opponent_summary_limit < 1
        ):
            raise ValueError("opponent_summary_limit must be >= 1")

    def nonce_record(self, nonce: str) -> RuntimeNonceRecord | None:
        """Return a replay record without changing its bounded insertion order."""

        return self.processed_nonces.get(nonce)

    def remember_nonce(
        self,
        nonce: str,
        *,
        fingerprint: str,
        accepted: bool,
        error_code: str | None,
        message: str,
    ) -> None:
        """Remember one processed host event without retaining its payload."""

        self.processed_nonces[nonce] = RuntimeNonceRecord(
            fingerprint=fingerprint,
            accepted=accepted,
            error_code=error_code,
            message=sanitize_public_text(
                message,
                secrets=(self.api_key,),
                limit=MAX_PUBLIC_MESSAGE_CHARS,
            ),
        )
        self.processed_nonces.move_to_end(nonce)
        while len(self.processed_nonces) > self.nonce_limit:
            self.processed_nonces.popitem(last=False)

    def set_advisor_answer(self, value: Any) -> None:
        """Publish only a bounded, reasoning-stripped advisor answer."""

        self.advisor_answer = sanitize_public_text(
            value,
            secrets=(self.api_key,),
            limit=MAX_PUBLIC_ADVISOR_CHARS,
        )

    def set_campaign_advice(self, value: Any) -> None:
        """Publish only bounded campaign advice, never a raw provider envelope."""

        self.campaign_advice = sanitize_public_text(
            value,
            secrets=(self.api_key,),
            limit=MAX_PUBLIC_CAMPAIGN_CHARS,
        )

    def publish_opponent_summary(
        self,
        summary: Mapping[str, Any] | str | None = None,
        *,
        action: str | None = None,
        fallback: bool | None = None,
        message: str | None = None,
    ) -> None:
        """Store a bounded, public-safe opponent result for the C3 month hook.

        The public runtime contract has no extra opponent field.  The latest
        summary is therefore reflected through the existing public ``message``
        field while a small private history remains available for host wiring.
        """

        if isinstance(summary, Mapping):
            action = str(summary.get("action", action or "")).strip().lower()
            fallback = bool(summary.get("fallback", fallback or False))
            message = str(summary.get("message", message or ""))
        elif isinstance(summary, str):
            message = summary

        clean_action = str(action or "").strip().lower()
        if clean_action not in OPPONENT_ACTIONS:
            clean_action = "hold"
        clean_fallback = bool(fallback)
        clean_message = sanitize_public_text(
            message or "",
            secrets=(self.api_key,),
            limit=MAX_PUBLIC_MESSAGE_CHARS,
        )
        if not clean_message:
            clean_message = (
                f"本月后金：{clean_action}（确定性回退）"
                if clean_fallback
                else f"本月后金：{clean_action}"
            )
        row = {
            "action": clean_action,
            "fallback": clean_fallback,
            "message": clean_message,
        }
        self._opponent_result_summaries.append(row)
        if len(self._opponent_result_summaries) > self.opponent_summary_limit:
            del self._opponent_result_summaries[
                : len(self._opponent_result_summaries) - self.opponent_summary_limit
            ]
        self.message = clean_message
        if self.connected:
            self.status = "warning" if clean_fallback else "ready"

    @property
    def last_opponent_result_summary(self) -> dict[str, Any] | None:
        """Return a detached public-safe copy of the latest opponent summary."""

        if not self._opponent_result_summaries:
            return None
        return deepcopy(self._opponent_result_summaries[-1])

    @property
    def opponent_result_summaries(self) -> tuple[dict[str, Any], ...]:
        """Return detached bounded summaries for optional host diagnostics."""

        return tuple(deepcopy(self._opponent_result_summaries))


# Short alias used by integration code and tests.
PlayerLLMRuntime = PlayerLLMRuntimeSession


def create_player_llm_runtime_session(
    *,
    nonce_limit: int = DEFAULT_RUNTIME_NONCE_LIMIT,
    opponent_summary_limit: int = DEFAULT_OPPONENT_SUMMARY_LIMIT,
) -> PlayerLLMRuntimeSession:
    """Create the deterministic, offline runtime used by default Player apps."""

    return PlayerLLMRuntimeSession(
        nonce_limit=nonce_limit,
        opponent_summary_limit=opponent_summary_limit,
    )


def create_player_llm_runtime(
    *,
    nonce_limit: int = DEFAULT_RUNTIME_NONCE_LIMIT,
    opponent_summary_limit: int = DEFAULT_OPPONENT_SUMMARY_LIMIT,
) -> PlayerLLMRuntimeSession:
    """Compatibility alias for :func:`create_player_llm_runtime_session`."""

    return create_player_llm_runtime_session(
        nonce_limit=nonce_limit,
        opponent_summary_limit=opponent_summary_limit,
    )


def normalize_public_base_url(value: Any) -> str:
    """Return scheme + host + path, dropping userinfo/query/fragment.

    Only HTTP(S) OpenAI-compatible endpoints are accepted.  The normalized
    value is safe to echo in the UI, though playtest evidence must omit it.
    """

    if not isinstance(value, str):
        raise RuntimeConfigurationError(
            "invalid_base_url",
            "Base URL 必须是 HTTP(S) 地址。",
        )
    raw = value.strip()
    if not raw or len(raw) > 2_048 or any(char.isspace() for char in raw):
        raise RuntimeConfigurationError(
            "invalid_base_url",
            "Base URL 必须是 HTTP(S) 地址。",
        )
    if "\\" in raw:
        raise RuntimeConfigurationError(
            "invalid_base_url",
            "Base URL 必须是 HTTP(S) 地址。",
        )
    try:
        parsed = urlsplit(raw)
        scheme = parsed.scheme.lower()
        hostname = parsed.hostname
        port = parsed.port
    except (TypeError, ValueError):
        raise RuntimeConfigurationError(
            "invalid_base_url",
            "Base URL 必须是 HTTP(S) 地址。",
        ) from None
    if scheme not in {"http", "https"} or not hostname:
        raise RuntimeConfigurationError(
            "invalid_base_url",
            "Base URL 必须是 HTTP(S) 地址。",
        )

    if any(char.isspace() for char in hostname):
        raise RuntimeConfigurationError(
            "invalid_base_url",
            "Base URL 必须是 HTTP(S) 地址。",
        )

    clean_host = hostname.lower()
    if ":" in clean_host and not clean_host.startswith("["):
        clean_host = f"[{clean_host}]"
    netloc = clean_host if port is None else f"{clean_host}:{port}"
    path = parsed.path.rstrip("/")
    return urlunsplit((scheme, netloc, path, "", ""))


def _normalized_public_url_in_text(match: re.Match[str]) -> str:
    candidate = match.group(0).rstrip(".,;，。；)")
    suffix = match.group(0)[len(candidate) :]
    try:
        return normalize_public_base_url(candidate) + suffix
    except RuntimeConfigurationError:
        return "[地址已隐藏]" + suffix


def sanitize_public_text(
    value: Any,
    *,
    secrets: tuple[str | None, ...] = (),
    limit: int = MAX_PUBLIC_MESSAGE_CHARS,
) -> str:
    """Bound provider text and remove common secret-bearing material."""

    text = strip_reasoning_blocks(str(value or ""))
    text = "".join(
        char for char in text if char in {"\n", "\t"} or ord(char) >= 32
    )
    for secret in secrets:
        if secret:
            text = text.replace(secret, "[密钥已隐藏]")
    text = _AUTHORIZATION_RE.sub("Authorization: [密钥已隐藏]", text)
    text = _BEARER_RE.sub("Bearer [密钥已隐藏]", text)
    text = _GENERIC_SECRET_RE.sub("[密钥已隐藏]", text)
    text = _URL_RE.sub(_normalized_public_url_in_text, text)
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    if limit < 1:
        return ""
    if len(text) > limit:
        text = text[: limit - 1].rstrip() + "…"
    return text


def _required_string(payload: Mapping[str, Any], key: str) -> str:
    value = payload.get(key)
    if not isinstance(value, str):
        raise RuntimeConfigurationError(
            "invalid_llm_config",
            "AI 设置字段或类型无效。",
        )
    clean = value.strip()
    if len(clean) > 2_048 or any(ord(char) < 32 for char in clean):
        raise RuntimeConfigurationError(
            "invalid_llm_config",
            "AI 设置字段或类型无效。",
        )
    return clean


def validate_runtime_settings(
    payload: Mapping[str, Any],
    runtime: PlayerLLMRuntimeSession,
) -> RuntimeSettings:
    """Validate an exact settings payload and apply blank-key preservation."""

    if not isinstance(payload, Mapping) or any(
        not isinstance(key, str) for key in payload
    ):
        raise RuntimeConfigurationError(
            "invalid_llm_config",
            "AI 设置字段或类型无效。",
        )
    if set(payload) != _SETTINGS_FIELDS:
        raise RuntimeConfigurationError(
            "invalid_llm_config",
            "AI 设置字段或类型无效。",
        )

    provider = _required_string(payload, "provider")
    opponent_mode = _required_string(payload, "opponent_mode")
    advisor_mode = _required_string(payload, "advisor_mode")
    campaign_assistant = _required_string(payload, "campaign_assistant")
    if any(
        payload[name] != clean
        for name, clean in (
            ("provider", provider),
            ("opponent_mode", opponent_mode),
            ("advisor_mode", advisor_mode),
            ("campaign_assistant", campaign_assistant),
        )
    ):
        raise RuntimeConfigurationError(
            "invalid_llm_config",
            "AI 运行模式无效。",
        )
    base_url_input = _required_string(payload, "base_url")
    model = _required_string(payload, "model")
    inbound_key = _required_string(payload, "api_key")
    raw_timeout = payload.get("timeout_s")
    if (
        isinstance(raw_timeout, bool)
        or not isinstance(raw_timeout, (int, float))
        or not float(raw_timeout).is_integer()
    ):
        raise RuntimeConfigurationError(
            "invalid_llm_config",
            "连接超时必须是 10 至 600 秒的整数。",
        )
    timeout_s = int(raw_timeout)
    if timeout_s < MIN_RUNTIME_TIMEOUT_S or timeout_s > MAX_RUNTIME_TIMEOUT_S:
        raise RuntimeConfigurationError(
            "invalid_llm_config",
            "连接超时必须是 10 至 600 秒的整数。",
        )
    if provider not in RUNTIME_PROVIDERS:
        raise RuntimeConfigurationError(
            "invalid_llm_config",
            "当前只支持确定性模式或 OpenAI-compatible provider。",
        )
    if (
        opponent_mode not in OPPONENT_MODES
        or advisor_mode not in ADVISOR_MODES
        or campaign_assistant not in CAMPAIGN_ASSISTANT_MODES
    ):
        raise RuntimeConfigurationError(
            "invalid_llm_config",
            "AI 运行模式无效。",
        )
    if len(inbound_key) > 4_096:
        raise RuntimeConfigurationError(
            "invalid_llm_config",
            "API key 输入无效。",
        )

    if provider == "deterministic":
        return RuntimeSettings(
            provider="deterministic",
            base_url="",
            model="",
            api_key=None,
            timeout_s=timeout_s,
            opponent_mode="deterministic",
            advisor_mode="off",
            campaign_assistant="human",
        )

    base_url = normalize_public_base_url(base_url_input)
    if not model or not _MODEL_RE.fullmatch(model):
        raise RuntimeConfigurationError(
            "invalid_llm_config",
            "模型名不能为空，且只能使用常见模型标识字符。",
        )
    same_target = (
        runtime.provider == "openai_compatible"
        and runtime.base_url == base_url
        and runtime.model == model
    )
    api_key = inbound_key or (runtime.api_key if same_target else None)
    protected_secrets = tuple(
        secret for secret in (inbound_key, runtime.api_key) if secret
    )
    if any(secret in base_url or secret in model for secret in protected_secrets):
        raise RuntimeConfigurationError(
            "invalid_llm_config",
            "API key 不能出现在公开设置字段中。",
        )
    return RuntimeSettings(
        provider=provider,
        base_url=base_url,
        model=model,
        api_key=api_key,
        timeout_s=timeout_s,
        opponent_mode=opponent_mode,
        advisor_mode=advisor_mode,
        campaign_assistant=campaign_assistant,
    )


def apply_runtime_settings(
    runtime: PlayerLLMRuntimeSession,
    payload: Mapping[str, Any],
    *,
    client_factory: Callable[[LLMConfig], LLMClient] | None = None,
) -> RuntimeSettings:
    """Atomically apply validated settings without performing a network call."""

    settings = validate_runtime_settings(payload, runtime)
    if settings.provider == "deterministic":
        clear_runtime_settings(runtime)
        runtime.timeout_s = settings.timeout_s
        return settings

    config = LLMConfig(
        provider="openai_compatible",
        model=settings.model,
        base_url=settings.base_url,
        api_key=settings.api_key,
        temperature=0.4,
        timeout_s=float(settings.timeout_s),
        max_output_tokens=1_200,
        cache_enabled=False,
    )
    factory = client_factory or create_llm_client
    try:
        client = factory(config)
    except Exception:
        raise RuntimeConfigurationError(
            "llm_client_error",
            "无法创建 AI 客户端，请检查设置。",
        ) from None

    runtime.provider = settings.provider
    runtime.base_url = settings.base_url
    runtime.model = settings.model
    runtime.api_key = settings.api_key
    runtime.timeout_s = settings.timeout_s
    runtime.opponent_mode = settings.opponent_mode
    runtime.advisor_mode = settings.advisor_mode
    runtime.campaign_assistant = settings.campaign_assistant
    runtime.config = config
    runtime.client = client
    runtime.configured = True
    runtime.connected = False
    runtime.status = "configured"
    runtime.message = "AI 设置已保存，尚未测试连接。"
    runtime.advisor_answer = ""
    runtime.campaign_advice = ""
    runtime._opponent_result_summaries.clear()
    return settings


def clear_runtime_settings(runtime: PlayerLLMRuntimeSession) -> None:
    """Wipe provider secret/client/advice while retaining nonce replay safety."""

    runtime.provider = "deterministic"
    runtime.base_url = ""
    runtime.model = ""
    runtime.api_key = None
    runtime.timeout_s = DEFAULT_RUNTIME_TIMEOUT_S
    runtime.opponent_mode = "deterministic"
    runtime.advisor_mode = "off"
    runtime.campaign_assistant = "human"
    runtime.configured = False
    runtime.connected = False
    runtime.status = "offline"
    runtime.message = "确定性离线模式"
    runtime.advisor_answer = ""
    runtime.campaign_advice = ""
    runtime.config = None
    runtime.client = None
    runtime._opponent_result_summaries.clear()


def reset_runtime_game_outputs(runtime: PlayerLLMRuntimeSession) -> None:
    """Clear advice tied to an old game while preserving session settings."""

    runtime.advisor_answer = ""
    runtime.campaign_advice = ""
    runtime._opponent_result_summaries.clear()
    if runtime.connected:
        runtime.status = "ready"
        runtime.message = "连接已就绪。"
    elif runtime.configured:
        runtime.status = "configured"
        runtime.message = "AI 设置已保存，尚未测试连接。"
    else:
        runtime.status = "offline"
        runtime.message = "确定性离线模式"


def build_player_runtime_state_v1(
    runtime: PlayerLLMRuntimeSession,
) -> dict[str, Any]:
    """Build the exact UI-compatible public runtime allowlist."""

    secrets = (runtime.api_key,)
    public_model = sanitize_public_text(runtime.model, secrets=secrets, limit=160)
    try:
        public_base_url = (
            normalize_public_base_url(runtime.base_url) if runtime.base_url else ""
        )
    except RuntimeConfigurationError:
        public_base_url = ""
    if runtime.api_key and runtime.api_key in public_base_url:
        public_base_url = ""
    return {
        "schema": dict(PLAYER_RUNTIME_SCHEMA),
        "llm": {
            "provider": runtime.provider,
            "configured": bool(runtime.configured),
            "connected": bool(runtime.connected),
            "status": sanitize_public_text(runtime.status, secrets=secrets, limit=32),
            "base_url": public_base_url,
            "model": public_model,
            "timeout_s": int(runtime.timeout_s),
            "opponent_mode": runtime.opponent_mode,
            "advisor_mode": runtime.advisor_mode,
            "campaign_assistant": runtime.campaign_assistant,
            "message": sanitize_public_text(
                runtime.message,
                secrets=secrets,
                limit=MAX_PUBLIC_MESSAGE_CHARS,
            ),
            "advisor_answer": sanitize_public_text(
                runtime.advisor_answer,
                secrets=secrets,
                limit=MAX_PUBLIC_ADVISOR_CHARS,
            ),
            "campaign_advice": sanitize_public_text(
                runtime.campaign_advice,
                secrets=secrets,
                limit=MAX_PUBLIC_CAMPAIGN_CHARS,
            ),
        },
    }


def build_public_runtime_state(
    runtime: PlayerLLMRuntimeSession,
) -> dict[str, Any]:
    """Compatibility alias for the V1 public runtime builder."""

    return build_player_runtime_state_v1(runtime)


__all__ = [
    "ADVISOR_MODES",
    "CAMPAIGN_ASSISTANT_MODES",
    "DEFAULT_RUNTIME_NONCE_LIMIT",
    "DEFAULT_RUNTIME_TIMEOUT_S",
    "MAX_PUBLIC_ADVISOR_CHARS",
    "MAX_PUBLIC_CAMPAIGN_CHARS",
    "MAX_PUBLIC_MESSAGE_CHARS",
    "OPPONENT_ACTIONS",
    "OPPONENT_MODES",
    "RUNTIME_PROVIDERS",
    "PLAYER_HOST_EVENT_RESULT_SCHEMA",
    "PLAYER_HOST_EVENT_SCHEMA",
    "PLAYER_RUNTIME_SCHEMA",
    "PlayerLLMRuntime",
    "PlayerLLMRuntimeSession",
    "RuntimeConfigurationError",
    "RuntimeNonceRecord",
    "RuntimeSettings",
    "apply_runtime_settings",
    "build_player_runtime_state_v1",
    "build_public_runtime_state",
    "clear_runtime_settings",
    "create_player_llm_runtime",
    "create_player_llm_runtime_session",
    "normalize_public_base_url",
    "reset_runtime_game_outputs",
    "sanitize_public_text",
    "validate_runtime_settings",
]
