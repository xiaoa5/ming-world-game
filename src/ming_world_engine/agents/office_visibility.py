"""Office-specific observation lenses for trace-only court issue context."""

from __future__ import annotations

from typing import Any

from ming_world_engine.domain.offices import OFFICE_SPECS


VISIBILITY_DOMAINS: tuple[str, ...] = (
    "treasury",
    "tax_base",
    "frontier_military",
    "army_logistics",
    "army_morale",
    "rebel_activity",
    "local_unrest",
    "corruption",
    "personnel_quality",
    "office_vacancy",
    "ritual_legitimacy",
    "eunuch_network",
    "occupation_pressure",
)
VISIBILITY_BANDS: tuple[str, ...] = ("high", "medium", "low", "none")

_NONE_MATRIX = {domain: "none" for domain in VISIBILITY_DOMAINS}

_OFFICE_VISIBILITY: dict[str, dict[str, str]] = {
    "户部尚书": {
        "treasury": "high",
        "tax_base": "high",
        "army_logistics": "medium",
        "frontier_military": "low",
        "personnel_quality": "low",
    },
    "兵部尚书": {
        "frontier_military": "high",
        "army_logistics": "high",
        "army_morale": "high",
        "treasury": "low",
        "occupation_pressure": "medium",
    },
    "吏部尚书": {
        "personnel_quality": "high",
        "office_vacancy": "high",
        "treasury": "low",
        "frontier_military": "medium",
    },
    "内阁首辅": {
        "treasury": "medium",
        "frontier_military": "medium",
        "army_logistics": "medium",
        "personnel_quality": "medium",
        "rebel_activity": "medium",
        "occupation_pressure": "medium",
        "ritual_legitimacy": "medium",
    },
    "左都御史": {
        "corruption": "high",
        "personnel_quality": "medium",
        "local_unrest": "medium",
        "treasury": "low",
    },
    "礼部尚书": {
        "ritual_legitimacy": "high",
        "local_unrest": "medium",
        "rebel_activity": "low",
    },
    "司礼监掌印": {
        "eunuch_network": "high",
        "treasury": "medium",
        "frontier_military": "medium",
        "personnel_quality": "medium",
    },
    "蓟辽督师": {
        "frontier_military": "high",
        "army_logistics": "high",
        "army_morale": "high",
        "treasury": "medium",
        "occupation_pressure": "medium",
    },
}

_LOCAL_VISIBILITY = {
    "local_unrest": "high",
    "rebel_activity": "high",
    "tax_base": "medium",
    "army_logistics": "medium",
    "personnel_quality": "medium",
    "occupation_pressure": "medium",
}
_MILITARY_VISIBILITY = {
    "frontier_military": "high",
    "army_logistics": "high",
    "army_morale": "high",
    "treasury": "low",
    "occupation_pressure": "medium",
}
_COURT_FALLBACK_VISIBILITY = {
    "treasury": "low",
    "personnel_quality": "low",
    "ritual_legitimacy": "low",
}


def _matrix_with(overrides: dict[str, str]) -> dict[str, str]:
    matrix = dict(_NONE_MATRIX)
    for domain, band in overrides.items():
        if domain in matrix and band in VISIBILITY_BANDS:
            matrix[domain] = band
    return matrix


def visibility_for_office(office_id: str) -> dict[str, str]:
    """Return the visibility lens for a canonical office id.

    The matrix is a lens, not authorization and not truth access.
    """

    office_id = str(office_id)
    if office_id in _OFFICE_VISIBILITY:
        return _matrix_with(_OFFICE_VISIBILITY[office_id])
    spec = OFFICE_SPECS.get(office_id)
    if spec is None:
        return _matrix_with(_COURT_FALLBACK_VISIBILITY)
    if spec.kind == "military":
        return _matrix_with(_MILITARY_VISIBILITY)
    if spec.kind == "local":
        return _matrix_with(_LOCAL_VISIBILITY)
    return _matrix_with(_COURT_FALLBACK_VISIBILITY)


def dominant_visibility_band(visibility: dict[str, str], domains: tuple[str, ...] | list[str]) -> str:
    """Return the strongest visibility band over the requested domains."""

    rank = {"none": 0, "low": 1, "medium": 2, "high": 3}
    best = "none"
    for domain in domains:
        band = visibility.get(str(domain), "none")
        if rank.get(band, 0) > rank.get(best, 0):
            best = band
    return best


def visibility_to_dict(office_id: str) -> dict[str, Any]:
    """Debug/test helper for a full office visibility row."""

    return {
        "office_id": str(office_id),
        "visibility": visibility_for_office(str(office_id)),
    }


__all__ = [
    "VISIBILITY_BANDS",
    "VISIBILITY_DOMAINS",
    "dominant_visibility_band",
    "visibility_for_office",
    "visibility_to_dict",
]
