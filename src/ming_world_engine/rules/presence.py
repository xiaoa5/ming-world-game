"""Region presence and contest-threshold helpers (PR-017d).

交战区有【门槛】：敌方不是一进入就 contested，必须长期维持 >= 守方有效军力的一半
（且不低于 MIN_CONTEST_MANPOWER），才算交战区。第一版 presence 动态计算、不存长期状态，
也不改 controller_id（动态控制权留 PR-020+）。
"""

from __future__ import annotations

from typing import Any

from ming_world_engine.domain import are_hostile_camps

CONTEST_RATIO = 0.5
MIN_CONTEST_MANPOWER = 5.0


def camp_id_for_power(world: dict[str, Any], power_id: str | None) -> str:
    if not power_id:
        return ""
    power = world.get("powers", {}).get(power_id)
    if not isinstance(power, dict):
        return ""
    return str(power.get("camp_id", ""))


def active_armies_in_region(world: dict[str, Any], region_id: str) -> list[dict]:
    return [
        army
        for army in world.get("armies", {}).values()
        if isinstance(army, dict)
        and army.get("status") == "active"
        and army.get("location") == region_id
    ]


def army_presence_strength(world: dict[str, Any], army: dict) -> float:
    morale = float(army.get("morale", 0.0))
    supply = float(army.get("supply", 0.0))
    readiness = 0.5 + 0.5 * min(morale, supply) / 100.0
    return float(army.get("manpower", 0.0)) * readiness


def garrison_presence_strength(
    world: dict[str, Any], region: dict
) -> tuple[str | None, float]:
    power_id = region.get("garrison_power_id")
    base = float(region.get("garrison_manpower", 0.0))
    if not power_id or base <= 0.0:
        return power_id, 0.0
    power = world.get("powers", {}).get(power_id, {})
    efficiency = 1.0
    if (
        isinstance(power, dict)
        and power.get("kind") == "frontier_command"
        and region.get("id", region.get("name")) in tuple(power.get("defense_regions", ()))
    ):
        efficiency = 1.15  # 藩镇守土效率
    return power_id, base * efficiency


def compute_region_presence(world: dict[str, Any], region_id: str) -> dict[str, float]:
    """camp_id -> 有效 presence（= 该区 active 军队 + controller 静态守备）。"""
    presence: dict[str, float] = {}
    for army in active_armies_in_region(world, region_id):
        camp = camp_id_for_power(world, army.get("power_id"))
        if not camp:
            continue
        presence[camp] = presence.get(camp, 0.0) + army_presence_strength(world, army)

    region = world["regions"][region_id]
    garrison_power, garrison_strength = garrison_presence_strength(world, region)
    if garrison_strength > 0.0:
        camp = camp_id_for_power(world, garrison_power)
        if camp:
            presence[camp] = presence.get(camp, 0.0) + garrison_strength
    return presence


def contested_camps(world: dict[str, Any], region_id: str) -> list[str]:
    """达到交战门槛的敌对阵营列表（相对该区 controller 阵营）。"""
    region = world["regions"][region_id]
    presence = compute_region_presence(world, region_id)
    defender_camp = camp_id_for_power(world, region.get("controller_id"))
    defender_presence = presence.get(defender_camp, 0.0)
    required = max(MIN_CONTEST_MANPOWER, defender_presence * CONTEST_RATIO)

    result: list[str] = []
    for camp, strength in presence.items():
        if camp == defender_camp or not defender_camp:
            continue
        if not are_hostile_camps(camp, defender_camp):
            continue
        if strength >= required:
            result.append(camp)
    return result


def is_region_contested(world: dict[str, Any], region_id: str) -> bool:
    return bool(contested_camps(world, region_id))
