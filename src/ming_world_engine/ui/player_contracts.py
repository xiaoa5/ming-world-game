"""Versioned, allowlisted contracts for the independent Player App.

Nothing in this module returns a raw world or debug snapshot.  Every public
object is assembled field by field, uses stable ordering, and contains only
plain finite JSON values.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict, is_dataclass
import math
from typing import Any, TYPE_CHECKING

from ming_world_engine.config.profiles import PROFILE_SPECS, get_profile
from ming_world_engine.delegation import (
    DELEGATION_STATE_KEY,
    validate_delegation_state,
)
from ming_world_engine.domain import are_hostile_camps
from ming_world_engine.rules.delegated_command import (
    DELEGATED_COMMAND_ACTIVE,
    DelegatedCommandActiveError,
)
from ming_world_engine.rules.presence import camp_id_for_power
from ming_world_engine.rules.time import month_index_to_year_month
from ming_world_engine.rules.transport import transport_cut_source_view
from ming_world_engine.simulation.experiment_packs import (
    get_experiment_pack,
    list_experiment_packs,
)
from ming_world_engine.tactical import campaign_view
from ming_world_engine.ui.fog_filter import apply_fog
from ming_world_engine.ui.formation_map import icon_id_for_region
from ming_world_engine.ui.html_bridge import build_jisi_board_state, campaign_choice_label
from ming_world_engine.ui.map_layout import REGION_POS, REGION_SHORT_LABELS

from ming_world_engine.player.actions import (
    build_action_registry_v1,
    build_dynamic_actions_v1,
    build_liaodong_queue_effect_forecasts,
)
from ming_world_engine.player.chapters import (
    CHAPTER_SPECS,
    build_chapter_summary_v1,
    get_chapter_spec,
)

if TYPE_CHECKING:
    from ming_world_engine.player.application import PlayerCampaignResult, PlayerMonthResult
    from ming_world_engine.player.session import PlayerSession


PLAYER_BOOTSTRAP_SCHEMA = {"name": "mwe.player_bootstrap", "version": 1}
PLAYER_SNAPSHOT_SCHEMA = {"name": "mwe.player_snapshot", "version": 1}
PLAYER_STATE_SCHEMA = {"name": "mwe.player_state", "version": 1}
DEFAULT_PLAYER_PROFILE_ID = "ming_demo_playable_v1"
DEFAULT_PLAYER_SCENARIO_ID = "balanced_base"

_STATE_TOP_LEVEL_KEYS = frozenset(
    {
        "schema",
        "revision",
        "run",
        "calendar",
        "resources",
        "alerts",
        "map",
        "commands",
        "queue",
        "receipt",
        "campaign",
        "history",
        "chapter",
        "outcome",
        "feedback",
        "capabilities",
    }
)
_CRISIS_CODES = {
    "辽饷": "liao_pressure",
    "辽饷危殆": "liao_pressure",
    "府库": "treasury_low",
    "府库将罄": "treasury_low",
    "流寇": "rebel_rising",
    "流寇蜂起": "rebel_rising",
}
_CAPABILITY_ORDER = (
    "queue_add_action",
    "queue_remove",
    "queue_move",
    "queue_clear",
    "execute_month",
    "campaign_choice",
    "new_game",
)

_DELEGATION_GOVERNANCE_SURFACE = "delegation"
_REGIONAL_DIRECT_CONTROL_FORMATIONS = {"辽东/关宁": "guanning_army"}
_LIAODONG_ACCOUNTING_RELATIONSHIP = "linked_non_additive_views"


def _direct_control_block_fields(
    formation_id: str,
    active_formations: frozenset[str],
) -> dict[str, Any]:
    """Return public UI guidance for one backend-blocked direct-control target."""

    if formation_id not in active_formations:
        return {}
    return {
        "enabled": False,
        "blocked_code": DELEGATED_COMMAND_ACTIVE,
        "blocked_message": str(DelegatedCommandActiveError(formation_id)),
        "governance_surface": _DELEGATION_GOVERNANCE_SURFACE,
    }


def _active_direct_control_formations(world: Mapping[str, Any]) -> frozenset[str]:
    """Validate delegation once and return its active formation assignments."""

    raw = world.get(DELEGATION_STATE_KEY)
    if raw is None:
        return frozenset()
    state = validate_delegation_state(raw)
    assignments = state["command_assignments"]
    return frozenset(
        str(row["formation_id"])
        for row in assignments.values()
        if isinstance(row, Mapping) and row.get("status") == "active"
    )


def _project_map_direct_control_blocks(
    armies: list[dict[str, Any]],
    active_formations: frozenset[str],
) -> None:
    """Apply public direct-control truth after player-fog projection."""

    for army in armies:
        formation_id = str(army.get("id", ""))
        block = _direct_control_block_fields(formation_id, active_formations)
        if not block:
            continue
        army["commandable"] = False
        army.update(block)


def _project_direct_control_blocks(
    commands: list[dict[str, Any]],
    active_formations: frozenset[str],
) -> list[dict[str, Any]]:
    """Annotate dynamic choices without asking the browser to infer authority."""

    for action in commands:
        for army in action.get("armies", ()):
            if not isinstance(army, dict):
                continue
            army.update(
                _direct_control_block_fields(
                    str(army.get("army_id", "")), active_formations
                )
            )
        if action.get("action_id") != "recruit":
            continue
        for region in action.get("regions", ()):
            if not isinstance(region, dict):
                continue
            formation_id = _REGIONAL_DIRECT_CONTROL_FORMATIONS.get(
                str(region.get("region_id", ""))
            )
            if formation_id is not None:
                region.update(
                    _direct_control_block_fields(formation_id, active_formations)
                )
    return commands


def _json_safe(value: Any) -> Any:
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("player contract contains a non-finite number")
        return value
    if is_dataclass(value):
        return _json_safe(asdict(value))
    if isinstance(value, Mapping):
        result: dict[str, Any] = {}
        for key, item in value.items():
            if not isinstance(key, str):
                raise TypeError("player contract mapping keys must be strings")
            result[key] = _json_safe(item)
        return result
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    raise TypeError(f"player contract contains unsupported value: {type(value).__name__}")


def _public_account_amount(value: Any) -> float | None:
    """Copy a finite non-negative account amount without a zero fallback."""

    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    amount = float(value)
    if not math.isfinite(amount) or amount < 0.0:
        return None
    return round(amount, 3)


def _project_liaodong_debt_view(observed: Mapping[str, Any]) -> dict[str, Any]:
    """Copy the sanctioned observed account view for both Player modes."""

    seen_liao = observed.get("liao")
    seen_liao = seen_liao if isinstance(seen_liao, Mapping) else {}
    central = seen_liao.get("central_dushi_budget_claim")
    central = central if isinstance(central, Mapping) else {}
    frontier = _public_account_amount(
        seen_liao.get("frontier_army_operational_arrears")
    )
    return {
        "accounting_relationship": _LIAODONG_ACCOUNTING_RELATIONSHIP,
        "central_dushi_budget_claim": {
            "monthly_due": _public_account_amount(central.get("monthly_due")),
            "actual_paid": _public_account_amount(central.get("actual_paid")),
            "arrears": _public_account_amount(central.get("arrears")),
        },
        "frontier_army_operational_arrears": frontier,
        # One-cycle compatibility alias; never a third/additive account.
        "arrears": frontier,
    }


def _date_label(month: int) -> str:
    year, period = month_index_to_year_month(month)
    era = "天启七年" if year <= 1627 else f"崇祯{year - 1627}年"
    return f"{era} · {year}-{period:02d}"


def _relation_to_player(world: Mapping[str, Any], power_id: Any) -> str:
    player_camp = camp_id_for_power(world, "ming")
    army_camp = camp_id_for_power(world, str(power_id or ""))
    if player_camp and army_camp == player_camp:
        return "friendly"
    if are_hostile_camps(player_camp, army_camp):
        return "hostile"
    return "neutral"


def _project_region_rows(
    world: Mapping[str, Any],
    debug: Mapping[str, Any],
    observed: Mapping[str, Any],
    *,
    mode: str,
) -> list[dict[str, Any]]:
    truth_regions = debug.get("regions", {})
    truth_meta = debug.get("regions_meta", {})
    observed_regions = observed.get("regions", {})
    observed_meta = observed.get("regions_meta", {})
    all_ids = sorted(
        {
            *(
                str(key)
                for key in truth_regions
                if isinstance(truth_regions, Mapping)
            ),
            *(
                str(key)
                for key in truth_meta
                if isinstance(truth_meta, Mapping)
            ),
        }
    )
    internal: dict[str, dict[str, Any]] = {}
    for region_id in all_ids:
        truth = truth_regions.get(region_id, {}) if isinstance(truth_regions, Mapping) else {}
        meta = truth_meta.get(region_id, {}) if isinstance(truth_meta, Mapping) else {}
        seen = observed_regions.get(region_id, {}) if isinstance(observed_regions, Mapping) else {}
        seen_meta = observed_meta.get(region_id, {}) if isinstance(observed_meta, Mapping) else {}
        source = seen if mode == "player_fog" else truth
        meta_source = seen_meta if mode == "player_fog" else meta
        internal[region_id] = {
            "id": region_id,
            "label": REGION_SHORT_LABELS.get(region_id, region_id),
            "owner_id": str(meta.get("owner_id", "")),
            "controller_id": str(meta_source.get("controller_id", meta.get("controller_id", ""))),
            "mode": str(meta_source.get("mode", meta.get("mode", ""))),
            "neighbors": sorted(str(value) for value in meta_source.get("neighbors", ())),
            "unrest_band": str(source.get("unrest_band", "—")),
            "rebel_band": str(source.get("rebel_band", "—")),
            "misery_band": str(source.get("misery_band", "—")),
            "devastation_band": str(source.get("devastation_band", "—")),
            "garrison_manpower": meta.get("garrison_manpower", 0.0),
        }
    filtered = (
        apply_fog({"regions_meta": internal, "armies": {}})["regions_meta"]
        if mode == "player_fog"
        else internal
    )
    rows: list[dict[str, Any]] = []
    for region_id in all_ids:
        row = filtered[region_id]
        projected = {
            "id": row["id"],
            "label": row["label"],
            "controller_id": row["controller_id"],
            "mode": row["mode"],
            "neighbors": list(row["neighbors"]),
            "unrest_band": row["unrest_band"],
            "rebel_band": row["rebel_band"],
            "misery_band": row["misery_band"],
            "devastation_band": row["devastation_band"],
            "garrison_manpower": row["garrison_manpower"],
        }
        provinces = world.get("provinces")
        canonical_regions = world.get("regions")
        canonical = (
            canonical_regions.get(region_id, {})
            if isinstance(canonical_regions, Mapping)
            else {}
        )
        if (
            isinstance(provinces, Mapping)
            and region_id in provinces
            and isinstance(canonical, Mapping)
            and canonical.get("owner_id") == "ming"
        ):
            transport = transport_cut_source_view(world, region_id)
            projected.update(
                {
                    "transport_cut_status": transport["status"],
                    "transport_cut_remaining_uses": transport["remaining_uses"],
                    "transport_cut_remaining_savings": transport[
                        "remaining_savings"
                    ],
                    "transport_cut_irreversible": transport["irreversible"],
                    "transport_cut_message": transport["message"],
                }
            )
        rows.append(projected)
    return rows


def _project_army_rows(
    world: Mapping[str, Any],
    debug: Mapping[str, Any],
    *,
    mode: str,
) -> list[dict[str, Any]]:
    truth_armies = debug.get("armies", {})
    canonical_armies = world.get("armies", {})
    internal: dict[str, dict[str, Any]] = {}
    if not isinstance(truth_armies, Mapping):
        return []
    for army_id in sorted(str(value) for value in truth_armies):
        army = truth_armies.get(army_id)
        if not isinstance(army, Mapping) or army.get("status") not in {"active", "routed"}:
            continue
        canonical = (
            canonical_armies.get(army_id, {}) if isinstance(canonical_armies, Mapping) else {}
        )
        power_id = str(army.get("power_id", ""))
        relation = _relation_to_player(world, power_id)
        internal[army_id] = {
            "id": army_id,
            "name": str(army.get("name", army_id)),
            "power_id": power_id,
            "relation_to_player": relation,
            "commandable": bool(
                relation == "friendly"
                and isinstance(canonical, Mapping)
                and canonical.get("status") == "active"
                and army.get("status") == "active"
            ),
            "location": str(army.get("location", "")),
            "status": str(army.get("status", "")),
            "manpower": army.get("manpower", 0.0),
            "morale": army.get("morale", 0.0),
            "supply": army.get("supply", 0.0),
            "training": army.get("training", 0.0),
            "equipment": army.get("equipment", 0.0),
        }
    filtered = (
        apply_fog({"regions_meta": {}, "armies": internal})["armies"]
        if mode == "player_fog"
        else internal
    )
    return [dict(filtered[army_id]) for army_id in sorted(filtered)]


def _public_events(debug: Mapping[str, Any]) -> list[dict[str, Any]]:
    events = debug.get("events", {})
    raw_rows = events.get("log_tail", ()) if isinstance(events, Mapping) else ()
    rows: list[dict[str, Any]] = []
    for raw in raw_rows:
        if not isinstance(raw, Mapping) or not raw.get("visible", True):
            continue
        rows.append(
            {
                "event_id": str(raw.get("event_id", "")),
                "title": str(raw.get("title", "")),
                "kind": str(raw.get("kind", "")),
                "month": int(raw.get("month", 0) or 0),
                "summary": str(raw.get("summary", "")),
            }
        )
    return sorted(rows, key=lambda row: (row["month"], row["event_id"]))


def _public_campaign_history(world: Mapping[str, Any]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    history = world.get("campaign_log")
    for raw in history if isinstance(history, list) else ():
        if not isinstance(raw, Mapping):
            continue
        battles = []
        for battle in raw.get("battle_outcomes", ()):
            if isinstance(battle, Mapping):
                battles.append(
                    {
                        "outcome": str(battle.get("outcome", "")),
                        "summary": str(battle.get("summary", "")),
                    }
                )
        rows.append(
            {
                "campaign_id": str(raw.get("campaign_id", "")),
                "title": str(raw.get("title", "")),
                "started_month": int(raw.get("started_month", 0) or 0),
                "resolved_month": int(raw.get("resolved_month", 0) or 0),
                "status": str(raw.get("result_status", raw.get("terminal_status", "resolved"))),
                "battle_outcomes": battles,
            }
        )
    return rows[-20:]


def _fog_chapter_summary(
    summary: Mapping[str, Any],
    *,
    observed: Mapping[str, Any],
    regions: list[dict[str, Any]],
    armies: list[dict[str, Any]],
) -> dict[str, Any]:
    """Filter the chapter readout through the same public fog surface."""

    seen_liao = observed.get("liao", {})
    if not isinstance(seen_liao, Mapping):
        seen_liao = {}
    debt = _project_liaodong_debt_view(observed)
    central_arrears = debt["central_dushi_budget_claim"]["arrears"]
    houjin_occupied = sum(
        1 for row in regions if row.get("controller_id") == "houjin"
    )
    ming_manpower = round(
        sum(
            float(row.get("manpower", 0.0) or 0.0)
            for row in armies
            if row.get("relation_to_player") == "friendly"
            and isinstance(row.get("manpower"), (int, float))
            and not isinstance(row.get("manpower"), bool)
        ),
        1,
    )
    filtered = dict(summary)
    filtered.update(
        {
            "treasury": int(observed.get("treasury", 0) or 0),
            "liao_pressure": str(seen_liao.get("warning_band", "未明")),
            "dushi_arrears": central_arrears,
            "accounting_relationship": debt["accounting_relationship"],
            "central_dushi_budget_claim": debt["central_dushi_budget_claim"],
            "frontier_army_operational_arrears": debt[
                "frontier_army_operational_arrears"
            ],
            "zonglu_arrears": "未明",
            "rebel_peak": "未明",
            "houjin_occupied": houjin_occupied,
            "ming_manpower": ming_manpower,
            "frontier_mutiny": bool(seen_liao.get("mutiny", False)),
        }
    )
    game_over = filtered.get("game_over")
    if isinstance(game_over, Mapping):
        public_game_over = dict(game_over)
        for field in ("treasury", "houjin_occupied", "ming_manpower", "frontier_mutiny"):
            public_game_over[field] = filtered[field]
        public_game_over["dushi_arrears"] = central_arrears
        for field in ("zonglu_arrears", "rebel_peak"):
            public_game_over[field] = "未明"
        filtered["game_over"] = public_game_over
    return filtered


def build_player_snapshot_v1(
    world: Mapping[str, Any],
    *,
    debug: Mapping[str, Any],
    observed: Mapping[str, Any],
    mode: str = "player_truth",
    chapter_id: str = "chongzhen_first_36m_v0",
) -> dict[str, Any]:
    """Build an explicit player projection; never subtract from debug truth."""

    if mode not in {"player_truth", "player_fog"}:
        raise ValueError(f"unknown player snapshot mode: {mode!r}")
    month = int(world.get("month", 0) or 0)
    truth_liao = debug.get("liao", {})
    seen_liao = observed.get("liao", {})
    truth_consensus = debug.get("consensus", {})
    seen_consensus = observed.get("consensus", {})
    debt = _project_liaodong_debt_view(observed)
    if mode == "player_fog":
        treasury: int | float = int(observed.get("treasury", 0) or 0)
        liao = {
            "pressure": str(seen_liao.get("warning_band", "未明")),
            "mutiny": bool(seen_liao.get("mutiny", False)),
            **debt,
        }
        consensus = {
            "orthodoxy": str(seen_consensus.get("orthodoxy_band", "未明")),
            "reform": str(seen_consensus.get("reform_band", "未明")),
            "eunuch_tolerance": str(seen_consensus.get("eunuch_tolerance_band", "未明")),
        }
        crises = [str(value) for value in seen_consensus.get("observed_crisis_windows", ())]
    else:
        treasury = float(debug.get("treasury", 0.0) or 0.0)
        liao = {
            "pressure": float(truth_liao.get("pressure", 0.0) or 0.0),
            "mutiny": bool(truth_liao.get("mutiny", False)),
            **debt,
        }
        consensus = {
            "orthodoxy": float(truth_consensus.get("orthodoxy", 0.0) or 0.0),
            "reform": float(truth_consensus.get("reform", 0.0) or 0.0),
            "eunuch_tolerance": float(truth_consensus.get("eunuch_tolerance", 0.0) or 0.0),
        }
        crises = [str(value) for value in debug.get("crisis_windows", ())]
    issue_rows = observed.get("issues", {})
    active_issues = (
        [str(value) for value in issue_rows.get("active", ())]
        if isinstance(issue_rows, Mapping)
        else []
    )
    regions = _project_region_rows(world, debug, observed, mode=mode)
    armies = _project_army_rows(world, debug, mode=mode)
    chapter = build_chapter_summary_v1(dict(world), chapter_id=chapter_id)
    if mode == "player_fog":
        chapter = _fog_chapter_summary(
            chapter,
            observed=observed,
            regions=regions,
            armies=armies,
        )
    snapshot = {
        "schema": dict(PLAYER_SNAPSHOT_SCHEMA),
        "mode": mode,
        "month": month,
        "date_label": _date_label(month),
        "treasury": treasury,
        "liao": liao,
        "consensus": consensus,
        "regions": regions,
        "armies": armies,
        "crises": sorted(crises),
        "active_issue_titles": sorted(active_issues),
        "public_events": _public_events(debug),
        "public_campaigns": _public_campaign_history(world),
        "chapter": chapter,
    }
    return _json_safe(snapshot)


def build_player_bootstrap_v1() -> dict[str, Any]:
    """Build static app registries; the default is local to Player App only."""

    profiles = [
        {
            "id": profile.id,
            "version": profile.version,
            "label": profile.label,
            "description": profile.description,
            "status": profile.status,
        }
        for profile in PROFILE_SPECS
    ]
    scenarios = [
        {
            "id": pack.id,
            "label": pack.label,
            "description": pack.description,
            "notes": list(pack.notes),
        }
        for pack in list_experiment_packs()
    ]
    chapters = [
        {
            "id": spec.id,
            "version": spec.version,
            "title": spec.title,
            "subtitle": spec.subtitle,
            "target_month": spec.target_month,
            "goal_text": list(spec.goal_text),
        }
        for spec in CHAPTER_SPECS.values()
    ]
    return _json_safe(
        {
            "schema": dict(PLAYER_BOOTSTRAP_SCHEMA),
            "profiles": profiles,
            "scenarios": scenarios,
            "default_profile_id": DEFAULT_PLAYER_PROFILE_ID,
            "default_scenario_id": DEFAULT_PLAYER_SCENARIO_ID,
            "chapters": chapters,
            "action_registry": build_action_registry_v1(),
        }
    )


def _safe_event_row(value: Any) -> dict[str, Any]:
    if isinstance(value, Mapping):
        raw = value
    else:
        raw = {
            "event_id": getattr(value, "event_id", ""),
            "title": getattr(value, "title", ""),
            "kind": getattr(value, "kind", ""),
            "month": getattr(value, "month", 0),
            "summary": getattr(value, "summary", ""),
            "visible": getattr(value, "visible", True),
        }
    if not raw.get("visible", True):
        return {}
    return {
        "event_id": str(raw.get("event_id", "")),
        "title": str(raw.get("title", "")),
        "kind": str(raw.get("kind", "")),
        "month": int(raw.get("month", 0) or 0),
        "summary": str(raw.get("summary", "")),
    }


def _public_edict(value: Any) -> dict[str, Any]:
    raw = value if isinstance(value, Mapping) else {}
    return {
        "id": str(raw.get("id", "")),
        "title": str(raw.get("title", "")),
        "command": str(raw.get("command", "")),
        "source": str(raw.get("source", "")),
        "issued_month": int(raw.get("issued_month", 0) or 0),
        "executed_month": int(raw.get("executed_month", 0) or 0),
    }


def _public_message(value: Any) -> dict[str, Any]:
    raw = value if isinstance(value, Mapping) else {}
    return {
        "id": str(raw.get("id", "")),
        "kind": str(raw.get("kind", "")),
        "source": str(raw.get("source", raw.get("sender", ""))),
        "recipient": str(raw.get("recipient", "")),
        "subject": str(raw.get("subject", raw.get("title", ""))),
        "delivered_month": int(raw.get("delivered_month", 0) or 0),
    }


def _month_receipt(result: PlayerMonthResult | None) -> dict[str, Any] | None:
    if result is None:
        return None
    error = (
        {"code": result.error.code, "message": result.error.message}
        if result.error is not None
        else None
    )
    receipt = {
        "execution_month": result.execution_month,
        "commands_submitted": list(result.commands_submitted),
        "confirmations": list(result.confirmations),
        "fired_cards": list(result.fired_cards),
        "fired_events": [
            row for value in result.fired_events if (row := _safe_event_row(value))
        ],
        "spent": float(result.spent),
        "executed_edicts": [_public_edict(value) for value in result.executed_edicts],
        "delivered_messages": [_public_message(value) for value in result.delivered_messages],
        "month_after": result.month_after,
        "active_campaign": result.active_campaign,
        "error": error,
    }
    if result.transport_cut_receipts:
        receipt["transport_cuts"] = [
            {
                "transaction_id": str(row["transaction_id"]),
                "region": str(row["region"]),
                "month": int(row["month"]),
                "status": str(row["status"]),
                "reason_code": str(row["reason_code"]),
                "source_before": dict(row["source_before"]),
                "source_consumed": bool(row["source_consumed"]),
                "source_after": dict(row["source_after"]),
                "treasury_before": float(row["treasury_before"]),
                "treasury_gain": float(row["treasury_gain"]),
                "treasury_after": float(row["treasury_after"]),
                "misery_before": float(row["misery_before"]),
                "misery_delta": float(row["misery_delta"]),
                "misery_after": float(row["misery_after"]),
                "unrest_before": float(row["unrest_before"]),
                "unrest_delta": float(row["unrest_delta"]),
                "unrest_after": float(row["unrest_after"]),
                "factor": float(row["factor"]),
                # The internal receipt keeps its exact storage locator for
                # replay audit.  Player V1 exposes only safe typed provenance,
                # never a raw-world path.
                "provenance": {
                    "kind": "regional_transport_source_consumption",
                    "record_version": 1,
                },
            }
            for row in result.transport_cut_receipts
        ]
    return receipt


def _campaign_receipt(result: PlayerCampaignResult | None) -> dict[str, Any] | None:
    if result is None:
        return None
    step = result.step_result
    battle = step.get("battle")
    battle_public = None
    if isinstance(battle, Mapping):
        battle_public = {
            "outcome": str(battle.get("outcome", "")),
            "summary": str(battle.get("summary", "")),
        }
    error = (
        {"code": result.error.code, "message": result.error.message}
        if result.error is not None
        else None
    )
    return {
        "choice_id": result.choice_id,
        "choice_label": campaign_choice_label(result.choice_id),
        "execution_month": result.execution_month,
        "month_after": result.month_after,
        "status": str(step.get("status", "")),
        "resolved": bool(step.get("resolved", False)),
        "active_campaign": result.active_campaign,
        "battle": battle_public,
        "error": error,
    }


def _active_campaign_public(world: Mapping[str, Any]) -> dict[str, Any] | None:
    if not campaign_view(dict(world)):
        return None
    board = build_jisi_board_state(world)
    options = []
    for option in board.get("options", ()):
        if not isinstance(option, Mapping):
            continue
        receipt = []
        for row in option.get("receipt", ()):
            if isinstance(row, (list, tuple)) and len(row) >= 2:
                receipt.append({"subject": str(row[0]), "effect": str(row[1])})
        options.append(
            {
                "id": str(option.get("id", "")),
                "label": str(option.get("label", "")),
                "summary": str(option.get("summary", "")),
                "historical": bool(option.get("historical", False)),
                "battle": bool(option.get("battle", False)),
                "receipt": receipt,
            }
        )
    return {
        "campaign_id": str(board.get("campaign_id", "")),
        "title": str(board.get("title", "")),
        "month": int(board.get("month", 0) or 0),
        "month_end": int(board.get("month_end", 0) or 0),
        "day": int(board.get("day", 0) or 0),
        "total_days": int(board.get("total_days", 0) or 0),
        "pending_kind": str(board.get("pending_kind", "")),
        "prompt": str(board.get("prompt", "")),
        "options": options,
    }


def _blockers(session: PlayerSession) -> list[dict[str, str]]:
    if session.world.get("game_over"):
        return [{"code": "game_over", "message": "完整长局已经结束。"}]
    if isinstance(session.world.get("active_campaign"), dict):
        return [{"code": "active_campaign", "message": "请先完成当前战役选择。"}]
    return []


def _capabilities(session: PlayerSession) -> dict[str, Any]:
    blockers = _blockers(session)
    campaign_active = isinstance(session.world.get("active_campaign"), dict)
    game_over = bool(session.world.get("game_over"))
    if campaign_active:
        allowed = {"campaign_choice", "new_game"}
    elif game_over:
        allowed = {"new_game"}
    else:
        allowed = {"queue_add_action", "execute_month", "new_game"}
        if session.pending_orders:
            allowed.update({"queue_remove", "queue_clear"})
        if len(session.pending_orders) > 1:
            allowed.add("queue_move")
    return {
        "event_kinds": [kind for kind in _CAPABILITY_ORDER if kind in allowed],
        "execute_month": "execute_month" in allowed,
        "campaign_choice": "campaign_choice" in allowed,
        "new_game": True,
        "blockers": blockers,
    }


def build_player_state_v1(session: PlayerSession) -> dict[str, Any]:
    """Build the only state shape intended for the formal Player App."""

    snapshot = build_player_snapshot_v1(
        session.world,
        debug=session.debug,
        observed=session.observed,
        mode=session.view_mode,
        chapter_id=session.chapter_id,
    )
    profile = get_profile(session.profile_id)
    scenario = get_experiment_pack(session.scenario_pack_id)
    chapter_spec = get_chapter_spec(session.chapter_id)
    chapter_summary = snapshot["chapter"]
    active_direct_control_formations = _active_direct_control_formations(
        session.world
    )
    _project_map_direct_control_blocks(
        snapshot["armies"],
        active_direct_control_formations,
    )
    blockers = _blockers(session)
    commands = [] if blockers else _project_direct_control_blocks(
        build_dynamic_actions_v1(
            session.world,
            session.debug,
            session.observed,
        ),
        active_direct_control_formations,
    )
    queue_items = []
    queue_forecasts = build_liaodong_queue_effect_forecasts(
        session.world,
        [str(item["canonical_command"]) for item in session.pending_orders],
    )
    for item, effect_forecast in zip(
        session.pending_orders,
        queue_forecasts,
        strict=True,
    ):
        queue_item: dict[str, Any] = {
            "queue_id": str(item["queue_id"]),
            "action_id": str(item["action_id"]),
            "label": str(item["label"]),
            "canonical_command": str(item["canonical_command"]),
            "structured_payload": {
                str(key): value
                for key, value in item["structured_payload"].items()
                if key in {"region", "army", "target", "amount"}
            },
            "validation_status": str(item["validation_status"]),
            "validation_message": str(item["validation_message"]),
            "estimated_cost": float(item["estimated_cost"]),
        }
        if effect_forecast is not None:
            queue_item["effect_forecast"] = effect_forecast
        queue_items.append(queue_item)
    alerts = [
        {
            "code": _CRISIS_CODES.get(label, "crisis"),
            "label": label,
            "severity": "warning",
        }
        for label in snapshot["crises"]
    ]
    alerts.extend(
        {"code": "active_issue", "label": title, "severity": "notice"}
        for title in snapshot["active_issue_titles"]
    )
    campaign = _active_campaign_public(session.world)
    receipt = {
        "month": _month_receipt(session.last_month_receipt),
        "campaign": _campaign_receipt(session.last_campaign_result),
    }
    if receipt == {"month": None, "campaign": None}:
        receipt = None
    state = {
        "schema": dict(PLAYER_STATE_SCHEMA),
        "revision": session.revision,
        "run": {
            "profile_id": profile.id,
            "profile_version": profile.version,
            "profile_label": profile.label,
            "scenario_id": scenario.id,
            "scenario_label": scenario.label,
            "seed": session.seed,
            "view_mode": session.view_mode,
        },
        "calendar": {
            "month": snapshot["month"],
            "date_label": snapshot["date_label"],
            "chapter_id": chapter_spec.id,
            "chapter_target_month": chapter_spec.target_month,
            "chapter_progress": min(
                1.0,
                max(0.0, snapshot["month"] / chapter_spec.target_month),
            ),
            "chapter_status": chapter_summary["status"],
        },
        "resources": {
            "treasury": snapshot["treasury"],
            "liao": snapshot["liao"],
            "consensus": snapshot["consensus"],
        },
        "alerts": alerts,
        "map": {
            "regions": snapshot["regions"],
            "armies": snapshot["armies"],
        },
        "commands": {
            "actions": commands,
            "source": "backend_dynamic_affordances",
        },
        "queue": {
            "items": queue_items,
            "estimated_total_cost": round(
                sum(float(item["estimated_cost"]) for item in queue_items),
                4,
            ),
            "blockers": blockers,
        },
        "receipt": receipt,
        "campaign": campaign,
        "history": [
            {**row, "choice_label": campaign_choice_label(str(row.get("choice_id", "")))}
            if row.get("kind") == "campaign" else row
            for row in session.recent_history
        ],
        "chapter": {
            "id": chapter_spec.id,
            "version": chapter_spec.version,
            "title": chapter_spec.title,
            "subtitle": chapter_spec.subtitle,
            "target_month": chapter_spec.target_month,
            "goal_text": list(chapter_spec.goal_text),
            "status": chapter_summary["status"],
            "summary": chapter_summary,
        },
        "outcome": (
            dict(chapter_summary["game_over"])
            if isinstance(chapter_summary.get("game_over"), Mapping)
            else None
        ),
        "feedback": dict(session.feedback) if session.feedback else None,
        "capabilities": _capabilities(session),
    }
    if frozenset(state) != _STATE_TOP_LEVEL_KEYS:
        raise AssertionError("PlayerStateV1 top-level contract drift")
    return _json_safe(state)


def player_state_v1_to_legacy_main_ui_state(state: Mapping[str, Any]) -> dict[str, Any]:
    """Adapt PlayerStateV1 to the existing temporary command-room component."""

    calendar = state.get("calendar", {})
    resources = state.get("resources", {})
    liao = resources.get("liao", {}) if isinstance(resources, Mapping) else {}
    queue = state.get("queue", {})
    map_state = state.get("map", {})
    regions = []
    for row in map_state.get("regions", ()) if isinstance(map_state, Mapping) else ():
        if not isinstance(row, Mapping):
            continue
        region_id = str(row.get("id", ""))
        x, y = REGION_POS.get(region_id, (None, None))
        regions.append(
            {
                "id": region_id,
                "label": str(row.get("label", region_id)),
                "icon_id": icon_id_for_region(region_id),
                "x": x,
                "y": y,
                "controller_id": str(row.get("controller_id", "")),
                "mode": str(row.get("mode", "")),
                "neighbors": list(row.get("neighbors", ())),
                "unrest_band": row.get("unrest_band", "—"),
                "rebel_band": row.get("rebel_band", "—"),
                "misery_band": row.get("misery_band", "—"),
                "devastation_band": row.get("devastation_band", "—"),
                "transport_cut_status": row.get("transport_cut_status"),
                "transport_cut_remaining_uses": row.get(
                    "transport_cut_remaining_uses"
                ),
                "transport_cut_remaining_savings": row.get(
                    "transport_cut_remaining_savings"
                ),
                "transport_cut_irreversible": row.get(
                    "transport_cut_irreversible"
                ),
                "transport_cut_message": row.get("transport_cut_message"),
                "badges": [],
            }
        )
    armies = [dict(row) for row in map_state.get("armies", ())] if isinstance(map_state, Mapping) else []
    campaign = state.get("campaign")
    feedback = state.get("feedback")
    liao_pressure = liao.get("pressure", 0) if isinstance(liao, Mapping) else 0
    if not isinstance(liao_pressure, (int, float)) or isinstance(liao_pressure, bool):
        liao_pressure = 0
    liao_arrears = (
        _public_account_amount(liao.get("arrears"))
        if isinstance(liao, Mapping)
        else None
    )
    return {
        "month": int(calendar.get("month", 0) or 0),
        "date_label": str(calendar.get("date_label", "")),
        "treasury": round(float(resources.get("treasury", 0.0) or 0.0)),
        "liao_pressure": round(float(liao_pressure)),
        "liao_arrears": liao_arrears,
        "crisis_count": len(state.get("alerts", ())),
        "crisis_list": [str(row.get("label", "")) for row in state.get("alerts", ())],
        "regions": regions,
        "armies": armies,
        "pending_orders": [
            str(item.get("canonical_command", ""))
            for item in queue.get("items", ())
        ] if isinstance(queue, Mapping) else [],
        "event_layer_enabled": True,
        "interactive_campaign": True,
        "view_mode": str(state.get("run", {}).get("view_mode", "player_truth")),
        "campaign": {
            "active": isinstance(campaign, Mapping),
            "pending_kind": str(campaign.get("pending_kind", "none")) if isinstance(campaign, Mapping) else "none",
            "day": int(campaign.get("day", 0) or 0) if isinstance(campaign, Mapping) else 0,
            "total_days": int(campaign.get("total_days", 0) or 0) if isinstance(campaign, Mapping) else 0,
            "prompt": str(campaign.get("prompt", "")) if isinstance(campaign, Mapping) else "",
            "options": list(campaign.get("options", ())) if isinstance(campaign, Mapping) else [],
        },
        "last_error": (
            str(feedback.get("message", ""))
            if isinstance(feedback, Mapping) and feedback.get("kind") == "error"
            else ""
        ),
    }


def player_state_v1_to_legacy_campaign_state(state: Mapping[str, Any]) -> dict[str, Any] | None:
    """Adapt the public active campaign to the existing temporary board."""

    campaign = state.get("campaign")
    if not isinstance(campaign, Mapping):
        return None
    return {
        "campaign_id": str(campaign.get("campaign_id", "")),
        "title": str(campaign.get("title", "")),
        "month": int(campaign.get("month", 0) or 0),
        "month_end": int(campaign.get("month_end", 0) or 0),
        "day": int(campaign.get("day", 0) or 0),
        "total_days": int(campaign.get("total_days", 0) or 0),
        "log": [],
        "raider_location": None,
        "options": list(campaign.get("options", ())),
        "prompt": str(campaign.get("prompt", "")),
        "pending_kind": str(campaign.get("pending_kind", "none")),
        "last_result": None,
        "show_debug": False,
    }


__all__ = [
    "DEFAULT_PLAYER_PROFILE_ID",
    "DEFAULT_PLAYER_SCENARIO_ID",
    "PLAYER_BOOTSTRAP_SCHEMA",
    "PLAYER_SNAPSHOT_SCHEMA",
    "PLAYER_STATE_SCHEMA",
    "build_player_bootstrap_v1",
    "build_player_snapshot_v1",
    "build_player_state_v1",
    "player_state_v1_to_legacy_campaign_state",
    "player_state_v1_to_legacy_main_ui_state",
]
