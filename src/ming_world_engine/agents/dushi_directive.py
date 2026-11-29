"""Bounded emperor-to-Dushi directive judgment.

This adapter classifies one canonical player argument.  It never receives or
mutates the world, never executes a military intent, and never owns the
borrowed Player LLM client.  The PlayerDelegation Host remains responsible for
candidate-world doctrine and structured-memory writes.
"""

from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass
from inspect import getattr_static
from math import isfinite
import json
from typing import Any

from ming_world_engine.agents.deliberation_text_safety import (
    DeliberationTextSafetyError,
    canonicalize_deliberation_argument,
    contains_endpoint_or_secret_shape,
    normalize_deliberation_text,
    sanitize_deliberation_metadata,
)
from ming_world_engine.llm.provider import LLMClient, LLMMessage


DUSHI_DIRECTIVE_PROMPT_VERSION = "dushi-emperor-directive-v1"
DUSHI_DIRECTIVE_OUTCOMES = ("swayed", "unmoved", "offended")
DUSHI_DOCTRINE_CODES = (
    "defend_frontier",
    "relieve_capital",
    "preserve_force",
    "prioritize_supply",
    "seek_battle",
    "insufficient_evidence",
)
DUSHI_DIRECTIVE_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "outcome": {"type": "string", "enum": list(DUSHI_DIRECTIVE_OUTCOMES)},
        "doctrine_code": {"type": "string", "enum": list(DUSHI_DOCTRINE_CODES)},
        "public_reason": {
            "type": "string",
            "minLength": 12,
            "maxLength": 180,
        },
    },
    "required": ["outcome", "doctrine_code", "public_reason"],
    "additionalProperties": False,
}

MAX_DUSHI_DIRECTIVE_CONTEXT_CHARS = 6_000
MAX_DUSHI_DIRECTIVE_TOKENS = 320
_INVALID_JSON_AFTER_RETRY = "LLM returned invalid JSON after retry"
_SEMANTIC_FALLBACK_REASON = "现有说辞不足以改变督师判断，本次记为保守回应并留待后续观察。"
_TECHNICAL_FAILURE_REASON = "暂时无法取得督师判断，本次谈话未消耗，也未改变任何军令偏好。"


class DushiDirectiveError(ValueError):
    """Stable validation failure for one bounded directive judgment."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = str(code)


@dataclass(frozen=True, slots=True)
class DushiDirectiveJudgment:
    outcome: str
    doctrine_code: str
    public_reason: str


@dataclass(frozen=True, slots=True)
class DushiDirectiveResult:
    """Normalized judgment with explicit talk-consumption semantics."""

    accepted: bool
    judgment: DushiDirectiveJudgment | None
    consume_talk: bool
    fallback: bool
    fallback_reason: str | None
    error_code: str | None
    provider: str
    model: str
    canonical_argument: str | None
    logical_call_made: bool


def _canonical_json(value: Any) -> str:
    try:
        return json.dumps(
            value,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        )
    except (TypeError, ValueError) as exc:
        raise DushiDirectiveError("invalid_context", "context is not canonical JSON") from exc


def _client_metadata(client: LLMClient | None) -> tuple[str, str]:
    if client is None:
        return "unknown", ""
    try:
        provider = getattr_static(client, "provider_name", "unknown")
    except Exception:
        provider = "unknown"
    try:
        model = getattr_static(client, "model", "")
    except Exception:
        model = ""
    return (
        sanitize_deliberation_metadata(provider, default="unknown", max_chars=128),
        sanitize_deliberation_metadata(model, default="", max_chars=256),
    )


def _public_reason(value: object) -> str:
    if type(value) is not str:
        raise DushiDirectiveError("invalid_semantic_response", "public_reason must be a string")
    try:
        normalized = normalize_deliberation_text(value)
    except DeliberationTextSafetyError as exc:
        raise DushiDirectiveError("invalid_semantic_response", "public_reason is unsafe") from exc
    if value != value.strip() or normalized != normalized.strip():
        raise DushiDirectiveError("invalid_semantic_response", "public_reason must be trimmed")
    if not 12 <= len(normalized) <= 180:
        raise DushiDirectiveError("invalid_semantic_response", "public_reason length is invalid")
    if (
        len(normalized.splitlines()) != 1
        or any(marker in normalized for marker in ("\r", "\n", "\u2028", "\u2029"))
    ):
        raise DushiDirectiveError("invalid_semantic_response", "public_reason must be one paragraph")
    if contains_endpoint_or_secret_shape(normalized):
        raise DushiDirectiveError("invalid_semantic_response", "public_reason contains unsafe metadata")
    return normalized


def parse_dushi_directive_judgment(value: object) -> DushiDirectiveJudgment:
    """Parse the exact three-field directive contract."""

    if type(value) is not dict or any(type(key) is not str for key in value):
        raise DushiDirectiveError("invalid_semantic_response", "judgment must be an object")
    if set(value) != {"outcome", "doctrine_code", "public_reason"}:
        raise DushiDirectiveError("invalid_semantic_response", "judgment fields differ")
    outcome = value.get("outcome")
    doctrine = value.get("doctrine_code")
    if type(outcome) is not str or outcome not in DUSHI_DIRECTIVE_OUTCOMES:
        raise DushiDirectiveError("invalid_semantic_response", "outcome is invalid")
    if type(doctrine) is not str or doctrine not in DUSHI_DOCTRINE_CODES:
        raise DushiDirectiveError("invalid_semantic_response", "doctrine_code is invalid")
    return DushiDirectiveJudgment(
        outcome=outcome,
        doctrine_code=doctrine,
        public_reason=_public_reason(value.get("public_reason")),
    )


def fallback_dushi_directive_judgment() -> DushiDirectiveJudgment:
    return DushiDirectiveJudgment(
        outcome="unmoved",
        doctrine_code="insufficient_evidence",
        public_reason=_SEMANTIC_FALLBACK_REASON,
    )


def _context_payload(context: Mapping[str, Any]) -> dict[str, Any]:
    if not isinstance(context, Mapping) or any(type(key) is not str for key in context):
        raise DushiDirectiveError("invalid_context", "context must be an object")
    encoded = _canonical_json(dict(context))
    if len(encoded) > MAX_DUSHI_DIRECTIVE_CONTEXT_CHARS:
        raise DushiDirectiveError("context_too_large", "directive context exceeds the bound")
    if contains_endpoint_or_secret_shape(encoded):
        raise DushiDirectiveError("unsafe_context", "directive context contains unsafe metadata")
    return json.loads(encoded)


def build_dushi_directive_messages(
    *,
    context: Mapping[str, Any],
    canonical_argument: str,
) -> list[LLMMessage]:
    """Build deterministic messages without world or executable action fields."""

    payload = {
        "prompt_version": DUSHI_DIRECTIVE_PROMPT_VERSION,
        "response_schema": DUSHI_DIRECTIVE_JSON_SCHEMA,
        "context": _context_payload(context),
        "emperor_argument": canonical_argument,
    }
    system = (
        "You only classify how one emperor statement changes a bounded military "
        "doctrine preference. You do not issue, approve, or execute an army order. "
        "Return exactly one JSON object matching response_schema. Do not reveal "
        "reasoning, hidden facts, provider metadata, endpoints, or credentials."
    )
    user = "Classify this bounded conversation turn.\n" + _canonical_json(payload)
    return [LLMMessage(role="system", content=system), LLMMessage(role="user", content=user)]


def _temperature(value: float) -> float:
    parsed = float(value)
    if not isfinite(parsed):
        raise DushiDirectiveError("invalid_temperature", "temperature must be finite")
    return max(0.0, min(parsed, 0.2))


def _max_tokens(value: int) -> int:
    if type(value) is not int or value < 1:
        raise DushiDirectiveError("invalid_max_tokens", "max_tokens must be positive")
    return min(value, MAX_DUSHI_DIRECTIVE_TOKENS)


def _technical_result(
    client: LLMClient | None,
    *,
    error_code: str,
    canonical_argument: str | None,
    logical_call_made: bool,
) -> DushiDirectiveResult:
    provider, model = _client_metadata(client)
    return DushiDirectiveResult(
        accepted=False,
        judgment=None,
        consume_talk=False,
        fallback=False,
        fallback_reason=None,
        error_code=error_code,
        provider=provider,
        model=model,
        canonical_argument=canonical_argument,
        logical_call_made=logical_call_made,
    )


def _semantic_result(
    client: LLMClient,
    *,
    reason: str,
    canonical_argument: str,
) -> DushiDirectiveResult:
    provider, model = _client_metadata(client)
    return DushiDirectiveResult(
        accepted=False,
        judgment=fallback_dushi_directive_judgment(),
        consume_talk=True,
        fallback=True,
        fallback_reason=reason,
        error_code=None,
        provider=provider,
        model=model,
        canonical_argument=canonical_argument,
        logical_call_made=True,
    )


def judge_dushi_directive(
    *,
    client: LLMClient,
    context: Mapping[str, Any],
    player_argument: object,
    temperature: float = 0.2,
    max_tokens: int = MAX_DUSHI_DIRECTIVE_TOKENS,
) -> DushiDirectiveResult:
    """Perform one logical judgment call with deterministic failure semantics."""

    try:
        canonical_argument = canonicalize_deliberation_argument(player_argument)
        messages = build_dushi_directive_messages(
            context=context,
            canonical_argument=canonical_argument,
        )
        bounded_temperature = _temperature(temperature)
        bounded_tokens = _max_tokens(max_tokens)
    except (DeliberationTextSafetyError, DushiDirectiveError) as exc:
        code = getattr(exc, "code", "invalid_directive_input")
        return _technical_result(
            client,
            error_code=str(code),
            canonical_argument=None,
            logical_call_made=False,
        )

    try:
        data, response = client.generate_json(
            messages,
            schema=deepcopy(DUSHI_DIRECTIVE_JSON_SCHEMA),
            temperature=bounded_temperature,
            max_tokens=bounded_tokens,
        )
    except Exception:
        return _technical_result(
            client,
            error_code="llm_provider_error",
            canonical_argument=canonical_argument,
            logical_call_made=True,
        )
    response_error = getattr(response, "error", None)
    if isinstance(response_error, str) and response_error and response_error != _INVALID_JSON_AFTER_RETRY:
        return _technical_result(
            client,
            error_code="llm_provider_error",
            canonical_argument=canonical_argument,
            logical_call_made=True,
        )
    if data is None:
        return _semantic_result(
            client,
            reason="malformed_json",
            canonical_argument=canonical_argument,
        )
    try:
        judgment = parse_dushi_directive_judgment(data)
    except DushiDirectiveError as exc:
        return _semantic_result(
            client,
            reason=exc.code,
            canonical_argument=canonical_argument,
        )
    provider, model = _client_metadata(client)
    return DushiDirectiveResult(
        accepted=True,
        judgment=judgment,
        consume_talk=True,
        fallback=False,
        fallback_reason=None,
        error_code=None,
        provider=provider,
        model=model,
        canonical_argument=canonical_argument,
        logical_call_made=True,
    )


def judge_dushi_directive_with_runtime(
    runtime: Any,
    *,
    context: Mapping[str, Any],
    player_argument: object,
    temperature: float = 0.2,
    max_tokens: int = MAX_DUSHI_DIRECTIVE_TOKENS,
) -> DushiDirectiveResult:
    """Borrow one runtime client; this function never creates or closes it."""

    from ming_world_engine.player.llm_runtime import PlayerLLMRuntimeSession

    if type(runtime) is not PlayerLLMRuntimeSession:
        raise TypeError("runtime must be a PlayerLLMRuntimeSession")
    client = runtime.client
    if (
        runtime.provider != "openai_compatible"
        or not runtime.connected
        or client is None
    ):
        return _technical_result(
            None,
            error_code="delegation_llm_unavailable",
            canonical_argument=None,
            logical_call_made=False,
        )
    return judge_dushi_directive(
        client=client,
        context=context,
        player_argument=player_argument,
        temperature=temperature,
        max_tokens=max_tokens,
    )


def technical_failure_public_reason() -> str:
    """Stable Host-facing copy; no provider diagnostics are exposed."""

    return _TECHNICAL_FAILURE_REASON


__all__ = [
    "DUSHI_DIRECTIVE_JSON_SCHEMA",
    "DUSHI_DIRECTIVE_OUTCOMES",
    "DUSHI_DIRECTIVE_PROMPT_VERSION",
    "DUSHI_DOCTRINE_CODES",
    "DushiDirectiveError",
    "DushiDirectiveJudgment",
    "DushiDirectiveResult",
    "build_dushi_directive_messages",
    "fallback_dushi_directive_judgment",
    "judge_dushi_directive",
    "judge_dushi_directive_with_runtime",
    "parse_dushi_directive_judgment",
    "technical_failure_public_reason",
]
