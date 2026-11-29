"""Explicit additive public projection for PlayerDelegation V2.

V1 remains byte frozen.  V2 reuses its unchanged public fields, then replaces
the lifecycle and observation sections from validated backend-owned state.
No identifier used to address a hostile formation or committed cause crosses
this projection.
"""

from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
from typing import Any

from ming_world_engine.agents.power_observation import build_power_observation
from ming_world_engine.delegation.reducer import (
    DELEGATION_STATE_KEY,
    validate_delegation_state,
)
from ming_world_engine.delegation.projection import freshness_for
from ming_world_engine.delegation.registry import capital_relief_return_target
from ming_world_engine.player.delegation_runtime import PlayerDelegationRuntimeSession
from ming_world_engine.player.session import PlayerSession

from .player_delegation_projection_v1 import (
    PLAYER_DELEGATION_EVENT_KINDS,
    _observation_row as _observation_row_v1,
    build_player_delegation_state_v1,
)


PLAYER_DELEGATION_STATE_SCHEMA_V2 = {
    "name": "mwe.player_delegation_state",
    "version": 2,
}
PLAYER_DELEGATION_EVENT_SCHEMA_V2 = {
    "name": "mwe.player_delegation_event",
    "version": 2,
}
PLAYER_DELEGATION_EVENT_RESULT_SCHEMA_V2 = {
    "name": "mwe.player_delegation_event_result",
    "version": 2,
}
PLAYER_DELEGATION_EVENT_KINDS_V2 = tuple(PLAYER_DELEGATION_EVENT_KINDS)

_ORDER_STATUS_PRIORITY = {"active": 3, "returning": 2, "closed": 1}
_ORDER_LIFECYCLE_LABELS = {
    "none": "尚无临时军令",
    "active": "执行中",
    "returning": "回防中",
    "closed": "已结案",
}
_OBJECTIVE_LABELS = {"relieve_capital": "驰援京师"}
_EXPIRY_LABELS = {"capital_relief_resolved": "京师解围后转入回防"}
_SOURCE_LABELS = {
    "local_direct": "辖区直报",
    "formation_direct": "所属军阵直报",
    "operational_dispatch": "临时军令协同",
    "scout_contact": "已提交战役或战斗接触",
}
_OBSERVATION_DESTINATIONS = {
    "own_local": "own_local",
    "own_formation": "own_formations",
    "friendly_formation": "friendly_formations",
    "enemy_contact": "enemy_last_contacts",
}
_MAX_PUBLIC_OBSERVATIONS = 64
_MAX_PUBLIC_ALLOWED_REGIONS = 32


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


def _current_order(
    state: Mapping[str, Any], mandate_id: str
) -> dict[str, Any] | None:
    orders = state.get("operational_orders")
    if not isinstance(orders, Mapping):
        return None
    rows = [
        deepcopy(row)
        for row in orders.values()
        if isinstance(row, Mapping) and row.get("mandate_id") == mandate_id
    ]
    if not rows:
        return None
    rows.sort(
        key=lambda row: (
            _ORDER_STATUS_PRIORITY.get(str(row.get("status", "")), 0),
            int(row.get("issued_month", 0) or 0),
            str(row.get("order_id", "")),
        ),
        reverse=True,
    )
    return rows[0]


def _nullable_month(value: object) -> int | None:
    return value if type(value) is int and value >= 0 else None


def _return_target_label(
    world: Mapping[str, Any], order: Mapping[str, Any]
) -> str | None:
    if order.get("status") != "returning":
        return None
    armies = world.get("armies")
    if not isinstance(armies, Mapping):
        return None
    locations: set[str] = set()
    for formation_id in order.get("assigned_formation_ids", ()):
        army = armies.get(formation_id)
        location = army.get("location") if isinstance(army, Mapping) else None
        if isinstance(location, str) and location:
            locations.add(location)
    if len(locations) != 1:
        return None
    return capital_relief_return_target(next(iter(locations)))


def _order_projection(
    world: Mapping[str, Any], order: Mapping[str, Any] | None
) -> dict[str, Any]:
    if order is None:
        return {
            "status": "none",
            "lifecycle_label": _ORDER_LIFECYCLE_LABELS["none"],
            "title": None,
            "objective_label": None,
            "allowed_region_labels": [],
            "expires_when_label": None,
            "issued_month": None,
            "return_started_month": None,
            "closed_month": None,
            "return_target_label": None,
            "resolution_code": None,
        }
    status = str(order.get("status", "none"))
    if status not in _ORDER_LIFECYCLE_LABELS:
        status = "none"
    return {
        "status": status,
        "lifecycle_label": _ORDER_LIFECYCLE_LABELS[status],
        "title": str(order.get("title", "")) or None,
        "objective_label": _OBJECTIVE_LABELS.get(
            str(order.get("objective", "")), "既定军事目标"
        ),
        "allowed_region_labels": [
            str(value)
            for value in order.get("allowed_regions", ())[:_MAX_PUBLIC_ALLOWED_REGIONS]
        ],
        "expires_when_label": _EXPIRY_LABELS.get(
            str(order.get("expires_when", "")), "任务完成后转入回防"
        ),
        "issued_month": _nullable_month(order.get("issued_month")),
        "return_started_month": _nullable_month(
            order.get("return_started_month")
        ),
        "closed_month": _nullable_month(
            order.get("closed_month", order.get("ended_month"))
        ),
        "return_target_label": _return_target_label(world, order),
        "resolution_code": (
            str(order.get("resolution_code"))
            if isinstance(order.get("resolution_code"), str)
            and order.get("resolution_code")
            else None
        ),
    }


def _observation_row_v2(
    world: Mapping[str, Any], row: Mapping[str, Any]
) -> dict[str, Any]:
    projected = _observation_row_v1(world, row)
    projected["observed_month"] = int(row.get("observed_month", 0) or 0)
    source = str(row.get("source", ""))
    projected["source_label"] = _SOURCE_LABELS.get(source, "已提交军情")
    return projected


def _committed_enemy_contact_archive(
    state: Mapping[str, Any],
    *,
    mandate_id: str,
    current_month: int,
) -> list[dict[str, Any]]:
    """Project stale-holder contacts without consulting live hostile state."""

    contacts = state.get("observation_contacts")
    if not isinstance(contacts, Mapping):
        return []
    archived = sorted(
        (
            row
            for row in contacts.values()
            if isinstance(row, Mapping)
            and row.get("mandate_id") == mandate_id
            and row.get("category") == "enemy_contact"
        ),
        key=lambda row: (
            int(row.get("observed_month", 0) or 0),
            str(row.get("observation_id", "")),
        ),
    )
    projected: list[dict[str, Any]] = []
    for index, row in enumerate(archived[:_MAX_PUBLIC_OBSERVATIONS], start=1):
        payload = row.get("payload")
        safe_payload = payload if isinstance(payload, Mapping) else {}
        observed_month = int(row.get("observed_month", 0) or 0)
        source = str(row.get("source", ""))
        projected.append(
            {
                "category": "enemy_contact",
                "label": f"敌情 {index}",
                "location_label": (
                    str(safe_payload.get("location"))
                    if safe_payload.get("location") is not None
                    else None
                ),
                "status_label": str(safe_payload.get("status", "known")),
                "freshness": freshness_for(
                    current_month=current_month,
                    observed_month=observed_month,
                ),
                "confidence": str(row.get("confidence", "medium")),
                "commandable": False,
                "strength_band": safe_payload.get("strength_band"),
                "supply_band": safe_payload.get("supply_band"),
                "morale_band": safe_payload.get("morale_band"),
                "fatigue_band": safe_payload.get("fatigue_band"),
                "unrest_band": None,
                "misery_band": None,
                "observed_month": observed_month,
                "source_label": _SOURCE_LABELS.get(source, "已提交军情"),
            }
        )
    return projected


def _observation_summary_v2(
    world: Mapping[str, Any],
    state: Mapping[str, Any] | None,
    mandate: Mapping[str, Any] | None,
    status: str,
) -> dict[str, list[dict[str, Any]]]:
    grouped: dict[str, list[dict[str, Any]]] = {
        "own_local": [],
        "own_formations": [],
        "friendly_formations": [],
        "enemy_last_contacts": [],
    }
    if mandate is None:
        return grouped
    if status == "stale_holder" and state is not None:
        grouped["enemy_last_contacts"] = _committed_enemy_contact_archive(
            state,
            mandate_id=str(mandate.get("mandate_id", "")),
            current_month=int(world.get("month", 0) or 0),
        )
        return grouped
    if status != "active":
        return grouped
    try:
        rows = build_power_observation(
            world,
            mandate_id=str(mandate["mandate_id"]),
            holder_id=str(mandate["holder_id"]),
        )
    except Exception:
        return grouped
    for row in rows[:_MAX_PUBLIC_OBSERVATIONS]:
        destination = _OBSERVATION_DESTINATIONS.get(str(row.get("category", "")))
        if destination is not None:
            grouped[destination].append(_observation_row_v2(world, row))
    return grouped


def _active_ming_successor_present(
    world: Mapping[str, Any], mandate: Mapping[str, Any]
) -> bool:
    """Whether the mandate's office has a distinct active Ming successor."""

    office_id = mandate.get("office_id")
    seats = world.get("seats")
    seat = seats.get(office_id) if isinstance(seats, Mapping) else None
    successor_id = seat.get("person_id") if isinstance(seat, Mapping) else None
    if (
        not isinstance(successor_id, str)
        or not successor_id
        or successor_id == mandate.get("holder_id")
    ):
        return False
    characters = world.get("characters")
    successor = (
        characters.get(successor_id) if isinstance(characters, Mapping) else None
    )
    return bool(
        isinstance(successor, Mapping)
        and successor.get("status") == "active"
        and successor.get("faction") == "ming"
    )


def build_player_delegation_state_v2(
    session: PlayerSession,
    runtime: PlayerDelegationRuntimeSession | None = None,
) -> dict[str, Any]:
    """Build the explicit V2 contract without changing or upgrading V1."""

    base = deepcopy(build_player_delegation_state_v1(session, runtime))
    base["schema"] = dict(PLAYER_DELEGATION_STATE_SCHEMA_V2)
    raw_state = session.world.get(DELEGATION_STATE_KEY)
    state: dict[str, Any] | None = None
    mandate: dict[str, Any] | None = None
    order: dict[str, Any] | None = None
    if raw_state is not None:
        try:
            state = validate_delegation_state(raw_state)
            mandate = _current_mandate(state)
            if mandate is not None:
                order = _current_order(state, str(mandate.get("mandate_id", "")))
        except Exception:
            mandate = None
            order = None
    base["operational_order"] = _order_projection(session.world, order)
    base["observation_summary"] = _observation_summary_v2(
        session.world,
        state,
        mandate,
        str(base.get("mandate", {}).get("status", "invalid")),
    )
    if order is not None:
        capabilities = base.get("capabilities")
        kinds = (
            capabilities.get("event_kinds")
            if isinstance(capabilities, Mapping)
            else None
        )
        if isinstance(kinds, list):
            capabilities["event_kinds"] = [
                kind
                for kind in kinds
                if kind != "delegation_issue_operational_order"
            ]
    capabilities = base.get("capabilities")
    kinds = (
        capabilities.get("event_kinds")
        if isinstance(capabilities, Mapping)
        else None
    )
    if (
        isinstance(kinds, list)
        and "delegation_transfer_to_current_holder" in kinds
        and (
            mandate is None
            or not _active_ming_successor_present(session.world, mandate)
        )
    ):
        capabilities["event_kinds"] = [
            kind
            for kind in kinds
            if kind != "delegation_transfer_to_current_holder"
        ]
    return base


__all__ = [
    "PLAYER_DELEGATION_EVENT_KINDS_V2",
    "PLAYER_DELEGATION_EVENT_RESULT_SCHEMA_V2",
    "PLAYER_DELEGATION_EVENT_SCHEMA_V2",
    "PLAYER_DELEGATION_STATE_SCHEMA_V2",
    "build_player_delegation_state_v2",
]
