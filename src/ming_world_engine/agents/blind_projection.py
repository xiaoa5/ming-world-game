"""Blind projection helpers for future decision agents.

This module builds anonymized, banded context. It is intentionally parallel to
the canonical context/memory/retrieval stack and does not switch any existing
LLM flow to blind mode.
"""

from __future__ import annotations

from typing import Any

from ming_world_engine.agents.action_affordances import (
    build_decision_affordances,
    decision_visible_affordances,
    spend_reserve_ceiling,
)
from ming_world_engine.agents.blind_actions import BLIND_TO_REAL_ACTION, anonymize_command
from ming_world_engine.agents.blind_action_doctrine import action_doctrine_for_actions
from ming_world_engine.agents.cabinet_deliberation import build_cabinet_deliberation_trace
from ming_world_engine.agents.audience_signal import build_audience_signal_context
from ming_world_engine.agents.dialogue_memory import office_id_for_advisor, own_memory_briefing
from ming_world_engine.agents.dushi_budget import (
    build_frontier_budget_feedback,
    frontier_budget_bias,
    frontier_funding_doctrine,
)
from ming_world_engine.agents.blind_alias import (
    alias_army,
    alias_character,
    alias_power,
    alias_region,
    alias_weapon,
)
from ming_world_engine.domain import are_hostile_camps
from ming_world_engine.agents.edict_delivery import edict_to_dict
from ming_world_engine.rules.army_actions import is_sea_edge


def band_value(value: float | int | None, *, low: float, high: float) -> str:
    """Return unknown/low/medium/high for a numeric value."""

    if value is None:
        return "unknown"
    try:
        numeric = float(value)
    except (TypeError, ValueError):
        return "unknown"
    if numeric < low:
        return "low"
    if numeric >= high:
        return "high"
    return "medium"


def blind_region_role(region_id: str, region: dict) -> str:
    """Return an abstract region role without exposing the canonical name."""

    if region_id == "北直隶/京师":
        return "capital_core"
    if region_id in {"山海关", "蓟镇", "宣大", "辽东/关宁"}:
        return "frontier_or_gate"
    if region_id == "东江/皮岛":
        return "offshore_outpost"
    if region_id in {"江南/南直隶"}:
        return "rich_tax_region"
    if region_id in {"江淮/淮扬"}:
        return "riverine_region"
    if region_id in {"陕西", "河南", "山西", "山东", "四川", "湖广"}:
        return "interior_region"
    if region.get("kind") == "homeland":
        return "external_homeland"
    return "region"


def _distance_band(role: str) -> str:
    if role == "capital_core":
        return "low"
    if role in {"frontier_or_gate", "offshore_outpost", "external_homeland"}:
        return "high"
    return "medium"


def _number(data: dict, key: str) -> float | None:
    try:
        return float(data[key])
    except (KeyError, TypeError, ValueError):
        return None


def _alias_power_or_unknown(alias_map: dict, power_id: object) -> str:
    if not power_id:
        return "unknown"
    return alias_power(alias_map, str(power_id), fallback="unknown")


def _alias_region_list(alias_map: dict, region_ids: object) -> list[str]:
    if not isinstance(region_ids, (list, tuple, set)):
        return []
    aliases: list[str] = []
    for region_id in region_ids:
        alias = alias_region(alias_map, str(region_id), fallback="")
        if alias:
            aliases.append(alias)
    return aliases


def _dominant_unit_role(unit_mix: object) -> str:
    if not isinstance(unit_mix, dict) or not unit_mix:
        return "infantry"
    top = max(unit_mix.items(), key=lambda item: float(item[1] or 0.0))[0]
    return {
        "骑兵": "cavalry",
        "步兵": "infantry",
        "火器": "firearms",
        "火炮": "artillery",
        "水师": "naval",
    }.get(str(top), "mixed")


def _army_role(world: dict, army: dict) -> str:
    tags = set(str(tag) for tag in army.get("tags", ()) if str(tag))
    power = world.get("powers", {}).get(army.get("power_id"), {})
    power_kind = power.get("kind", "") if isinstance(power, dict) else ""
    if "capital" in tags:
        return "capital_garrison"
    if "frontier" in tags:
        return "frontier_garrison"
    if "rebel" in tags:
        return "mobile_irregular_force"
    if power_kind == "external_state":
        return "external_field_army"
    return "army"


def _army_camp(world: dict, army: dict) -> str:
    power = world.get("powers", {}).get(army.get("power_id"), {})
    return str(power.get("camp_id", "")) if isinstance(power, dict) else ""


def _has_navy(army: dict) -> bool:
    return float((army.get("unit_mix") or {}).get("水师", 0.0)) > 0.0


def _reachable_neighbors(world: dict, army: dict) -> list[str]:
    current = str(army.get("location", ""))
    regions = world.get("regions", {})
    neighbors = sorted(str(item) for item in regions.get(current, {}).get("neighbors", ()) if item in regions)
    if _has_navy(army):
        return neighbors
    return [region_id for region_id in neighbors if not is_sea_edge(current, region_id)]


def _same_region_hostile_army_aliases(world: dict, alias_map: dict, army: dict) -> list[str]:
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


def commandable_army_ids(world: dict) -> list[str]:
    """Return active armies the central player can issue army orders to."""

    result: list[str] = []
    for army_id, army in sorted(world.get("armies", {}).items()):
        if not isinstance(army, dict):
            continue
        if army.get("status") != "active":
            continue
        if _army_camp(world, army) == "ming_camp":
            result.append(str(army_id))
    return result


def _recruitment_model(world: dict, army: dict) -> str:
    power = world.get("powers", {}).get(army.get("power_id"), {})
    power_kind = power.get("kind", "") if isinstance(power, dict) else ""
    if power_kind == "rebel_power":
        return "irregular"
    if power_kind == "external_state":
        return "household_muster"
    if power_kind == "frontier_command":
        return "subsidy"
    return "cash"


def build_blind_region_card(alias_map: dict, debug: dict, observed: dict, region_id: str) -> dict[str, Any]:
    """Build a blind, banded region card."""

    debug_regions = debug.get("regions", {}) if isinstance(debug.get("regions"), dict) else {}
    debug_meta = debug.get("regions_meta", {}) if isinstance(debug.get("regions_meta"), dict) else {}
    observed_regions = observed.get("regions", {}) if isinstance(observed.get("regions"), dict) else {}
    region = debug_regions.get(region_id, {})
    meta = debug_meta.get(region_id, {})
    observed_region = observed_regions.get(region_id, {})
    role = blind_region_role(region_id, {**meta, **region})
    return {
        "id": alias_region(alias_map, region_id),
        "kind": "region",
        "role": role,
        "control_status": str(meta.get("mode") or observed_region.get("mode") or "unknown"),
        "owner": _alias_power_or_unknown(alias_map, meta.get("owner_id")),
        "controller": _alias_power_or_unknown(alias_map, meta.get("controller_id") or observed_region.get("controller_id")),
        "unrest_band": band_value(
            observed_region.get("observed_unrest", region.get("unrest")),
            low=30,
            high=60,
        ),
        "misery_band": band_value(_number(region, "misery"), low=30, high=60),
        "devastation_band": band_value(_number(region, "devastation"), low=10, high=40),
        "rebel_presence_band": band_value(_number(region, "rebel_power"), low=20, high=60),
        "distance_band": _distance_band(role),
        "contested": bool(meta.get("contested", False)),
        "active_armies_count": len(meta.get("active_armies", ()) or ()),
    }


def build_blind_army_card(alias_map: dict, world: dict, army_id: str) -> dict[str, Any]:
    """Build a blind, banded army card."""

    army = world.get("armies", {}).get(army_id)
    if not isinstance(army, dict):
        raise ValueError(f"unknown army: {army_id}")
    return {
        "id": alias_army(alias_map, army_id),
        "kind": "army",
        "role": _army_role(world, army),
        "power": _alias_power_or_unknown(alias_map, army.get("power_id")),
        "location": alias_region(alias_map, str(army.get("location", "")), fallback="unknown"),
        "status": str(army.get("status", "unknown")),
        "manpower_band": band_value(_number(army, "manpower"), low=15, high=35),
        "supply_band": band_value(_number(army, "supply"), low=35, high=65),
        "morale_band": band_value(_number(army, "morale"), low=35, high=65),
        "training_band": band_value(_number(army, "training"), low=35, high=65),
        "equipment_band": band_value(_number(army, "equipment"), low=35, high=65),
        "mobility_band": band_value(_number(army, "mobility"), low=35, high=65),
        "dominant_unit_role": _dominant_unit_role(army.get("unit_mix")),
        "recruitment_model": _recruitment_model(world, army),
    }


def build_blind_power_card(alias_map: dict, world: dict, power_id: str) -> dict[str, Any]:
    """Build a blind, banded power card."""

    power = world.get("powers", {}).get(power_id)
    if not isinstance(power, dict):
        raise ValueError(f"unknown power: {power_id}")
    leader_id = power.get("leader_id")
    return {
        "id": alias_power(alias_map, power_id),
        "kind": str(power.get("kind", "power")),
        "leader": alias_character(alias_map, str(leader_id), fallback="unknown") if leader_id else "unknown",
        "overlord": _alias_power_or_unknown(alias_map, power.get("overlord_id")),
        "controlled_regions": _alias_region_list(alias_map, power.get("controlled_regions", ())),
        "defense_regions": _alias_region_list(alias_map, power.get("defense_regions", ())),
        "treasury_band": band_value(_number(power, "treasury"), low=50, high=180),
        "cohesion_band": band_value(_number(power, "cohesion"), low=35, high=65),
        "supply_band": band_value(_number(power, "supply"), low=35, high=65),
        "military_strength_band": band_value(_number(power, "military_strength"), low=35, high=65),
        "leverage_band": band_value(_number(power, "leverage"), low=35, high=65),
        "stance": str(power.get("stance_to_ming", "unknown")),
    }


def _decision_power_card(alias_map: dict, world: dict, power_id: str) -> dict[str, Any]:
    card = build_blind_power_card(alias_map, world, power_id)
    controlled = list(card.pop("controlled_regions", []))
    defense = list(card.pop("defense_regions", []))
    card["controlled_region_count"] = len(controlled)
    card["defense_region_count"] = len(defense)
    card["region_alias_lists_omitted"] = "descriptive power regions are not selectable action targets"
    return card


def build_blind_character_card(alias_map: dict, debug: dict, character_id: str) -> dict[str, Any]:
    """Build a blind, banded character card."""

    characters = debug.get("characters", {}) if isinstance(debug.get("characters"), dict) else {}
    character = characters.get(character_id)
    if not isinstance(character, dict):
        raise ValueError(f"unknown character: {character_id}")
    return {
        "id": alias_character(alias_map, character_id),
        "kind": "character",
        "role": str(character.get("office_type") or "official"),
        "location": alias_region(alias_map, str(character.get("location", "")), fallback="unknown"),
        "status": str(character.get("status", "unknown")),
        "loyalty_band": band_value(_number(character, "loyalty"), low=35, high=70),
        "ability_band": band_value(_number(character, "ability"), low=35, high=70),
        "authority_scope": _alias_region_list(alias_map, character.get("authority_scope", ())),
    }


def _weapon_role(weapon_id: str) -> str:
    return {
        "步兵": "infantry",
        "骑兵": "cavalry",
        "火器": "firearms",
        "火炮": "artillery",
        "水师": "naval",
        "西洋火器": "firearm_technology",
        "燧发枪": "firearm_upgrade",
        "近代骑兵": "cavalry_upgrade",
        "法国炮": "artillery_upgrade",
        "棱堡筑城": "fortification_technology",
        "海贸": "trade_technology",
        "农政": "agriculture_technology",
    }.get(weapon_id, "technology")


def build_blind_weapon_card(alias_map: dict, weapon_id: str) -> dict[str, Any]:
    """Build a blind weapon/technology card."""

    return {
        "id": alias_weapon(alias_map, weapon_id),
        "kind": "capability",
        "role": _weapon_role(weapon_id),
    }


def _blind_edict_rows(alias_map: dict, world: dict, bucket: str, *, limit: int = 12) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for edict in world.get(bucket, [])[-limit:]:
        if not isinstance(edict, dict):
            continue
        if bucket == "edict_queue" and str(edict.get("status", "pending")) != "pending":
            continue
        command = str(edict.get("command", "")).strip()
        if not command:
            continue
        try:
            action = anonymize_command(alias_map, command, world)
        except ValueError:
            continue
        rows.append(
            {
                "month": edict.get("issued_month", edict.get("executed_month")),
                "status": edict.get("status", ""),
                "due_month": edict.get("due_month", ""),
                "action": action,
            }
        )
    return rows


def _treasury_feedback_band(value: object) -> str:
    try:
        treasury = float(value or 0.0)
    except (TypeError, ValueError):
        return "unknown"
    if treasury <= 0.0:
        return "empty"
    if treasury < 80.0:
        return "low"
    if treasury < 180.0:
        return "strained"
    return "stable"


def _recent_ming_warning_texts(world: dict, *, limit: int = 12) -> list[str]:
    warnings: list[str] = []
    for row in world.get("observer_log", [])[-limit:]:
        if not isinstance(row, dict):
            continue
        for item in row.get("ming_validator_warnings", []) or []:
            text = str(item).strip()
            if text:
                warnings.append(text)
    return warnings


def _count_warning_matches(warnings: list[str], needles: tuple[str, ...]) -> int:
    lowered_needles = tuple(needle.lower() for needle in needles)
    count = 0
    for warning in warnings:
        lowered = warning.lower()
        if any(needle in lowered for needle in lowered_needles):
            count += 1
    return count


def _edict_family_key(row: dict[str, Any]) -> tuple[str, str, str]:
    try:
        data = edict_to_dict(row)
    except (TypeError, ValueError):
        data = dict(row)
    return (
        str(data.get("core_action_kind") or "unknown"),
        str(data.get("core_target_id") or "unknown"),
        str(data.get("core_actor_id") or ""),
    )


def _duplicate_family_count(rows: list[dict[str, Any]]) -> int:
    counts: dict[tuple[str, str, str], int] = {}
    for raw in rows:
        if not isinstance(raw, dict):
            continue
        key = _edict_family_key(raw)
        if key[0] == "unknown" and key[1] == "unknown":
            continue
        counts[key] = counts.get(key, 0) + 1
    return sum(count - 1 for count in counts.values() if count > 1)


def _pending_edicts(world: dict) -> list[dict[str, Any]]:
    return [
        dict(row)
        for row in world.get("edict_queue", [])
        if isinstance(row, dict) and str(row.get("status", "pending")) == "pending"
    ]


def _capital_controller_band(world: dict) -> str:
    capital = world.get("capital", {})
    capital_id = capital.get("ming") if isinstance(capital, dict) else None
    regions = world.get("regions", {})
    region = regions.get(capital_id, {}) if isinstance(regions, dict) else {}
    if not capital_id or not isinstance(region, dict):
        return "unknown"
    if str(region.get("mode", "")) == "contested":
        return "contested"
    controller_id = str(region.get("controller_id", "") or "")
    if controller_id == "ming":
        return "own"
    if controller_id:
        return "enemy"
    return "unknown"


def _capital_threat_band(world: dict) -> str:
    controller_band = _capital_controller_band(world)
    if controller_band == "enemy":
        return "lost"
    if controller_band == "contested":
        return "high"
    if controller_band == "own":
        return "low"
    return "unknown"


def _budget_posture(treasury_band: str, overspend_count: int, fiscal_count: int) -> str:
    if treasury_band == "empty":
        return "emergency"
    if treasury_band in {"low", "strained"} or overspend_count > 0 or fiscal_count >= 3:
        return "conserve"
    return "normal"


def _duplicate_posture(
    pending_count: int,
    similar_pending_count: int,
    duplicate_warning_count: int,
    executed_duplicate_count: int,
) -> str:
    if similar_pending_count > 0 or duplicate_warning_count >= 2:
        return "wait_for_delivery"
    if pending_count > 0 or duplicate_warning_count > 0 or executed_duplicate_count > 0:
        return "avoid_redundancy"
    return "normal"


def _fiscal_structure_signal(world: dict) -> dict[str, Any]:
    """Expose whether a standing structural deficit exists, distinct from one bad month.

    raise_tax/audit/fiscal_reform only treat the current month; land_survey,
    audit_exemption, and cut_stipends are the only actions that permanently grow
    the tax base or cut a recurring national obligation. Real-tunnel testing
    showed the model treating a stable treasury as safe and never reaching for
    these reforms because nothing in context named the structural gap.
    """

    zonglu = world.get("fixed_claims", {}).get("zonglu", {})
    provinces = world.get("provinces", {})
    hidden_total = 0.0
    registered_total = 0.0
    for province in provinces.values():
        if not isinstance(province, dict):
            continue
        hidden_total += float(province.get("hidden_base", 0.0) or 0.0)
        registered_total += float(province.get("registered_base", 0.0) or 0.0)
    hidden_share_pct = 100.0 * hidden_total / registered_total if registered_total > 0 else 0.0
    return {
        "zonglu_arrears_band": band_value(_number(zonglu, "arrears"), low=1, high=60),
        "zonglu_remaining_due_band": band_value(_number(zonglu, "due"), low=1, high=15),
        "unregistered_tax_base_band": band_value(hidden_share_pct, low=15, high=30),
        "rules": [
            "central upkeep and zonglu stipends are paid every month regardless of action; raise_tax/audit/fiscal_reform do not grow the underlying tax base",
            "if unregistered_tax_base_band is medium or high, or treasury has stayed low/strained across many turns, use land_survey or audit_exemption on a controlled region",
            "if zonglu_arrears_band is medium or high, cut_stipends is a no-cost national lever that directly relieves it",
            "if zonglu_remaining_due_band is low, the stipend obligation is already cut to nothing: repeating cut_stipends has no further effect, do not propose it again",
        ],
    }


def _capital_posture(world: dict, controller_band: str, threat_band: str) -> str:
    history = world.get("capital_history", [])
    has_recent_relocation = isinstance(history, list) and bool(history)
    if threat_band == "lost" or has_recent_relocation:
        return "lost_or_relocated"
    if controller_band == "contested" or threat_band == "high":
        return "threatened"
    return "normal"


def _strategic_feedback_biases(
    budget_posture: str,
    duplicate_posture: str,
    capital_posture: str,
) -> list[str]:
    biases: list[str] = []
    if budget_posture in {"conserve", "emergency"}:
        biases.extend(["prefer_fiscal_recovery", "prefer_low_cost"])
    if budget_posture == "emergency":
        biases.append("prefer_no_cost_when_possible")
    if duplicate_posture in {"avoid_redundancy", "wait_for_delivery"}:
        biases.append("avoid_duplicate_pending")
    if duplicate_posture == "wait_for_delivery":
        biases.append("wait_for_delivery")
    if capital_posture in {"threatened", "lost_or_relocated"}:
        biases.extend(["prefer_capital_stabilization", "prefer_emergency_defense"])
    if not biases:
        biases.append("maintain_current_priorities")
    return list(dict.fromkeys(biases))


def build_ming_strategic_feedback(world: dict, alias_map: dict) -> dict[str, Any]:
    """Build trace-only strategic feedback for the central blind decision prompt.

    The block intentionally exposes only bands, counts, and safe rule text.
    It never exposes raw command strings, canonical ids, region names, office
    names, person names, army names, or any mutating recommendation.
    """

    del alias_map
    warnings = _recent_ming_warning_texts(world)
    pending = _pending_edicts(world)
    executed = [dict(row) for row in world.get("edict_log", [])[-24:] if isinstance(row, dict)]
    overspend_count = _count_warning_matches(
        warnings,
        ("exceeds current treasury", "overspend", "over budget"),
    )
    duplicate_pending_count = _count_warning_matches(
        warnings,
        ("pending delivery", "duplicate"),
    )
    duplicate_executed_count = _count_warning_matches(
        warnings,
        ("executed before", "already executed"),
    )
    similar_pending_count = _duplicate_family_count(pending)
    recent_executed_duplicate_count = duplicate_executed_count + _duplicate_family_count(executed)
    treasury_band = _treasury_feedback_band(world.get("treasury"))
    fiscal_warning_count = _count_warning_matches(
        warnings,
        ("treasury", "cost", "budget", "fiscal"),
    )
    capital_controller_band = _capital_controller_band(world)
    capital_threat_band = _capital_threat_band(world)
    budget_posture = _budget_posture(treasury_band, overspend_count, fiscal_warning_count)
    duplicate_posture = _duplicate_posture(
        len(pending),
        similar_pending_count,
        duplicate_pending_count,
        recent_executed_duplicate_count,
    )
    capital_posture = _capital_posture(world, capital_controller_band, capital_threat_band)
    frontier_budget = build_frontier_budget_feedback(world)
    frontier_doctrine = frontier_funding_doctrine(frontier_budget, budget_posture=budget_posture)
    recommended_action_bias = list(
        dict.fromkeys(
            [
                *_strategic_feedback_biases(budget_posture, duplicate_posture, capital_posture),
                *frontier_budget_bias(frontier_budget, budget_posture=budget_posture),
            ]
        )
    )
    return {
        "treasury_status": {
            "treasury_band": treasury_band,
            "current_treasury": "band_only",
            "safe_total_spend_ceiling": spend_reserve_ceiling(world),
            "recent_overspend_warning_count": overspend_count,
            "recent_fiscal_warning_count": fiscal_warning_count,
            "rules": [
                "high-cost proposals may validate but can deepen fiscal strain",
                "prefer lower-cost or fiscal recovery proposals when treasury is low",
                "safe_total_spend_ceiling is a combined cap for the whole recommended proposal, not per action",
            ],
        },
        "edict_feedback": {
            "pending_delivery_count": len(pending),
            "similar_pending_action_count": similar_pending_count,
            "recent_duplicate_warning_count": duplicate_pending_count,
            "recent_executed_duplicate_count": recent_executed_duplicate_count,
            "rules": [
                "avoid repeating actions already pending delivery",
                "wait for delayed edicts to resolve before issuing redundant duplicates",
            ],
        },
        "capital_status": {
            "capital_controller_band": capital_controller_band,
            "capital_threat_band": capital_threat_band,
            "rules": [
                "capital loss should affect priority and emergency posture",
            ],
        },
        "frontier_budget": frontier_budget,
        "fiscal_structure": _fiscal_structure_signal(world),
        "proposal_contract": {
            "budget_posture": budget_posture,
            "duplicate_posture": duplicate_posture,
            "capital_posture": capital_posture,
            "frontier_posture": frontier_budget["frontier_posture"],
            "frontier_funding_doctrine": frontier_doctrine,
            "recommended_action_bias": recommended_action_bias,
            "requires_explanation_if_violated": True,
        },
        "trace_only": True,
    }


def _speaker_card(alias_map: dict, debug: dict, speaker_id: str) -> dict[str, Any]:
    if speaker_id.startswith("power:"):
        power_id = speaker_id.split(":", 1)[1]
        return {"kind": "power", "id": alias_power(alias_map, power_id, fallback="unknown")}
    if speaker_id.startswith("advisor:"):
        advisor_id = speaker_id.split(":", 1)[1]
        advisor_roles = {
            "neige": "grand_secretary",
            "hubu": "finance_advisor",
            "bingbu": "military_advisor",
            "silijian": "palace_secretariat",
        }
        return {"kind": "court_office", "role": advisor_roles.get(advisor_id, "court_advisor")}
    characters = debug.get("characters", {}) if isinstance(debug.get("characters"), dict) else {}
    if speaker_id in characters:
        return {"kind": "character", "id": alias_character(alias_map, speaker_id)}
    return {"kind": "speaker", "role": "unknown"}


def _safe_scene_kind(scene_kind: str) -> str:
    lowered = scene_kind.lower()
    for token in ("ming", "houjin", "guanning", "shaanxi", "henan", "liaodong", "dongjiang"):
        if token in lowered:
            return "decision_scene"
    return scene_kind or "decision_scene"


def _decision_region_ids_from_affordances(world: dict, alias_map: dict, affordances: dict[str, Any]) -> list[str]:
    alias_to_region = alias_map.get("alias_to_region", {})
    alias_to_army = alias_map.get("alias_to_army", {})
    regions = world.get("regions", {})
    armies = world.get("armies", {})
    selected: set[str] = set()

    admin = affordances.get("administrative_affordances", {})
    for row in admin.get("allowed_regions", []) if isinstance(admin, dict) else []:
        if not isinstance(row, dict):
            continue
        region_id = alias_to_region.get(str(row.get("region_alias", "")))
        if region_id in regions:
            selected.add(region_id)

    military = affordances.get("military_affordances", {})
    for row in military.get("commandable_armies", []) if isinstance(military, dict) else []:
        if not isinstance(row, dict):
            continue
        location_id = alias_to_region.get(str(row.get("location_alias", "")))
        if location_id in regions:
            selected.add(location_id)
        for alias in row.get("reachable_march_targets", []):
            region_id = alias_to_region.get(str(alias))
            if region_id in regions:
                selected.add(region_id)
        for alias in row.get("attack_targets", []):
            army_id = alias_to_army.get(str(alias))
            army = armies.get(army_id, {}) if army_id else {}
            location_id = army.get("location") if isinstance(army, dict) else None
            if location_id in regions:
                selected.add(str(location_id))

    if not selected:
        selected.update(sorted(regions)[:6])
    return sorted(selected)


def _blind_own_memory(world: dict, debug: dict, speaker_id: str) -> dict[str, list[dict[str, Any]]]:
    npc_memory = debug.get("dialogue_memory", {}) if isinstance(debug.get("dialogue_memory"), dict) else {}
    npc_memory = npc_memory.get("npc_memory", {}) if isinstance(npc_memory.get("npc_memory"), dict) else {}
    office_id = ""
    character_id = ""
    if speaker_id.startswith("advisor:"):
        office_id = office_id_for_advisor(speaker_id.split(":", 1)[1]) or ""
        if office_id:
            seat = world.get("seats", {}).get(office_id)
            character_id = str(seat.get("person_id") or "") if isinstance(seat, dict) else ""
    elif speaker_id in world.get("characters", {}):
        character_id = speaker_id
    return own_memory_briefing(npc_memory, character_id=character_id, office_id=office_id, include_text=False)


def build_blind_decision_context(
    world: dict,
    debug: dict,
    observed: dict,
    *,
    alias_map: dict,
    speaker_id: str,
    scene_kind: str,
    relevant_region_ids: list[str] | None = None,
    relevant_army_ids: list[str] | None = None,
    allowed_actions: list[str] | None = None,
) -> dict[str, Any]:
    """Build a minimal blind decision context without raw canonical memory/facts."""

    if relevant_army_ids is None:
        relevant_army_ids = commandable_army_ids(world)
    commandable = commandable_army_ids(world)
    power_ids = sorted(world.get("powers", {}).keys())
    weapon_ids = sorted(alias_map.get("weapon_to_alias", {}).keys())
    actions = list(allowed_actions) if allowed_actions is not None else sorted(BLIND_TO_REAL_ACTION)
    liao = debug.get("liao", {}) if isinstance(debug.get("liao"), dict) else world.get("liao", {})
    consensus = debug.get("consensus", {}) if isinstance(debug.get("consensus"), dict) else world.get("consensus", {})
    affordances = decision_visible_affordances(build_decision_affordances(world, debug, observed, alias_map))
    if relevant_region_ids is None:
        relevant_region_ids = _decision_region_ids_from_affordances(world, alias_map, affordances)
    march_targets_by_army: dict[str, list[str]] = {}
    attack_targets_by_army: dict[str, list[str]] = {}
    for army_id in commandable:
        army = world.get("armies", {}).get(army_id, {})
        if not isinstance(army, dict):
            continue
        army_alias = alias_army(alias_map, army_id)
        march_targets_by_army[army_alias] = [
            alias_region(alias_map, region_id) for region_id in _reachable_neighbors(world, army)
        ]
        attack_targets_by_army[army_alias] = _same_region_hostile_army_aliases(world, alias_map, army)
    return {
        "blind_level": "era_blind_v1",
        "scene": {
            "month_index": int(world.get("month", 0)),
            "kind": _safe_scene_kind(str(scene_kind)),
            "channel": "decision_context",
        },
        "speaker": _speaker_card(alias_map, debug, speaker_id),
        "state": {
            "treasury_band": band_value(world.get("treasury"), low=100, high=300),
            "frontier_pressure_band": band_value(_number(liao, "pressure"), low=30, high=70),
            "court_orthodoxy_band": band_value(_number(consensus, "orthodoxy"), low=35, high=70),
            "reform_acceptance_band": band_value(_number(consensus, "reform"), low=25, high=60),
        },
        "regions": [
            build_blind_region_card(alias_map, debug, observed, region_id)
            for region_id in relevant_region_ids
            if region_id in world.get("regions", {})
        ],
        "armies": [
            build_blind_army_card(alias_map, world, army_id)
            for army_id in relevant_army_ids
            if army_id in world.get("armies", {})
        ],
        "powers": [_decision_power_card(alias_map, world, power_id) for power_id in power_ids],
        "weapons": [build_blind_weapon_card(alias_map, weapon_id) for weapon_id in weapon_ids],
        "allowed_actions": actions,
        "action_doctrine": action_doctrine_for_actions(actions),
        "affordances": affordances,
        "command_permissions": {
            "army_action_aliases": [
                alias_army(alias_map, army_id)
                for army_id in commandable
                if army_id in world.get("armies", {})
            ],
            "region_action_aliases": [
                str(row.get("region_alias", ""))
                for row in affordances["administrative_affordances"]["allowed_regions"]
                if row.get("region_alias")
            ],
            "march_targets_by_army": march_targets_by_army,
            "attack_targets_by_army": attack_targets_by_army,
            "compatibility_note": "legacy_command_permissions_present_for_compatibility; prompts should use affordances",
            "notes": [
                "train/equip/resupply/march/attack actor army must use army_action_aliases only",
                "march region must come from march_targets_by_army[army_alias]",
                "attack target must come from attack_targets_by_army[actor_army]",
                "do not issue army orders to external, rebel, routed, destroyed, or offstage armies",
            ],
        },
        "edict_history": {
            "pending_delivery": _blind_edict_rows(alias_map, world, "edict_queue"),
            "recent_executed": _blind_edict_rows(alias_map, world, "edict_log"),
            "avoid_duplicate_rule": "Treat pending or recent same-target actions as warnings, not absolute bans.",
            "duplicate_guidance": "Pending or recent same-target actions are warnings, not absolute bans. Prefer alternatives unless pressure persists.",
        },
        "strategic_feedback": build_ming_strategic_feedback(world, alias_map),
        "cabinet_deliberation_trace": build_cabinet_deliberation_trace(
            world, alias_map, court_issue_context=affordances.get("court_issue_context", {})
        ),
        "audience_signal_context": build_audience_signal_context(world, alias_map),
        # R7 L2：本人 + 本职过往记事摘要——盲名纪律：scoped note 的 "text" 字段是普通
        # 字符串摘要(含真名)，没有走 MemoryItem 的 CoreID 符号化，不能进盲 prompt；
        # 这里只给 month/kind/outcome 结构化元数据(include_text=False)，没有自由文本，
        # 天然过 assert_no_forbidden_decision_tokens。
        "own_memory": _blind_own_memory(world, debug, speaker_id),
        "safety_boundary": [
            "decision context uses aliases only",
            "decision output is abstract action draft only",
            "de-anonymizer and deterministic validators remain authoritative",
            "no automatic execution",
        ],
    }


__all__ = [
    "band_value",
    "blind_region_role",
    "build_blind_army_card",
    "build_blind_character_card",
    "build_blind_decision_context",
    "build_blind_power_card",
    "build_blind_region_card",
    "build_blind_weapon_card",
    "build_ming_strategic_feedback",
    "commandable_army_ids",
]
