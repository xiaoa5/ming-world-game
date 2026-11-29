"""Filtered context builder for Grand Secretary monthly ticketing."""

from __future__ import annotations

from typing import Any

from .dialogue_memory import own_memory_briefing

GRAND_SECRETARY_OFFICE_ID = "内阁首辅"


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


def _tail(items: list[Any], limit: int = 8) -> list[Any]:
    return list(items or [])[-limit:]


def _high_risk_regions(observed: dict[str, Any], limit: int = 8) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for region_id, region in observed.get("regions", {}).items():
        if not isinstance(region, dict):
            continue
        unrest = int(region.get("observed_unrest", 0) or 0)
        if unrest < 25 and region.get("unrest_band") in {"平静", "未明", ""}:
            continue
        rows.append(
            {
                "region_id": region_id,
                "observed_unrest": unrest,
                "unrest_band": region.get("unrest_band", ""),
                "mode": region.get("mode", ""),
                "controller_id": region.get("controller_id", ""),
                "control_note": region.get("control_note", ""),
                "reporter": region.get("reporter"),
                "note": region.get("note", ""),
            }
        )
    rows.sort(key=lambda item: int(item.get("observed_unrest", 0)), reverse=True)
    return rows[:limit]


def _fiscal_summary(debug: dict[str, Any], observed: dict[str, Any]) -> dict[str, Any]:
    last_fiscal = debug.get("last_fiscal", {}) if isinstance(debug.get("last_fiscal"), dict) else {}
    reserve = debug.get("last_reserve_ledger", {}) if isinstance(debug.get("last_reserve_ledger"), dict) else {}
    fixed = debug.get("fixed_claims", {}) if isinstance(debug.get("fixed_claims"), dict) else {}
    return {
        "treasury_observed": observed.get("treasury", debug.get("treasury", 0)),
        "fiscal_pressure": {
            "dushi_shortfall": last_fiscal.get("dushi_shortfall"),
            "zonglu_shortfall": last_fiscal.get("zonglu_shortfall", 0),
            "action_spending": last_fiscal.get("action_spending", 0),
            "ending_treasury": last_fiscal.get("ending_treasury", observed.get("treasury", 0)),
        },
        "reserve_summary": {
            "registered_base_total": reserve.get("registered_base_total", 0),
            "lost_base_total": reserve.get("lost_base_total", 0),
            "leakage_pressure_avg": reserve.get("leakage_pressure_avg", 0),
            "taxpayer_burden_index": reserve.get("taxpayer_burden_index", 0),
        },
        "fixed_claims_summary": {
            key: {
                "due": value.get("due", 0),
                "arrears": value.get("arrears", 0),
                "political_sensitivity": value.get("political_sensitivity", 0),
            }
            for key, value in fixed.items()
            if isinstance(value, dict)
        },
    }


def _message_rows(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for message in _tail(messages, 8):
        payload = message.get("payload", {}) if isinstance(message.get("payload"), dict) else {}
        rows.append(
            {
                "id": message.get("id", ""),
                "created_month": message.get("created_month", ""),
                "due_month": message.get("due_month", ""),
                "source": message.get("source", ""),
                "channel": message.get("channel", ""),
                "region_id": message.get("region_id", ""),
                "title": message.get("title", ""),
                "status": payload.get("report_status", ""),
            }
        )
    return rows


def _edict_rows(edicts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for edict in _tail(edicts, 8):
        rows.append(
            {
                "id": edict.get("id", ""),
                "issued_month": edict.get("issued_month", ""),
                "due_month": edict.get("due_month", ""),
                "executed_month": edict.get("executed_month", ""),
                "command": edict.get("command", ""),
                "target_region": edict.get("target_region", ""),
                "status": edict.get("status", ""),
                "title": edict.get("title", ""),
                "approval_path": edict.get("approval_path", ""),
            }
        )
    return rows


def _valid_ming_action_targets() -> list[str]:
    from ming_sketch import MING_ADMIN_REGION_IDS

    return list(MING_ADMIN_REGION_IDS)


def _valid_ming_army_actors(world: dict[str, Any]) -> list[dict[str, Any]]:
    from ming_world_engine.rules.presence import camp_id_for_power

    rows: list[dict[str, Any]] = []
    for army_id, army in sorted(world.get("armies", {}).items()):
        if not isinstance(army, dict):
            continue
        if army.get("status") != "active":
            continue
        if camp_id_for_power(world, army.get("power_id")) != "ming_camp":
            continue
        rows.append(
            {
                "id": army_id,
                "name": army.get("name", army_id),
                "location": army.get("location", ""),
                "status": army.get("status", ""),
                "allowed_action_kinds": ["练兵", "配械", "补给", "进军"],
            }
        )
    return rows


def build_grand_secretary_context(
    world: dict,
    debug: dict,
    observed: dict,
    *,
    pending_orders: list[str],
) -> dict:
    """Build filtered court-level context for ticketing."""

    messages = debug.get("messages", {}) if isinstance(debug.get("messages"), dict) else {}
    edicts = debug.get("edicts", {}) if isinstance(debug.get("edicts"), dict) else {}
    dialogue_memory = debug.get("dialogue_memory", {}) if isinstance(debug.get("dialogue_memory"), dict) else {}
    npc_memory = dialogue_memory.get("npc_memory", {}) if isinstance(dialogue_memory.get("npc_memory"), dict) else {}
    grand_secretary_holder_id = ""
    for row in debug.get("seats", []):
        if isinstance(row, dict) and row.get("office_id") == GRAND_SECRETARY_OFFICE_ID:
            grand_secretary_holder_id = str(row.get("person_id", ""))
            break
    issues = observed.get("issues", debug.get("issues", {}))
    events = debug.get("events", {}) if isinstance(debug.get("events"), dict) else {}
    return _jsonable(
        {
            "month": observed.get("month", world.get("month", 0)),
            "fiscal": _fiscal_summary(debug, observed),
            "liao": observed.get("liao", debug.get("liao", {})),
            "consensus_bands": observed.get("consensus", {}),
            "active_issues": issues.get("active", []) if isinstance(issues, dict) else [],
            "valid_ming_action_targets": _valid_ming_action_targets(),
            "invalid_target_examples": ["全国", "川陕", "江北各镇", "江南/浙江"],
            "valid_ming_army_actors": _valid_ming_army_actors(world),
            "recent_visible_events": _tail(events.get("log_tail", []), 8),
            "recent_battles": _tail(debug.get("battle_log", []), 6),
            "recent_control": _tail(debug.get("control_log", []), 6),
            "messages": {
                "queue": _message_rows(messages.get("queue", [])),
                "log": _message_rows(messages.get("log", [])),
            },
            "edicts": {
                "queue": _edict_rows(edicts.get("queue", [])),
                "log": _edict_rows(edicts.get("log", [])),
            },
            "already_issued_commands": [
                str(item.get("command", ""))
                for item in _tail(edicts.get("queue", []) + edicts.get("log", []), 12)
                if isinstance(item, dict) and item.get("command")
            ],
            "recent_local_reports": [
                item
                for item in _tail(dialogue_memory.get("memory_log", []), 12)
                if isinstance(item, dict) and item.get("kind") in {"local_report", "grand_secretary_ticket"}
            ],
            "recent_advisor_memory": [
                item
                for item in _tail(dialogue_memory.get("memory_log", []), 12)
                if isinstance(item, dict) and str(item.get("speaker_id", "")).startswith("advisor:")
            ],
            "recent_approved_proposals": [
                item
                for item in _tail(dialogue_memory.get("memory_log", []), 20)
                if isinstance(item, dict) and item.get("status") == "approved_to_queue"
            ],
            "pending_orders": list(pending_orders),
            "high_risk_regions": _high_risk_regions(observed),
            # R7 L2：首辅本人 + 内阁首辅一职过往记事摘要(供参考,非指令)。
            "own_memory": own_memory_briefing(
                npc_memory, character_id=grand_secretary_holder_id, office_id=GRAND_SECRETARY_OFFICE_ID
            ),
            "visibility": {
                "mode": "grand_secretary_filtered",
                "uses_full_debug_truth": False,
                "notes": "court-level filtered summaries only; raw regions and armies are omitted",
            },
        }
    )


__all__ = ["build_grand_secretary_context"]
