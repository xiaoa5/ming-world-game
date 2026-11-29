"""Atomic dispatcher for the explicit multi-policy PlayerDeliberation V3."""

from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
from enum import Enum
from hashlib import sha256
import json
from typing import Any

from ming_world_engine.agents.deliberation_judge import (
    DeliberationJudgmentResult,
    judge_central_official_with_llm,
    talk_to_local_official_with_llm,
)
from ming_world_engine.agents.deliberation_text_safety import (
    DeliberationTextSafetyError,
    canonicalize_deliberation_argument,
)
from ming_world_engine.deliberation.central_authorization import (
    ACTIVE_CENTRAL_KEY,
    CentralAuthorizationError,
    get_policy_central_council_profile,
    validate_active_central_record,
)
from ming_world_engine.deliberation.local_cooperation import (
    LocalCooperationRejected,
    load_local_cooperation,
)
from ming_world_engine.deliberation.operation_binding import (
    bind_amount_only_operation,
)
from ming_world_engine.deliberation.policy_authorization import (
    PolicyAuthorizationError,
    get_policy_authorization,
)
from ming_world_engine.deliberation.policy_registry import (
    POLICY_AUTHORIZATION_REGISTRY,
)
from ming_world_engine.deliberation.runtime import (
    ACTIVE_LOCAL_KEY,
    MingDeliberationError,
    abandon_local_cooperation,
    bypass_policy_authorization,
    convene_policy_council,
    open_policy_lobbying,
    request_local_cooperation,
    resolve_policy_vote,
    shelve_policy_deliberation,
    start_local_assistance_session,
    start_policy_deliberation,
)
from ming_world_engine.player.deliberation_runtime import (
    DELIBERATION_EVENT_KINDS,
    PlayerDeliberationRuntimeSession,
    restore_player_deliberation_runtime_session,
)
from ming_world_engine.player.llm_runtime import PlayerLLMRuntimeSession
from ming_world_engine.player.session import (
    PLAYER_EVENT_SCHEMA,
    PlayerSession,
    apply_player_event,
)

from .player_deliberation_host import _restore_player_session
from .player_deliberation_projection import _CONCERN_LABELS
from .player_deliberation_projection_v3 import (
    AMOUNT_ONLY_OPERATION_SHAPE,
    PLAYER_DELIBERATION_EVENT_RESULT_SCHEMA_V3,
    PLAYER_DELIBERATION_EVENT_SCHEMA_V3,
    REGION_AMOUNT_OPERATION_SHAPE,
    build_player_deliberation_state_v3,
)


_EMPTY_PAYLOAD_EVENTS = frozenset(
    {
        "deliberation_convene_central",
        "deliberation_resolve_vote",
        "deliberation_shelve_central",
        "deliberation_request_local",
        "deliberation_abandon_local",
    }
)
_TALK_EVENTS = frozenset(
    {"deliberation_talk_central", "deliberation_talk_local"}
)
_OPERATION_EVENTS = frozenset(
    {"deliberation_start_local", "deliberation_queue_operation"}
)


class PlayerDeliberationEventV3ValidationError(ValueError):
    """A strict V3 envelope or payload validation failure."""


class _DispatchRejected(ValueError):
    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(message)


def _fingerprint(event: Mapping[str, Any]) -> str:
    canonical = json.dumps(
        event, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    return sha256(canonical.encode("utf-8")).hexdigest()


def _bounded_identifier(value: object, *, label: str, limit: int = 160) -> str:
    if (
        type(value) is not str
        or value != value.strip()
        or not value
        or len(value) > limit
        or any(ord(char) < 32 for char in value)
    ):
        raise PlayerDeliberationEventV3ValidationError(f"{label} is invalid")
    return value


def _argument(value: object) -> str:
    try:
        return canonicalize_deliberation_argument(value)
    except DeliberationTextSafetyError as exc:
        raise PlayerDeliberationEventV3ValidationError(str(exc)) from exc


def _amount(value: object) -> int:
    if type(value) is not int or not 1 <= value <= 200:
        raise PlayerDeliberationEventV3ValidationError("amount is invalid")
    return value


def _region_amount_payload(payload: Mapping[str, Any]) -> dict[str, Any]:
    expected = {"action_id", "operation_shape", "region", "amount"}
    if (
        set(payload) != expected
        or payload.get("operation_shape") != REGION_AMOUNT_OPERATION_SHAPE
    ):
        raise PlayerDeliberationEventV3ValidationError(
            "region_amount operation payload fields differ"
        )
    return {
        "action_id": _bounded_identifier(
            payload.get("action_id"), label="action_id"
        ),
        "operation_shape": REGION_AMOUNT_OPERATION_SHAPE,
        "region": _bounded_identifier(
            payload.get("region"), label="region", limit=40
        ),
        "amount": _amount(payload.get("amount")),
    }


def _amount_only_payload(payload: Mapping[str, Any]) -> dict[str, Any]:
    expected = {"action_id", "operation_shape", "amount"}
    if (
        set(payload) != expected
        or payload.get("operation_shape") != AMOUNT_ONLY_OPERATION_SHAPE
    ):
        raise PlayerDeliberationEventV3ValidationError(
            "amount_only operation payload fields differ"
        )
    try:
        binding = bind_amount_only_operation(
            action_id=_bounded_identifier(
                payload.get("action_id"), label="action_id"
            ),
            amount=_amount(payload.get("amount")),
        )
    except (TypeError, ValueError) as exc:
        raise PlayerDeliberationEventV3ValidationError(
            "amount_only operation is invalid"
        ) from exc
    return {
        "action_id": binding.action_id,
        "operation_shape": AMOUNT_ONLY_OPERATION_SHAPE,
        "amount": binding.amount,
    }


def validate_player_deliberation_event_v3(
    event: Any,
) -> tuple[str, str, int, dict[str, Any]]:
    """Validate one exact V3 event without version or shape inference."""

    if type(event) is not dict or any(type(key) is not str for key in event):
        raise PlayerDeliberationEventV3ValidationError(
            "event must be an exact object"
        )
    if set(event) != {
        "schema",
        "event",
        "nonce",
        "expected_player_revision",
        "payload",
    }:
        raise PlayerDeliberationEventV3ValidationError("event fields differ")
    if event.get("schema") != PLAYER_DELIBERATION_EVENT_SCHEMA_V3:
        raise PlayerDeliberationEventV3ValidationError(
            "unsupported deliberation event version"
        )
    kind = event.get("event")
    if type(kind) is not str or kind not in DELIBERATION_EVENT_KINDS:
        raise PlayerDeliberationEventV3ValidationError(
            "unknown deliberation event"
        )
    nonce = _bounded_identifier(event.get("nonce"), label="nonce", limit=128)
    revision = event.get("expected_player_revision")
    if type(revision) is not int or revision < 0:
        raise PlayerDeliberationEventV3ValidationError(
            "expected_player_revision is invalid"
        )
    payload = event.get("payload")
    if type(payload) is not dict or any(type(key) is not str for key in payload):
        raise PlayerDeliberationEventV3ValidationError(
            "payload must be an exact object"
        )
    if kind in _EMPTY_PAYLOAD_EVENTS:
        if payload:
            raise PlayerDeliberationEventV3ValidationError(
                "payload must be empty"
            )
        normalized: dict[str, Any] = {}
    elif kind == "deliberation_start_policy":
        if set(payload) != {"policy_id"}:
            raise PlayerDeliberationEventV3ValidationError(
                "policy payload fields differ"
            )
        normalized = {
            "policy_id": _bounded_identifier(
                payload.get("policy_id"), label="policy_id"
            )
        }
    elif kind == "deliberation_talk_central":
        if set(payload) != {"seat_id", "argument"}:
            raise PlayerDeliberationEventV3ValidationError(
                "central talk payload fields differ"
            )
        normalized = {
            "seat_id": _bounded_identifier(
                payload.get("seat_id"), label="seat_id"
            ),
            "argument": _argument(payload.get("argument")),
        }
    elif kind == "deliberation_talk_local":
        if set(payload) != {"argument"}:
            raise PlayerDeliberationEventV3ValidationError(
                "local talk payload fields differ"
            )
        normalized = {"argument": _argument(payload.get("argument"))}
    elif kind == "deliberation_bypass_policy":
        if set(payload) != {"policy_id", "confirmed"}:
            raise PlayerDeliberationEventV3ValidationError(
                "bypass payload fields differ"
            )
        if payload.get("confirmed") is not True:
            raise PlayerDeliberationEventV3ValidationError(
                "bypass requires confirmed=true"
            )
        normalized = {
            "policy_id": _bounded_identifier(
                payload.get("policy_id"), label="policy_id"
            ),
            "confirmed": True,
        }
    elif kind == "deliberation_start_local":
        # ``amount_only`` is not a local variant.  Rejecting it during exact
        # validation precedes nonce, capability, revision and provider work.
        normalized = _region_amount_payload(payload)
    elif kind == "deliberation_queue_operation":
        shape = payload.get("operation_shape")
        if shape == REGION_AMOUNT_OPERATION_SHAPE:
            normalized = _region_amount_payload(payload)
        elif shape == AMOUNT_ONLY_OPERATION_SHAPE:
            normalized = _amount_only_payload(payload)
        else:
            raise PlayerDeliberationEventV3ValidationError(
                "operation_shape is invalid"
            )
    else:  # pragma: no cover - guarded by the exact event tuple
        raise PlayerDeliberationEventV3ValidationError("unsupported payload")
    return kind, nonce, revision, normalized


def _public_message(value: object) -> str:
    if type(value) is not str:
        return "廷议事件未能处理。"
    clean = " ".join(value.split())
    return clean[:320] if clean else "廷议事件未能处理。"


def _result(
    session: PlayerSession,
    runtime: PlayerDeliberationRuntimeSession,
    *,
    accepted: bool,
    applied: bool,
    duplicate: bool,
    revision_before: int,
    error_code: str | None,
    message: str,
    judgment: Mapping[str, object] | None = None,
    fallback: bool = False,
    fallback_reason: str | None = None,
    staging_events: list[dict[str, Any]] | None = None,
    state: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "schema": dict(PLAYER_DELIBERATION_EVENT_RESULT_SCHEMA_V3),
        "accepted": bool(accepted),
        "applied": bool(applied),
        "duplicate": bool(duplicate),
        "player_revision_before": revision_before,
        "player_revision_after": session.revision,
        "error_code": error_code,
        "message": _public_message(message),
        "state": (
            dict(state)
            if isinstance(state, Mapping)
            else build_player_deliberation_state_v3(session, runtime)
        ),
        "judgment": None if judgment is None else dict(judgment),
        "fallback": bool(fallback),
        "fallback_reason": fallback_reason,
        "staging_events": [] if staging_events is None else staging_events,
    }


def _domain_error_code(error: BaseException) -> str:
    value = getattr(error, "code", "deliberation_rejected")
    if isinstance(value, Enum):
        value = value.value
    clean = str(value)
    return clean if clean and len(clean) <= 80 else "deliberation_rejected"


def _quote_for(
    state: Mapping[str, Any], payload: Mapping[str, Any]
) -> tuple[Mapping[str, Any], Mapping[str, Any]] | None:
    action = next(
        (
            row
            for row in state.get("action_catalog", ())
            if isinstance(row, Mapping)
            and row.get("action_id") == payload.get("action_id")
            and row.get("operation_shape") == payload.get("operation_shape")
        ),
        None,
    )
    quotes = action.get("quotes", ()) if isinstance(action, Mapping) else ()
    shape = payload.get("operation_shape")
    quote = next(
        (
            row
            for row in quotes
            if isinstance(row, Mapping)
            and row.get("action_id") == payload.get("action_id")
            and row.get("operation_shape") == shape
            and row.get("amount") == payload.get("amount")
            and (
                shape == AMOUNT_ONLY_OPERATION_SHAPE
                or row.get("region") == payload.get("region")
            )
        ),
        None,
    )
    if not isinstance(action, Mapping) or not isinstance(quote, Mapping):
        return None
    return action, quote


def _active_policy_id(world: Mapping[str, Any]) -> str | None:
    active = world.get(ACTIVE_CENTRAL_KEY)
    if not isinstance(active, Mapping):
        return None
    state = validate_active_central_record(active)
    if state.grant_scope.kind != "policy" or len(state.grant_scope.target_ids) != 1:
        return None
    policy_id = state.grant_scope.target_ids[0]
    policy = POLICY_AUTHORIZATION_REGISTRY.get(policy_id)
    if (
        policy is None
        or policy.status != "active"
        or state.procedure_id != policy.procedure_id
        or state.procedure_version != policy.procedure_version
    ):
        return None
    return policy_id


def _direct_or_rejected_bypass(world: dict[str, Any], *, policy_id: str) -> None:
    try:
        bypass_policy_authorization(world, policy_id=policy_id)
    except CentralAuthorizationError as first_error:
        try:
            start_policy_deliberation(world, policy_id=policy_id)
            bypass_policy_authorization(world, policy_id=policy_id)
        except Exception:
            raise first_error


def _can_bypass_policy(world: Mapping[str, Any], policy_id: object) -> bool:
    if type(policy_id) is not str:
        return False
    policy = POLICY_AUTHORIZATION_REGISTRY.get(policy_id)
    if (
        policy is None
        or policy.status != "active"
        or policy.procedure_id is None
        or get_policy_authorization(world, policy_id) is not None
    ):
        return False
    candidate = deepcopy(dict(world))
    try:
        _direct_or_rejected_bypass(candidate, policy_id=policy_id)
    except Exception:
        return False
    return True


def _event_available(
    state: Mapping[str, Any],
    world: Mapping[str, Any],
    *,
    kind: str,
    payload: Mapping[str, Any],
) -> bool:
    capabilities = state.get("capabilities")
    kinds = (
        capabilities.get("event_kinds", ())
        if isinstance(capabilities, Mapping)
        else ()
    )
    if kind not in kinds:
        return False
    if kind == "deliberation_start_policy":
        row = next(
            (
                policy
                for policy in state.get("policy_catalog", ())
                if isinstance(policy, Mapping)
                and policy.get("policy_id") == payload.get("policy_id")
            ),
            None,
        )
        return isinstance(row, Mapping) and row.get("can_start_central") is True
    if kind == "deliberation_bypass_policy":
        return _can_bypass_policy(world, payload.get("policy_id"))
    if kind == "deliberation_talk_central":
        central = state.get("central_deliberation")
        seats = central.get("seats", ()) if isinstance(central, Mapping) else ()
        row = next(
            (
                seat
                for seat in seats
                if isinstance(seat, Mapping)
                and seat.get("seat_id") == payload.get("seat_id")
            ),
            None,
        )
        return isinstance(row, Mapping) and row.get("can_talk") is True
    if kind in {
        "deliberation_talk_local",
        "deliberation_request_local",
        "deliberation_abandon_local",
    }:
        local = state.get("local_assistance")
        required = {
            "deliberation_talk_local": "can_talk",
            "deliberation_request_local": "can_request",
            "deliberation_abandon_local": "can_abandon",
        }[kind]
        return isinstance(local, Mapping) and local.get(required) is True
    if kind in _OPERATION_EVENTS:
        selected = _quote_for(state, payload)
        required = (
            "can_start_local"
            if kind == "deliberation_start_local"
            else "can_queue"
        )
        return selected is not None and selected[1].get(required) is True
    return True


def _public_judgment(
    result: DeliberationJudgmentResult, *, scope: str
) -> dict[str, str] | None:
    judgment = result.judgment
    if judgment is None:
        return None
    return {
        "scope": scope,
        "outcome": judgment.outcome.value,
        "concern_code": judgment.concern_code,
        "public_reason": judgment.public_reason,
    }


def _talk_metadata(
    session: PlayerSession,
    public_state: Mapping[str, Any],
    *,
    scope: str,
    seat_id: str | None = None,
) -> dict[str, str]:
    if scope == "central":
        active = session.world.get(ACTIVE_CENTRAL_KEY)
        if not isinstance(active, Mapping):
            raise ValueError("central talk target is unavailable")
        state = validate_active_central_record(active)
        policy_id = _active_policy_id(session.world)
        if policy_id is None:
            raise ValueError("central policy target is unavailable")
        profile = get_policy_central_council_profile(policy_id)
        seat = next((row for row in state.seats if row.seat_id == seat_id), None)
        central = public_state.get("central_deliberation")
        public_rows = central.get("seats", ()) if isinstance(central, Mapping) else ()
        public = next(
            (
                row
                for row in public_rows
                if isinstance(row, Mapping) and row.get("seat_id") == seat_id
            ),
            None,
        )
        if seat is None or not isinstance(public, Mapping):
            raise ValueError("central talk target is unavailable")
        values = {
            "session_id": state.session_id,
            "office_id": profile.seat_to_office[seat.seat_id],
            "office_label": public.get("office_label"),
            "holder_id": seat.holder_id,
            "holder_name": public.get("holder_name"),
        }
    else:
        active = session.world.get(ACTIVE_LOCAL_KEY)
        if not isinstance(active, Mapping):
            raise ValueError("local talk target is unavailable")
        state = load_local_cooperation(session.world, active)
        public = public_state.get("local_assistance")
        if not isinstance(public, Mapping):
            raise ValueError("local talk target is unavailable")
        values = {
            "session_id": state.session_id,
            "office_id": state.office_id,
            "office_label": public.get("office_label"),
            "holder_id": state.holder_id,
            "holder_name": public.get("holder_name"),
        }
    if any(type(value) is not str or not value for value in values.values()):
        raise ValueError("talk target identity is unavailable")
    return {key: str(value) for key, value in values.items()}


def _queue_operation(
    session: PlayerSession, *, payload: Mapping[str, Any], nonce: str
) -> str:
    structured: dict[str, Any] = {
        "action_id": payload["action_id"],
        "amount": payload["amount"],
    }
    if payload.get("operation_shape") == REGION_AMOUNT_OPERATION_SHAPE:
        structured["region"] = payload["region"]
    player_nonce = "delib-v3-" + sha256(nonce.encode("utf-8")).hexdigest()
    result = apply_player_event(
        session,
        {
            "schema": dict(PLAYER_EVENT_SCHEMA),
            "event": "queue_add_action",
            "nonce": player_nonce,
            "expected_revision": session.revision,
            "payload": structured,
        },
    )
    if result.get("accepted") is not True:
        raise _DispatchRejected(
            str(result.get("error_code") or "operation_queue_rejected")[:80],
            "具体事务未能加入御案。",
        )
    return "具体事务已按现有御案规则加入队列。"


def _dispatch_deterministic(
    session: PlayerSession,
    *,
    kind: str,
    payload: Mapping[str, Any],
    nonce: str,
) -> str:
    world = session.world
    if kind == "deliberation_start_policy":
        policy_id = str(payload["policy_id"])
        start_policy_deliberation(world, policy_id=policy_id)
        open_policy_lobbying(world)
        return "国策已起议，现进入中央游说阶段。"
    if kind == "deliberation_convene_central":
        policy_id = _active_policy_id(world)
        if policy_id is None:
            raise _DispatchRejected(
                "active_policy_session_required",
                "当前没有可召开的正式国策廷议。",
            )
        convene_policy_council(world, policy_id=policy_id)
        return "中央廷议已召开，票序由制度内核结算。"
    if kind == "deliberation_resolve_vote":
        resolve_policy_vote(world)
        return "中央表决已结算。"
    if kind == "deliberation_shelve_central":
        shelve_policy_deliberation(world)
        return "本次中央廷议已搁置。"
    if kind == "deliberation_bypass_policy":
        _direct_or_rejected_bypass(world, policy_id=str(payload["policy_id"]))
        return "中旨已开行该项国策。"
    if kind == "deliberation_start_local":
        start_local_assistance_session(
            world,
            action_id=str(payload["action_id"]),
            region=str(payload["region"]),
            amount=int(payload["amount"]),
        )
        return "地方协作已为这条具体事务开启；地方助力不解锁国策。"
    if kind == "deliberation_request_local":
        request_local_cooperation(world)
        return "地方官已作决定；结果只影响这条事务的执行条件。"
    if kind == "deliberation_abandon_local":
        abandon_local_cooperation(world)
        return "地方协作已放弃；若国策门满足，仍可按全额成本执行。"
    if kind == "deliberation_queue_operation":
        return _queue_operation(session, payload=payload, nonce=nonce)
    raise AssertionError(kind)


def _dispatch_talk(
    world: dict[str, Any],
    *,
    kind: str,
    payload: Mapping[str, Any],
    llm_runtime: PlayerLLMRuntimeSession,
) -> tuple[DeliberationJudgmentResult | None, str | None, str]:
    if (
        llm_runtime.provider != "openai_compatible"
        or not llm_runtime.connected
        or llm_runtime.client is None
    ):
        return (
            None,
            "deliberation_llm_unavailable",
            "请先连接兼容的 LLM 服务；本次谈话未消耗。",
        )
    result = (
        judge_central_official_with_llm(
            world,
            seat_id=str(payload["seat_id"]),
            player_argument=payload["argument"],
            client=llm_runtime.client,
        )
        if kind == "deliberation_talk_central"
        else talk_to_local_official_with_llm(
            world,
            player_argument=payload["argument"],
            client=llm_runtime.client,
        )
    )
    if result.applied:
        message = (
            "官员已作公开答复；语义异常已按保守判断处理。"
            if result.fallback
            else "官员已作公开答复。"
        )
    else:
        message = result.public_reason
    return result, result.error_code, message


def _policy_outcome_stage(
    *,
    policy_id: str,
    kind: str,
    mode: str,
    before_world: Mapping[str, Any],
    after_world: Mapping[str, Any],
) -> dict[str, Any]:
    before_legitimacy = before_world.get("legitimacy", {})
    after_legitimacy = after_world.get("legitimacy", {})
    before = (
        float(before_legitimacy.get("procedural", 0.0))
        if isinstance(before_legitimacy, Mapping)
        else 0.0
    )
    after = (
        float(after_legitimacy.get("procedural", 0.0))
        if isinstance(after_legitimacy, Mapping)
        else 0.0
    )
    delta = round(after - before, 6)
    return {
        "kind": kind,
        "policy_id": policy_id,
        "title": POLICY_AUTHORIZATION_REGISTRY[policy_id].title,
        "mode": mode,
        "mode_label": {
            "council": "廷议通过",
            "rejected": "廷议否决",
            "bypass": "中旨开行",
        }[mode],
        "procedural_delta": delta,
        "procedural_label": f"程序正当 {delta:+g}",
    }


def _local_stage_fields(state: Mapping[str, Any]) -> dict[str, Any]:
    local = state.get("local_assistance")
    if not isinstance(local, Mapping):
        raise ValueError("local projection is unavailable")
    values = {
        "action_id": local.get("action_id"),
        "action_title": local.get("action_title"),
        "region_label": local.get("target_region_label"),
        "amount": local.get("amount"),
    }
    if (
        any(
            type(values[key]) is not str or not values[key]
            for key in ("action_id", "action_title", "region_label")
        )
        or type(values["amount"]) is not int
    ):
        raise ValueError("local staging identity is unavailable")
    return dict(values)


def _staging_events(
    *,
    kind: str,
    payload: Mapping[str, Any],
    before_session: PlayerSession,
    after_session: PlayerSession,
    before_state: Mapping[str, Any],
    after_state: Mapping[str, Any],
    judgment: Mapping[str, object] | None,
    judgment_fallback: bool,
    metadata: Mapping[str, str] | None,
) -> list[dict[str, Any]]:
    if kind == "deliberation_start_policy":
        policy_id = str(payload["policy_id"])
        return [
            {
                "kind": "central_session_opened",
                "policy_id": policy_id,
                "title": POLICY_AUTHORIZATION_REGISTRY[policy_id].title,
            }
        ]
    if kind in _TALK_EVENTS:
        if judgment is None or metadata is None:
            return []
        return [
            {
                "kind": "official_judgment",
                "scope": str(judgment["scope"]),
                "office_label": metadata["office_label"],
                "holder_name": metadata["holder_name"],
                "outcome": str(judgment["outcome"]),
                "outcome_label": {
                    "swayed": "有所转圜",
                    "unmoved": "立场未变",
                    "offended": "言辞触怒",
                }[str(judgment["outcome"])],
                "concern_code": str(judgment["concern_code"]),
                "concern_label": _CONCERN_LABELS.get(
                    str(judgment["concern_code"]), "关切未明"
                ),
                "public_reason": str(judgment["public_reason"]),
                "fallback": judgment_fallback,
            }
        ]
    if kind == "deliberation_convene_central":
        central = after_state["central_deliberation"]
        return [
            {
                "kind": "council_convened",
                "policy_id": central["policy_id"],
                "title": POLICY_AUTHORIZATION_REGISTRY[
                    central["policy_id"]
                ].title,
            }
        ]
    if kind == "deliberation_resolve_vote":
        central = after_state["central_deliberation"]
        rows = [
            {
                "kind": "vote_cast",
                "ordinal": vote["ordinal"],
                "office_label": vote["office_label"],
                "holder_name": vote["holder_name"],
                "vote": vote["vote"],
                "vote_label": vote["vote_label"],
            }
            for vote in central["votes"]
        ]
        policy_id = str(central["policy_id"])
        authorized = central["authorization_status"] == "council"
        rows.append(
            _policy_outcome_stage(
                policy_id=policy_id,
                kind="policy_authorized" if authorized else "policy_rejected",
                mode="council" if authorized else "rejected",
                before_world=before_session.world,
                after_world=after_session.world,
            )
        )
        return rows
    if kind == "deliberation_bypass_policy":
        policy_id = str(payload["policy_id"])
        return [
            _policy_outcome_stage(
                policy_id=policy_id,
                kind="policy_bypassed",
                mode="bypass",
                before_world=before_session.world,
                after_world=after_session.world,
            )
        ]
    if kind == "deliberation_shelve_central":
        central = after_state["central_deliberation"]
        policy_id = str(central["policy_id"])
        return [
            {
                "kind": "central_session_shelved",
                "policy_id": policy_id,
                "title": POLICY_AUTHORIZATION_REGISTRY[policy_id].title,
            }
        ]
    if kind == "deliberation_start_local":
        local = after_state["local_assistance"]
        values = _local_stage_fields(after_state)
        return [
            {
                "kind": "local_session_opened",
                **values,
                "office_label": local["office_label"],
                "holder_name": local["holder_name"],
            }
        ]
    if kind == "deliberation_request_local":
        local = after_state["local_assistance"]
        values = _local_stage_fields(after_state)
        if local["phase"] == "endorsed":
            return [
                {
                    "kind": "local_assistance_endorsed",
                    **values,
                    "modifier_label": local["modifier_label"],
                    "base_cost": local["base_cost"],
                    "assisted_cost": local["assisted_cost"],
                }
            ]
        return [
            {
                "kind": "local_assistance_refused",
                **values,
                "reason_label": "地方官未予助力",
            }
        ]
    if kind == "deliberation_abandon_local":
        return [
            {
                "kind": "local_session_abandoned",
                **_local_stage_fields(after_state),
            }
        ]
    if kind == "deliberation_queue_operation":
        selected = _quote_for(before_state, payload)
        if selected is None:
            raise ValueError("operation quote is unavailable")
        action, quote = selected
        row = {
            "kind": "operation_queued",
            "operation_shape": payload["operation_shape"],
            "action_id": payload["action_id"],
            "action_title": action["title"],
            "amount": payload["amount"],
            "estimated_cost": quote["effective_cost"],
        }
        if payload["operation_shape"] == REGION_AMOUNT_OPERATION_SHAPE:
            row["region_label"] = quote["region_label"]
        return [row]
    return []


def dispatch_player_deliberation_event_v3(
    session: PlayerSession,
    runtime: PlayerDeliberationRuntimeSession,
    llm_runtime: PlayerLLMRuntimeSession,
    event: Any,
) -> dict[str, Any]:
    """Validate and atomically apply one explicit V3 event."""

    if type(session) is not PlayerSession:
        raise TypeError("session must be a PlayerSession")
    if type(runtime) is not PlayerDeliberationRuntimeSession:
        raise TypeError("runtime must be a PlayerDeliberationRuntimeSession")
    if type(llm_runtime) is not PlayerLLMRuntimeSession:
        raise TypeError("llm_runtime must be a PlayerLLMRuntimeSession")
    revision_before = session.revision
    try:
        kind, nonce, expected_revision, payload = (
            validate_player_deliberation_event_v3(event)
        )
    except PlayerDeliberationEventV3ValidationError:
        return _result(
            session,
            runtime,
            accepted=False,
            applied=False,
            duplicate=False,
            revision_before=revision_before,
            error_code="invalid_deliberation_event",
            message="廷议事件的 schema、字段或类型无效。",
        )

    # The fingerprint is over the original V3 envelope, before revision,
    # capability or provider checks.  V2 and V3 therefore cannot alias one
    # another merely because their normalized domain payloads happen to match.
    fingerprint = _fingerprint(event)
    previous = runtime.nonce_record(nonce)
    if previous is not None:
        if previous.fingerprint != fingerprint:
            return _result(
                session,
                runtime,
                accepted=False,
                applied=False,
                duplicate=False,
                revision_before=revision_before,
                error_code="nonce_conflict",
                message="该 nonce 已用于另一廷议事件。",
            )
        return _result(
            session,
            runtime,
            accepted=False,
            applied=False,
            duplicate=True,
            revision_before=revision_before,
            error_code=previous.error_code,
            message="重复廷议事件已安全忽略。",
            judgment=previous.judgment,
            staging_events=[],
        )

    candidate_session = deepcopy(session)
    candidate_runtime = deepcopy(runtime)
    accepted = False
    applied = False
    error_code: str | None = None
    message = "廷议事件未能处理。"
    judgment: dict[str, str] | None = None
    fallback = False
    fallback_reason: str | None = None
    metadata: dict[str, str] | None = None
    before_state: Mapping[str, Any] | None = None

    if expected_revision != revision_before:
        error_code = "stale_player_revision"
        message = (
            f"廷议事件 revision {expected_revision} 已过期；"
            f"当前为 {revision_before}。"
        )
    else:
        try:
            before_state = build_player_deliberation_state_v3(session, runtime)
            if not _event_available(
                before_state,
                session.world,
                kind=kind,
                payload=payload,
            ):
                error_code = "deliberation_event_unavailable"
                message = "当前制度阶段不允许该操作。"
            elif kind in _TALK_EVENTS:
                scope = "central" if kind == "deliberation_talk_central" else "local"
                seat_id = str(payload["seat_id"]) if scope == "central" else None
                metadata = _talk_metadata(
                    session, before_state, scope=scope, seat_id=seat_id
                )
                talk_result, error_code, message = _dispatch_talk(
                    candidate_session.world,
                    kind=kind,
                    payload=payload,
                    llm_runtime=llm_runtime,
                )
                if talk_result is not None:
                    accepted = talk_result.accepted
                    applied = talk_result.applied
                    judgment = _public_judgment(talk_result, scope=scope)
                    fallback = talk_result.fallback
                    fallback_reason = talk_result.fallback_reason
                    candidate_runtime.record_talk_exchange(
                        scope=scope,
                        session_id=metadata["session_id"],
                        office_id=metadata["office_id"],
                        office_label=metadata["office_label"],
                        holder_id=metadata["holder_id"],
                        holder_name=metadata["holder_name"],
                        player_argument=payload["argument"],
                        judgment=judgment,
                        month=int(session.world.get("month", 0) or 0),
                        applied=applied,
                        fallback=fallback,
                        seat_id=seat_id,
                    )
            else:
                message = _dispatch_deterministic(
                    candidate_session,
                    kind=kind,
                    payload=payload,
                    nonce=nonce,
                )
                accepted = True
                applied = True
        except (
            CentralAuthorizationError,
            PolicyAuthorizationError,
            LocalCooperationRejected,
            MingDeliberationError,
            _DispatchRejected,
        ) as exc:
            error_code = _domain_error_code(exc)
            message = "当前制度状态拒绝了该操作。"
        except Exception:
            error_code = "deliberation_host_error"
            message = "廷议 Host 处理异常，游戏状态未改变。"
            accepted = False
            applied = False
            judgment = None
            fallback = False
            fallback_reason = None
            metadata = None

    if applied:
        if kind == "deliberation_queue_operation":
            if candidate_session.revision != revision_before + 1:
                return _result(
                    session,
                    runtime,
                    accepted=False,
                    applied=False,
                    duplicate=False,
                    revision_before=revision_before,
                    error_code="deliberation_transaction_failed",
                    message="御案队列未能按一次 revision 原子提交。",
                )
        else:
            candidate_session.revision = revision_before + 1
    else:
        candidate_session = deepcopy(session)

    feedback_kind = (
        "success"
        if accepted and applied
        else "warning"
        if applied or fallback
        else "error"
    )
    feedback_code = kind if accepted else str(
        error_code or fallback_reason or "deliberation_rejected"
    )
    try:
        candidate_runtime.set_feedback(
            kind=feedback_kind,
            code=feedback_code,
            message=message,
        )
        candidate_runtime.remember_nonce(
            nonce,
            fingerprint=fingerprint,
            accepted=accepted,
            applied=applied,
            revision_before=revision_before,
            revision_after=candidate_session.revision,
            error_code=error_code,
            message=message,
            judgment=judgment,
            fallback=fallback,
            fallback_reason=fallback_reason,
        )
        prospective_state = build_player_deliberation_state_v3(
            candidate_session, candidate_runtime
        )
        staging = (
            _staging_events(
                kind=kind,
                payload=payload,
                before_session=session,
                after_session=candidate_session,
                before_state=(
                    before_state
                    if before_state is not None
                    else build_player_deliberation_state_v3(session, runtime)
                ),
                after_state=prospective_state,
                judgment=judgment,
                judgment_fallback=fallback,
                metadata=metadata,
            )
            if applied
            else []
        )
    except Exception:
        return _result(
            session,
            runtime,
            accepted=False,
            applied=False,
            duplicate=False,
            revision_before=revision_before,
            error_code="deliberation_transaction_failed",
            message="廷议 transaction 收尾失败，游戏与对话状态均未改变。",
        )

    session_before = deepcopy(session)
    runtime_before = deepcopy(runtime)
    try:
        if applied:
            _restore_player_session(session, candidate_session)
        restore_player_deliberation_runtime_session(runtime, candidate_runtime)
    except Exception:
        _restore_player_session(session, session_before)
        restore_player_deliberation_runtime_session(runtime, runtime_before)
        return _result(
            session,
            runtime,
            accepted=False,
            applied=False,
            duplicate=False,
            revision_before=revision_before,
            error_code="deliberation_transaction_failed",
            message="廷议 transaction 提交失败，游戏与对话状态均已恢复。",
        )
    return _result(
        session,
        runtime,
        accepted=accepted,
        applied=applied,
        duplicate=False,
        revision_before=revision_before,
        error_code=error_code,
        message=message,
        judgment=judgment,
        fallback=fallback,
        fallback_reason=fallback_reason,
        staging_events=staging,
        state=prospective_state,
    )


__all__ = [
    "PlayerDeliberationEventV3ValidationError",
    "dispatch_player_deliberation_event_v3",
    "validate_player_deliberation_event_v3",
]
