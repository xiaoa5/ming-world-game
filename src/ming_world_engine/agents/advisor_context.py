"""Filtered context builders for court advisors.

The Debug UI owns a full truth snapshot, but remote advisors should receive only
advisor-specific slices. These helpers are pure: they read cached snapshots and
return JSON-serializable dictionaries without mutating world state.
"""

from __future__ import annotations

from typing import Any

from .advisors import get_advisor
from .dialogue_memory import office_id_for_advisor, own_memory_briefing

FISCAL_KEYS = (
    "regional_remit",
    "central_upkeep",
    "central_admin_upkeep",
    "zonglu_due",
    "zonglu_paid",
    "zonglu_arrears",
    "dushi_due",
    "dushi_paid",
    "dushi_shortfall",
    "dushi_arrears",
    "action_spending",
    "tax_pulse_income",
    "rule_effects",
    "ending_treasury",
)


def _jsonable(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_jsonable(item) for item in value]
    if isinstance(value, float):
        return round(value, 3)
    if isinstance(value, (str, int, bool)) or value is None:
        return value
    return str(value)


def _select(data: dict[str, Any], keys: tuple[str, ...]) -> dict[str, Any]:
    return {key: _jsonable(data[key]) for key in keys if key in data}


def _tail(items: list[Any], limit: int = 6) -> list[Any]:
    return [_jsonable(item) for item in items[-limit:]]


def _dark_flow_band(value: float) -> str:
    if value >= 0.15:
        return "极高"
    if value >= 0.10:
        return "高"
    if value >= 0.06:
        return "中"
    return "低"


def _pressure_band(value: float) -> str:
    if value >= 70:
        return "极高"
    if value >= 45:
        return "高"
    if value >= 25:
        return "中"
    return "低"


def _base_context(world_debug: dict, observed: dict, advisor_id: str) -> dict[str, Any]:
    advisor = get_advisor(advisor_id)
    return {
        "month": int(observed.get("month", world_debug.get("month", 0))),
        "advisor": {"id": advisor.id, "title": advisor.title, "focus": advisor.focus},
        "input_boundary": "filtered advisor context; not full debug truth",
    }


def _visible_liao(world_debug: dict, observed: dict) -> dict[str, Any]:
    observed_liao = observed.get("liao", {})
    debug_liao = world_debug.get("liao", {})
    return {
        "observed": _jsonable(observed_liao),
        # Debt truth comes from the sanctioned observed account projection above.
        # ``cost``/``arrears`` on the debug legacy object belong to the disabled
        # pre-Dushi path and must not manufacture a zero-debt advisor signal.
        "internal_summary": _select(debug_liao, ("pressure", "mutiny")),
    }


def _fiscal_pressure(world_debug: dict, observed: dict) -> dict[str, Any]:
    return {
        "observed_treasury": observed.get("treasury", round(float(world_debug.get("treasury", 0.0)))),
        "last_fiscal": _select(world_debug.get("last_fiscal", {}), FISCAL_KEYS),
        "bankruptcy_streak": world_debug.get("bankruptcy_streak", 0),
        "liao": _visible_liao(world_debug, observed),
    }


def _hubu_high_risk_regions(world_debug: dict, observed: dict) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    regions = world_debug.get("regions", {})
    regions_meta = world_debug.get("regions_meta", {})
    observed_regions = observed.get("regions", {})
    for region_id, region in regions.items():
        meta = regions_meta.get(region_id, {})
        observed_region = observed_regions.get(region_id, {})
        misery = float(region.get("misery", 0.0))
        devastation = float(region.get("devastation", 0.0))
        unrest = float(region.get("unrest", 0.0))
        hidden = float(region.get("hidden_base", 0.0))
        remit = float(meta.get("remit_factor", 1.0))
        risk_score = misery + devastation + unrest * 0.25 + hidden * 0.03 + (1.0 - remit) * 20.0
        if risk_score < 20 and region_id not in {"辽东/关宁", "陕西", "江南/南直隶"}:
            continue
        rows.append(
            {
                "region": region_id,
                "observed_unrest": observed_region.get("observed_unrest"),
                "misery_band": observed_region.get("misery_band", _pressure_band(misery)),
                "devastation_band": observed_region.get("devastation_band", _pressure_band(devastation)),
                "rebel_band": observed_region.get("rebel_band", "未明"),
                "remit_factor": round(remit, 3),
                "fiscal_risk": _pressure_band(risk_score),
                "report_note": observed_region.get("note", ""),
            }
        )
    rows.sort(key=lambda row: {"极高": 3, "高": 2, "中": 1, "低": 0}[row["fiscal_risk"]], reverse=True)
    return rows[:8]


def _build_hubu_context(world_debug: dict, observed: dict) -> dict[str, Any]:
    context = _base_context(world_debug, observed, "hubu")
    context.update(
        {
            "treasury": {
                "observed": observed.get("treasury"),
                "debug_panel_value": round(float(world_debug.get("treasury", 0.0)), 1),
            },
            "fiscal": _select(world_debug.get("last_fiscal", {}), FISCAL_KEYS),
            "reserve": _jsonable(world_debug.get("last_reserve_ledger", {})),
            "fixed_claims": {
                "zonglu": _jsonable(world_debug.get("fixed_claims", {}).get("zonglu", {}))
            },
            "liao_payment": _visible_liao(world_debug, observed),
            "high_risk_regions": _hubu_high_risk_regions(world_debug, observed),
        }
    )
    return context


def _army_summary(army_id: str, army: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": army_id,
        "name": army.get("name", army_id),
        "power_id": army.get("power_id", ""),
        "camp_id": army.get("camp_id", ""),
        "location": army.get("location", ""),
        "commander_id": army.get("commander_id") or "",
        "status": army.get("status", ""),
        "manpower": _jsonable(army.get("manpower", 0.0)),
        "combat_power": _jsonable(army.get("combat_power")),
        "supply": _jsonable(army.get("supply", 0.0)),
        "morale": _jsonable(army.get("morale", 0.0)),
        "loyalty": _jsonable(army.get("loyalty", 0.0)),
        "arrears": _jsonable(army.get("arrears", 0.0)),
    }


def _region_military_summary(region_id: str, meta: dict[str, Any]) -> dict[str, Any]:
    return {
        "region": region_id,
        "owner_id": meta.get("owner_id"),
        "controller_id": meta.get("controller_id"),
        "mode": meta.get("mode"),
        "presence": _jsonable(meta.get("presence", {})),
        "contested": bool(meta.get("contested")),
        "contested_camps": _jsonable(meta.get("contested_camps", [])),
        "active_armies": _jsonable(meta.get("active_armies", [])),
        "devastation": _jsonable(meta.get("devastation")),
        "remit_factor": _jsonable(meta.get("remit_factor")),
    }


def _build_bingbu_context(world_debug: dict, observed: dict) -> dict[str, Any]:
    context = _base_context(world_debug, {"month": world_debug.get("month", 0)}, "bingbu")
    armies = world_debug.get("armies", {})
    regions_meta = world_debug.get("regions_meta", {})
    observed_liao = observed.get("liao", {}) if isinstance(observed.get("liao"), dict) else {}
    debug_liao = world_debug.get("liao", {}) if isinstance(world_debug.get("liao"), dict) else {}
    derived_liao = (
        world_debug.get("liao_derived", {})
        if isinstance(world_debug.get("liao_derived"), dict)
        else {}
    )
    delta_liao = (
        world_debug.get("liao_delta", {})
        if isinstance(world_debug.get("liao_delta"), dict)
        else {}
    )
    military_liao_keys = ("surge", "morale", "loyalty", "pressure", "mutiny")
    context.update(
        {
            "armies_summary": [_army_summary(army_id, army) for army_id, army in sorted(armies.items())],
            "regions_military": [
                _region_military_summary(region_id, meta)
                for region_id, meta in sorted(regions_meta.items())
                if meta.get("contested") or meta.get("active_armies") or meta.get("mode") != "administered"
            ],
            "liao": {
                "observed_accounts": _select(
                    observed_liao,
                    (
                        "accounting_relationship",
                        "central_dushi_budget_claim",
                        "frontier_army_operational_arrears",
                    ),
                ),
                # ``cost`` and ``arrears`` on the debug shadow are detached
                # legacy fields.  Keep the military signals this role already
                # receives, but source debt only from the sanctioned projection.
                "current": _select(debug_liao, military_liao_keys),
                "derived_from_armies": _select(derived_liao, military_liao_keys),
                "delta": _select(delta_liao, military_liao_keys),
            },
            "battle_log_tail": _tail(list(world_debug.get("battle_log", [])), limit=8),
            "control_log_tail": _tail(list(world_debug.get("control_log", [])), limit=8),
        }
    )
    return context


def _active_issue_rows(world_debug: dict) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for issue_id, issue in world_debug.get("issues", {}).get("active", {}).items():
        if not isinstance(issue, dict):
            continue
        rows.append(
            {
                "id": issue_id,
                "title": issue.get("title", issue_id),
                "kind": issue.get("kind", ""),
                "status": issue.get("status", "active"),
                "started_month": issue.get("started_month"),
                "last_month": issue.get("last_month"),
            }
        )
    return rows


def _recent_visible_events(world_debug: dict) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for entry in world_debug.get("timeline", {}).get("log_tail", []):
        if entry.get("visible", True) is False:
            continue
        rows.append(
            {
                "source": entry.get("source", ""),
                "event_id": entry.get("event_id", ""),
                "title": entry.get("title", ""),
                "kind": entry.get("kind", ""),
                "month": entry.get("month", ""),
                "summary": entry.get("summary", ""),
            }
        )
    return rows[-8:]


def _build_neige_context(world_debug: dict, observed: dict) -> dict[str, Any]:
    context = _base_context(world_debug, observed, "neige")
    context.update(
        {
            "consensus": {
                "internal": _jsonable(world_debug.get("consensus", {})),
                "observed_bands": _jsonable(observed.get("consensus", {})),
            },
            "active_issues": _active_issue_rows(world_debug),
            "crisis_windows": {
                "observed": _jsonable(observed.get("consensus", {}).get("observed_crisis_windows", [])),
                "internal": _jsonable(world_debug.get("crisis_windows", [])),
            },
            "recent_visible_events": _recent_visible_events(world_debug),
            "control_summary": _tail(list(world_debug.get("control_log", [])), limit=5),
            "fiscal_pressure": _fiscal_pressure(world_debug, observed),
        }
    )
    return context


def _build_silijian_context(world_debug: dict, observed: dict) -> dict[str, Any]:
    context = _base_context(world_debug, observed, "silijian")
    regions = world_debug.get("regions", {})
    observed_regions = observed.get("regions", {})
    eunuch_regions = [
        {
            "region": region_id,
            "observed_unrest": observed_regions.get(region_id, {}).get("observed_unrest"),
            "note": observed_regions.get(region_id, {}).get("note", ""),
        }
        for region_id, region in sorted(regions.items())
        if region.get("eunuch")
    ]
    dark_flow_bands = [
        {
            "region": region_id,
            "dark_flow_band": _dark_flow_band(float(region.get("dark_flow", 0.0))),
            "agent": region.get("agent", ""),
            "eunuch": bool(region.get("eunuch")),
        }
        for region_id, region in sorted(regions.items())
        if _dark_flow_band(float(region.get("dark_flow", 0.0))) in {"中", "高", "极高"} or region.get("eunuch")
    ]
    context.update(
        {
            "eunuch_tolerance": {
                "internal_value": _jsonable(world_debug.get("consensus", {}).get("eunuch_tolerance")),
                "observed_band": observed.get("consensus", {}).get("eunuch_tolerance_band"),
            },
            "eunuch_regions": eunuch_regions,
            "dark_flow_bands": dark_flow_bands,
            "crisis_windows": {
                "observed": _jsonable(observed.get("consensus", {}).get("observed_crisis_windows", [])),
                "internal": _jsonable(world_debug.get("crisis_windows", [])),
            },
            "hard_measures_reference": [
                "派太监：提高内廷经手能力，但损外廷共识",
                "封锁：压低流寇机动，围堵不足时只削弱不歼灭",
                "核账：查地方亏空与漏损",
                "非常手段只可建议，本 PR 不生成可执行旨意",
            ],
        }
    )
    return context


def build_advisor_context(world_debug: dict, observed: dict, advisor_id: str) -> dict[str, Any]:
    """Return advisor-specific filtered context.

    The result is JSON-serializable and intentionally omits full debug truth such
    as raw world, unfiltered armies, and complete per-region internals.
    """

    builders = {
        "hubu": _build_hubu_context,
        "bingbu": _build_bingbu_context,
        "neige": _build_neige_context,
        "silijian": _build_silijian_context,
    }
    if advisor_id not in builders:
        get_advisor(advisor_id)
    context = builders[advisor_id](world_debug, observed)
    # R7 L2：本人(此刻在任者) + 本职过往记事摘要(供参考,非指令)。
    office_id = office_id_for_advisor(advisor_id) or ""
    holder_id = ""
    for row in world_debug.get("seats", []):
        if isinstance(row, dict) and row.get("office_id") == office_id:
            holder_id = str(row.get("person_id", ""))
            break
    dialogue_memory = world_debug.get("dialogue_memory", {})
    npc_memory = dialogue_memory.get("npc_memory", {}) if isinstance(dialogue_memory, dict) else {}
    context["own_memory"] = own_memory_briefing(npc_memory, character_id=holder_id, office_id=office_id)
    return _jsonable(context)
