"""Filtered context builders for local official reports.

The Debug UI owns full truth, but local officials should only receive their own
observed region slice, their own character/official state, local log tails, and
small public court bands. These helpers are pure and do not mutate world state.
"""

from __future__ import annotations

from typing import Any

from ming_world_engine.domain.regions import canonical_region_id

from .dialogue_memory import own_memory_briefing
from .proposal_prompts import ALLOWED_PROPOSAL_KINDS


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


def _tail(items: list[Any], limit: int = 5) -> list[Any]:
    return [_jsonable(item) for item in items[-limit:]]


def _treasury_band(observed_treasury: Any) -> str:
    try:
        value = float(observed_treasury)
    except (TypeError, ValueError):
        return "未知"
    if value >= 300:
        return "充裕"
    if value >= 160:
        return "尚可"
    if value >= 80:
        return "吃紧"
    return "将罄"


def _resolve_official(world_debug: dict, official_name_or_id: str) -> tuple[str | None, dict, dict | None]:
    officials = world_debug.get("officials", {})
    characters = world_debug.get("characters", {})
    if official_name_or_id in officials:
        official = officials[official_name_or_id]
        character = characters.get(official.get("character_id", ""))
        return official_name_or_id, official, character if isinstance(character, dict) else None

    for name, official in officials.items():
        character_id = official.get("character_id", "")
        character = characters.get(character_id)
        if character_id == official_name_or_id:
            return name, official, character if isinstance(character, dict) else None
        if isinstance(character, dict) and character.get("name") == official_name_or_id:
            return name, official, character

    return None, {}, None


def _hostile_controlled_meta(meta: dict[str, Any]) -> bool:
    return (
        meta.get("mode") == "controlled"
        and meta.get("owner_camp")
        and meta.get("controller_camp")
        and meta.get("owner_camp") != meta.get("controller_camp")
    )


def _report_status(
    *,
    official: dict,
    character: dict | None,
    region_id: str,
    observed_region: dict,
    meta: dict[str, Any],
) -> tuple[str, bool, list[str]]:
    limitations: list[str] = []
    can_report = True

    if not official:
        return "unknown_official", False, ["未找到该地方官"]

    if character is None:
        limitations.append("缺少 character bridge")
        can_report = False
    elif character.get("status") != "active" or character.get("faction") != "ming":
        limitations.append("官员非 active Ming 状态")
        can_report = False
    elif character.get("location") != official.get("province"):
        limitations.append("官员人物位置与经手地区不一致")
        can_report = False

    if official.get("province") != region_id:
        limitations.append("官员不在所问地区任事")
        can_report = False

    if observed_region.get("control_note") == "occupied" or _hostile_controlled_meta(meta):
        limitations.append("本地已失控，奏报多为旧闻，政令不达")
        return "occupied_stale", False, limitations

    if observed_region.get("control_note") == "contested" or meta.get("contested") or meta.get("mode") == "contested":
        limitations.append("本地交战或驿路不稳，奏报迟误")
        return "delayed_contested", can_report, limitations

    if not can_report:
        return "limited", False, limitations
    return "current", True, limitations


def _local_battle_tail(world_debug: dict, region_id: str) -> list[dict[str, Any]]:
    rows = [
        item
        for item in world_debug.get("battle_log", [])
        if isinstance(item, dict) and item.get("region_id") == region_id
    ]
    return _tail(rows, limit=5)


def _local_control_tail(world_debug: dict, region_id: str) -> list[dict[str, Any]]:
    rows = [
        item
        for item in world_debug.get("control_log", [])
        if isinstance(item, dict) and item.get("region_id") == region_id
    ]
    return _tail(rows, limit=5)


def _local_timeline_tail(world_debug: dict, region_id: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for item in world_debug.get("timeline", {}).get("log_tail", []):
        if not isinstance(item, dict) or item.get("visible", True) is False:
            continue
        if item.get("region_id") not in {None, "", region_id}:
            continue
        rows.append(
            {
                "source": item.get("source", ""),
                "event_id": item.get("event_id", ""),
                "title": item.get("title", ""),
                "kind": item.get("kind", ""),
                "month": item.get("month", ""),
                "summary": item.get("summary", ""),
            }
        )
    return _tail(rows, limit=5)


def build_local_official_context(
    world_debug: dict,
    observed: dict,
    official_name_or_id: str,
    region_id: str | None = None,
) -> dict[str, Any]:
    """Return a local-official-specific filtered context.

    The result intentionally omits full debug truth such as complete region
    internals, raw armies, raw dark_flow/tax_base, and unfiltered world state.
    """

    official_name, official, character = _resolve_official(world_debug, official_name_or_id)
    requested_region = canonical_region_id(region_id or official.get("province", ""))
    observed_region = dict(observed.get("regions", {}).get(requested_region, {}))
    meta = dict(world_debug.get("regions_meta", {}).get(requested_region, {}))
    report_status, can_report, limitations = _report_status(
        official=official,
        character=character,
        region_id=requested_region,
        observed_region=observed_region,
        meta=meta,
    )

    context = {
        "month": int(observed.get("month", world_debug.get("month", 0))),
        "input_boundary": "filtered local official context; not full debug truth",
        "official": {
            "name": official_name or official_name_or_id,
            "character_id": official.get("character_id", ""),
            "role": official.get("role", ""),
            "assigned_region": official.get("province", ""),
            "loyalty": _jsonable(official.get("loyalty")),
            "character_status": character.get("status", "") if character else "",
            "character_faction": character.get("faction", "") if character else "",
            "office": character.get("office", "") if character else "",
            "office_type": character.get("office_type", "") if character else "",
            "location": character.get("location", "") if character else "",
            "ability": _jsonable(character.get("ability")) if character else None,
            "authority_scope": _jsonable(character.get("authority_scope", ())) if character else [],
        },
        "region": {
            "id": requested_region,
            "observed": _jsonable(observed_region),
            "mode": meta.get("mode", observed_region.get("mode", "")),
            "controller_id": meta.get("controller_id", observed_region.get("controller_id", "")),
            "control_note": observed_region.get("control_note", ""),
            "report_status": report_status,
            "can_serve_as_reporter": can_report,
            "limitations": limitations,
            "active_armies_here_count": (
                len(meta.get("active_armies", ()))
                if isinstance(meta.get("active_armies"), (list, tuple))
                else 0
            ),
            "contested_camps": _jsonable(meta.get("contested_camps", [])),
        },
        "recent_local_events": _local_timeline_tail(world_debug, requested_region),
        "recent_local_battles": _local_battle_tail(world_debug, requested_region),
        "recent_local_control": _local_control_tail(world_debug, requested_region),
        # R7 L2：本人 + 本职过往记事摘要(供参考,非指令)——找不到 character_id/office
        # 就是空列表,不硬凑。
        "own_memory": own_memory_briefing(
            world_debug.get("dialogue_memory", {}).get("npc_memory", {})
            if isinstance(world_debug.get("dialogue_memory"), dict)
            else {},
            character_id=str(official.get("character_id", "")),
            office_id=str(character.get("office", "")) if character else "",
        ),
        "allowed_order_kinds": list(ALLOWED_PROPOSAL_KINDS),
        "court_public": {
            "treasury_band": _treasury_band(observed.get("treasury")),
            "liao_warning_band": observed.get("liao", {}).get("warning_band", "未知"),
            "consensus_bands": _jsonable(observed.get("consensus", {})),
        },
    }
    return _jsonable(context)


__all__ = ["build_local_official_context"]
