"""Bridge the legacy liao summary to frontier military state.

PR-019 keeps cost/arrears read-only from the derived view, while softly
syncing readiness fields such as morale, loyalty, pressure, and mutiny.
"""

from __future__ import annotations

from typing import Any

from ming_world_engine.rules.presence import is_region_contested

LIAO_REGION_ID = "辽东/关宁"
FRONTIER_REGION_IDS = frozenset(("辽东/关宁", "东江/皮岛", "山海关", "蓟镇", "沈阳/盛京"))
FRONTIER_ARMY_IDS = ("guanning_army", "dongjiang_garrison")
FRONTIER_POWER_IDS = ("guanning", "dongjiang_command")
HOUJIN_ARMY_ID = "houjin_main"

LIAO_NUMERIC_FIELDS = ("cost", "surge", "arrears", "morale", "loyalty", "pressure")
LIAO_FIELDS = LIAO_NUMERIC_FIELDS + ("mutiny",)
SOFT_SYNC_WEIGHT = 0.35


def _clamp(value: float, low: float = 0.0, high: float = 100.0) -> float:
    return max(low, min(high, value))


def _float_value(record: dict[str, Any], key: str, default: float = 0.0) -> float:
    try:
        return float(record.get(key, default))
    except (TypeError, ValueError):
        return default


def _army(world: dict[str, Any], army_id: str) -> dict[str, Any] | None:
    army = world.get("armies", {}).get(army_id)
    return army if isinstance(army, dict) else None


def _power(world: dict[str, Any], power_id: str) -> dict[str, Any]:
    power = world.get("powers", {}).get(power_id)
    return power if isinstance(power, dict) else {}


def _frontier_armies(world: dict[str, Any]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for army_id in FRONTIER_ARMY_IDS:
        army = _army(world, army_id)
        if not army:
            continue
        if army.get("status") in {"offstage", "destroyed"}:
            continue
        result.append(army)
    return result


def _weighted_average(
    records: list[dict[str, Any]],
    field: str,
    default: float,
    *,
    weight_field: str = "manpower",
) -> float:
    total_weight = 0.0
    total_value = 0.0
    for record in records:
        weight = max(1.0, _float_value(record, weight_field, 0.0))
        total_weight += weight
        total_value += _float_value(record, field, default) * weight
    if total_weight <= 0.0:
        return default
    return total_value / total_weight


def _frontier_power_average(world: dict[str, Any], field: str, default: float) -> float:
    values = [_float_value(_power(world, power_id), field, default) for power_id in FRONTIER_POWER_IDS]
    return sum(values) / len(values) if values else default


def _frontier_subsidy_need(world: dict[str, Any]) -> float:
    return sum(_float_value(_power(world, power_id), "subsidy_need", 0.0) for power_id in FRONTIER_POWER_IDS)


def _frontier_power_arrears(world: dict[str, Any]) -> float:
    return sum(_float_value(_power(world, power_id), "arrears", 0.0) for power_id in FRONTIER_POWER_IDS)


def _readiness_pressure(army: dict[str, Any]) -> float:
    supply = _float_value(army, "supply", 50.0)
    morale = _float_value(army, "morale", 50.0)
    loyalty = _float_value(army, "loyalty", 50.0)
    fatigue = _float_value(army, "fatigue", 0.0)
    arrears = _float_value(army, "arrears", 0.0)

    pressure = (
        max(0.0, 60.0 - supply) * 0.50
        + max(0.0, 55.0 - morale) * 0.45
        + max(0.0, 55.0 - loyalty) * 0.35
        + fatigue * 0.10
        + arrears * 0.70
    )
    if army.get("status") in {"routed", "mutiny"}:
        pressure += 15.0
    return pressure


def _weighted_readiness_pressure(armies: list[dict[str, Any]]) -> float:
    if not armies:
        return 0.0
    weighted: list[dict[str, Any]] = [
        {
            "pressure": _readiness_pressure(army),
            "manpower": max(1.0, _float_value(army, "manpower", 0.0)),
        }
        for army in armies
    ]
    return _weighted_average(weighted, "pressure", 0.0)


def _recent_frontier_battle_count(world: dict[str, Any]) -> int:
    count = 0
    for battle in list(world.get("battle_log", []))[-6:]:
        if not isinstance(battle, dict):
            continue
        if battle.get("region_id") in FRONTIER_REGION_IDS:
            count += 1
    return count


def _strategic_pressure(world: dict[str, Any]) -> float:
    pressure = 0.0
    regions = world.get("regions", {})
    liao_region = regions.get(LIAO_REGION_ID, {}) if isinstance(regions, dict) else {}
    neighbors = set(liao_region.get("neighbors", ())) if isinstance(liao_region, dict) else set()

    houjin = _army(world, HOUJIN_ARMY_ID)
    if houjin and houjin.get("status") == "active":
        location = str(houjin.get("location", ""))
        if location == LIAO_REGION_ID:
            pressure += 25.0
        elif location in neighbors:
            pressure += 10.0
        elif location in FRONTIER_REGION_IDS:
            pressure += 6.0

    try:
        if is_region_contested(world, LIAO_REGION_ID):
            pressure += 20.0
    except (KeyError, TypeError, ValueError):
        pass

    pressure += min(18.0, _recent_frontier_battle_count(world) * 4.0)
    if isinstance(liao_region, dict):
        pressure += _float_value(liao_region, "devastation", 0.0) * 0.15
    return pressure


def current_liao_view(world: dict[str, Any]) -> dict[str, Any]:
    """Return the legacy liao object normalized to the public field shape."""

    liao = world.get("liao", {})
    if not isinstance(liao, dict):
        liao = {}
    return {
        "cost": _float_value(liao, "cost", 0.0),
        "surge": _float_value(liao, "surge", 0.0),
        "arrears": _float_value(liao, "arrears", 0.0),
        "morale": _float_value(liao, "morale", 70.0),
        "loyalty": _float_value(liao, "loyalty", 70.0),
        "pressure": _float_value(liao, "pressure", 0.0),
        "mutiny": bool(liao.get("mutiny", False)),
    }


def derive_liao_from_armies(world: dict[str, Any]) -> dict[str, Any]:
    """Derive a shadow liao summary from frontier armies, powers, and battle context."""

    current = current_liao_view(world)
    armies = _frontier_armies(world)
    total_manpower = sum(max(0.0, _float_value(army, "manpower", 0.0)) for army in armies)

    army_morale = _weighted_average(armies, "morale", current["morale"])
    army_loyalty = _weighted_average(armies, "loyalty", current["loyalty"])
    power_loyalty = _frontier_power_average(world, "loyalty_to_overlord", army_loyalty)
    morale = _clamp(army_morale)
    loyalty = _clamp(army_loyalty * 0.70 + power_loyalty * 0.30)

    army_arrears = sum(max(0.0, _float_value(army, "arrears", 0.0)) for army in armies)
    power_arrears = _frontier_power_arrears(world)
    arrears = max(0.0, current["arrears"] + army_arrears * 0.50 + power_arrears * 0.50)

    pressure = _clamp(
        _weighted_readiness_pressure(armies)
        + _strategic_pressure(world)
        + max(0.0, 70.0 - power_loyalty) * 0.15
        + power_arrears * 0.30
        + current["arrears"] * 0.05
    )

    cost = max(
        0.0,
        total_manpower * 0.42
        + _frontier_subsidy_need(world) * 0.25
        + pressure * 0.08
        + current["surge"],
    )
    mutiny = (
        bool(current["mutiny"])
        or any(army.get("status") == "mutiny" for army in armies)
        or morale <= 25.0
        or loyalty <= 25.0
        or arrears >= 100.0
        or pressure >= 95.0
    )

    return {
        "cost": round(cost, 3),
        "surge": round(current["surge"], 3),
        "arrears": round(arrears, 3),
        "morale": round(morale, 3),
        "loyalty": round(loyalty, 3),
        "pressure": round(pressure, 3),
        "mutiny": mutiny,
    }


def liao_delta(current: dict[str, Any], derived: dict[str, Any]) -> dict[str, Any]:
    """Return derived-current deltas for debug display."""

    result: dict[str, Any] = {}
    for field in LIAO_NUMERIC_FIELDS:
        result[field] = round(_float_value(derived, field, 0.0) - _float_value(current, field, 0.0), 3)
    result["mutiny"] = bool(derived.get("mutiny", False)) != bool(current.get("mutiny", False))
    return result


def _blend(old: float, new: float, weight: float) -> float:
    return old * (1.0 - weight) + new * weight


def sync_liao_soft_from_armies(world: dict[str, Any], weight: float = SOFT_SYNC_WEIGHT) -> dict[str, Any]:
    """Soft-sync live liao morale/loyalty/pressure from the derived military view.

    This deliberately does not sync cost or arrears. Treasury deduction and
    shortfall accumulation remain inside the legacy run_economy path.
    """

    liao = world.setdefault("liao", {})
    derived = derive_liao_from_armies(world)
    weight = _clamp(float(weight), 0.0, 1.0)

    liao["morale"] = round(
        _clamp(_blend(_float_value(liao, "morale", 70.0), _float_value(derived, "morale", 70.0), weight)),
        3,
    )
    liao["loyalty"] = round(
        _clamp(_blend(_float_value(liao, "loyalty", 70.0), _float_value(derived, "loyalty", 70.0), weight)),
        3,
    )
    liao["pressure"] = round(
        _clamp(max(_float_value(liao, "pressure", 0.0), _float_value(derived, "pressure", 0.0))),
        3,
    )
    liao["mutiny"] = bool(liao.get("mutiny", False)) or bool(derived.get("mutiny", False))
    return derived
