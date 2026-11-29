"""Pure banding and detached projection helpers for delegation state."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from .ledger import detached_json
from .models import JSONValue


def _number(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0.0
    return float(value)


def band(value: Any, *, low_below: float, high_at: float) -> str:
    numeric = _number(value)
    if numeric < low_below:
        return "low"
    if numeric >= high_at:
        return "high"
    return "medium"


def army_observation_payload(army: Mapping[str, Any]) -> dict[str, JSONValue]:
    """Project one army into current banded, non-exact operational detail."""

    return {
        "location": str(army.get("location", "unknown")),
        "status": str(army.get("status", "unknown")),
        "strength_band": band(army.get("manpower"), low_below=15.0, high_at=30.0),
        "supply_band": band(army.get("supply"), low_below=35.0, high_at=65.0),
        "morale_band": band(army.get("morale"), low_below=35.0, high_at=65.0),
        "fatigue_band": band(army.get("fatigue"), low_below=25.0, high_at=60.0),
    }


def local_observation_payload(
    region_id: str,
    region: Mapping[str, Any],
) -> dict[str, JSONValue]:
    return {
        "region": region_id,
        "control": "controlled",
        "unrest_band": band(region.get("unrest"), low_below=30.0, high_at=70.0),
        "misery_band": band(region.get("misery"), low_below=40.0, high_at=90.0),
    }


def freshness_for(*, current_month: int, observed_month: int) -> str:
    delta = max(0, int(current_month) - int(observed_month))
    if delta == 0:
        return "current"
    if delta == 1:
        return "recent"
    return "stale"


def detached_record(value: Mapping[str, Any]) -> dict[str, JSONValue]:
    result = detached_json(dict(value))
    if not isinstance(result, dict):
        raise TypeError("projection must be an object")
    return result


__all__ = [
    "army_observation_payload",
    "band",
    "detached_record",
    "freshness_for",
    "local_observation_payload",
]
