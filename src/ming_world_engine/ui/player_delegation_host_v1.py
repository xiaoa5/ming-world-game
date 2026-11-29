"""Atomic dispatcher for the independent PlayerDelegation V1 contract."""

from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
from dataclasses import fields
from hashlib import sha256
import json
from typing import Any

from ming_world_engine.agents.deliberation_text_safety import (
    DeliberationTextSafetyError,
    canonicalize_deliberation_argument,
)
from ming_world_engine.agents.dialogue_memory import (
    own_memory_briefing,
    record_scoped_note,
)
from ming_world_engine.agents.dushi_directive import (
    judge_dushi_directive,
    technical_failure_public_reason,
)
from ming_world_engine.delegation.models import (
    AssignFormationCommand,
    CompleteHandoverCommand,
    IssueMandateCommand,
    IssueOperationalOrderCommand,
    MarkMandateStaleCommand,
    RevokeMandateCommand,
    TransferMandateCommand,
    UpdateMandateCapabilitiesCommand,
)
from ming_world_engine.delegation.reducer import (
    DELEGATION_STATE_KEY,
    effective_mandate_status,
    handle_delegation_command,
    initialize_delegated_command,
    validate_delegation_state,
)
from ming_world_engine.delegation.registry import (
    CAPITAL_RELIEF_ORDER_ID,
    LIAODONG_CAPABILITIES,
    LIAODONG_FULL_COMMAND_TEMPLATE,
    LIAODONG_FULL_COMMAND_TEMPLATE_ID,
)
from ming_world_engine.player.delegation_runtime import (
    PlayerDelegationRuntimeSession,
    restore_player_delegation_runtime_session,
)
from ming_world_engine.player.llm_runtime import PlayerLLMRuntimeSession
from ming_world_engine.player.session import PlayerSession

from .player_delegation_projection_v1 import (
    PLAYER_DELEGATION_EVENT_KINDS,
    PLAYER_DELEGATION_EVENT_RESULT_SCHEMA_V1,
    PLAYER_DELEGATION_EVENT_SCHEMA_V1,
    build_player_delegation_state_v1,
)


class PlayerDelegationEventV1ValidationError(ValueError):
    """Strict envelope or event payload validation failure."""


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


def _identifier(value: object, *, label: str, limit: int = 160) -> str:
    if (
        type(value) is not str
        or value != value.strip()
        or not value
        or len(value) > limit
        or any(ord(char) < 32 for char in value)
    ):
        raise PlayerDelegationEventV1ValidationError(f"{label} is invalid")
    return value


def _argument(value: object) -> str:
    try:
        return canonicalize_deliberation_argument(value)
    except DeliberationTextSafetyError as exc:
        raise PlayerDelegationEventV1ValidationError(str(exc)) from exc


def validate_player_delegation_event_v1(
    event: Any,
) -> tuple[str, str, int, dict[str, Any]]:
    """Validate an exact V1 envelope without inference or normalization."""

    if type(event) is not dict or any(type(key) is not str for key in event):
        raise PlayerDelegationEventV1ValidationError("event must be an exact object")
    if set(event) != {
        "schema",
        "event",
        "nonce",
        "expected_player_revision",
        "payload",
    }:
        raise PlayerDelegationEventV1ValidationError("event fields differ")
    if event.get("schema") != PLAYER_DELEGATION_EVENT_SCHEMA_V1:
        raise PlayerDelegationEventV1ValidationError(
            "unsupported delegation event version"
        )
    kind = event.get("event")
    if type(kind) is not str or kind not in PLAYER_DELEGATION_EVENT_KINDS:
        raise PlayerDelegationEventV1ValidationError("unknown delegation event")
    nonce = _identifier(event.get("nonce"), label="nonce", limit=128)
    revision = event.get("expected_player_revision")
    if type(revision) is not int or revision < 0:
        raise PlayerDelegationEventV1ValidationError(
            "expected_player_revision is invalid"
        )
    payload = event.get("payload")
    if type(payload) is not dict or any(type(key) is not str for key in payload):
        raise PlayerDelegationEventV1ValidationError("payload must be an exact object")

    if kind == "delegation_issue_mandate":
        if set(payload) != {"template_id"}:
            raise PlayerDelegationEventV1ValidationError(
                "mandate payload fields differ"
            )
        template_id = _identifier(payload.get("template_id"), label="template_id")
        if template_id != LIAODONG_FULL_COMMAND_TEMPLATE_ID:
            raise PlayerDelegationEventV1ValidationError("mandate template is invalid")
        normalized = {"template_id": template_id}
    elif kind == "delegation_update_capabilities":
        if set(payload) != {"enabled_capability_ids"}:
            raise PlayerDelegationEventV1ValidationError(
                "capability payload fields differ"
            )
        values = payload.get("enabled_capability_ids")
        if type(values) is not list or len(values) > len(LIAODONG_CAPABILITIES):
            raise PlayerDelegationEventV1ValidationError(
                "enabled_capability_ids is invalid"
            )
        normalized_values = [
            _identifier(value, label="capability_id") for value in values
        ]
        if len(set(normalized_values)) != len(normalized_values) or any(
            value not in LIAODONG_CAPABILITIES for value in normalized_values
        ):
            raise PlayerDelegationEventV1ValidationError(
                "enabled_capability_ids is invalid"
            )
        normalized = {"enabled_capability_ids": normalized_values}
    elif kind == "delegation_issue_operational_order":
        if set(payload) != {"order_id"}:
            raise PlayerDelegationEventV1ValidationError("order payload fields differ")
        order_id = _identifier(payload.get("order_id"), label="order_id")
        if order_id != CAPITAL_RELIEF_ORDER_ID:
            raise PlayerDelegationEventV1ValidationError("operational order is invalid")
        normalized = {"order_id": order_id}
    elif kind == "delegation_talk_to_holder":
        if set(payload) != {"argument"}:
            raise PlayerDelegationEventV1ValidationError("talk payload fields differ")
        normalized = {"argument": _argument(payload.get("argument"))}
    elif kind == "delegation_transfer_to_current_holder":
        if payload:
            raise PlayerDelegationEventV1ValidationError("payload must be empty")
        normalized = {}
    elif kind in {"delegation_revoke_mandate", "delegation_complete_handover"}:
        if set(payload) != {"confirmed"} or payload.get("confirmed") is not True:
            raise PlayerDelegationEventV1ValidationError(
                "event requires confirmed=true"
            )
        normalized = {"confirmed": True}
    else:  # pragma: no cover - exact event set above
        raise AssertionError(kind)
    return kind, nonce, revision, normalized


def _public_message(value: object) -> str:
    clean = " ".join(str(value or "").split())
    return clean[:320] if clean else "委任事件未能处理。"


def _result(
    session: PlayerSession,
    runtime: PlayerDelegationRuntimeSession,
    *,
    accepted: bool,
    applied: bool,
    duplicate: bool,
    revision_before: int,
    error_code: str | None,
    message: str,
    judgment: Mapping[str, Any] | None = None,
    fallback: bool = False,
    fallback_reason: str | None = None,
    staging_events: list[dict[str, Any]] | None = None,
    state: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "schema": dict(PLAYER_DELEGATION_EVENT_RESULT_SCHEMA_V1),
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
            else build_player_delegation_state_v1(session, runtime)
        ),
        "judgment": None if judgment is None else dict(judgment),
        "fallback": bool(fallback),
        "fallback_reason": fallback_reason,
        "staging_events": [] if staging_events is None else staging_events,
    }


def _restore_player_session(target: PlayerSession, snapshot: PlayerSession) -> None:
    world = deepcopy(snapshot.world)
    target.world.clear()
    target.world.update(world)
    for descriptor in fields(PlayerSession):
        if descriptor.name != "world":
            setattr(
                target, descriptor.name, deepcopy(getattr(snapshot, descriptor.name))
            )


def _current_mandate(world: Mapping[str, Any]) -> dict[str, Any]:
    raw = world.get(DELEGATION_STATE_KEY)
    if raw is None:
        raise _DispatchRejected("delegation_not_initialized", "尚未签发委任。")
    state = validate_delegation_state(raw)
    rows = [row for row in state["mandates"].values() if isinstance(row, Mapping)]
    if not rows:
        raise _DispatchRejected("mandate_not_found", "尚未签发委任。")
    priority = {"active": 3, "stale_holder": 2, "revoked": 1}
    rows.sort(
        key=lambda row: (
            priority.get(str(row.get("status", "")), 0),
            int(row.get("issued_month", 0) or 0),
            str(row.get("mandate_id", "")),
        ),
        reverse=True,
    )
    return dict(rows[0])


def _command_id(fingerprint: str, ordinal: int) -> str:
    return f"player-delegation-v1:{fingerprint[:40]}:{ordinal:02d}"


def _run_command(world: dict[str, Any], command: Any) -> None:
    result = handle_delegation_command(world, command)
    if not result.accepted:
        raise _DispatchRejected(
            str(result.error_code or "delegation_command_rejected"),
            result.message,
        )


def _deterministic_dispatch(
    session: PlayerSession,
    *,
    kind: str,
    payload: Mapping[str, Any],
    fingerprint: str,
) -> str:
    month = int(session.world.get("month", 0) or 0)
    if kind == "delegation_issue_mandate":
        initialize_delegated_command(session.world)
        mandate_id = f"mandate:liaodong:{fingerprint[:16]}"
        _run_command(
            session.world,
            IssueMandateCommand(
                command_id=_command_id(fingerprint, 1),
                month=month,
                mandate_id=mandate_id,
                template_id=str(payload["template_id"]),
            ),
        )
        _run_command(
            session.world,
            AssignFormationCommand(
                command_id=_command_id(fingerprint, 2),
                month=month,
                mandate_id=mandate_id,
                formation_id="guanning_army",
            ),
        )
        return "全权经略已签发，关宁军已纳入督师指挥。"

    mandate = _current_mandate(session.world)
    mandate_id = str(mandate["mandate_id"])
    if kind == "delegation_update_capabilities":
        _run_command(
            session.world,
            UpdateMandateCapabilitiesCommand(
                command_id=_command_id(fingerprint, 1),
                month=month,
                mandate_id=mandate_id,
                enabled_capabilities=tuple(payload["enabled_capability_ids"]),
            ),
        )
        return "督师授权清单已更新。"
    if kind == "delegation_issue_operational_order":
        _run_command(
            session.world,
            IssueOperationalOrderCommand(
                command_id=_command_id(fingerprint, 1),
                month=month,
                mandate_id=mandate_id,
                order_id=str(payload["order_id"]),
            ),
        )
        return "己巳勤王任务已签发。"
    if kind == "delegation_transfer_to_current_holder":
        status = effective_mandate_status(session.world, mandate_id)
        ordinal = 1
        if str(mandate.get("status")) == "active" and status == "stale_holder":
            _run_command(
                session.world,
                MarkMandateStaleCommand(
                    command_id=_command_id(fingerprint, ordinal),
                    month=month,
                    mandate_id=mandate_id,
                ),
            )
            ordinal += 1
        _run_command(
            session.world,
            TransferMandateCommand(
                command_id=_command_id(fingerprint, ordinal),
                month=month,
                mandate_id=mandate_id,
            ),
        )
        return "委任已转授给现任督师。"
    if kind == "delegation_revoke_mandate":
        _run_command(
            session.world,
            RevokeMandateCommand(
                command_id=_command_id(fingerprint, 1),
                month=month,
                mandate_id=mandate_id,
            ),
        )
        return "委任已撤销；关宁军仍待交接。"
    if kind == "delegation_complete_handover":
        _run_command(
            session.world,
            CompleteHandoverCommand(
                command_id=_command_id(fingerprint, 1),
                month=month,
                mandate_id=mandate_id,
            ),
        )
        return "委任交接已完成，关宁军恢复皇帝直接控制。"
    raise AssertionError(kind)


def _holder_metadata(world: Mapping[str, Any]) -> tuple[str, str]:
    mandate = _current_mandate(world)
    office_label = str(mandate.get("office_id", ""))
    holder_id = str(mandate.get("holder_id", ""))
    characters = world.get("characters")
    holder = characters.get(holder_id) if isinstance(characters, Mapping) else None
    holder_name = (
        str(holder.get("name", "在任督师"))
        if isinstance(holder, Mapping)
        else "在任督师"
    )
    return holder_id, holder_name or "在任督师"


def _dispatch_talk(
    session: PlayerSession,
    runtime: PlayerDelegationRuntimeSession,
    llm_runtime: PlayerLLMRuntimeSession,
    *,
    argument: str,
) -> tuple[bool, bool, dict[str, str] | None, bool, str | None, str | None, str]:
    if (
        llm_runtime.provider != "openai_compatible"
        or not llm_runtime.connected
        or llm_runtime.client is None
    ):
        return (
            False,
            False,
            None,
            False,
            None,
            "delegation_llm_unavailable",
            "AI 服务暂不可用，本次召见未消耗。",
        )
    holder_id, holder_name = _holder_metadata(session.world)
    public_state = build_player_delegation_state_v1(session, runtime)
    observations = public_state["observation_summary"]
    context = {
        "office_alias": "frontier_commander",
        "mandate_status": public_state["mandate"]["status"],
        "enabled_capability_labels": [
            row["label"]
            for row in public_state["capability_checklist"]
            if row["enabled"] is True
        ],
        "mission_title": public_state["operational_order"]["title"],
        "observation_counts": {
            key: len(observations[key])
            for key in (
                "own_local",
                "own_formations",
                "friendly_formations",
                "enemy_last_contacts",
            )
        },
        "latest_doctrine": public_state["conversation"]["doctrine_code"],
        "own_memory": own_memory_briefing(
            (
                session.world.get("npc_memory", {})
                if isinstance(session.world.get("npc_memory"), dict)
                else {}
            ),
            character_id=holder_id,
            office_id=LIAODONG_FULL_COMMAND_TEMPLATE.office_id,
            include_text=False,
        ),
    }
    directive = judge_dushi_directive(
        client=llm_runtime.client,
        context=context,
        player_argument=argument,
    )
    if not directive.consume_talk or directive.judgment is None:
        return (
            False,
            False,
            None,
            False,
            None,
            "delegation_llm_unavailable",
            technical_failure_public_reason(),
        )
    judgment = {
        "outcome": directive.judgment.outcome,
        "doctrine_code": directive.judgment.doctrine_code,
        "public_reason": directive.judgment.public_reason,
    }
    fallback = directive.fallback
    runtime.record_exchange(
        office_label=LIAODONG_FULL_COMMAND_TEMPLATE.office_id,
        holder_name=holder_name,
        argument=argument,
        judgment=judgment,
        fallback=fallback,
    )
    note = (
        f"皇帝召见：outcome={judgment['outcome']}; "
        f"doctrine={judgment['doctrine_code']}; {judgment['public_reason']}"
    )
    record_scoped_note(
        session.world,
        f"person:{holder_id}",
        kind="emperor_directive",
        text=note,
        outcome=judgment["outcome"],
    )
    record_scoped_note(
        session.world,
        f"office:{LIAODONG_FULL_COMMAND_TEMPLATE.office_id}",
        kind="emperor_directive",
        text=note,
        outcome=judgment["outcome"],
    )
    return (
        not fallback,
        True,
        judgment,
        fallback,
        directive.fallback_reason if fallback else None,
        None,
        ("督师答复格式异常，已按保守判断记录。" if fallback else "督师已作公开答复。"),
    )


def _event_available(state: Mapping[str, Any], kind: str) -> bool:
    capabilities = state.get("capabilities")
    kinds = (
        capabilities.get("event_kinds", ()) if isinstance(capabilities, Mapping) else ()
    )
    return kind in kinds


def _staging_events(
    *,
    kind: str,
    message: str,
    judgment: Mapping[str, Any] | None,
    fallback: bool,
) -> list[dict[str, Any]]:
    staging_kind = {
        "delegation_issue_mandate": "mandate_issued",
        "delegation_update_capabilities": "capabilities_updated",
        "delegation_issue_operational_order": "operational_order_issued",
        "delegation_talk_to_holder": "holder_judgment",
        "delegation_transfer_to_current_holder": "mandate_stale",
        "delegation_revoke_mandate": "mandate_revoked",
        "delegation_complete_handover": "handover_completed",
    }[kind]
    row: dict[str, Any] = {"kind": staging_kind, "message": _public_message(message)}
    if judgment is not None:
        row.update(
            {
                "outcome": str(judgment["outcome"]),
                "doctrine_code": str(judgment["doctrine_code"]),
                "fallback": bool(fallback),
            }
        )
    return [row]


def dispatch_player_delegation_event_v1(
    session: PlayerSession,
    runtime: PlayerDelegationRuntimeSession,
    llm_runtime: PlayerLLMRuntimeSession,
    event: Any,
) -> dict[str, Any]:
    """Validate and atomically apply one PlayerDelegation V1 event."""

    if type(session) is not PlayerSession:
        raise TypeError("session must be a PlayerSession")
    if type(runtime) is not PlayerDelegationRuntimeSession:
        raise TypeError("runtime must be a PlayerDelegationRuntimeSession")
    if type(llm_runtime) is not PlayerLLMRuntimeSession:
        raise TypeError("llm_runtime must be a PlayerLLMRuntimeSession")
    revision_before = session.revision
    try:
        kind, nonce, expected_revision, payload = validate_player_delegation_event_v1(
            event
        )
    except PlayerDelegationEventV1ValidationError:
        return _result(
            session,
            runtime,
            accepted=False,
            applied=False,
            duplicate=False,
            revision_before=revision_before,
            error_code="invalid_delegation_event",
            message="委任事件的 schema、字段或类型无效。",
        )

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
                message="该 nonce 已用于另一委任事件。",
            )
        return _result(
            session,
            runtime,
            accepted=False,
            applied=False,
            duplicate=True,
            revision_before=revision_before,
            error_code=previous.error_code,
            message="重复委任事件已安全忽略。",
            judgment=previous.judgment,
            staging_events=[],
        )

    candidate_session = deepcopy(session)
    candidate_runtime = deepcopy(runtime)
    accepted = False
    applied = False
    error_code: str | None = None
    message = "委任事件未能处理。"
    judgment: dict[str, str] | None = None
    fallback = False
    fallback_reason: str | None = None
    before_state: Mapping[str, Any] | None = None

    if expected_revision != revision_before:
        error_code = "stale_player_revision"
        message = (
            f"委任事件 revision {expected_revision} 已过期；当前为 {revision_before}。"
        )
    else:
        try:
            before_state = build_player_delegation_state_v1(session, runtime)
            if not _event_available(before_state, kind):
                raise _DispatchRejected(
                    "delegation_event_unavailable",
                    "当前委任阶段不允许该操作。",
                )
            if kind == "delegation_talk_to_holder":
                (
                    accepted,
                    applied,
                    judgment,
                    fallback,
                    fallback_reason,
                    error_code,
                    message,
                ) = _dispatch_talk(
                    candidate_session,
                    candidate_runtime,
                    llm_runtime,
                    argument=str(payload["argument"]),
                )
            else:
                message = _deterministic_dispatch(
                    candidate_session,
                    kind=kind,
                    payload=payload,
                    fingerprint=fingerprint,
                )
                accepted = True
                applied = True
        except _DispatchRejected as exc:
            error_code = exc.code
            message = str(exc)
        except Exception:
            accepted = False
            applied = False
            judgment = None
            fallback = False
            fallback_reason = None
            error_code = "delegation_host_error"
            message = "委任 Host 处理异常，游戏状态未改变。"

    if applied:
        candidate_session.revision = revision_before + 1
    else:
        candidate_session = deepcopy(session)
        # A talk adapter may have staged presentation state before a later
        # memory/domain write failed.  Rejections retain only their bounded
        # feedback and nonce outcome, never a partially consumed exchange.
        candidate_runtime = deepcopy(runtime)

    feedback_kind = (
        "success"
        if accepted and applied
        else "warning" if applied or fallback else "error"
    )
    feedback_code = (
        kind
        if accepted
        else str(error_code or fallback_reason or "delegation_rejected")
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
        prospective_state = build_player_delegation_state_v1(
            candidate_session,
            candidate_runtime,
        )
        staging = (
            _staging_events(
                kind=kind,
                message=message,
                judgment=judgment,
                fallback=fallback,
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
            error_code="delegation_transaction_failed",
            message="委任 transaction 收尾失败，游戏与对话状态均未改变。",
        )

    session_before = deepcopy(session)
    runtime_before = deepcopy(runtime)
    try:
        if applied:
            _restore_player_session(session, candidate_session)
        restore_player_delegation_runtime_session(runtime, candidate_runtime)
    except Exception:
        _restore_player_session(session, session_before)
        restore_player_delegation_runtime_session(runtime, runtime_before)
        return _result(
            session,
            runtime,
            accepted=False,
            applied=False,
            duplicate=False,
            revision_before=revision_before,
            error_code="delegation_transaction_failed",
            message="委任 transaction 提交失败，游戏与对话状态均已恢复。",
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
    "PlayerDelegationEventV1ValidationError",
    "dispatch_player_delegation_event_v1",
    "validate_player_delegation_event_v1",
]
