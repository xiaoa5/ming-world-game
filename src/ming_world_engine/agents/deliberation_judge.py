"""Bounded LLM judgment adapters for Ming central and local deliberation.

The provider may classify one argument, but it never receives a mutable world
reference and never applies state.  Parsed judgments enter the existing
deterministic runtime on a detached candidate; judgment application and the two
structured memory writes commit atomically only after every step succeeds.
"""

from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass
from hashlib import sha256
from inspect import getattr_static
from math import isfinite
import re
from typing import Any

from ming_world_engine.agents.blind_tokens import (
    assert_no_forbidden_decision_tokens,
)
from ming_world_engine.agents.deliberation_context import (
    DeliberationContextError,
    build_central_deliberation_context,
    build_local_deliberation_context,
    build_policy_deliberation_context,
)
from ming_world_engine.agents.deliberation_text_safety import (
    DeliberationTextSafetyError,
    canonicalize_deliberation_argument,
    contains_endpoint_or_secret_shape,
    normalize_deliberation_text,
    sanitize_deliberation_metadata,
)
from ming_world_engine.agents.deliberation_prompts import (
    build_deliberation_llm_messages,
    concern_codes_for_scope,
    deliberation_judgment_json_schema,
)
from ming_world_engine.agents.dialogue_memory import record_scoped_note
from ming_world_engine.bureau.model import (
    DeliberationPhase,
    JudgmentOutcome,
)
from ming_world_engine.config import feature_enabled
from ming_world_engine.deliberation.central_authorization import (
    ACTIVE_CENTRAL_KEY,
    CENTRAL_SEAT_TO_OFFICE,
    CentralAuthorizationError,
    get_policy_central_council_profile,
    resolve_central_seats,
    validate_active_central_record,
    validate_central_world_state,
)
from ming_world_engine.deliberation.action_governance import (
    get_local_assistance_spec,
)
from ming_world_engine.deliberation.local_cooperation import (
    LOCAL_ASSISTANCE_SCHEMA_VERSION,
    LOCAL_COOPERATION_SPECS,
    LocalCooperationPhase,
    LocalCooperationRejected,
    load_local_cooperation,
    resolve_local_official,
)
from ming_world_engine.deliberation.runtime import (
    ACTIVE_LOCAL_KEY,
    MingDeliberationError,
    apply_local_judgment,
    judge_central_official,
    validate_local_world_state,
)
from ming_world_engine.deliberation.specs import (
    QINGZHANG_PROCEDURE,
    get_central_procedure,
)
from ming_world_engine.llm.provider import LLMClient


_FALLBACK_REASON = "此说尚不足以改变本官判断。"
_PROVIDER_ERROR_REASON = "暂无法取得判断，本次说辞未被应用。"
_PRECONDITION_REASON = "当前状态不允许进行这次判断。"
_BLIND_ERROR_REASON = "说辞未能通过匿名化检查，本次未被应用。"
_DETERMINISTIC_ERROR_REASON = "判断未能进入制度流程，本次没有生效。"
_INVALID_JSON_AFTER_RETRY = "LLM returned invalid JSON after retry"
_FORMAL_LOCAL_TALKS_PER_SESSION = 2

_ALIAS_RE = re.compile(
    r"(?<![A-Za-z0-9])(?:OFF|POLICY|PROCEDURE|ACTION|R|O|P|A|W)\d{2,}(?![A-Za-z0-9])",
    re.IGNORECASE,
)
_ACTION_CLAIM_RE = re.compile(
    r"(?i)(?:批准|表决通过|投票通过|签发|授权|准予|"
    r"(?:我|本官|已经|现已|已|将|应|须|必须|请|马上|立刻)"
    r"\s*(?:予以|立即)?\s*执行|执行(?:完毕|成功|完成|生效)|"
    r"\bapproved?\b|\bexecute(?:d)?\b|\bgrant(?:ed)?\b|\bvote(?:d)?\b|"
    r"\bauthori[sz](?:e|ed|ation)\b)"
)
_REASONING_RE = re.compile(
    r"(?i)(?:```|<\s*/?\s*think\s*>|\bchain[ _-]?of[ _-]?thought\b|"
    r"\banalysis\s*:|\breasoning\s*:|推理过程|思维链)"
)
_MODEL_IDENTITY_RE = re.compile(r"(?i)(?:\bLLM\b|\bAI\b|\bGemma\b|语言模型|人工智能)")


class DeliberationJudgmentParseError(ValueError):
    """A provider response parsed as JSON but violated the exact contract."""


@dataclass(frozen=True, slots=True)
class DeliberationJudgment:
    outcome: JudgmentOutcome
    concern_code: str
    public_reason: str


@dataclass(frozen=True, slots=True)
class DeliberationJudgmentResult:
    accepted: bool
    applied: bool
    judgment: DeliberationJudgment | None
    fallback: bool
    fallback_reason: str | None
    provider: str
    model: str
    public_reason: str
    error_code: str | None


@dataclass(frozen=True, slots=True)
class _JudgmentTarget:
    scope: str
    session_id: str
    seat_id: str
    office_id: str
    holder_id: str
    target_kind: str
    target_core_id: str
    procedure_id: str
    stance: int
    hardened: bool
    talks_used: int
    talks_limit: int


def _client_metadata(client: LLMClient) -> tuple[str, str]:
    try:
        provider_value = getattr_static(client, "provider_name", "unknown")
    except Exception:
        provider_value = "unknown"
    try:
        model_value = getattr_static(client, "model", "")
    except Exception:
        model_value = ""
    return (
        sanitize_deliberation_metadata(
            provider_value,
            default="unknown",
            max_chars=128,
        ),
        sanitize_deliberation_metadata(
            model_value,
            default="",
            max_chars=256,
        ),
    )


def _result_error(
    client: LLMClient,
    *,
    error_code: str,
    public_reason: str,
) -> DeliberationJudgmentResult:
    provider, model = _client_metadata(client)
    return DeliberationJudgmentResult(
        accepted=False,
        applied=False,
        judgment=None,
        fallback=False,
        fallback_reason=None,
        provider=provider,
        model=model,
        public_reason=public_reason,
        error_code=error_code,
    )


def _validate_public_reason(value: object) -> str:
    if type(value) is not str:
        raise DeliberationJudgmentParseError("public_reason must be a string")
    try:
        normalized = normalize_deliberation_text(value)
    except DeliberationTextSafetyError as exc:
        raise DeliberationJudgmentParseError(
            "public_reason contains unsafe Unicode"
        ) from exc
    if value != value.strip() or normalized != normalized.strip():
        raise DeliberationJudgmentParseError("public_reason must be trimmed")
    if not 12 <= len(normalized) <= 180:
        raise DeliberationJudgmentParseError(
            "public_reason must contain 12 to 180 characters"
        )
    if len(normalized.splitlines()) != 1 or any(
        marker in normalized for marker in ("\r", "\n", "\u2028", "\u2029")
    ):
        raise DeliberationJudgmentParseError("public_reason must be one paragraph")
    if contains_endpoint_or_secret_shape(normalized):
        raise DeliberationJudgmentParseError("public_reason contains unsafe metadata")
    if _ALIAS_RE.search(normalized) or "principal" in normalized.casefold():
        raise DeliberationJudgmentParseError("public_reason contains blind aliases")
    if _ACTION_CLAIM_RE.search(normalized):
        raise DeliberationJudgmentParseError(
            "public_reason claims an authoritative action"
        )
    if _REASONING_RE.search(normalized) or _MODEL_IDENTITY_RE.search(normalized):
        raise DeliberationJudgmentParseError(
            "public_reason contains reasoning or model identity"
        )
    try:
        assert_no_forbidden_decision_tokens(normalized)
    except AssertionError as exc:
        raise DeliberationJudgmentParseError(
            "public_reason contains forbidden historical tokens"
        ) from exc
    return normalized


def parse_deliberation_judgment(
    value: object,
    *,
    scope: str,
) -> DeliberationJudgment:
    """Parse an exact, public-safe three-field provider response."""

    if type(value) is not dict or any(type(key) is not str for key in value):
        raise DeliberationJudgmentParseError("judgment response must be an object")
    expected = {"outcome", "concern_code", "public_reason"}
    if set(value) != expected:
        raise DeliberationJudgmentParseError(
            f"judgment response fields differ: {sorted(set(value) ^ expected)!r}"
        )
    outcome_value = value.get("outcome")
    if type(outcome_value) is not str:
        raise DeliberationJudgmentParseError("outcome must be a string")
    try:
        outcome = JudgmentOutcome(outcome_value)
    except ValueError as exc:
        raise DeliberationJudgmentParseError("outcome is not registered") from exc
    concern = value.get("concern_code")
    if type(concern) is not str or concern not in concern_codes_for_scope(scope):
        raise DeliberationJudgmentParseError(
            f"concern_code is not registered for {scope}"
        )
    return DeliberationJudgment(
        outcome=outcome,
        concern_code=concern,
        public_reason=_validate_public_reason(value.get("public_reason")),
    )


def fallback_deliberation_judgment() -> DeliberationJudgment:
    return DeliberationJudgment(
        outcome=JudgmentOutcome.UNMOVED,
        concern_code="insufficient_evidence",
        public_reason=_FALLBACK_REASON,
    )


def _temperature(value: float) -> float:
    parsed = float(value)
    if not isfinite(parsed):
        raise ValueError("temperature must be finite")
    return max(0.0, min(parsed, 0.2))


def _max_tokens(value: int) -> int:
    if type(value) is not int or value < 1:
        raise ValueError("max_tokens must be a positive int")
    return min(value, 320)


def _feature_precondition(world: Mapping[str, Any]) -> str | None:
    try:
        if not feature_enabled(world, "deliberation"):
            return "feature_disabled"
    except (TypeError, ValueError):
        return "invalid_feature_config"
    return None


def _central_target(
    world: Mapping[str, Any], seat_id: str
) -> tuple[_JudgmentTarget | None, str | None]:
    feature_error = _feature_precondition(world)
    if feature_error:
        return None, feature_error
    active = world.get(ACTIVE_CENTRAL_KEY)
    if not isinstance(active, Mapping):
        return None, "no_active_central_session"
    try:
        validate_central_world_state(world)
        state = validate_active_central_record(active)
        live = resolve_central_seats(
            world,
            procedure_id=state.procedure_id,
            procedure_version=state.procedure_version,
        )
    except (CentralAuthorizationError, TypeError, ValueError):
        return None, "invalid_central_session"
    if state.phase is not DeliberationPhase.LOBBYING:
        return None, "central_wrong_phase"
    seat = next((item for item in state.seats if item.seat_id == seat_id), None)
    if seat is None:
        return None, "central_unknown_seat"
    if not seat.present:
        return None, "central_seat_vacant"
    live_roster = tuple((item.seat_id, item.holder_id, item.present) for item in live)
    stored_roster = tuple(
        (item.seat_id, item.holder_id, item.present) for item in state.seats
    )
    if live_roster != stored_roster:
        return None, "central_roster_stale"
    try:
        procedure = get_central_procedure(state.procedure_id, state.procedure_version)
    except ValueError:
        return None, "invalid_central_scope"
    if seat.talks_used >= procedure.talks_per_seat:
        return None, "central_talk_budget_exhausted"
    targets = state.grant_scope.target_ids
    if len(targets) != 1 or state.grant_scope.kind not in {"province", "policy"}:
        return None, "invalid_central_scope"
    if state.grant_scope.kind == "policy":
        try:
            profile = get_policy_central_council_profile(targets[0])
        except ValueError:
            return None, "invalid_central_scope"
        if (
            profile.procedure_id != state.procedure_id
            or profile.procedure_version != state.procedure_version
        ):
            return None, "invalid_central_scope"
        office_id = profile.seat_to_office.get(seat.seat_id)
    else:
        # Preserve the historical province-scoped Qingzhang binding.
        office_id = CENTRAL_SEAT_TO_OFFICE.get(seat.seat_id)
    if office_id is None:
        return None, "central_unknown_seat"
    return (
        _JudgmentTarget(
            scope="central",
            session_id=state.session_id,
            seat_id=seat.seat_id,
            office_id=office_id,
            holder_id=seat.holder_id,
            target_kind=state.grant_scope.kind,
            target_core_id=targets[0],
            procedure_id=state.procedure_id,
            stance=int(seat.stance),
            hardened=seat.hardened,
            talks_used=seat.talks_used,
            talks_limit=procedure.talks_per_seat,
        ),
        None,
    )


def _local_target(
    world: Mapping[str, Any]
) -> tuple[_JudgmentTarget | None, str | None]:
    feature_error = _feature_precondition(world)
    if feature_error:
        return None, feature_error
    active = world.get(ACTIVE_LOCAL_KEY)
    if not isinstance(active, Mapping):
        return None, "no_active_local_session"
    try:
        validate_local_world_state(world)
        session = load_local_cooperation(world, active)
        current = resolve_local_official(world, session.target_region_id)
    except (LocalCooperationRejected, MingDeliberationError, TypeError, ValueError):
        return None, "invalid_local_session"
    if session.phase not in {
        LocalCooperationPhase.PENDING,
        LocalCooperationPhase.CONSULTING,
    }:
        return None, "local_wrong_phase"
    if current.office_id != session.office_id or current.holder_id != session.holder_id:
        return None, "local_holder_stale"
    if session.schema_version == LOCAL_ASSISTANCE_SCHEMA_VERSION:
        try:
            assistance = get_local_assistance_spec(session.policy_kind)
        except ValueError:
            return None, "unsupported_local_action"
        talks_limit = _FORMAL_LOCAL_TALKS_PER_SESSION
        procedure_id = assistance.action_id
    else:
        spec = LOCAL_COOPERATION_SPECS.get(session.policy_kind)
        if spec is None:
            return None, "unsupported_local_policy"
        talks_limit = spec.talks_per_session
        procedure_id = QINGZHANG_PROCEDURE.procedure_id
    if session.talks_used >= talks_limit:
        return None, "local_talk_budget_exhausted"
    return (
        _JudgmentTarget(
            scope="local",
            session_id=session.session_id,
            seat_id="local_civil_governor",
            office_id=session.office_id,
            holder_id=session.holder_id,
            target_kind="province",
            target_core_id=session.target_region_core_id,
            procedure_id=procedure_id,
            stance=int(session.stance),
            hardened=session.hardened,
            talks_used=session.talks_used,
            talks_limit=talks_limit,
        ),
        None,
    )


def _structured_memory_text(
    target: _JudgmentTarget,
    judgment: DeliberationJudgment,
    player_argument: str,
) -> str:
    argument_digest = sha256(player_argument.encode("utf-8")).hexdigest()
    if target.target_kind == "province":
        target_fact = f"target={target.target_core_id};"
    else:
        target_fact = f"policy={target.target_core_id};"
    return (
        f"procedure={target.procedure_id};"
        f"{target_fact}"
        f"outcome={judgment.outcome.value};"
        f"concern={judgment.concern_code};"
        f"argument_sha256={argument_digest}"
    )


def _apply_and_remember(
    world: dict[str, Any],
    *,
    target: _JudgmentTarget,
    judgment: DeliberationJudgment,
    player_argument: str,
) -> bool:
    candidate = deepcopy(world)
    try:
        if target.scope == "central":
            judge_central_official(
                candidate,
                seat_id=target.seat_id,
                outcome=judgment.outcome,
                reason_code=f"llm_{judgment.concern_code}",
            )
        else:
            apply_local_judgment(
                candidate,
                outcome=judgment.outcome,
                concern_code=judgment.concern_code,
            )
        kind = (
            f"deliberation:{target.scope}:{target.procedure_id}:{judgment.concern_code}"
        )
        text = _structured_memory_text(target, judgment, player_argument)
        for scope_key in (
            f"person:{target.holder_id}",
            f"office:{target.office_id}",
        ):
            record_scoped_note(
                candidate,
                scope_key,
                kind=kind,
                text=text,
                outcome=judgment.outcome.value,
                refs=[target.session_id],
            )
    except (
        CentralAuthorizationError,
        LocalCooperationRejected,
        MingDeliberationError,
        TypeError,
        ValueError,
    ):
        return False
    world.clear()
    world.update(candidate)
    return True


def _judge_with_llm(
    world: dict[str, Any],
    *,
    target: _JudgmentTarget,
    player_argument: str,
    client: LLMClient,
    temperature: float,
    max_tokens: int,
) -> DeliberationJudgmentResult:
    try:
        canonical_argument = canonicalize_deliberation_argument(player_argument)
    except DeliberationTextSafetyError as exc:
        return _result_error(
            client,
            error_code=exc.code,
            public_reason=_BLIND_ERROR_REASON,
        )
    before_provider = deepcopy(world)
    try:
        if target.scope == "central" and target.target_kind == "policy":
            context = build_policy_deliberation_context(
                world,
                seat_id=target.seat_id,
                player_argument=player_argument,
            )
        elif target.scope == "central":
            context = build_central_deliberation_context(
                world,
                seat_id=target.seat_id,
                player_argument=player_argument,
            )
        else:
            context = build_local_deliberation_context(
                world,
                player_argument=player_argument,
            )
        messages = build_deliberation_llm_messages(context)
    except DeliberationContextError as exc:
        if world != before_provider:
            world.clear()
            world.update(before_provider)
        return _result_error(
            client,
            error_code=exc.code,
            public_reason=_BLIND_ERROR_REASON,
        )
    except (AssertionError, KeyError, TypeError, ValueError):
        if world != before_provider:
            world.clear()
            world.update(before_provider)
        return _result_error(
            client,
            error_code="blind_context_error",
            public_reason=_BLIND_ERROR_REASON,
        )
    if world != before_provider:
        world.clear()
        world.update(before_provider)
        return _result_error(
            client,
            error_code="blind_context_mutation",
            public_reason=_BLIND_ERROR_REASON,
        )
    try:
        data, response = client.generate_json(
            messages,
            schema=deliberation_judgment_json_schema(target.scope),
            temperature=_temperature(temperature),
            max_tokens=_max_tokens(max_tokens),
        )
    except Exception:
        if world != before_provider:
            world.clear()
            world.update(before_provider)
        return _result_error(
            client,
            error_code="llm_provider_error",
            public_reason=_PROVIDER_ERROR_REASON,
        )
    if world != before_provider:
        world.clear()
        world.update(before_provider)
        return _result_error(
            client,
            error_code="llm_provider_mutation",
            public_reason=_PROVIDER_ERROR_REASON,
        )

    semantic_failure: str | None = None
    raw_response_error = getattr_static(response, "error", "")
    response_error = raw_response_error if type(raw_response_error) is str else ""
    if response_error and response_error != _INVALID_JSON_AFTER_RETRY:
        return _result_error(
            client,
            error_code="llm_provider_error",
            public_reason=_PROVIDER_ERROR_REASON,
        )
    if data is None:
        semantic_failure = "malformed_json"
        judgment = fallback_deliberation_judgment()
    else:
        try:
            judgment = parse_deliberation_judgment(data, scope=target.scope)
        except DeliberationJudgmentParseError:
            semantic_failure = "invalid_semantic_response"
            judgment = fallback_deliberation_judgment()

    if not _apply_and_remember(
        world,
        target=target,
        judgment=judgment,
        player_argument=canonical_argument,
    ):
        return _result_error(
            client,
            error_code="deterministic_apply_error",
            public_reason=_DETERMINISTIC_ERROR_REASON,
        )
    provider, model = _client_metadata(client)
    return DeliberationJudgmentResult(
        accepted=semantic_failure is None,
        applied=True,
        judgment=judgment,
        fallback=semantic_failure is not None,
        fallback_reason=semantic_failure,
        provider=provider,
        model=model,
        public_reason=judgment.public_reason,
        error_code=None,
    )


def judge_central_official_with_llm(
    world: dict[str, Any],
    *,
    seat_id: str,
    player_argument: object,
    client: LLMClient,
    temperature: float = 0.2,
    max_tokens: int = 320,
) -> DeliberationJudgmentResult:
    """Classify one central argument and apply it only through the existing FSM."""

    before = deepcopy(world)
    target, error = _central_target(world, seat_id)
    if world != before:
        world.clear()
        world.update(before)
        error = "precondition_mutation"
        target = None
    if target is None:
        return _result_error(
            client,
            error_code=error or "invalid_precondition",
            public_reason=_PRECONDITION_REASON,
        )
    return _judge_with_llm(
        world,
        target=target,
        player_argument=player_argument,
        client=client,
        temperature=temperature,
        max_tokens=max_tokens,
    )


def talk_to_local_official_with_llm(
    world: dict[str, Any],
    *,
    player_argument: object,
    client: LLMClient,
    temperature: float = 0.2,
    max_tokens: int = 320,
) -> DeliberationJudgmentResult:
    """Classify one local argument without requesting cooperation or a grant."""

    before = deepcopy(world)
    target, error = _local_target(world)
    if world != before:
        world.clear()
        world.update(before)
        error = "precondition_mutation"
        target = None
    if target is None:
        return _result_error(
            client,
            error_code=error or "invalid_precondition",
            public_reason=_PRECONDITION_REASON,
        )
    return _judge_with_llm(
        world,
        target=target,
        player_argument=player_argument,
        client=client,
        temperature=temperature,
        max_tokens=max_tokens,
    )


__all__ = [
    "DeliberationJudgment",
    "DeliberationJudgmentParseError",
    "DeliberationJudgmentResult",
    "fallback_deliberation_judgment",
    "judge_central_official_with_llm",
    "parse_deliberation_judgment",
    "talk_to_local_official_with_llm",
]
