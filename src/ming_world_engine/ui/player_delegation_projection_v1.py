"""Detached backend-owned projection for PlayerDelegation V1."""

from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
from typing import Any

from ming_world_engine.agents.power_observation import (
    build_mandate_report,
    build_power_observation,
)
from ming_world_engine.delegation.reducer import (
    DELEGATION_STATE_KEY,
    effective_mandate_status,
    validate_delegation_state,
)
from ming_world_engine.delegation.registry import (
    CAPITAL_RELIEF_ORDER_ID,
    LIAODONG_CAPABILITIES,
    LIAODONG_FULL_COMMAND_TEMPLATE,
)
from ming_world_engine.player.delegation_runtime import (
    PlayerDelegationRuntimeSession,
)
from ming_world_engine.player.session import PlayerSession


PLAYER_DELEGATION_STATE_SCHEMA_V1 = {
    "name": "mwe.player_delegation_state",
    "version": 1,
}
PLAYER_DELEGATION_EVENT_SCHEMA_V1 = {
    "name": "mwe.player_delegation_event",
    "version": 1,
}
PLAYER_DELEGATION_EVENT_RESULT_SCHEMA_V1 = {
    "name": "mwe.player_delegation_event_result",
    "version": 1,
}

PLAYER_DELEGATION_EVENT_KINDS = (
    "delegation_issue_mandate",
    "delegation_update_capabilities",
    "delegation_issue_operational_order",
    "delegation_talk_to_holder",
    "delegation_transfer_to_current_holder",
    "delegation_revoke_mandate",
    "delegation_complete_handover",
)

MAX_PUBLIC_ASSIGNED_FORMATIONS = 16
MAX_PUBLIC_ALLOWED_REGIONS = 32
MAX_PUBLIC_OBSERVATIONS = 64
MAX_PUBLIC_REPORT_ROWS = 64
MAX_PUBLIC_CONVERSATION_TURNS = 24

_CAPABILITY_LABELS = {
    "hold_assigned_formations": "固守所属军队",
    "move_assigned_formations": "调动所属军队",
    "attack_with_assigned_formations": "令所属军队攻击",
    "reinforce_assigned_formations": "补员",
    "resupply_assigned_formations": "补给",
}
_MANDATE_STATUS_LABELS = {
    "none": "尚未委任",
    "active": "有效",
    "stale_holder": "任职人已变更，等待转授",
    "revoked_pending_handover": "已撤销，等待交接",
    "handover_complete": "交接完成",
    "invalid": "委任状态不可用",
}
_FORMATION_BLOCKED_MESSAGE = (
    "此军已委任蓟辽督师；请通过召见、调整授权、调整任务、改隶或撤销处理。"
)
_OBJECTIVE_LABELS = {
    "relieve_capital": "驰援京师",
}
_EXPIRY_LABELS = {
    "capital_relief_resolved": "京师解围后结束",
}


def _current_holder(world: Mapping[str, Any]) -> tuple[str | None, str | None]:
    seats = world.get("seats")
    seat = (
        seats.get(LIAODONG_FULL_COMMAND_TEMPLATE.office_id)
        if isinstance(seats, Mapping)
        else None
    )
    holder_id = seat.get("person_id") if isinstance(seat, Mapping) else None
    if not isinstance(holder_id, str) or not holder_id:
        return None, None
    characters = world.get("characters")
    holder = characters.get(holder_id) if isinstance(characters, Mapping) else None
    if not isinstance(holder, Mapping):
        return holder_id, "在任督师"
    name = holder.get("name")
    return holder_id, str(name) if isinstance(name, str) and name else "在任督师"


def _current_mandate(state: Mapping[str, Any]) -> dict[str, Any] | None:
    mandates = state.get("mandates")
    if not isinstance(mandates, Mapping):
        return None
    rows = [deepcopy(row) for row in mandates.values() if isinstance(row, Mapping)]
    if not rows:
        return None
    priority = {"active": 3, "stale_holder": 2, "revoked": 1}
    rows.sort(
        key=lambda row: (
            priority.get(str(row.get("status", "")), 0),
            int(row.get("issued_month", 0) or 0),
            str(row.get("mandate_id", "")),
        ),
        reverse=True,
    )
    return rows[0]


def _active_assignments(
    state: Mapping[str, Any], mandate_id: str
) -> list[dict[str, Any]]:
    assignments = state.get("command_assignments")
    if not isinstance(assignments, Mapping):
        return []
    return sorted(
        (
            deepcopy(row)
            for row in assignments.values()
            if isinstance(row, Mapping)
            and row.get("mandate_id") == mandate_id
            and row.get("status") == "active"
        ),
        key=lambda row: str(row.get("formation_id", "")),
    )


def _active_order(state: Mapping[str, Any], mandate_id: str) -> dict[str, Any] | None:
    orders = state.get("operational_orders")
    if not isinstance(orders, Mapping):
        return None
    rows = sorted(
        (
            deepcopy(row)
            for row in orders.values()
            if isinstance(row, Mapping)
            and row.get("mandate_id") == mandate_id
            and row.get("status") == "active"
        ),
        key=lambda row: str(row.get("order_id", "")),
    )
    return rows[0] if rows else None


def _public_status(
    world: Mapping[str, Any],
    mandate: Mapping[str, Any] | None,
    assignments: list[dict[str, Any]],
) -> str:
    if mandate is None:
        return "none"
    mandate_id = str(mandate.get("mandate_id", ""))
    try:
        status = effective_mandate_status(world, mandate_id)
    except Exception:
        return "invalid"
    if status == "revoked":
        return "revoked_pending_handover" if assignments else "handover_complete"
    return status if status in {"active", "stale_holder"} else "invalid"


def _formation_rows(
    world: Mapping[str, Any], assignments: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    armies = world.get("armies")
    result: list[dict[str, Any]] = []
    for assignment in assignments:
        formation_id = str(assignment.get("formation_id", ""))
        army = armies.get(formation_id) if isinstance(armies, Mapping) else None
        if not isinstance(army, Mapping):
            continue
        result.append(
            {
                "label": str(army.get("name", "所属军队")),
                "status": str(army.get("status", "unknown")),
                "location_label": str(army.get("location", "未知")),
                "direct_control_blocked": True,
                "blocked_code": "delegated_command_active",
                "blocked_message": _FORMATION_BLOCKED_MESSAGE,
            }
        )
    return result


def _observation_row(
    world: Mapping[str, Any], row: Mapping[str, Any]
) -> dict[str, Any]:
    category = str(row.get("category", ""))
    subject_id = str(row.get("subject_id", ""))
    if row.get("subject_kind") == "formation":
        subjects = world.get("armies")
    else:
        subjects = world.get("regions")
    subject = subjects.get(subject_id) if isinstance(subjects, Mapping) else None
    label = (
        str(subject.get("name", "可见对象"))
        if isinstance(subject, Mapping)
        else "可见对象"
    )
    payload = row.get("payload") if isinstance(row.get("payload"), Mapping) else {}
    return {
        "category": category,
        "label": label,
        "location_label": (
            str(payload.get("location"))
            if payload.get("location") is not None
            else None
        ),
        "status_label": str(payload.get("status", payload.get("control", "known"))),
        "freshness": str(row.get("freshness", "current")),
        "confidence": str(row.get("confidence", "direct")),
        "commandable": bool(row.get("commandable", False)),
        "strength_band": payload.get("strength_band"),
        "supply_band": payload.get("supply_band"),
        "morale_band": payload.get("morale_band"),
        "fatigue_band": payload.get("fatigue_band"),
        "unrest_band": payload.get("unrest_band"),
        "misery_band": payload.get("misery_band"),
    }


def _observation_summary(
    world: Mapping[str, Any],
    mandate: Mapping[str, Any] | None,
    status: str,
) -> dict[str, list[dict[str, Any]]]:
    grouped = {
        "own_local": [],
        "own_formations": [],
        "friendly_formations": [],
        "enemy_last_contacts": [],
    }
    if mandate is None or status != "active":
        return grouped
    try:
        rows = build_power_observation(
            world,
            mandate_id=str(mandate["mandate_id"]),
            holder_id=str(mandate["holder_id"]),
        )
    except Exception:
        return grouped
    destinations = {
        "own_local": "own_local",
        "own_formation": "own_formations",
        "friendly_formation": "friendly_formations",
        "enemy_contact": "enemy_last_contacts",
    }
    for row in rows[:MAX_PUBLIC_OBSERVATIONS]:
        category = str(row.get("category", ""))
        destination = destinations.get(category)
        if destination is not None:
            grouped[destination].append(_observation_row(world, row))
    return grouped


def _mandate_report(
    world: Mapping[str, Any],
    runtime: PlayerDelegationRuntimeSession,
    mandate: Mapping[str, Any] | None,
    holder_name: str | None,
    status: str,
) -> dict[str, Any]:
    base = {
        "status": "unavailable",
        "public_report": "尚无督师奏报。",
        "own_formation_labels": [],
        "friendly_support_labels": [],
        "enemy_contact_labels": [],
        "requests": [],
        "risks": [],
    }
    if mandate is None:
        return base
    try:
        report = build_mandate_report(world, mandate_id=str(mandate["mandate_id"]))
    except Exception:
        return base
    thread_id = (
        runtime.conversation_id(LIAODONG_FULL_COMMAND_TEMPLATE.office_id, holder_name)
        if holder_name
        else None
    )
    latest = runtime.latest_report_by_thread.get(thread_id, {}) if thread_id else {}
    report_ready = (
        status == "active"
        and isinstance(latest, Mapping)
        and latest.get("schema") == {
            "name": "mwe.dushi_month_summary",
            "version": 1,
        }
        and isinstance(latest.get("public_report"), str)
        and bool(str(latest["public_report"]).strip())
    )
    if not report_ready:
        return base
    return {
        "status": "ready",
        "public_report": str(latest["public_report"]),
        "own_formation_labels": [
            str(row.get("label", "所属军队"))
            for row in report.get("own_formations", ())[:MAX_PUBLIC_REPORT_ROWS]
            if isinstance(row, Mapping)
        ],
        "friendly_support_labels": [
            str(row.get("label", "友军"))
            for row in report.get("friendly_support", ())[:MAX_PUBLIC_REPORT_ROWS]
            if isinstance(row, Mapping)
        ],
        "enemy_contact_labels": [
            str(row.get("label", "敌情"))
            for row in report.get("enemy_last_contacts", ())[:MAX_PUBLIC_REPORT_ROWS]
            if isinstance(row, Mapping)
        ],
        "requests": [str(value) for value in report.get("requests", ())[:5]],
        "risks": [str(value) for value in report.get("risks", ())[:5]],
    }


def _conversation(
    runtime: PlayerDelegationRuntimeSession,
    holder_name: str | None,
) -> dict[str, Any]:
    if holder_name is None:
        return {
            "holder_name": None,
            "talks_used": 0,
            "talks_limit": runtime.talk_limit,
            "talks_remaining": runtime.talk_limit,
            "doctrine_code": None,
            "turns": [],
        }
    conversation_id = runtime.conversation_id(
        LIAODONG_FULL_COMMAND_TEMPLATE.office_id,
        holder_name,
    )
    used = runtime.talks_used(conversation_id)
    return {
        "holder_name": holder_name,
        "talks_used": used,
        "talks_limit": runtime.talk_limit,
        "talks_remaining": max(0, runtime.talk_limit - used),
        "doctrine_code": runtime.doctrine_by_thread.get(conversation_id),
        "turns": deepcopy(
            runtime.conversations.get(conversation_id, [])[
                -MAX_PUBLIC_CONVERSATION_TURNS:
            ]
        ),
    }


def _event_capabilities(
    *,
    holder_present: bool,
    mandate: Mapping[str, Any] | None,
    status: str,
    assignments: list[dict[str, Any]],
    order: Mapping[str, Any] | None,
    talks_remaining: int,
) -> list[str]:
    available: set[str] = set()
    if holder_present and (mandate is None or status == "handover_complete"):
        available.add("delegation_issue_mandate")
    if mandate is not None and status == "active":
        available.add("delegation_update_capabilities")
        available.add("delegation_revoke_mandate")
        if assignments and order is None:
            available.add("delegation_issue_operational_order")
        if talks_remaining > 0:
            available.add("delegation_talk_to_holder")
    if mandate is not None and status == "stale_holder" and holder_present:
        available.add("delegation_transfer_to_current_holder")
        available.add("delegation_revoke_mandate")
    if mandate is not None and status == "revoked_pending_handover" and assignments:
        available.add("delegation_complete_handover")
    return [kind for kind in PLAYER_DELEGATION_EVENT_KINDS if kind in available]


def _feedback(
    runtime: PlayerDelegationRuntimeSession,
    *,
    invalid: bool,
) -> dict[str, str]:
    if invalid:
        return {
            "kind": "error",
            "code": "invalid_delegation_state",
            "message": "委任指挥状态暂不可用。",
        }
    if isinstance(runtime.feedback, Mapping) and set(runtime.feedback) == {
        "kind",
        "code",
        "message",
    }:
        return {key: str(runtime.feedback[key]) for key in ("kind", "code", "message")}
    return {
        "kind": "notice",
        "code": "delegation_ready",
        "message": "军镇与督师界面已就绪。",
    }


def build_player_delegation_state_v1(
    session: PlayerSession,
    runtime: PlayerDelegationRuntimeSession | None = None,
) -> dict[str, Any]:
    """Build one detached public state without normalizing the world."""

    if type(session) is not PlayerSession:
        raise TypeError("session must be a PlayerSession")
    if runtime is None:
        runtime = PlayerDelegationRuntimeSession()
    if type(runtime) is not PlayerDelegationRuntimeSession:
        raise TypeError("runtime must be a PlayerDelegationRuntimeSession")

    holder_id, holder_name = _current_holder(session.world)
    raw_state = session.world.get(DELEGATION_STATE_KEY)
    invalid = False
    if raw_state is None:
        state: dict[str, Any] = {
            "mandates": {},
            "command_assignments": {},
            "operational_orders": {},
        }
    else:
        try:
            state = validate_delegation_state(raw_state)
        except Exception:
            invalid = True
            state = {
                "mandates": {},
                "command_assignments": {},
                "operational_orders": {},
            }
    mandate = _current_mandate(state)
    mandate_id = str(mandate.get("mandate_id", "")) if mandate else ""
    assignments = _active_assignments(state, mandate_id) if mandate else []
    order = _active_order(state, mandate_id) if mandate else None
    status = (
        "invalid" if invalid else _public_status(session.world, mandate, assignments)
    )
    conversation = _conversation(runtime, holder_name)
    enabled = set(mandate.get("capabilities", ())) if mandate else set()
    event_kinds = _event_capabilities(
        holder_present=holder_id is not None,
        mandate=mandate,
        status=status,
        assignments=assignments,
        order=order,
        talks_remaining=int(conversation["talks_remaining"]),
    )
    return {
        "schema": dict(PLAYER_DELEGATION_STATE_SCHEMA_V1),
        "player_revision": session.revision,
        "month": int(session.world.get("month", 0) or 0),
        "office": {
            "office_label": LIAODONG_FULL_COMMAND_TEMPLATE.office_id,
            "holder_name": holder_name,
            "status": "filled" if holder_id is not None else "vacant",
        },
        "mandate": {
            "status": status,
            "status_label": _MANDATE_STATUS_LABELS[status],
            "title": str(mandate.get("title", "")) if mandate else None,
            "holder_name": (
                str(
                    session.world.get("characters", {})
                    .get(str(mandate.get("holder_id", "")), {})
                    .get("name", "在任督师")
                )
                if mandate
                else None
            ),
            "issued_month": int(mandate.get("issued_month", 0)) if mandate else None,
            "direct_control_blocked": bool(assignments),
        },
        "capability_checklist": [
            {
                "capability_id": capability,
                "label": _CAPABILITY_LABELS[capability],
                "enabled": capability in enabled,
            }
            for capability in LIAODONG_CAPABILITIES
        ],
        "assigned_formations": _formation_rows(
            session.world,
            assignments,
        )[:MAX_PUBLIC_ASSIGNED_FORMATIONS],
        "operational_order": {
            "status": str(order.get("status", "none")) if order else "none",
            "title": str(order.get("title", "")) if order else None,
            "objective_label": (
                _OBJECTIVE_LABELS.get(
                    str(order.get("objective", "")),
                    "既定军事目标",
                )
                if order
                else None
            ),
            "allowed_region_labels": (
                [
                    str(value)
                    for value in order.get("allowed_regions", ())[
                        :MAX_PUBLIC_ALLOWED_REGIONS
                    ]
                ]
                if order
                else []
            ),
            "expires_when_label": (
                _EXPIRY_LABELS.get(
                    str(order.get("expires_when", "")),
                    "任务完成后结束",
                )
                if order
                else None
            ),
        },
        "observation_summary": _observation_summary(
            session.world,
            mandate,
            status,
        ),
        "mandate_report": _mandate_report(
            session.world,
            runtime,
            mandate,
            holder_name,
            status,
        ),
        "conversation": conversation,
        "capabilities": {"event_kinds": event_kinds},
        "feedback": _feedback(runtime, invalid=invalid),
    }


__all__ = [
    "PLAYER_DELEGATION_EVENT_KINDS",
    "PLAYER_DELEGATION_EVENT_RESULT_SCHEMA_V1",
    "PLAYER_DELEGATION_EVENT_SCHEMA_V1",
    "PLAYER_DELEGATION_STATE_SCHEMA_V1",
    "build_player_delegation_state_v1",
]
