"""Seat-aware office/person context adapter for blind LLM agents.

This module reads DAO7 personnel truth from ``world["seats"]`` and
``world["personnel_log"]`` and projects it into alias-only context. It must not
mutate the world or duplicate personnel execution semantics.
"""

from __future__ import annotations

from typing import Any

from ming_world_engine.agents.blind_alias import alias_army, alias_character, alias_office, alias_region
from ming_world_engine.domain.offices import OFFICE_SPECS

COMPETENCE_KEYS: tuple[str, ...] = ("military", "administration", "fiscal", "logistics")
SEAT_CONTEXT_RULES: tuple[str, ...] = (
    "seat cards are context only",
    "personnel context does not execute appointments",
    "appointments/dismissals/recalls require deterministic validators",
)
_UNKNOWN_COMPETENCE = {key: "unknown" for key in COMPETENCE_KEYS}
_ACTION_LABELS = {
    "任命": "appoint",
    "出缺": "vacate",
    "罢免": "dismiss",
    "召回": "recall",
}
_OFFICE_ROLES = {
    "内阁首辅": "central_coordinator",
    "吏部尚书": "personnel_minister",
    "户部尚书": "fiscal_minister",
    "兵部尚书": "military_minister",
    "礼部尚书": "legitimacy_minister",
    "左都御史": "censorate_lead",
    "司礼监掌印": "inner_court_coordinator",
    "蓟辽督师": "frontier_theater_coordinator",
    "陕西巡抚": "regional_governor",
    "河南巡抚": "regional_governor",
    "山西巡抚": "regional_governor",
    "山东巡抚": "regional_governor",
    "江南布政使": "regional_fiscal_officer",
    "关宁主将": "frontier_army_commander",
    "东江主将": "frontier_army_commander",
    "京营提督": "capital_garrison_commander",
    "山海关守将": "frontier_pass_commander",
    "宣大总兵": "frontier_army_commander",
}


def _band(value: object) -> str:
    if value is None:
        return "unknown"
    try:
        numeric = float(value)
    except (TypeError, ValueError):
        return "unknown"
    if numeric < 0.35:
        return "low"
    if numeric < 0.70:
        return "medium"
    return "high"


def _competence_bands(character: dict[str, Any] | None) -> dict[str, str]:
    if not isinstance(character, dict):
        return dict(_UNKNOWN_COMPETENCE)
    competence = character.get("competence", {})
    if not isinstance(competence, dict):
        return dict(_UNKNOWN_COMPETENCE)
    return {key: _band(competence.get(key)) for key in COMPETENCE_KEYS}


def _office_ids_from_world(world: dict[str, Any]) -> list[str]:
    seats = world.get("seats")
    if not isinstance(seats, dict):
        return []
    return sorted(str(office_id) for office_id in seats)


def _office_alias(alias_map: dict, office_id: str) -> str:
    return alias_office(alias_map, str(office_id), fallback="OFF_UNKNOWN")


def _office_role(office_id: str) -> str:
    spec = OFFICE_SPECS.get(office_id)
    if spec is None:
        return "unknown_office_role"
    return _OFFICE_ROLES.get(office_id, f"{spec.kind}_office")


def _scope_aliases(alias_map: dict, office_id: str) -> list[str]:
    spec = OFFICE_SPECS.get(office_id)
    if spec is None:
        return []
    aliases: list[str] = []
    for region_id in spec.region_scope:
        region_alias = alias_region(alias_map, str(region_id), fallback="")
        if region_alias:
            aliases.append(region_alias)
    return aliases


def _bound_army_alias(alias_map: dict, office_id: str) -> str | None:
    spec = OFFICE_SPECS.get(office_id)
    if spec is None or not spec.army_id:
        return None
    return alias_army(alias_map, spec.army_id, fallback="unknown")


def build_person_competence_card(world: dict[str, Any], alias_map: dict, person_id: str) -> dict[str, Any]:
    """Build an alias-only competence card for one character."""

    character = world.get("characters", {}).get(person_id)
    if not isinstance(character, dict):
        character = None
    return {
        "person_alias": alias_character(alias_map, str(person_id), fallback="unknown"),
        "status": str(character.get("status", "unknown")) if character else "unknown",
        "competence_bands": _competence_bands(character),
    }


def build_office_holder_card(world: dict[str, Any], alias_map: dict, office_id: str) -> dict[str, Any]:
    """Build alias-only holder fields for one seat."""

    seat = world.get("seats", {}).get(office_id, {})
    if not isinstance(seat, dict):
        seat = {}
    person_id = seat.get("person_id")
    if not person_id:
        return {
            "office_alias": _office_alias(alias_map, office_id),
            "holder_alias": None,
            "holder_status": "vacant",
            "competence_bands": dict(_UNKNOWN_COMPETENCE),
            "vacant": True,
        }
    card = build_person_competence_card(world, alias_map, str(person_id))
    return {
        "office_alias": _office_alias(alias_map, office_id),
        "holder_alias": card["person_alias"],
        "holder_status": card["status"],
        "competence_bands": card["competence_bands"],
        "vacant": False,
    }


def build_seat_cards(world: dict[str, Any], alias_map: dict) -> list[dict[str, Any]]:
    """Project ``world["seats"]`` into provider-visible alias-only cards."""

    seats = world.get("seats")
    if not isinstance(seats, dict):
        return []
    cards: list[dict[str, Any]] = []
    for office_id in _office_ids_from_world(world):
        spec = OFFICE_SPECS.get(office_id)
        seat = seats.get(office_id, {})
        if not isinstance(seat, dict):
            seat = {}
        holder = build_office_holder_card(world, alias_map, office_id)
        cards.append(
            {
                "office_alias": holder["office_alias"],
                "office_kind": spec.kind if spec else "unknown",
                "office_role": _office_role(office_id),
                "scope_aliases": _scope_aliases(alias_map, office_id),
                "bound_army_alias": _bound_army_alias(alias_map, office_id),
                "holder_alias": holder["holder_alias"],
                "holder_status": holder["holder_status"],
                "competence_bands": holder["competence_bands"],
                "seat_since_month": int(seat.get("since_month", 0) or 0),
                "via_libu": bool(seat.get("via_libu", False)),
                "vacant": bool(holder["vacant"]),
                "context_only": True,
            }
        )
    return cards


def recent_personnel_log_cards(world: dict[str, Any], alias_map: dict, limit: int = 8) -> list[dict[str, Any]]:
    """Return recent personnel events with aliases only."""

    rows = world.get("personnel_log", [])
    if not isinstance(rows, list):
        return []
    limit_count = max(0, int(limit))
    if limit_count == 0:
        return []
    cards: list[dict[str, Any]] = []
    for row in rows[-limit_count:]:
        if not isinstance(row, dict):
            continue
        office_id = str(row.get("office_id", ""))
        person_id = row.get("person_id")
        errors = row.get("errors", [])
        error_count = len(errors) if isinstance(errors, list) else int(bool(errors))
        cards.append(
            {
                "month": int(row.get("month", 0) or 0),
                "action": _ACTION_LABELS.get(str(row.get("action", "")), "personnel_event"),
                "person_alias": alias_character(alias_map, str(person_id), fallback="unknown") if person_id else None,
                "office_alias": _office_alias(alias_map, office_id) if office_id else None,
                "via_libu": bool(row.get("via_libu", False)),
                "ok": bool(row.get("ok", True)),
                "error_count": error_count,
            }
        )
    return cards


def build_office_person_context(world: dict[str, Any], alias_map: dict) -> dict[str, Any]:
    """Build the seat-aware personnel context used by blind decision agents."""

    seats = world.get("seats")
    if not isinstance(seats, dict):
        return {
            "seat_context_version": "seat_context_v0",
            "seat_source": "missing",
            "seats_available": False,
            "seat_cards": [],
            "recent_personnel_log": [],
            "rules": list(SEAT_CONTEXT_RULES),
        }
    return {
        "seat_context_version": "seat_context_v0",
        "seat_source": "world.seats",
        "seats_available": True,
        "seat_cards": build_seat_cards(world, alias_map),
        "recent_personnel_log": recent_personnel_log_cards(world, alias_map),
        "rules": list(SEAT_CONTEXT_RULES),
    }


__all__ = [
    "build_office_holder_card",
    "build_office_person_context",
    "build_person_competence_card",
    "build_seat_cards",
    "recent_personnel_log_cards",
]
