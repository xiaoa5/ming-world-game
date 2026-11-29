"""Blind battlefield context for external power agents."""

from __future__ import annotations

import json
from typing import Any

from ming_world_engine.agents.blind_alias import alias_army, alias_power, alias_region
from ming_world_engine.agents.blind_projection import band_value, build_blind_army_card
from ming_world_engine.agents.blind_tokens import assert_no_forbidden_decision_tokens
from ming_world_engine.agents.power_agent_intents import ALLOWED_POWER_INTENT_KINDS
from ming_world_engine.domain import are_hostile_camps
from ming_world_engine.rules.army_actions import is_sea_edge
from ming_world_engine.rules.capacity import capacity_remaining
from ming_world_engine.rules.obligation import max_mobilization
from ming_world_engine.rules.power_ai import HOUJIN_REINFORCE_AMOUNT
from ming_world_engine.rules.presence import camp_id_for_power, compute_region_presence

# Mirrors the greedy policy's fixed resupply amount (see rules/power_ai.py
# _houjin_greedy_policy); no named constant exists there since greedy always uses
# this literal value.
HOUJIN_AGENT_RESUPPLY_CEILING = 20


def _number(data: dict, key: str) -> float | None:
    try:
        return float(data[key])
    except (KeyError, TypeError, ValueError):
        return None


def _power_camp(world: dict, power_id: str) -> str:
    return camp_id_for_power(world, power_id)


def _army_camp(world: dict, army: dict) -> str:
    return camp_id_for_power(world, army.get("power_id"))


def _camp_relation(world: dict, power_id: str, other_camp: str) -> str:
    own = _power_camp(world, power_id)
    if not other_camp:
        return "unknown"
    if other_camp == own:
        return "own"
    if are_hostile_camps(own, other_camp):
        return "enemy"
    return "neutral"


def _has_navy(army: dict) -> bool:
    return float((army.get("unit_mix") or {}).get("水师", 0.0)) > 0.0


def viable_power_armies(world: dict, power_id: str) -> list[str]:
    """Return active power armies that can be offered move/attack choices."""

    regions = world.get("regions", {})
    rows: list[str] = []
    for army_id, army in sorted(world.get("armies", {}).items()):
        if not isinstance(army, dict):
            continue
        if str(army.get("power_id", "")) != power_id:
            continue
        if str(army.get("status", "")) != "active":
            continue
        try:
            manpower = float(army.get("manpower", 0.0) or 0.0)
        except (TypeError, ValueError):
            manpower = 0.0
        if manpower <= 0.0:
            continue
        if str(army.get("location", "")) not in regions:
            continue
        rows.append(str(army_id))
    return rows


def _reachable_neighbors(world: dict, army: dict) -> list[str]:
    current = str(army.get("location", ""))
    regions = world.get("regions", {})
    neighbors = sorted(str(item) for item in regions.get(current, {}).get("neighbors", ()) if item in regions)
    if _has_navy(army):
        return neighbors
    return [region_id for region_id in neighbors if not is_sea_edge(current, region_id)]


def _presence_band(world: dict, region_id: str, camp_id: str) -> str:
    presence = compute_region_presence(world, region_id)
    return band_value(float(presence.get(camp_id, 0.0)), low=8, high=24)


def _enemy_firepower_band(world: dict, region_id: str, power_id: str) -> str:
    own_camp = _power_camp(world, power_id)
    total_mp = 0.0
    weighted = 0.0
    for army in world.get("armies", {}).values():
        if not isinstance(army, dict):
            continue
        if army.get("location") != region_id or army.get("status") != "active":
            continue
        camp = _army_camp(world, army)
        if not are_hostile_camps(own_camp, camp):
            continue
        mp = max(0.0, float(army.get("manpower", 0.0)))
        mix = army.get("unit_mix") or {}
        firepower = float(mix.get("火炮", 0.0)) + float(mix.get("火器", 0.0))
        total_mp += mp
        weighted += mp * firepower
    ratio = weighted / total_mp if total_mp > 0 else 0.0
    return band_value(ratio, low=0.15, high=0.35)


def _same_region_enemy_aliases(world: dict, alias_map: dict, army: dict) -> list[str]:
    own_camp = _army_camp(world, army)
    location = army.get("location")
    aliases: list[str] = []
    for target_id, target in sorted(world.get("armies", {}).items()):
        if not isinstance(target, dict):
            continue
        if target.get("location") != location:
            continue
        if target.get("status") not in {"active", "routed"}:
            continue
        if are_hostile_camps(own_camp, _army_camp(world, target)):
            aliases.append(alias_army(alias_map, str(target_id)))
    return aliases


def _same_region_enemy_cards(world: dict, alias_map: dict, army: dict) -> list[dict[str, Any]]:
    own_camp = _army_camp(world, army)
    location = army.get("location")
    rows: list[dict[str, Any]] = []
    for target_id, target in sorted(world.get("armies", {}).items()):
        if not isinstance(target, dict):
            continue
        if target.get("location") != location:
            continue
        if target.get("status") not in {"active", "routed"}:
            continue
        if not are_hostile_camps(own_camp, _army_camp(world, target)):
            continue
        rows.append(
            {
                "target_army_alias": alias_army(alias_map, str(target_id)),
                "status": str(target.get("status", "unknown")),
                "strength_band": band_value(_number(target, "manpower"), low=15, high=35),
                "supply_band": band_value(_number(target, "supply"), low=35, high=65),
            }
        )
    return rows


def _move_target_cards(world: dict, alias_map: dict, power_id: str, region_ids: list[str]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for region_id in region_ids:
        card = _region_card(world, alias_map, power_id, region_id)
        rows.append(
            {
                "target_region_alias": card["region_alias"],
                "controller_relation": card["controller_relation"],
                "enemy_presence_band": card["enemy_presence_band"],
                "own_presence_band": card["own_presence_band"],
                "contested": card["contested"],
                "recent_attack_result": card["recent_attack_result"],
                "lesson_tags": card["lesson_tags"],
            }
        )
    rows.sort(
        key=lambda row: (
            row["enemy_presence_band"] == "high",
            row["controller_relation"] == "enemy",
            row["contested"] is True,
        ),
        reverse=True,
    )
    return rows


def _recent_attack_result(world: dict, power_id: str, region_id: str) -> str:
    for battle in reversed(list(world.get("battle_log", []))[-12:]):
        if not isinstance(battle, dict) or battle.get("region_id") != region_id:
            continue
        attacker = world.get("armies", {}).get(str(battle.get("attacker_id", "")), {})
        if not isinstance(attacker, dict) or attacker.get("power_id") != power_id:
            continue
        outcome = str(battle.get("outcome", ""))
        losses = float(battle.get("attacker_losses", 0.0) or 0.0)
        if outcome == "defender_hold" or losses >= 4.0:
            return "heavy_loss"
        if outcome == "bloody_stalemate":
            return "costly_stalemate"
        if outcome == "attacker_win":
            return "success"
        return outcome or "unknown"
    return "none"


def _battle_lesson_tags(result: str, region_card: dict) -> list[str]:
    tags: list[str] = []
    if result in {"heavy_loss", "costly_stalemate"}:
        tags.append("avoid_repeat_attack")
    if region_card.get("fortification_band") == "high" or region_card.get("enemy_artillery_band") == "high":
        tags.append("enemy_fortified")
    if not tags:
        tags.append("no_recent_lesson")
    return tags


def _region_card(world: dict, alias_map: dict, power_id: str, region_id: str) -> dict[str, Any]:
    region = world.get("regions", {}).get(region_id, {})
    controller_camp = camp_id_for_power(world, region.get("controller_id"))
    own_camp = _power_camp(world, power_id)
    result = _recent_attack_result(world, power_id, region_id)
    card = {
        "region_alias": alias_region(alias_map, region_id),
        "controller_relation": _camp_relation(world, power_id, controller_camp),
        "fortification_band": band_value(_number(region, "fortification"), low=20, high=50),
        "own_presence_band": _presence_band(world, region_id, own_camp),
        "enemy_presence_band": "unknown",
        "enemy_artillery_band": _enemy_firepower_band(world, region_id, power_id),
        "contested": bool(region.get("mode") == "contested"),
        "recent_attack_result": result,
    }
    enemy_presence = 0.0
    for camp, value in compute_region_presence(world, region_id).items():
        if are_hostile_camps(own_camp, camp):
            enemy_presence += float(value)
    card["enemy_presence_band"] = band_value(enemy_presence, low=8, high=24)
    card["lesson_tags"] = _battle_lesson_tags(result, card)
    return card


def _visible_enemy_armies(world: dict, alias_map: dict, power_id: str, visible_regions: set[str]) -> list[dict[str, Any]]:
    own_camp = _power_camp(world, power_id)
    rows: list[dict[str, Any]] = []
    for army_id, army in sorted(world.get("armies", {}).items()):
        if not isinstance(army, dict):
            continue
        if army.get("location") not in visible_regions:
            continue
        if army.get("status") not in {"active", "routed"}:
            continue
        if not are_hostile_camps(own_camp, _army_camp(world, army)):
            continue
        rows.append(
            {
                "army_alias": alias_army(alias_map, str(army_id)),
                "location_alias": alias_region(alias_map, str(army.get("location", ""))),
                "strength_band": band_value(_number(army, "manpower"), low=15, high=35),
                "supply_band": band_value(_number(army, "supply"), low=35, high=65),
                "status": str(army.get("status", "unknown")),
            }
        )
    return rows[:8]


def _recent_power_memory(world: dict, alias_map: dict, power_id: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for item in reversed(list(world.get("power_agent_log", []))[-8:]):
        if not isinstance(item, dict) or item.get("agent_id") != f"power:{power_id}":
            continue
        row: dict[str, Any] = {
            "month": item.get("month", ""),
            "intent_kind": item.get("intent_kind", ""),
            "result": "executed" if item.get("executed") else "rejected",
            "lesson_tags": list(item.get("lesson_tags") or item.get("rationale_tags") or []),
        }
        if item.get("target_region_id"):
            row["target_region_alias"] = alias_region(alias_map, str(item["target_region_id"]), fallback="unknown")
        if item.get("target_army_id"):
            row["target_army_alias"] = alias_army(alias_map, str(item["target_army_id"]), fallback="unknown")
        if item.get("errors"):
            row["result"] = "invalid_intent"
            row["lesson_tags"] = ["repair_schema_or_target"]
        rows.append(row)
    for battle in reversed(list(world.get("battle_log", []))[-8:]):
        if not isinstance(battle, dict):
            continue
        attacker = world.get("armies", {}).get(str(battle.get("attacker_id", "")), {})
        if not isinstance(attacker, dict) or attacker.get("power_id") != power_id:
            continue
        result = _recent_attack_result(world, power_id, str(battle.get("region_id", "")))
        rows.append(
            {
                "month": battle.get("month", ""),
                "intent_kind": "attack_army",
                "target_region_alias": alias_region(alias_map, str(battle.get("region_id", "")), fallback="unknown"),
                "result": result,
                "lesson_tags": _battle_lesson_tags(result, {"fortification_band": "unknown"}),
            }
        )
    return rows[:6]


def _amount_options(treasury: float, ceiling: float) -> list[int]:
    if treasury <= 0.0:
        return []
    capped = min(ceiling, treasury)
    options = sorted({int(capped), int(capped * 0.5)})
    return [option for option in options if option > 0]


def _own_army_card(world: dict, alias_map: dict, army_id: str) -> dict[str, Any]:
    card = build_blind_army_card(alias_map, world, army_id)
    return {
        "army_alias": card["id"],
        "location_alias": card["location"],
        "status": card["status"],
        "manpower_band": card["manpower_band"],
        "supply_band": card["supply_band"],
        "morale_band": card["morale_band"],
        "fatigue_band": band_value(_number(world["armies"][army_id], "fatigue"), low=25, high=60),
        "dominant_unit_role": card["dominant_unit_role"],
    }


def build_houjin_power_context(world: dict, alias_map: dict) -> dict[str, Any]:
    """Build the first blind battlefield context for the external commander."""

    power_id = "houjin"
    if power_id not in world.get("powers", {}):
        raise ValueError("power missing")
    own_army_ids = [
        str(army_id)
        for army_id, army in sorted(world.get("armies", {}).items())
        if isinstance(army, dict) and army.get("power_id") == power_id
    ]
    active_own_armies = viable_power_armies(world, power_id)
    holdable_own_armies = [
        army_id
        for army_id in own_army_ids
        if world["armies"][army_id].get("status") not in {"destroyed", "offstage"}
    ]
    no_viable_army = not active_own_armies
    power_treasury = float(world.get("powers", {}).get(power_id, {}).get("treasury", 0.0) or 0.0)
    # M3：募兵还要看这个月工坊/招兵产能还剩多少，不是有钱就能无限出货（补给不设产能，不受影响）。
    recruit_capacity = capacity_remaining(world, power_id, "募兵")
    recruit_ceiling = HOUJIN_REINFORCE_AMOUNT if recruit_capacity is None else min(HOUJIN_REINFORCE_AMOUNT, recruit_capacity)
    recruit_amount_options = _amount_options(power_treasury, recruit_ceiling)
    resupply_amount_options = _amount_options(power_treasury, HOUJIN_AGENT_RESUPPLY_CEILING)
    primary_army = world["armies"][active_own_armies[0]] if active_own_armies else {}
    primary_army_manpower = float(primary_army.get("manpower", 0.0))
    mobilization_cap = None
    if primary_army.get("manpower_model", "cash") == "obligation":
        ledger_id = str(primary_army.get("ledger_id") or power_id)
        mobilization_cap = max_mobilization(world, ledger_id)
    mobilization_cap_reached = bool(
        mobilization_cap is not None and primary_army_manpower >= mobilization_cap - 1e-9
    )
    if mobilization_cap_reached:
        recruit_amount_options = []
    visible_regions: set[str] = set()
    move_targets_by_army: dict[str, list[str]] = {}
    move_target_cards_by_army: dict[str, list[dict[str, Any]]] = {}
    attack_targets_by_army: dict[str, list[str]] = {}
    attack_target_cards_by_army: dict[str, list[dict[str, Any]]] = {}
    for army_id in own_army_ids:
        army = world["armies"][army_id]
        location = str(army.get("location", ""))
        if location in world.get("regions", {}):
            visible_regions.add(location)
        can_act = army_id in active_own_armies
        reachable = _reachable_neighbors(world, army) if can_act else []
        visible_regions.update(reachable)
        army_alias = alias_army(alias_map, army_id)
        move_targets_by_army[army_alias] = [alias_region(alias_map, region_id) for region_id in reachable]
        move_target_cards_by_army[army_alias] = _move_target_cards(world, alias_map, power_id, reachable)
        attack_targets_by_army[army_alias] = _same_region_enemy_aliases(world, alias_map, army) if can_act else []
        attack_target_cards_by_army[army_alias] = _same_region_enemy_cards(world, alias_map, army) if can_act else []

    context = {
        "blind_level": "era_blind_power_v1",
        "scene": {
            "month_index": int(world.get("month", 0)),
            "kind": "external_power_turn",
            "channel": "single_step_debug",
        },
        "agent": {
            "kind": "external_power_commander",
            "power_alias": alias_power(alias_map, power_id),
            "policy": "external_commander_v0",
        },
        "own_armies": [_own_army_card(world, alias_map, army_id) for army_id in own_army_ids],
        "neighbor_regions": [
            _region_card(world, alias_map, power_id, region_id) for region_id in sorted(visible_regions)
        ],
        "enemy_armies_visible": _visible_enemy_armies(world, alias_map, power_id, visible_regions),
        "recent_power_memory": _recent_power_memory(world, alias_map, power_id),
        "army_status": {
            "viable_army_count": len(active_own_armies),
            "can_attack": any(attack_targets_by_army.values()),
            "can_move": any(move_targets_by_army.values()),
            "recommended_posture": "hold_or_recover" if no_viable_army else "maneuver_or_attack",
            "reason_tags": ["no_viable_active_army"] if no_viable_army else ["viable_active_army_available"],
        },
        "own_power_status": {
            "treasury_band": band_value(power_treasury, low=25, high=80),
            "recruit_amount_options": recruit_amount_options,
            "resupply_amount_options": resupply_amount_options,
            "mobilization_cap_reached": mobilization_cap_reached,
        },
        "command_permissions": {
            "army_aliases": [alias_army(alias_map, army_id) for army_id in active_own_armies],
            "hold_army_aliases": [alias_army(alias_map, army_id) for army_id in holdable_own_armies],
            "move_targets_by_army": move_targets_by_army,
            "move_target_cards_by_army": move_target_cards_by_army,
            "attack_targets_by_army": attack_targets_by_army,
            "attack_target_cards_by_army": attack_target_cards_by_army,
            "allowed_intent_kinds": list(ALLOWED_POWER_INTENT_KINDS),
            "max_intents": 1,
            "engagement_guidance": [
                (
                    "if army_status.viable_army_count is 0, choose hold/noop and do not propose attack_army, move_army, recruit_army, or resupply_army"
                    if no_viable_army
                    else "if attack_targets_by_army[army_alias] is non-empty, attack_army is a legal option"
                ),
                (
                    "destroyed, absent, zero-strength, or non-active armies cannot move, attack, recruit, or resupply"
                    if no_viable_army
                    else "if no same-region attack target exists, move_army may advance toward enemy or contested neighboring regions"
                ),
                "hold is legal for recovery, no viable army, or when move/attack is strategically poor",
                "recruit_army and resupply_army use army_aliases, need no target region or army, and pick amount from own_power_status.recruit_amount_options/resupply_amount_options",
                "if an army's manpower_band is low and recruit_amount_options is non-empty, recruit_army rebuilds strength before committing to attack or move",
                "if an army's supply_band is low and resupply_amount_options is non-empty, resupply_army restores it before a costly march or attack",
                "recruit_amount_options/resupply_amount_options empty means that lever cannot help this turn (treasury cannot afford it, or for recruit_army the homeland mobilization cap is already reached)",
                "if own_power_status.mobilization_cap_reached is true, recruit_army will not increase manpower further no matter the amount; do not recruit, consider resupply_army, move_army, or hold instead",
            ],
        },
        "safety_boundary": [
            "policy proposes one blind intent only",
            "trusted runtime resolves aliases",
            "deterministic validator decides legality",
            "executor alone mutates world",
        ],
    }
    assert_no_forbidden_decision_tokens(json.dumps(context, ensure_ascii=False, sort_keys=True))
    return context


__all__ = ["build_houjin_power_context", "viable_power_armies"]
