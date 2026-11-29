"""Dynamic action affordance surfaces for blind decision agents.

Affordances tell a decision model what is currently selectable. They do not
validate tickets, execute actions, or change gameplay formulas.
"""

from __future__ import annotations

from typing import Any

from ming_world_engine.agents.blind_actions import BLIND_TO_REAL_ACTION
from ming_world_engine.agents.blind_alias import alias_army, alias_character, alias_region
from ming_world_engine.agents.issue_observations import build_court_issue_context
from ming_world_engine.agents.office_person_context import build_office_person_context
from ming_world_engine.agents.personnel_recommendations import build_libu_personnel_recommendations
from ming_world_engine.domain import are_hostile_camps
from ming_world_engine.rules.army_actions import is_sea_edge
from ming_world_engine.rules.presence import camp_id_for_power
from ming_world_engine.rules.region_control import (
    controller_camp,
    is_hostile_controlled_ming_region,
    is_ming_action_allowed,
    owner_camp,
)
from ming_world_engine.rules.transport import transport_cut_source_view


ADMINISTRATIVE_ACTIONS: tuple[str, ...] = (
    "audit",
    "fiscal_reform",
    "raise_tax",
    "relief",
    "pacify",
    "suppress_rebels",
    "frontier_pay",
    "blockade",
    "cut_transport",
    "recruit",
    "land_survey",
    "audit_exemption",
)
MILITARY_ACTIONS: tuple[str, ...] = ("resupply", "train", "equip", "march", "attack")
FUTURE_DISABLED_PERSON_ACTIONS: tuple[str, ...] = (
    "appoint",
    "dismiss",
    "recall",
    "transfer",
    "supervise",
    "assign_army_officer",
    "eunuch",
)
MAX_BLOCKED_REGIONS = 8
MAX_BLOCKED_ARMIES = 8
MAX_CONTEXT_ONLY_PERSONS = 12


def _band_value(value: float | int | None, *, low: float, high: float) -> str:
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


def _number(data: dict[str, Any], key: str) -> float | None:
    try:
        return float(data[key])
    except (KeyError, TypeError, ValueError):
        return None


MAX_PROPOSAL_ACTIONS = 3  # BLIND_TICKET_JSON_SCHEMA proposals.items.actions.maxItems


def spend_reserve_ceiling(world: dict) -> int:
    """Combined safe-spend budget for one ticket's recommended proposal.

    Reserves at least half of current treasury and caps the rest at 150, so
    a proposal that maxes out every allowed action (see MAX_PROPOSAL_ACTIONS)
    still cannot empty the treasury in a single turn. Real-tunnel testing
    (gemma-4-31b via the Grand Secretary blind prompt) showed treasury
    hitting 0 by month 3-4 even after the prompt was told to sum drafted
    amounts against a ceiling — small local models do not reliably do that
    arithmetic, so the ceiling has to be enforced structurally through the
    per-action suggested_max_amount instead of relying on prompt compliance.
    """

    treasury = max(0.0, float(world.get("treasury", 0.0) or 0.0))
    return int(min(150.0, treasury * 0.5))


def _spend_cap(world: dict) -> int:
    return spend_reserve_ceiling(world) // MAX_PROPOSAL_ACTIONS


def _region_alias(alias_map: dict, region_id: str) -> str:
    return alias_region(alias_map, region_id, fallback="unknown")


def _army_alias(alias_map: dict, army_id: str) -> str:
    return alias_army(alias_map, army_id, fallback="unknown")


def _character_alias(alias_map: dict, character_id: str) -> str:
    return alias_character(alias_map, character_id, fallback="unknown")


def _region_control_status(world: dict, region_id: str) -> str:
    region = world.get("regions", {}).get(region_id)
    if not isinstance(region, dict):
        return "unknown_region"
    if region.get("mode") == "wasteland":
        return "wasteland"
    legal = owner_camp(world, region_id)
    practical = controller_camp(world, region_id)
    if legal != "ming_camp":
        return "non_court_region"
    if is_hostile_controlled_ming_region(world, region_id):
        return "enemy_controlled"
    if practical == "ming_camp":
        if region.get("mode") == "contested":
            return "contested_court_controlled"
        return "court_controlled"
    return "not_court_controlled"


def _region_blocked_reason(world: dict, region_id: str) -> str:
    region = world.get("regions", {}).get(region_id)
    if not isinstance(region, dict):
        return "unknown_region"
    if region.get("mode") == "wasteland":
        return "wasteland"
    if owner_camp(world, region_id) != "ming_camp":
        return "non_court_region"
    if is_hostile_controlled_ming_region(world, region_id):
        return "enemy_controlled"
    if controller_camp(world, region_id) != "ming_camp":
        return "not_court_controlled"
    return "no_current_administrative_action"


def _allowed_region_actions(world: dict, region_id: str) -> list[str]:
    allowed: list[str] = []
    for blind_kind in ADMINISTRATIVE_ACTIONS:
        real_kind = BLIND_TO_REAL_ACTION[blind_kind]
        ok, _reason = is_ming_action_allowed(world, region_id, real_kind)
        if ok:
            allowed.append(blind_kind)
    return allowed


def _observed_region(observed: dict, region_id: str) -> dict[str, Any]:
    regions = observed.get("regions", {}) if isinstance(observed.get("regions"), dict) else {}
    item = regions.get(region_id, {})
    return item if isinstance(item, dict) else {}


def _administrative_region_row(
    world: dict,
    observed: dict,
    alias_map: dict,
    region_id: str,
    allowed_actions: list[str],
) -> dict[str, Any]:
    region = world.get("regions", {}).get(region_id, {})
    observed_region = _observed_region(observed, region_id)
    row: dict[str, Any] = {
        "region_alias": _region_alias(alias_map, region_id),
        "control_status": _region_control_status(world, region_id),
        "allowed_actions": list(allowed_actions),
        "unrest_band": _band_value(
            observed_region.get("observed_unrest", region.get("unrest")),
            low=30,
            high=60,
        ),
        "misery_band": _band_value(_number(region, "misery"), low=30, high=60),
        "leakage_band": _band_value(_number(region, "dark_flow"), low=0.18, high=0.35),
        "tax_band": _band_value(_number(region, "tax_base"), low=80, high=180),
        "blocked_reason": None,
        "suggested_max_amount": _spend_cap(world),
    }
    if not allowed_actions:
        row["blocked_reason"] = _region_blocked_reason(world, region_id)
    provinces = world.get("provinces", {})
    if (
        isinstance(provinces, dict)
        and region_id in provinces
        and isinstance(region, dict)
        and region.get("owner_id") == "ming"
    ):
        # This is backend-owned public truth.  The click UI must display it
        # verbatim and must not infer replenishment from month/control changes.
        row["transport_source"] = transport_cut_source_view(world, region_id)
    return row


def _frontier_budget_amount_options(world: dict) -> list[int]:
    treasury = float(world.get("treasury", 0.0) or 0.0)
    if treasury <= 0.0:
        return []
    # frontier_budget_extra draws from the same reserve_ceiling as every other
    # costed action (see spend_reserve_ceiling docstring): otherwise this lever
    # bypasses the combined per-ticket cap entirely and alone can drain a turn's
    # treasury regardless of what the administrative/military rows suggest.
    ceiling = spend_reserve_ceiling(world)
    if ceiling <= 0:
        return []
    if treasury < 80.0:
        return [min(20, ceiling)]
    if treasury < 180.0:
        return sorted({min(20, ceiling), min(50, ceiling)})
    return sorted({min(20, ceiling), min(50, ceiling), min(100, ceiling)})


def _frontier_budget_actions(world: dict) -> list[dict[str, Any]]:
    """Expose the dushi (frontier) budget lever only when 刀9 is active and strained."""

    claim = world.get("fixed_claims", {}).get("dushi_liaodong")
    if not isinstance(claim, dict):
        return []  # 刀9 dushi budget not active yet -> no affordance
    from ming_world_engine.agents.dushi_budget import build_frontier_budget_feedback

    feedback = build_frontier_budget_feedback(world)
    debt_bands = {
        feedback["central_claim_arrears_band"],
        feedback["frontier_army_arrears_band"],
    }
    pressure = (
        feedback["frontier_posture"] in {"strained", "in_arrears"}
        or bool(debt_bands & {"low", "medium", "high"})
        or feedback["frontier_supply_band"] == "low"
    )
    if not pressure:
        return []
    recommended_when: list[str] = []
    if (
        feedback["frontier_posture"] == "in_arrears"
        or bool(debt_bands & {"medium", "high"})
    ):
        recommended_when.append("frontier_budget_in_arrears")
    if feedback["frontier_supply_band"] == "low":
        recommended_when.append("frontier_supply_low")
    return [
        {
            "kind": "frontier_budget_extra",
            "amount_options": _frontier_budget_amount_options(world),
            "recommended_when": recommended_when or ["frontier_budget_strained"],
            "requires_region": False,
            "requires_army": False,
        }
    ]


def _stipend_cut_amount_options(world: dict) -> list[int]:
    due = float(world.get("fixed_claims", {}).get("zonglu", {}).get("due", 0.0) or 0.0)
    if due <= 0.0:
        return []
    # cut = min(due, amount * reform_case_strength); strength ranges ~0.3-1.5, so size
    # options up to 3x due so even a weak reform case can make a meaningful dent.
    options = sorted(
        {
            int(round(min(200.0, due))),
            int(round(min(200.0, due * 2))),
            int(round(min(200.0, due * 3))),
        }
    )
    return [option for option in options if option > 0]


def _stipend_cut_actions(world: dict) -> list[dict[str, Any]]:
    """Expose the national 裁宗禄 (cut noble stipends) lever: no region/army, costs no treasury."""

    zonglu = world.get("fixed_claims", {}).get("zonglu")
    if not isinstance(zonglu, dict):
        return []
    amount_options = _stipend_cut_amount_options(world)
    if not amount_options:
        return []
    recommended_when: list[str] = []
    if float(zonglu.get("arrears", 0.0) or 0.0) > 0.0:
        recommended_when.append("zonglu_in_arrears")
    if float(world.get("treasury", 0.0) or 0.0) < 180.0:
        recommended_when.append("treasury_strained")
    return [
        {
            "kind": "cut_stipends",
            "amount_options": amount_options,
            "recommended_when": recommended_when or ["standing_fiscal_deficit"],
            "requires_region": False,
            "requires_army": False,
        }
    ]


def build_administrative_affordances(
    world: dict,
    debug: dict,
    observed: dict,
    alias_map: dict,
) -> dict[str, Any]:
    """Build region-level action affordances for court administration."""

    del debug
    allowed_regions: list[dict[str, Any]] = []
    blocked_regions: list[dict[str, Any]] = []
    transport_source_regions: list[dict[str, Any]] = []
    for region_id in sorted(world.get("regions", {})):
        allowed_actions = _allowed_region_actions(world, region_id)
        row = _administrative_region_row(world, observed, alias_map, region_id, allowed_actions)
        if "transport_source" in row:
            transport_source_regions.append(
                {
                    "region_alias": row["region_alias"],
                    "control_status": row["control_status"],
                    "allowed_actions": list(row["allowed_actions"]),
                    "transport_source": row["transport_source"],
                    "suggested_max_amount": row["suggested_max_amount"],
                }
            )
        if allowed_actions:
            allowed_regions.append(row)
        else:
            blocked_row = {
                "region_alias": row["region_alias"],
                "control_status": row["control_status"],
                "allowed_actions": [],
                "blocked_reason": row["blocked_reason"],
            }
            if "transport_source" in row:
                blocked_row["transport_source"] = row["transport_source"]
            blocked_regions.append(blocked_row)
    return {
        "allowed_regions": allowed_regions,
        "blocked_regions": blocked_regions[:MAX_BLOCKED_REGIONS],
        "transport_source_regions": transport_source_regions,
        "frontier_budget_actions": _frontier_budget_actions(world),
        "national_administrative_actions": _stipend_cut_actions(world),
        "rules": [
            "administrative actions must choose region_alias from allowed_regions",
            "do not infer administrative targets from the full region table",
            "frontier_budget_extra needs no region or army; pick amount from amount_options",
            "cut_stipends needs no region or army; pick amount from national_administrative_actions.amount_options",
            "land_survey and audit_exemption permanently grow a region's tax base; use them for a standing deficit, not a one-month shortfall",
            "repeated choices are warnings or metrics, not illegal solely because repeated",
        ],
    }


def _army_camp(world: dict, army: dict) -> str:
    return camp_id_for_power(world, army.get("power_id"))


def _has_navy(army: dict) -> bool:
    return float((army.get("unit_mix") or {}).get("\u6c34\u5e08", 0.0)) > 0.0


def _reachable_neighbors(world: dict, army: dict) -> list[str]:
    current = str(army.get("location", ""))
    regions = world.get("regions", {})
    neighbors = sorted(str(item) for item in regions.get(current, {}).get("neighbors", ()) if item in regions)
    if _has_navy(army):
        return neighbors
    return [region_id for region_id in neighbors if not is_sea_edge(current, region_id)]


def _same_region_hostile_armies(world: dict, army: dict) -> list[str]:
    own_camp = _army_camp(world, army)
    location = army.get("location")
    result: list[str] = []
    for target_id, target in sorted(world.get("armies", {}).items()):
        if not isinstance(target, dict):
            continue
        if target.get("location") != location:
            continue
        if target.get("status") not in {"active", "routed"}:
            continue
        if are_hostile_camps(own_camp, _army_camp(world, target)):
            result.append(str(target_id))
    return result


def _army_blocked_reason(world: dict, army: dict) -> str:
    if _army_camp(world, army) != "ming_camp":
        return "non_court_army"
    if army.get("status") != "active":
        return "not_active"
    location = str(army.get("location", ""))
    if location not in world.get("regions", {}):
        return "unknown_location"
    return "not_commandable"


def _is_commandable_army(world: dict, army: dict) -> bool:
    return _army_camp(world, army) == "ming_camp" and army.get("status") == "active"


def _military_army_row(world: dict, alias_map: dict, army_id: str, army: dict) -> dict[str, Any]:
    march_targets = [_region_alias(alias_map, region_id) for region_id in _reachable_neighbors(world, army)]
    attack_targets = [_army_alias(alias_map, target_id) for target_id in _same_region_hostile_armies(world, army)]
    allowed_actions = ["resupply", "train", "equip"]
    if march_targets:
        allowed_actions.append("march")
    if attack_targets:
        allowed_actions.append("attack")
    return {
        "army_alias": _army_alias(alias_map, army_id),
        "status": str(army.get("status", "unknown")),
        "location_alias": _region_alias(alias_map, str(army.get("location", ""))),
        "allowed_actions": allowed_actions,
        "supply_band": _band_value(_number(army, "supply"), low=35, high=65),
        "morale_band": _band_value(_number(army, "morale"), low=35, high=65),
        "fatigue_band": _band_value(_number(army, "fatigue"), low=35, high=70),
        "training_band": _band_value(_number(army, "training"), low=35, high=65),
        "equipment_band": _band_value(_number(army, "equipment"), low=35, high=65),
        "reachable_march_targets": march_targets,
        "attack_targets": attack_targets,
        "blocked_reason": None,
        "suggested_max_amount": _spend_cap(world),
    }


def build_military_affordances(
    world: dict,
    debug: dict,
    observed: dict,
    alias_map: dict,
) -> dict[str, Any]:
    """Build army-level action affordances for court-commandable forces."""

    del debug, observed
    commandable_armies: list[dict[str, Any]] = []
    blocked_armies: list[dict[str, Any]] = []
    for army_id, army in sorted(world.get("armies", {}).items()):
        if not isinstance(army, dict):
            continue
        if _is_commandable_army(world, army):
            commandable_armies.append(_military_army_row(world, alias_map, str(army_id), army))
        else:
            blocked_armies.append(
                {
                    "army_alias": _army_alias(alias_map, str(army_id)),
                    "status": str(army.get("status", "unknown")),
                    "allowed_actions": [],
                    "blocked_reason": _army_blocked_reason(world, army),
                }
            )
    return {
        "commandable_armies": commandable_armies,
        "blocked_armies": blocked_armies[:MAX_BLOCKED_ARMIES],
        "rules": [
            "military actions must choose army_alias from commandable_armies",
            "march target must come from reachable_march_targets for that army",
            "attack target must come from attack_targets for that army",
            "do not infer military targets from the full army table",
        ],
    }


def _safe_person_role(character: dict[str, Any]) -> str:
    if character.get("authority_scope"):
        return "local_official"
    if character.get("location"):
        return "court_actor"
    return "known_actor"


def _person_visible(character_id: str, character: dict[str, Any]) -> bool:
    if character.get("status") != "active":
        return False
    if character_id == "chongzhen":
        return True
    if character.get("authority_scope"):
        return True
    if character.get("office_type"):
        return True
    return str(character.get("faction", "")) in {"ming", "court"}


def build_person_affordances(
    world: dict,
    debug: dict,
    observed: dict,
    alias_map: dict,
) -> dict[str, Any]:
    """Build context-only person affordances. Person actions stay disabled."""

    del debug, observed
    persons: list[dict[str, Any]] = []
    for character_id, character in sorted(world.get("characters", {}).items()):
        if not isinstance(character, dict) or not _person_visible(str(character_id), character):
            continue
        location = str(character.get("location", ""))
        scope = character.get("authority_scope", ())
        scope_aliases = (
            [_region_alias(alias_map, str(region_id)) for region_id in scope]
            if isinstance(scope, (list, tuple, set))
            else []
        )
        reachable = location in world.get("regions", {}) and controller_camp(world, location) == "ming_camp"
        persons.append(
            {
                "person_alias": _character_alias(alias_map, str(character_id)),
                "office_or_role": _safe_person_role(character),
                "location_alias": _region_alias(alias_map, location) if location else "unknown",
                "authority_scope_aliases": scope_aliases,
                "loyalty_band": _band_value(_number(character, "loyalty"), low=35, high=70),
                "ability_band": _band_value(_number(character, "ability"), low=35, high=70),
                "reachable": bool(reachable),
                "allowed_person_actions": [],
                "future_disabled_actions": list(FUTURE_DISABLED_PERSON_ACTIONS),
                "blocked_reason": "person_actions_disabled_in_this_pr",
            }
        )
        if len(persons) >= MAX_CONTEXT_ONLY_PERSONS:
            break
    return {
        "office_person_context": build_office_person_context(world, alias_map),
        "personnel_recommendations": build_libu_personnel_recommendations(world, alias_map),
        "context_only_persons": persons,
        "rules": [
            "person affordances are context only in this version",
            "do not output person actions",
            "appoint/dismiss/recall/transfer/supervise/eunuch are future-disabled",
            "assign_army_officer is future-disabled",
            "personnel recommendations are trace-only context and do not enable actions",
        ],
    }


def build_decision_affordances(world: dict, debug: dict, observed: dict, alias_map: dict) -> dict[str, Any]:
    """Build all dynamic decision affordance surfaces."""

    return {
        "administrative_affordances": build_administrative_affordances(world, debug, observed, alias_map),
        "military_affordances": build_military_affordances(world, debug, observed, alias_map),
        "person_affordances": build_person_affordances(world, debug, observed, alias_map),
        "court_issue_context": build_court_issue_context(world, alias_map),
    }


def decision_visible_affordances(affordances: dict[str, Any]) -> dict[str, Any]:
    """Strip blocked target aliases before sending affordances to a model.

    Allowed rows need aliases because the model must choose from them. Blocked
    rows are useful diagnostics, but exposing blocked aliases invites invalid
    target selection, so the decision prompt receives only abstract reasons.
    """

    admin = dict(affordances.get("administrative_affordances", {}))
    military = dict(affordances.get("military_affordances", {}))
    persons = dict(affordances.get("person_affordances", {}))
    court_issue_context = dict(affordances.get("court_issue_context", {}))
    # This complete list exists only so the point-and-click Player adapter can
    # retain exhausted rows across temporary loss of control.  Decision prompts
    # continue to receive only selectable aliases plus abstract blocked reasons.
    admin.pop("transport_source_regions", None)
    admin["blocked_regions"] = [
        {
            "control_status": row.get("control_status", "unknown"),
            "allowed_actions": [],
            "blocked_reason": row.get("blocked_reason", "blocked"),
        }
        for row in admin.get("blocked_regions", [])
        if isinstance(row, dict)
    ]
    military["blocked_armies"] = [
        {
            "status": row.get("status", "unknown"),
            "allowed_actions": [],
            "blocked_reason": row.get("blocked_reason", "blocked"),
        }
        for row in military.get("blocked_armies", [])
        if isinstance(row, dict)
    ]
    return {
        "administrative_affordances": admin,
        "military_affordances": military,
        "person_affordances": persons,
        "court_issue_context": court_issue_context,
    }


__all__ = [
    "ADMINISTRATIVE_ACTIONS",
    "FUTURE_DISABLED_PERSON_ACTIONS",
    "MILITARY_ACTIONS",
    "build_administrative_affordances",
    "build_decision_affordances",
    "build_military_affordances",
    "build_person_affordances",
    "decision_visible_affordances",
]
