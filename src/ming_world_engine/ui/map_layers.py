"""Pure strategy-map layer builders for app_debug."""

from __future__ import annotations

from typing import Any

from ming_world_engine.ui.map_layout import (
    REGION_POS,
    VIEW_ADMIN,
    VIEW_LOGISTICS,
    VIEW_MILITARY,
    VIEW_POLITICAL,
)

OWNER_COLORS = {
    "ming": "#2f6f9f",
    "houjin": "#3f7f4f",
    "guanning": "#386f9d",
    "dongjiang_command": "#4d7f88",
    "rebels_shaanxi": "#9f5b2f",
    "rebels_li_zicheng": "#a33d2f",
}

CAMP_COLORS = {
    "ming_camp": "#1f5f99",
    "houjin_camp": "#8f2f24",
    "rebel_camp": "#9a5a1f",
}


def _float_value(value: object, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _presence_cell(presence: object) -> str:
    if not isinstance(presence, dict):
        return ""
    return "、".join(
        f"{camp}:{_float_value(strength):.1f}"
        for camp, strength in sorted(presence.items())
        if _float_value(strength) > 0.0
    )


def _presence_memory_cell(memory: object) -> str:
    if not isinstance(memory, dict):
        return ""
    parts: list[str] = []
    for camp, record in sorted(memory.items()):
        if not isinstance(record, dict):
            continue
        strength = _float_value(record.get("last_strength"))
        months = int(_float_value(record.get("dominance_months")))
        if strength <= 0.0 and months <= 0:
            continue
        parts.append(f"{camp}:{strength:.1f}/dom{months}")
    return "、".join(parts)


def _recent_control_log_cell(debug: dict[str, Any], region_id: str) -> str:
    entries = [
        entry
        for entry in debug.get("control_log", [])[-10:]
        if isinstance(entry, dict) and entry.get("region_id") == region_id
    ][-3:]
    parts: list[str] = []
    for entry in entries:
        old_mode = entry.get("old_mode", "")
        new_mode = entry.get("new_mode", "")
        from_controller = entry.get("from_controller") or entry.get("controller_id", "")
        to_controller = entry.get("to_controller") or entry.get("controller_id", "")
        direction = entry.get("direction", entry.get("type", "control"))
        parts.append(
            f"{entry.get('month', '')}:{direction} {old_mode}->{new_mode} {from_controller}->{to_controller}"
        )
    return " | ".join(parts)


def _region_source(debug: dict[str, Any], view: str) -> dict[str, dict[str, Any]]:
    if view == VIEW_ADMIN:
        return {
            region_id: region
            for region_id, region in debug.get("regions", {}).items()
            if region_id in REGION_POS
        }
    return {
        region_id: region
        for region_id, region in debug.get("regions_meta", {}).items()
        if region_id in REGION_POS
    }


def _admin_score(region: dict[str, Any]) -> tuple[float, str]:
    rebel = _float_value(region.get("rebel_power"))
    misery = _float_value(region.get("misery"))
    unrest = _float_value(region.get("unrest"))
    devastation = _float_value(region.get("devastation"))
    if region.get("eunuch"):
        return 70.0, "#8c5aa4"
    if rebel >= 20.0:
        return rebel, "#a3332a"
    if rebel >= 5.0:
        return rebel, "#d07a2d"
    if misery >= 35.0:
        return misery, "#d4a72c"
    if unrest >= 55.0:
        return unrest, "#c68035"
    if devastation >= 25.0:
        return devastation, "#9b8061"
    return max(unrest, misery, rebel), "#d9c78e"


def _military_color(region: dict[str, Any]) -> str:
    if region.get("contested"):
        return "#cf6a4c"
    if region.get("mode") == "wasteland":
        return "#8f8773"
    controller = str(region.get("controller_id") or region.get("owner_id", ""))
    return OWNER_COLORS.get(controller, "#d7c495")


def _political_color(region: dict[str, Any]) -> str:
    controller = str(region.get("controller_id", ""))
    if controller != region.get("owner_id"):
        return "#9f6a3b"
    return OWNER_COLORS.get(controller, "#d7c495")


def _logistics_color(region: dict[str, Any]) -> str:
    devastation = _float_value(region.get("devastation"))
    if devastation >= 60.0:
        return "#8f2f24"
    if devastation >= 30.0:
        return "#c26a2a"
    if region.get("kind") == "frontier":
        return "#b99a51"
    return "#d4bf82"


def _node_style(region: dict[str, Any], view: str) -> tuple[str, str, float]:
    if view == VIEW_ADMIN:
        _, color = _admin_score(region)
    elif view == VIEW_MILITARY:
        color = _military_color(region)
    elif view == VIEW_POLITICAL:
        color = _political_color(region)
    elif view == VIEW_LOGISTICS:
        color = _logistics_color(region)
    else:
        color = "#d7c495"
    contested = bool(region.get("contested"))
    if contested:
        return color, "#8f1f17", 3.0
    if region.get("owner_id") and region.get("controller_id") and region.get("owner_id") != region.get("controller_id"):
        return color, "#cc4125", 3.2
    return color, "#3b2d1f", 1.2


def build_region_hover(debug: dict[str, Any], region_id: str, view: str) -> str:
    source = _region_source(debug, view)
    region = source.get(region_id, {})
    meta = debug.get("regions_meta", {}).get(region_id, {})
    admin = debug.get("regions", {}).get(region_id, {})
    armies = debug.get("armies", {})
    active_armies = [
        armies.get(army_id, {}).get("name", army_id)
        for army_id in meta.get("active_armies", ())
    ]
    lines = [
        f"<b>{region_id}</b>",
        f"mode: {meta.get('mode', region.get('mode', ''))}",
        f"owner/controller: {meta.get('owner_id', region.get('owner_id', ''))} / {meta.get('controller_id', region.get('controller_id', ''))}",
        f"fiscal/remit: {meta.get('fiscal_owner_id', '')} / {_float_value(meta.get('remit_factor', 1.0)):.2f}",
    ]
    if view == VIEW_ADMIN and admin:
        lines.extend(
            [
                f"unrest: {_float_value(admin.get('unrest')):.1f}",
                f"misery: {_float_value(admin.get('misery')):.1f}",
                f"rebel_power: {_float_value(admin.get('rebel_power')):.1f}",
                f"devastation: {_float_value(admin.get('devastation')):.1f}",
            ]
        )
    if view == VIEW_LOGISTICS:
        lines.extend(
            [
                f"forage: {_float_value(meta.get('forage_base', region.get('forage_base'))):.1f}",
                f"devastation: {_float_value(meta.get('devastation', admin.get('devastation'))):.1f}",
            ]
        )
    if active_armies:
        lines.append("armies: " + " / ".join(active_armies))
    if meta.get("contested"):
        lines.append("CONTESTED: " + " / ".join(str(camp) for camp in meta.get("contested_camps", ())))
    elif meta.get("mode") == "controlled" and meta.get("owner_id") != meta.get("controller_id"):
        lines.append(f"CONTROLLED BY: {meta.get('controller_id', '')}")
    if meta.get("controller_candidate"):
        lines.append(f"candidate: {meta.get('controller_candidate')}")
    return "<br>".join(lines)


def build_region_nodes(debug: dict[str, Any], view: str) -> list[dict[str, Any]]:
    nodes: list[dict[str, Any]] = []
    for region_id, region in sorted(_region_source(debug, view).items()):
        x, y = REGION_POS[region_id]
        color, line_color, line_width = _node_style(region, view)
        meta = debug.get("regions_meta", {}).get(region_id, {})
        admin = debug.get("regions", {}).get(region_id, {})
        size = 18.0
        if view == VIEW_ADMIN:
            score, _ = _admin_score(region)
            size += min(14.0, score / 8.0)
        elif view == VIEW_MILITARY:
            size += min(14.0, sum(_float_value(v) for v in meta.get("presence", {}).values()) / 12.0)
        elif view == VIEW_LOGISTICS:
            size += min(12.0, _float_value(meta.get("devastation", admin.get("devastation"))) / 5.0)
        nodes.append(
            {
                "id": region_id,
                "x": x,
                "y": y,
                "size": round(size, 2),
                "color": color,
                "line_color": line_color,
                "line_width": line_width,
                "contested": bool(meta.get("contested", region.get("contested", False))),
                "hover": build_region_hover(debug, region_id, view),
            }
        )
    return nodes


def build_region_edges(debug: dict[str, Any], view: str) -> list[dict[str, Any]]:
    source = _region_source(debug, view)
    edges: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for region_id, region in sorted(source.items()):
        if region_id not in REGION_POS:
            continue
        for neighbor in region.get("neighbors", ()):
            if neighbor not in source or neighbor not in REGION_POS:
                continue
            key = tuple(sorted((region_id, str(neighbor))))
            if key in seen:
                continue
            seen.add(key)
            x0, y0 = REGION_POS[region_id]
            x1, y1 = REGION_POS[str(neighbor)]
            controller = region.get("controller_id") or region.get("owner_id")
            other = source.get(str(neighbor), {})
            other_controller = other.get("controller_id") or other.get("owner_id")
            dashed = bool(controller and other_controller and controller != other_controller)
            edges.append(
                {
                    "source": region_id,
                    "target": str(neighbor),
                    "x0": x0,
                    "y0": y0,
                    "x1": x1,
                    "y1": y1,
                    "dashed": dashed,
                    "color": "#7b2f28" if dashed else "#6f5d3b",
                }
            )
    return edges


def build_army_tokens(debug: dict[str, Any]) -> list[dict[str, Any]]:
    by_region: dict[str, int] = {}
    tokens: list[dict[str, Any]] = []
    for army_id, army in sorted(debug.get("armies", {}).items()):
        location = str(army.get("location", ""))
        if army.get("status") != "active" or location not in REGION_POS:
            continue
        offset = by_region.get(location, 0)
        by_region[location] = offset + 1
        x, y = REGION_POS[location]
        dx = (offset % 3 - 1) * 1.6
        dy = (offset // 3) * 1.6
        manpower = _float_value(army.get("manpower"))
        hover = "<br>".join(
            [
                f"<b>{army.get('name', army_id)}</b>",
                f"id: {army_id}",
                f"power: {army.get('power_id', '')}",
                f"camp: {army.get('camp_id', '')}",
                f"location: {location}",
                f"manpower: {manpower:.1f}",
                f"combat_power: {_float_value(army.get('combat_power')):.1f}",
                f"supply/fatigue/arrears: {_float_value(army.get('supply')):.1f} / {_float_value(army.get('fatigue')):.1f} / {_float_value(army.get('arrears')):.1f}",
            ]
        )
        tokens.append(
            {
                "id": army_id,
                "name": army.get("name", army_id),
                "location": location,
                "x": x + dx,
                "y": y + dy,
                "camp": army.get("camp_id", ""),
                "color": CAMP_COLORS.get(str(army.get("camp_id", "")), "#555555"),
                "size": max(14.0, min(30.0, 10.0 + manpower * 0.35)),
                "hover": hover,
            }
        )
    return tokens


def build_battle_markers(debug: dict[str, Any]) -> list[dict[str, Any]]:
    markers: list[dict[str, Any]] = []
    for battle in debug.get("battle_log", [])[-10:]:
        if not isinstance(battle, dict):
            continue
        region_id = str(battle.get("region_id", ""))
        if region_id not in REGION_POS:
            continue
        x, y = REGION_POS[region_id]
        markers.append(
            {
                "region": region_id,
                "x": x + 2.2,
                "y": y - 2.2,
                "month": battle.get("month", ""),
                "type": battle.get("type", ""),
                "outcome": battle.get("outcome", ""),
                "hover": "<br>".join(
                    [
                        f"<b>{battle.get('type', 'battle')}</b> @ {region_id}",
                        f"month: {battle.get('month', '')}",
                        f"outcome: {battle.get('outcome', '')}",
                        str(battle.get("summary", "")),
                    ]
                ),
            }
        )
    return markers


def build_inspector_rows(debug: dict[str, Any], selected_id: str, view: str) -> list[dict[str, Any]]:
    armies = debug.get("armies", {})
    if selected_id in armies:
        army = armies[selected_id]
        keys = (
            "name",
            "power_id",
            "camp_id",
            "location",
            "commander_id",
            "status",
            "manpower",
            "combat_power",
            "training",
            "equipment",
            "supply",
            "morale",
            "loyalty",
            "fatigue",
            "arrears",
        )
        return [{"项": key, "值": army.get(key, "")} for key in keys]

    meta = debug.get("regions_meta", {}).get(selected_id, {})
    admin = debug.get("regions", {}).get(selected_id, {})
    source = _region_source(debug, view).get(selected_id, {})
    if not source and not meta and not admin:
        return []
    rows = [
        {"项": "region", "值": selected_id},
        {"项": "owner", "值": meta.get("owner_id", source.get("owner_id", ""))},
        {"项": "controller", "值": meta.get("controller_id", source.get("controller_id", ""))},
        {"项": "owner_camp", "值": meta.get("owner_camp", "")},
        {"项": "controller_camp", "值": meta.get("controller_camp", "")},
        {"项": "fiscal_owner", "值": meta.get("fiscal_owner_id", "")},
        {"项": "mode", "值": meta.get("mode", source.get("mode", ""))},
        {"项": "remit_factor", "值": round(_float_value(meta.get("remit_factor", 1.0)), 2)},
        {"项": "controller_candidate", "值": meta.get("controller_candidate", "") or ""},
        {"项": "kind", "值": meta.get("kind", source.get("kind", ""))},
        {"项": "presence", "值": _presence_cell(meta.get("presence", {}))},
        {"项": "presence_memory", "值": _presence_memory_cell(meta.get("presence_memory", {}))},
        {"项": "recent_control_log", "值": _recent_control_log_cell(debug, selected_id)},
        {"项": "active_armies", "值": "、".join(str(item) for item in meta.get("active_armies", ()))},
        {"项": "unrest", "值": round(_float_value(admin.get("unrest")), 1) if admin else ""},
        {"项": "misery", "值": round(_float_value(admin.get("misery")), 1) if admin else ""},
        {"项": "rebel_power", "值": round(_float_value(admin.get("rebel_power")), 1) if admin else ""},
        {"项": "devastation", "值": round(_float_value(meta.get("devastation", admin.get("devastation"))), 1)},
    ]
    return rows
