"""Structured truth/debug snapshots."""

from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy

from ming_world_engine.config import FEATURE_SPECS, feature_enabled
from ming_world_engine.observation import crisis_windows
from ming_world_engine.rules import EventLogEntry, event_log_entry_to_dict
from ming_world_engine.scenarios.default import PROVINCE_ORDER
from ming_world_engine.rules._shared import (
    devastation_band,
    misery_band,
    rebel_band,
    unrest_band,
)
from ming_world_engine.rules.battles import effective_combat_power
from ming_world_engine.rules.capacity import MONTHLY_CAPACITY, capacity_remaining
from ming_world_engine.rules.fanzhen import fanzhen_risk_gauge
from ming_world_engine.rules.liao_bridge import (
    current_liao_view,
    derive_liao_from_armies,
    liao_delta,
)
from ming_world_engine.rules.obligation import core_population, max_mobilization
from ming_world_engine.rules.personnel import capable_agent, seat_rows
from ming_world_engine.rules.presence import compute_region_presence, contested_camps
from ming_world_engine.rules.rebellion import _new_rebel_delta
from ming_world_engine.rules.region_control import (
    controller_camp,
    fiscal_remit_factor,
    owner_camp,
)
from ming_world_engine.rules.terminal import run_summary


_FRONTIER_FISCAL_CHANNELS = frozenset(
    {"frontier_local_retention", "frontier_likin", "frontier_subsidy"}
)


def _feature_control_snapshot(world: dict) -> tuple[dict | None, dict, dict, dict]:
    """Return detached config and three deliberately distinct feature surfaces."""

    raw_config = world.get("run_config")
    run_config = deepcopy(raw_config) if isinstance(raw_config, Mapping) else None
    raw_overrides = (
        raw_config.get("feature_overrides", {})
        if isinstance(raw_config, Mapping)
        else world.get("features", {})
    )
    overrides: dict[str, bool] = {}
    for spec in FEATURE_SPECS:
        if not isinstance(raw_overrides, Mapping) or spec.name not in raw_overrides:
            continue
        value = raw_overrides[spec.name]
        if type(value) is not bool:
            raise TypeError(f"feature override {spec.name!r} must be a bool")
        overrides[spec.name] = value
    effective = {
        spec.name: feature_enabled(world, spec.name) for spec in FEATURE_SPECS
    }
    features = {
        spec.name: {
            "enabled": effective[spec.name],
            "overridden": spec.name in overrides,
            "default_enabled": spec.default_enabled,
            "layer": spec.layer,
            "description": spec.description,
            "off_behavior": spec.off_behavior,
        }
        for spec in FEATURE_SPECS
    }
    return run_config, features, overrides, effective


def _event_causality_snapshot(world: dict) -> list[dict]:
    """Return pure Sprint 08D event why-not rows for debug consumers."""

    from ming_world_engine.rules.events import sprint08d_event_diagnostic
    from ming_world_engine.rules.historical_events import JISI_LUBIAN_EVENT
    from ming_world_engine.rules.whatif_events import TAIWAN_EXPEDITION_EVENT

    return [
        sprint08d_event_diagnostic(world, rule)
        for rule in (JISI_LUBIAN_EVENT, TAIWAN_EXPEDITION_EVENT)
    ]


def _capacity_snapshot(world: dict) -> dict[str, dict[str, dict]]:
    """Expose current caps plus raw historical usage without creating ledgers."""

    enabled = feature_enabled(world, "capacity_caps")
    powers = world.get("powers", {})
    result: dict[str, dict[str, dict]] = {}
    for power_id, caps in MONTHLY_CAPACITY.items():
        power = powers.get(power_id, {}) if isinstance(powers, Mapping) else {}
        used_block = power.get("capacity_used") if isinstance(power, Mapping) else None
        stored_month = (
            int(used_block.get("_month", -1))
            if isinstance(used_block, Mapping) and "_month" in used_block
            else None
        )
        result[power_id] = {
            kind: {
                "enabled": enabled,
                "cap": float(cap),
                "used": (
                    float(used_block.get(kind, 0.0) or 0.0)
                    if isinstance(used_block, Mapping)
                    else 0.0
                ),
                "remaining": capacity_remaining(world, power_id, kind),
                "month": stored_month,
            }
            for kind, cap in caps.items()
        }
    return result


def _obligation_ledger_ids(world: dict) -> list[str]:
    ledger_ids: set[str] = set()
    for region in world.get("regions", {}).values():
        if isinstance(region, Mapping) and "core_population" in region:
            ledger_id = str(region.get("owner_id", ""))
            if ledger_id:
                ledger_ids.add(ledger_id)
    for army in world.get("armies", {}).values():
        if not isinstance(army, Mapping) or army.get("manpower_model") != "obligation":
            continue
        ledger_id = str(army.get("ledger_id") or army.get("power_id") or "")
        if ledger_id:
            ledger_ids.add(ledger_id)
    for power_id, power in world.get("powers", {}).items():
        if isinstance(power, Mapping) and any(
            str(key).startswith("obligation_") for key in power
        ):
            ledger_ids.add(str(power_id))
    return sorted(ledger_ids)


def _obligation_snapshot(world: dict) -> dict[str, dict]:
    """Summarize only quantities strictly derivable from obligation state."""

    enabled = feature_enabled(world, "obligation_caps")
    powers = world.get("powers", {})
    armies = world.get("armies", {})
    result: dict[str, dict] = {}
    for ledger_id in _obligation_ledger_ids(world):
        active_manpower = sum(
            float(army.get("manpower", 0.0) or 0.0)
            for army in armies.values()
            if isinstance(army, Mapping)
            and army.get("manpower_model") == "obligation"
            and str(army.get("ledger_id") or army.get("power_id") or "") == ledger_id
            and army.get("status") == "active"
        )
        ledger = powers.get(ledger_id, {}) if isinstance(powers, Mapping) else {}
        population = core_population(world, ledger_id)
        mobilization_cap = max_mobilization(world, ledger_id)
        result[ledger_id] = {
            "enabled": enabled,
            "core_population": population,
            "max_mobilization": mobilization_cap,
            "active_obligation_manpower": active_manpower,
            "population_lost": (
                float(ledger.get("obligation_population_lost", 0.0) or 0.0)
                if isinstance(ledger, Mapping)
                else 0.0
            ),
            "free_replacement_remaining": (
                float(ledger.get("obligation_free_budget_remaining", 0.0) or 0.0)
                if isinstance(ledger, Mapping)
                else 0.0
            ),
            "over_cap_amount": (
                max(0.0, active_manpower - mobilization_cap)
                if mobilization_cap is not None
                else None
            ),
        }
    return result


def _frontier_fiscal_summary(world: dict) -> dict[str, dict]:
    """Summarize each frontier command's most recent named income month."""

    entries = [
        entry
        for entry in world.get("fiscal_effect_log", []) or []
        if isinstance(entry, dict) and entry.get("channel") in _FRONTIER_FISCAL_CHANNELS
    ]
    powers = world.get("powers", {})
    result: dict[str, dict] = {}
    for power_id in ("guanning", "dongjiang_command"):
        account = f"power:{power_id}"
        relevant = [
            entry
            for entry in entries
            if entry.get("account") == account or entry.get("counterparty_account") == account
        ]
        latest_month = max((int(entry.get("month", 0)) for entry in relevant), default=None)
        latest = (
            [entry for entry in relevant if int(entry.get("month", 0)) == latest_month]
            if latest_month is not None
            else []
        )
        totals = {channel: 0.0 for channel in sorted(_FRONTIER_FISCAL_CHANNELS)}
        for entry in latest:
            channel = str(entry.get("channel", ""))
            if entry.get("account") == account:
                amount = float(entry.get("delta", 0.0) or 0.0)
            else:
                amount = float(entry.get("counterparty_delta", 0.0) or 0.0)
            totals[channel] = totals.get(channel, 0.0) + amount
        power = powers.get(power_id, {})
        result[power_id] = {
            "month": latest_month,
            "treasury": float(power.get("treasury", 0.0)) if isinstance(power, dict) else 0.0,
            **{channel: round(amount, 4) for channel, amount in totals.items()},
        }
    return result


def debug_snapshot(
    world: dict,
    fired: list[str],
    fired_events: list[EventLogEntry] | None = None,
) -> dict:
    """完整 truth 快照，供 Debug UI 使用。纯读，不改任何 state。

    C1 可见性契约见 docs/r6_c1_visibility_contract.md。
    p_fire 以概率（0~0.9）给出，与 run_economy 里的点火概率同式；UI 自行决定是否乘 100 显示。
    fired_this_month 来自 run_economy 设的瞬时标记 _fired_this_month。
    """
    regions: dict[str, dict] = {}
    for name in PROVINCE_ORDER:
        province = world["provinces"][name]
        regions[name] = {
            "tax_base": province["tax_base"],
            "dark_flow": province["dark_flow"],
            "registered_base": province.get("registered_base", province["tax_base"]),
            "hidden_base": province.get("hidden_base", 0.0),
            "lost_base": province.get("lost_base", 0.0),
            "leakage_pressure": province.get("leakage_pressure", 0.0),
            "last_reserve_delta": province.get("last_reserve_delta", 0.0),
            "unrest": province["unrest"],
            "unrest_band": unrest_band(province["unrest"]),
            "misery": province["misery"],
            "misery_band": misery_band(province["misery"]),
            "rebel_power": province["rebel_power"],
            "rebel_band": rebel_band(province["rebel_power"]),
            "rebel_food": province.get("rebel_food", 0.0),
            "rebel_mobility": province.get("rebel_mobility", 1.0),
            "rebel_org": province.get("rebel_org", 0.0),
            "rebel_support": province.get("rebel_support", 0.0),
            "recruit_pool": province.get("recruit_pool", 0.0),
            "rebel_delta": dict(province.get("rebel_delta", _new_rebel_delta())),
            "devastation": province["devastation"],
            "devastation_band": devastation_band(province["devastation"]),
            "capture_bonus": province["capture_bonus"],
            "bureaucracy": province["bureaucracy"],
            "p_fire": min(0.90, (province["misery"] / 100.0) ** 1.5),
            "agent": capable_agent(world, name),
            "eunuch": bool(province.get("eunuch")),
            "fired_this_month": bool(province.get("_fired_this_month")),
            "neighbors": list(province["neighbors"]),
            "specialty": province.get("specialty", ""),
            "commercial_base": province.get("commercial_base", 0.0),
            "facilities": list(province.get("facilities", ())),
            "owner_id": province.get("owner_id", "ming"),
            "controller_id": province.get("controller_id", "ming"),
            "mode": province.get("mode", "administered"),
            "garrison_manpower": province.get("garrison_manpower", 0.0),
            "occupation_unrest_months": province.get("occupation_unrest_months", 0),
            "occupation_conversion": province.get("occupation_conversion", 0.0),
            "occupation_converting": bool(province.get("occupation_converting", False)),
        }
    officials = {
        name: {
            "character_id": official.get("character_id", ""),
            "province": official["province"],
            "loyalty": official["loyalty"],
            "role": official["role"],
        }
        for name, official in world["officials"].items()
    }
    characters = {
        character_id: dict(character)
        for character_id, character in world.get("characters", {}).items()
        if isinstance(character, dict)
    }
    timeline: list[dict] = []
    for source, entries in (
        ("event", world.get("event_log", [])),
        ("issue", world.get("issue_log", [])),
    ):
        for entry in entries:
            item = event_log_entry_to_dict(entry)
            item["source"] = source
            timeline.append(item)
    timeline.sort(key=lambda item: (item["month"], item["event_id"]))
    liao = world["liao"]
    c = world["consensus"]
    powers = world.get("powers", {})
    active_armies_by_region: dict[str, list[str]] = {}
    army_snapshots: dict[str, dict] = {}
    for army_id, army in world.get("armies", {}).items():
        if not isinstance(army, dict):
            continue
        army_data = dict(army)
        power = powers.get(army.get("power_id"), {})
        army_data["camp_id"] = power.get("camp_id", "") if isinstance(power, dict) else ""
        if army.get("status") == "active":
            location = str(army.get("location", ""))
            active_armies_by_region.setdefault(location, []).append(army_id)
            try:
                army_data["combat_power"] = round(
                    effective_combat_power(world, army_id, location, role="attacker"), 3
                )
            except (KeyError, TypeError, ValueError):
                army_data["combat_power"] = 0.0
        else:
            army_data["combat_power"] = None
        army_snapshots[army_id] = army_data

    regions_meta: dict[str, dict] = {}
    for region_id, region in world.get("regions", {}).items():
        try:
            presence = compute_region_presence(world, region_id)
            hostile = contested_camps(world, region_id)
        except (KeyError, TypeError, ValueError):
            presence = {}
            hostile = []
        regions_meta[region_id] = {
            "owner_id": region.get("owner_id"),
            "controller_id": region.get("controller_id"),
            "owner_camp": owner_camp(world, region_id),
            "controller_camp": controller_camp(world, region_id),
            "fiscal_owner_id": region.get("fiscal_owner_id"),
            "mode": region.get("mode"),
            "kind": region.get("kind"),
            "neighbors": list(region.get("neighbors", ())),
            "garrison_power_id": region.get("garrison_power_id"),
            "garrison_manpower": region.get("garrison_manpower"),
            "devastation": region.get("devastation"),
            "presence": {camp: round(value, 3) for camp, value in presence.items()},
            "presence_memory": dict(region.get("presence_memory", {})),
            "controller_candidate": region.get("controller_candidate"),
            "remit_factor": fiscal_remit_factor(world, region_id),
            "contested": bool(hostile),
            "contested_camps": list(hostile),
            "active_armies": list(active_armies_by_region.get(region_id, ())),
        }
    current_liao = current_liao_view(world)
    derived_liao = derive_liao_from_armies(world)
    fiscal_effect_log_tail = [
        dict(entry)
        for entry in list(world.get("fiscal_effect_log", []) or [])[-20:]
        if isinstance(entry, dict)
    ]
    run_config, features, feature_overrides, effective_features = (
        _feature_control_snapshot(world)
    )
    return {
        "month": world["month"],
        "treasury": world["treasury"],
        "run_config": run_config,
        "features": features,
        "feature_overrides": feature_overrides,
        "effective_features": effective_features,
        "capacity": _capacity_snapshot(world),
        "obligation": _obligation_snapshot(world),
        "gentry_flight_log": deepcopy(world.get("gentry_flight_log", [])),
        "regions": regions,
        "officials": officials,
        "characters": characters,
        "liao": current_liao,
        "liao_derived": derived_liao,
        "liao_delta": liao_delta(current_liao, derived_liao),
        "consensus": {
            "orthodoxy": c["orthodoxy"],
            "reform": c["reform"],
            "eunuch_tolerance": c["eunuch_tolerance"],
        },
        "bankruptcy_streak": world["bankruptcy_streak"],
        "last_fiscal": dict(world["last_fiscal"]),
        "fiscal_effect_log_tail": fiscal_effect_log_tail,
        "frontier_fiscal": _frontier_fiscal_summary(world),
        "campaign_log_tail": [
            deepcopy(entry)
            for entry in list(world.get("campaign_log", []) or [])[-20:]
            if isinstance(entry, dict)
        ],
        "trade_routes": [
            {
                "name": r.get("name", ""),
                "value": float(r.get("value", 0.0)),
                "通": all(
                    world.get("regions", {}).get(e, {}).get("controller_id") == "ming"
                    for e in r.get("endpoints", ())
                ),
                "endpoints": "、".join(r.get("endpoints", ())),
            }
            for r in world.get("trade_routes", [])
        ],
        "seats": seat_rows(world),
        "personnel_log_tail": list(world.get("personnel_log", []))[-12:],
        "game_over": world.get("game_over"),
        "run_summary": run_summary(world),
        "last_reserve_ledger": dict(world.get("last_reserve_ledger", {})),
        "fixed_claims": {
            claim_id: dict(claim)
            for claim_id, claim in world.get("fixed_claims", {}).items()
            if isinstance(claim, dict)
        },
        "crisis_windows": crisis_windows(world, observed=False),
        "fired_cards": list(fired),
        "events": {
            "fired_this_month": [
                event_log_entry_to_dict(entry) for entry in (fired_events or [])
            ],
            "flags": dict(world.get("event_flags", {})),
            "log_tail": [
                event_log_entry_to_dict(entry)
                for entry in world.get("event_log", [])[-10:]
            ],
            "causality_diagnostics": _event_causality_snapshot(world),
        },
        "issues": {
            "active": {
                issue_id: dict(issue)
                for issue_id, issue in world.get("active_issues", {}).items()
                if isinstance(issue, dict)
            },
            "log_tail": [
                event_log_entry_to_dict(entry)
                for entry in world.get("issue_log", [])[-10:]
            ],
        },
        "timeline": {"log_tail": timeline[-20:]},
        "armies": army_snapshots,
        "battle_log": list(world.get("battle_log", []))[-20:],
        "regions_meta": regions_meta,
        "control_log": list(world.get("control_log", []))[-20:],
        "messages": {
            "queue": list(world.get("message_queue", []))[-20:],
            "log": list(world.get("message_log", []))[-20:],
        },
        "edicts": {
            "queue": list(world.get("edict_queue", []))[-20:],
            "log": list(world.get("edict_log", []))[-20:],
        },
        "dialogue_memory": {
            "dialogue_log": list(world.get("dialogue_log", []))[-20:],
            "memory_log": list(world.get("memory_log", []))[-20:],
            "npc_memory": dict(world.get("npc_memory", {})),
        },
        "relations": {"log_tail": list(world.get("relations", []))[-20:]},
        "facts": {"log_tail": list(world.get("fact_log", []))[-20:]},
        "power_agents": {"log_tail": list(world.get("power_agent_log", []))[-20:]},
        "fanzhen_risk": fanzhen_risk_gauge(world),  # 设计债 B4：藩镇可用兵力/倒戈风险仪表(纯读)
    }
