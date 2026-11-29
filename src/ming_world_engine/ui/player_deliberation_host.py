"""Atomic host dispatcher for the strict PlayerDeliberation V1 contract."""

from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
from dataclasses import fields
from enum import Enum
from hashlib import sha256
import json
from typing import Any

from ming_world_engine.agents.deliberation_judge import (
    DeliberationJudgmentResult,
    judge_central_official_with_llm,
    talk_to_local_official_with_llm,
)
from ming_world_engine.deliberation.central_authorization import (
    ACTIVE_CENTRAL_KEY,
    CENTRAL_SEAT_TO_OFFICE,
    CentralAuthorizationError,
    validate_active_central_record,
)
from ming_world_engine.deliberation.local_cooperation import (
    LocalCooperationRejected,
    load_local_cooperation,
)
from ming_world_engine.deliberation.policy_authorization import (
    PolicyAuthorizationError,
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
    start_operation_local_cooperation,
    start_policy_deliberation,
)
from ming_world_engine.deliberation.specs import LAND_SURVEY_POLICY_PROCEDURE
from ming_world_engine.player.actions import validate_structured_player_action
from ming_world_engine.player.deliberation_runtime import (
    DELIBERATION_EVENT_KINDS,
    PLAYER_DELIBERATION_EVENT_RESULT_SCHEMA,
    PLAYER_DELIBERATION_EVENT_SCHEMA,
    DeliberationNonceRecord,
    PlayerDeliberationRuntimeSession,
    restore_player_deliberation_runtime_session,
)
from ming_world_engine.player.llm_runtime import PlayerLLMRuntimeSession
from ming_world_engine.player.session import (
    PLAYER_EVENT_SCHEMA,
    PlayerSession,
    apply_player_event,
)

from .player_deliberation_projection import (
    OPERATION_ACTION_ID,
    POLICY_ID,
    build_player_deliberation_state_v1,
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
_MAX_ARGUMENT_CHARS = 600


class PlayerDeliberationEventValidationError(ValueError):
    """A strict envelope or payload validation failure."""


class _DispatchRejected(ValueError):
    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(message)


def _fingerprint(event: Mapping[str, Any]) -> str:
    canonical = json.dumps(
        event,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return sha256(canonical.encode("utf-8")).hexdigest()


def _validate_argument(value: object) -> str:
    if type(value) is not str or value != value.strip() or not value:
        raise PlayerDeliberationEventValidationError(
            "argument must be a non-empty trimmed string"
        )
    if len(value) > _MAX_ARGUMENT_CHARS or any(ord(char) < 32 for char in value):
        raise PlayerDeliberationEventValidationError("argument is not bounded text")
    return value


def _validate_policy_id(value: object) -> str:
    if value != POLICY_ID:
        raise PlayerDeliberationEventValidationError("policy_id is not available")
    return POLICY_ID


def _validate_operation_payload(payload: Mapping[str, Any]) -> dict[str, Any]:
    if set(payload) != {"policy_id", "region", "amount"}:
        raise PlayerDeliberationEventValidationError(
            "operation payload fields differ"
        )
    policy_id = _validate_policy_id(payload.get("policy_id"))
    region = payload.get("region")
    amount = payload.get("amount")
    if (
        type(region) is not str
        or region != region.strip()
        or not region
        or len(region) > 40
        or any(ord(char) < 32 for char in region)
    ):
        raise PlayerDeliberationEventValidationError("region is invalid")
    if type(amount) is not int or not 1 <= amount <= 50:
        raise PlayerDeliberationEventValidationError("amount is invalid")
    return {"policy_id": policy_id, "region": region, "amount": amount}


def _validate_event(event: Any) -> tuple[str, str, int, dict[str, Any]]:
    if type(event) is not dict or any(type(key) is not str for key in event):
        raise PlayerDeliberationEventValidationError("event must be an exact object")
    expected = {
        "schema",
        "event",
        "nonce",
        "expected_player_revision",
        "payload",
    }
    if set(event) != expected:
        raise PlayerDeliberationEventValidationError("event fields differ")
    if event.get("schema") != PLAYER_DELIBERATION_EVENT_SCHEMA:
        raise PlayerDeliberationEventValidationError("unsupported event schema")
    kind = event.get("event")
    if type(kind) is not str or kind not in DELIBERATION_EVENT_KINDS:
        raise PlayerDeliberationEventValidationError("unknown deliberation event")
    nonce = event.get("nonce")
    if (
        type(nonce) is not str
        or nonce != nonce.strip()
        or not nonce
        or len(nonce) > 128
        or any(ord(char) < 32 for char in nonce)
    ):
        raise PlayerDeliberationEventValidationError("nonce is invalid")
    revision = event.get("expected_player_revision")
    if type(revision) is not int or revision < 0:
        raise PlayerDeliberationEventValidationError(
            "expected_player_revision is invalid"
        )
    payload = event.get("payload")
    if type(payload) is not dict or any(type(key) is not str for key in payload):
        raise PlayerDeliberationEventValidationError("payload must be an exact object")

    normalized: dict[str, Any]
    if kind in _EMPTY_PAYLOAD_EVENTS:
        if payload:
            raise PlayerDeliberationEventValidationError("payload must be empty")
        normalized = {}
    elif kind == "deliberation_start_policy":
        if set(payload) != {"policy_id"}:
            raise PlayerDeliberationEventValidationError(
                "policy payload fields differ"
            )
        normalized = {"policy_id": _validate_policy_id(payload.get("policy_id"))}
    elif kind == "deliberation_talk_central":
        if set(payload) != {"seat_id", "argument"}:
            raise PlayerDeliberationEventValidationError(
                "central talk payload fields differ"
            )
        seat_id = payload.get("seat_id")
        if seat_id not in LAND_SURVEY_POLICY_PROCEDURE.council_order:
            raise PlayerDeliberationEventValidationError("seat_id is invalid")
        normalized = {
            "seat_id": str(seat_id),
            "argument": _validate_argument(payload.get("argument")),
        }
    elif kind == "deliberation_talk_local":
        if set(payload) != {"argument"}:
            raise PlayerDeliberationEventValidationError(
                "local talk payload fields differ"
            )
        normalized = {"argument": _validate_argument(payload.get("argument"))}
    elif kind == "deliberation_bypass_policy":
        if set(payload) != {"policy_id", "confirmed"}:
            raise PlayerDeliberationEventValidationError(
                "bypass payload fields differ"
            )
        if payload.get("confirmed") is not True:
            raise PlayerDeliberationEventValidationError(
                "bypass requires confirmed=true"
            )
        normalized = {
            "policy_id": _validate_policy_id(payload.get("policy_id")),
            "confirmed": True,
        }
    elif kind in _OPERATION_EVENTS:
        normalized = _validate_operation_payload(payload)
    else:  # guarded by the registered event tuple
        raise PlayerDeliberationEventValidationError("unsupported payload")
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
    state: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "schema": dict(PLAYER_DELIBERATION_EVENT_RESULT_SCHEMA),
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
            else build_player_deliberation_state_v1(session, runtime)
        ),
        "judgment": None if judgment is None else dict(judgment),
        "fallback": bool(fallback),
        "fallback_reason": fallback_reason,
    }


def _invalid_result(
    session: PlayerSession, runtime: PlayerDeliberationRuntimeSession
) -> dict[str, Any]:
    return _result(
        session,
        runtime,
        accepted=False,
        applied=False,
        duplicate=False,
        revision_before=session.revision,
        error_code="invalid_deliberation_event",
        message="廷议事件的 schema、字段或类型无效。",
    )


def _replay_result(
    session: PlayerSession,
    runtime: PlayerDeliberationRuntimeSession,
    record: DeliberationNonceRecord,
) -> dict[str, Any]:
    return _result(
        session,
        runtime,
        accepted=False,
        applied=False,
        duplicate=True,
        revision_before=session.revision,
        error_code=record.error_code,
        message="重复廷议事件已安全忽略。",
        judgment=record.judgment,
    )


def _domain_error_code(error: BaseException) -> str:
    value = getattr(error, "code", "deliberation_rejected")
    if isinstance(value, Enum):
        value = value.value
    clean = str(value)
    return clean if clean and len(clean) <= 80 else "deliberation_rejected"


def _quote_for(
    state: Mapping[str, Any], payload: Mapping[str, Any]
) -> Mapping[str, Any] | None:
    operation = state.get("operation")
    quotes = operation.get("quotes", ()) if isinstance(operation, Mapping) else ()
    return next(
        (
            row
            for row in quotes
            if isinstance(row, Mapping)
            and row.get("region") == payload.get("region")
            and row.get("amount") == payload.get("amount")
        ),
        None,
    )


def _event_available(
    state: Mapping[str, Any], *, kind: str, payload: Mapping[str, Any]
) -> bool:
    capabilities = state.get("capabilities")
    kinds = (
        capabilities.get("event_kinds", ())
        if isinstance(capabilities, Mapping)
        else ()
    )
    if kind not in kinds:
        return False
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
    if kind == "deliberation_talk_local":
        local = state.get("local_cooperation")
        return isinstance(local, Mapping) and local.get("can_talk") is True
    if kind == "deliberation_request_local":
        local = state.get("local_cooperation")
        return isinstance(local, Mapping) and local.get("can_request") is True
    if kind == "deliberation_abandon_local":
        local = state.get("local_cooperation")
        return isinstance(local, Mapping) and local.get("can_abandon") is True
    if kind in _OPERATION_EVENTS:
        quote = _quote_for(state, payload)
        required = "can_start_local" if kind == "deliberation_start_local" else "can_queue"
        return isinstance(quote, Mapping) and quote.get(required) is True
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
        if (
            state.procedure_id != LAND_SURVEY_POLICY_PROCEDURE.procedure_id
            or state.procedure_version != LAND_SURVEY_POLICY_PROCEDURE.version
            or state.grant_scope.kind != "policy"
            or state.grant_scope.target_ids != (POLICY_ID,)
        ):
            raise ValueError("central talk target is not the formal policy session")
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
            "office_id": CENTRAL_SEAT_TO_OFFICE[seat.seat_id],
            "office_label": public.get("office_label"),
            "holder_id": seat.holder_id,
            "holder_name": public.get("holder_name"),
        }
    else:
        active = session.world.get(ACTIVE_LOCAL_KEY)
        if not isinstance(active, Mapping):
            raise ValueError("local talk target is unavailable")
        state = load_local_cooperation(session.world, active)
        public = public_state.get("local_cooperation")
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


def _direct_or_rejected_bypass(world: dict[str, Any]) -> None:
    try:
        bypass_policy_authorization(world, policy_id=POLICY_ID)
    except CentralAuthorizationError as first_error:
        try:
            start_policy_deliberation(world, policy_id=POLICY_ID)
            bypass_policy_authorization(world, policy_id=POLICY_ID)
        except Exception:
            raise first_error


def _queue_operation(
    session: PlayerSession, *, payload: Mapping[str, Any], nonce: str
) -> str:
    structured = {
        "action_id": OPERATION_ACTION_ID,
        "region": payload["region"],
        "amount": payload["amount"],
    }
    player_nonce = "delib-" + sha256(nonce.encode("utf-8")).hexdigest()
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
        start_policy_deliberation(world, policy_id=str(payload["policy_id"]))
        open_policy_lobbying(world)
        return "清丈国策已起议，现进入中央游说阶段。"
    if kind == "deliberation_convene_central":
        convene_policy_council(world, policy_id=POLICY_ID)
        return "中央廷议已召开，票序由制度内核结算。"
    if kind == "deliberation_resolve_vote":
        resolve_policy_vote(world)
        return "中央表决已结算；通过时国策能力已持续生效。"
    if kind == "deliberation_shelve_central":
        shelve_policy_deliberation(world)
        return "本次中央廷议已搁置。"
    if kind == "deliberation_bypass_policy":
        _direct_or_rejected_bypass(world)
        return "中旨已一次性开行清丈国策；以后具体事务不重复扣除程序代价。"
    if kind == "deliberation_start_local":
        structured = {
            "action_id": OPERATION_ACTION_ID,
            "region": payload["region"],
            "amount": payload["amount"],
        }
        validate_structured_player_action(
            session.world, session.debug, session.observed, structured
        )
        start_operation_local_cooperation(
            world,
            policy_id=str(payload["policy_id"]),
            region=str(payload["region"]),
            amount=int(payload["amount"]),
        )
        return "地方协作已为这条具体事务开启；地方官不参与中央表决。"
    if kind == "deliberation_request_local":
        request_local_cooperation(world)
        return "地方官已作决定；结果只影响这条事务的经办成本。"
    if kind == "deliberation_abandon_local":
        abandon_local_cooperation(world)
        return "地方协作已放弃；仍可按全额成本执行该事务。"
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


def _restore_player_session(target: PlayerSession, snapshot: PlayerSession) -> None:
    """Restore every mutable Player field while preserving object identity."""

    world = deepcopy(snapshot.world)
    target.world.clear()
    target.world.update(world)
    for descriptor in fields(PlayerSession):
        if descriptor.name == "world":
            continue
        setattr(target, descriptor.name, deepcopy(getattr(snapshot, descriptor.name)))


def dispatch_player_deliberation_event(
    session: PlayerSession,
    runtime: PlayerDeliberationRuntimeSession,
    llm_runtime: PlayerLLMRuntimeSession,
    event: Any,
) -> dict[str, Any]:
    """Validate and atomically apply one PlayerDeliberation V1 event.

    Exact replay is checked before revision, capability and provider work.
    Queueing delegates to ``apply_player_event`` on a detached PlayerSession;
    every Player field is committed together only after the new public state
    can be projected successfully.
    """

    if type(session) is not PlayerSession:
        raise TypeError("session must be a PlayerSession")
    if type(runtime) is not PlayerDeliberationRuntimeSession:
        raise TypeError("runtime must be a PlayerDeliberationRuntimeSession")
    if type(llm_runtime) is not PlayerLLMRuntimeSession:
        raise TypeError("llm_runtime must be a PlayerLLMRuntimeSession")
    revision_before = session.revision
    try:
        kind, nonce, expected_revision, payload = _validate_event(event)
    except PlayerDeliberationEventValidationError:
        return _invalid_result(session, runtime)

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
        return _replay_result(session, runtime, previous)

    candidate_session = deepcopy(session)
    candidate_runtime = deepcopy(runtime)
    accepted = False
    applied = False
    error_code: str | None = None
    message = "廷议事件未能处理。"
    judgment: dict[str, str] | None = None
    fallback = False
    fallback_reason: str | None = None

    if expected_revision != revision_before:
        error_code = "stale_player_revision"
        message = f"廷议事件 revision {expected_revision} 已过期；当前为 {revision_before}。"
    else:
        try:
            before_state = build_player_deliberation_state_v1(session, runtime)
            if not _event_available(before_state, kind=kind, payload=payload):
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
        "success" if accepted and applied else "warning" if applied or fallback else "error"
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
        prospective_state = build_player_deliberation_state_v1(
            candidate_session, candidate_runtime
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
        state=prospective_state,
    )


# Historical compatibility name.  Production imports the explicit V2 host;
# the unversioned symbol remains only so pre-V2 callers do not change meaning.
dispatch_player_deliberation_event_v1 = dispatch_player_deliberation_event


__all__ = [
    "PlayerDeliberationEventValidationError",
    "dispatch_player_deliberation_event",
    "dispatch_player_deliberation_event_v1",
]
