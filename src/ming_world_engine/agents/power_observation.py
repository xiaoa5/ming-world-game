"""Holder-scoped power observation and reduced emperor reports.

This module never builds a global military view.  Own territory comes from the
delegated power's actual ``controlled_regions``; own formations come from
active assignments; friendly formations come only from active operational
orders; enemy truth comes only from stored contact snapshots.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Set
from typing import Any

from ming_world_engine.delegation.ledger import detached_json
from ming_world_engine.delegation.models import (
    DelegationError,
    MandateReport,
    PowerObservation,
    dataclass_record,
)
from ming_world_engine.delegation.projection import (
    army_observation_payload,
    freshness_for,
    local_observation_payload,
)
from ming_world_engine.delegation.reducer import (
    DELEGATION_STATE_KEY,
    effective_mandate_status,
    validate_delegation_state,
)


POWER_OBSERVATION_SCHEMA = {"name": "mwe.power_observation", "version": 1}
MANDATE_REPORT_SCHEMA = {"name": "mwe.mandate_report", "version": 1}


def _current_holder(world: Mapping[str, Any], office_id: str) -> str | None:
    seats = world.get("seats")
    seat = seats.get(office_id) if isinstance(seats, Mapping) else None
    holder = seat.get("person_id") if isinstance(seat, Mapping) else None
    return str(holder) if isinstance(holder, str) and holder else None


def _holder_active(world: Mapping[str, Any], holder_id: str) -> bool:
    characters = world.get("characters")
    holder = characters.get(holder_id) if isinstance(characters, Mapping) else None
    return bool(
        isinstance(holder, Mapping)
        and holder.get("status") == "active"
        and holder.get("faction") == "ming"
    )


def _state_and_mandate(
    world: Mapping[str, Any],
    mandate_id: str,
) -> tuple[dict[str, Any], dict[str, Any]]:
    raw = world.get(DELEGATION_STATE_KEY)
    if raw is None:
        raise DelegationError("delegation_not_initialized", "delegated command state is not initialized")
    state = validate_delegation_state(raw)
    mandate = state["mandates"].get(mandate_id)
    if not isinstance(mandate, dict):
        raise DelegationError("mandate_not_found", f"unknown delegated mandate: {mandate_id}")
    return state, mandate


def _authorize_holder(
    world: Mapping[str, Any],
    mandate: Mapping[str, Any],
    holder_id: str,
) -> None:
    if mandate.get("status") != "active":
        raise DelegationError("mandate_inactive", "delegated mandate is not active")
    bound_holder = str(mandate.get("holder_id", ""))
    current_holder = _current_holder(world, str(mandate.get("office_id", "")))
    if current_holder != bound_holder or not _holder_active(world, bound_holder):
        raise DelegationError("stale_holder", "delegated mandate holder no longer matches the active seat")
    if holder_id != bound_holder:
        raise DelegationError("holder_not_authorized", "caller is not the holder bound to this mandate")


def _observation_record(observation: PowerObservation) -> dict[str, Any]:
    record = dataclass_record(observation)
    record["schema"] = dict(POWER_OBSERVATION_SCHEMA)
    clean = detached_json(record)
    if not isinstance(clean, dict):
        raise AssertionError("power observation must be an object")
    return clean


def build_power_observation(
    world: Mapping[str, Any],
    *,
    mandate_id: str,
    holder_id: str,
) -> list[dict[str, Any]]:
    """Return the four bounded observation categories for the active holder."""

    state, mandate = _state_and_mandate(world, mandate_id)
    _authorize_holder(world, mandate, holder_id)
    month = int(world.get("month", 0))
    rows: list[dict[str, Any]] = []

    powers = world.get("powers")
    delegated_power = powers.get(mandate["delegated_power_id"]) if isinstance(powers, Mapping) else None
    regions = world.get("regions")
    if isinstance(delegated_power, Mapping) and isinstance(regions, Mapping):
        for region_id in sorted(str(value) for value in delegated_power.get("controlled_regions", ())):
            region = regions.get(region_id)
            if not isinstance(region, Mapping):
                continue
            rows.append(
                _observation_record(
                    PowerObservation(
                        observation_id=f"live-local:{mandate_id}:{region_id}",
                        mandate_id=mandate_id,
                        category="own_local",
                        subject_kind="region",
                        subject_id=region_id,
                        source="local_direct",
                        observed_month=month,
                        freshness="current",
                        confidence="direct",
                        payload=local_observation_payload(region_id, region),
                        commandable=False,
                    )
                )
            )

    assignments = [
        row
        for row in state["command_assignments"].values()
        if isinstance(row, Mapping)
        and row.get("mandate_id") == mandate_id
        and row.get("status") == "active"
    ]
    armies = world.get("armies")
    for assignment in sorted(assignments, key=lambda row: str(row.get("formation_id", ""))):
        formation_id = str(assignment.get("formation_id", ""))
        army = armies.get(formation_id) if isinstance(armies, Mapping) else None
        if not isinstance(army, Mapping):
            continue
        rows.append(
            _observation_record(
                PowerObservation(
                    observation_id=f"live-formation:{mandate_id}:{formation_id}",
                    mandate_id=mandate_id,
                    category="own_formation",
                    subject_kind="formation",
                    subject_id=formation_id,
                    source="formation_direct",
                    observed_month=month,
                    freshness="current",
                    confidence="direct",
                    payload=army_observation_payload(army),
                    commandable=True,
                )
            )
        )

    friendly_ids: set[str] = set()
    for order in state["operational_orders"].values():
        if not isinstance(order, Mapping):
            continue
        if order.get("mandate_id") != mandate_id or order.get("status") != "active":
            continue
        friendly_ids.update(str(value) for value in order.get("cooperating_friendly_formation_ids", ()))
    for formation_id in sorted(friendly_ids):
        army = armies.get(formation_id) if isinstance(armies, Mapping) else None
        if not isinstance(army, Mapping):
            continue
        rows.append(
            _observation_record(
                PowerObservation(
                    observation_id=f"live-friendly:{mandate_id}:{formation_id}",
                    mandate_id=mandate_id,
                    category="friendly_formation",
                    subject_kind="formation",
                    subject_id=formation_id,
                    source="operational_dispatch",
                    observed_month=month,
                    freshness="current",
                    confidence="high",
                    payload=army_observation_payload(army),
                    commandable=False,
                )
            )
        )

    contacts = [
        row
        for row in state["observation_contacts"].values()
        if isinstance(row, Mapping)
        and row.get("mandate_id") == mandate_id
        and row.get("category") == "enemy_contact"
    ]
    for contact in sorted(contacts, key=lambda row: str(row.get("subject_id", ""))):
        observed_month = int(contact.get("observed_month", 0))
        rows.append(
            _observation_record(
                PowerObservation(
                    observation_id=str(contact.get("observation_id", "")),
                    mandate_id=mandate_id,
                    category="enemy_contact",
                    subject_kind=str(contact.get("subject_kind", "formation")),
                    subject_id=str(contact.get("subject_id", "")),
                    source="scout_contact",
                    observed_month=observed_month,
                    freshness=freshness_for(current_month=month, observed_month=observed_month),
                    confidence=str(contact.get("confidence", "medium")),
                    payload=dict(contact.get("payload", {})),
                    commandable=False,
                )
            )
        )
    return rows


def _bounded_text(values: Iterable[str]) -> tuple[str, ...]:
    if isinstance(values, (str, bytes)):
        values = (str(values),)
    elif isinstance(values, Set):
        # Unordered callers must not make reports depend on PYTHONHASHSEED.
        values = tuple(sorted(str(value) for value in values))
    result: list[str] = []
    for value in values:
        clean = str(value).strip()
        if clean and clean not in result:
            result.append(clean[:160])
        if len(result) == 5:
            break
    return tuple(result)


def build_mandate_report(
    world: Mapping[str, Any],
    *,
    mandate_id: str,
    requests: Iterable[str] = (),
    risks: Iterable[str] = (),
) -> dict[str, Any]:
    """Build the emperor's reduced report without raw observations or callbacks."""

    state, mandate = _state_and_mandate(world, mandate_id)
    bound_holder = str(mandate.get("holder_id", ""))
    status = effective_mandate_status(world, mandate_id)
    observations: list[dict[str, Any]] = []
    if status == "active":
        observations = build_power_observation(
            world,
            mandate_id=mandate_id,
            holder_id=bound_holder,
        )

    armies = world.get("armies")
    own: list[dict[str, Any]] = []
    friendly: list[dict[str, Any]] = []
    enemy: list[dict[str, Any]] = []
    derived_risks = list(_bounded_text(risks))
    for row in observations:
        category = row["category"]
        payload = detached_json(row["payload"])
        if not isinstance(payload, dict):
            continue
        if category in {"own_formation", "friendly_formation"}:
            army = armies.get(row["subject_id"]) if isinstance(armies, Mapping) else None
            summary = {
                "label": str(army.get("name", "所属军队")) if isinstance(army, Mapping) else "所属军队",
                **payload,
            }
            (own if category == "own_formation" else friendly).append(summary)
        elif category == "enemy_contact":
            enemy.append(
                {
                    "label": f"敌情 {len(enemy) + 1}",
                    "observed_month": row["observed_month"],
                    "freshness": row["freshness"],
                    "confidence": row["confidence"],
                    **payload,
                }
            )
            if row["freshness"] == "stale" and "敌情接触已过时" not in derived_risks:
                derived_risks.append("敌情接触已过时")

    active_orders = [
        row
        for row in state["operational_orders"].values()
        if isinstance(row, Mapping)
        and row.get("mandate_id") == mandate_id
        and row.get("status") == "active"
    ]
    order = sorted(active_orders, key=lambda row: str(row.get("order_id", "")))[0] if active_orders else None
    report = MandateReport(
        schema=dict(MANDATE_REPORT_SCHEMA),
        mandate={
            "title": str(mandate.get("title", "")),
            "office": str(mandate.get("office_id", "")),
            "holder": str(
                world.get("characters", {}).get(bound_holder, {}).get("name", "在任督师")
            ),
            "status": status,
            "enabled_capabilities": list(mandate.get("capabilities", ())),
        },
        mission=(
            {
                "title": str(order.get("title", "")),
                "objective": str(order.get("objective", "")),
                "allowed_regions": list(order.get("allowed_regions", ())),
                "expires_when": str(order.get("expires_when", "")),
                "status": str(order.get("status", "")),
            }
            if isinstance(order, Mapping)
            else {"status": "none"}
        ),
        own_formations=tuple(own),
        friendly_support=tuple(friendly),
        enemy_last_contacts=tuple(enemy),
        requests=_bounded_text(requests),
        risks=_bounded_text(derived_risks),
    )
    clean = detached_json(dataclass_record(report))
    if not isinstance(clean, dict):
        raise AssertionError("mandate report must be an object")
    return clean


__all__ = [
    "MANDATE_REPORT_SCHEMA",
    "POWER_OBSERVATION_SCHEMA",
    "build_mandate_report",
    "build_power_observation",
]
