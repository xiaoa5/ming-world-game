"""Compact summaries for Auto Observer Mode."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any


@dataclass(frozen=True)
class ObserverMonthSummary:
    month_start: int
    month_end: int

    ming_ticket_attempted: bool
    ming_ticket_ok: bool
    ming_approved_count: int
    ming_issued_edict_count: int
    ming_executed_edict_count: int
    ming_validator_errors: tuple[str, ...]
    ming_validator_warnings: tuple[str, ...]

    houjin_attempted: bool
    houjin_ok: bool
    houjin_executed: bool
    houjin_intent_kind: str | None
    houjin_errors: tuple[str, ...]
    houjin_warnings: tuple[str, ...]

    treasury: float
    houjin_main_manpower: float | None
    houjin_main_location: str | None
    frontier_pressure: float | None
    rebel_peak: float
    capital_controller: str | None

    notes: tuple[str, ...] = ()
    experiment_pack_id: str | None = None
    experiment_pack_label: str | None = None
    # 刀11 terminal outcome (survived / southern_ming / fallen) once the run ends; None while ongoing.
    outcome: str | None = None
    # Per-node campaign/court decisions resolved this month (己巳之变/斩毛文龙/
    # 袁下狱…), each {campaign_id, day, choice, reasoning, llm_error,
    # fallback_to_default_history, status}. Empty on months with no campaign.
    campaign_decisions: tuple[dict[str, Any], ...] = ()


def observer_month_summary_to_dict(summary: ObserverMonthSummary | dict[str, Any]) -> dict[str, Any]:
    """Return a JSON-serializable observer summary dict."""

    data = asdict(summary) if isinstance(summary, ObserverMonthSummary) else dict(summary)
    for key, value in list(data.items()):
        if isinstance(value, tuple):
            data[key] = list(value)
    return data


def _float_or_none(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def summarize_world_metrics(world: dict[str, Any]) -> dict[str, Any]:
    """Collect core observer metrics without assuming optional state exists."""

    provinces = world.get("provinces", {})
    rebel_values = []
    if isinstance(provinces, dict):
        for province in provinces.values():
            if isinstance(province, dict):
                rebel_values.append(float(province.get("rebel_power", 0.0) or 0.0))

    regions = world.get("regions", {})
    capital_id = None
    capital = world.get("capital", {})
    if isinstance(capital, dict):
        capital_id = capital.get("ming")
    capital_region = regions.get(capital_id, {}) if isinstance(regions, dict) else {}
    if not isinstance(capital_region, dict):
        capital_region = {}

    armies = world.get("armies", {})
    houjin_main = armies.get("houjin_main", {}) if isinstance(armies, dict) else {}
    if not isinstance(houjin_main, dict):
        houjin_main = {}

    liao = world.get("liao", {})
    if not isinstance(liao, dict):
        liao = {}

    return {
        "month": int(world.get("month", 0) or 0),
        "treasury": float(world.get("treasury", 0.0) or 0.0),
        "capital_controller": capital_region.get("controller_id"),
        "rebel_peak": max(rebel_values) if rebel_values else 0.0,
        "houjin_main_manpower": _float_or_none(houjin_main.get("manpower")),
        "houjin_main_location": houjin_main.get("location"),
        "frontier_pressure": _float_or_none(liao.get("pressure")),
        "edict_queue_len": len(world.get("edict_queue", []) or []),
        "pending_orders_len": len(world.get("pending_orders", []) or []),
        "power_agent_log_len": len(world.get("power_agent_log", []) or []),
        "battle_count": len(world.get("battle_log", []) or []),
        "experiment_pack_id": (
            world.get("experiment", {}).get("pack_id") if isinstance(world.get("experiment"), dict) else None
        ),
        "experiment_pack_label": (
            world.get("experiment", {}).get("label") if isinstance(world.get("experiment"), dict) else None
        ),
    }


__all__ = [
    "ObserverMonthSummary",
    "observer_month_summary_to_dict",
    "summarize_world_metrics",
]
