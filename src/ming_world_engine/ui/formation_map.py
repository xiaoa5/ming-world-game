"""Pure formation-map view-model builder and SVG renderer."""

from __future__ import annotations

from collections.abc import Mapping
from html import escape
from typing import Any

from ming_world_engine.contracts.visibility_bands import (
    SERIOUS_REBEL_BANDS,
    SEVERE_DEVASTATION_BANDS,
    SEVERE_MISERY_BANDS,
)
from ming_world_engine.ui.map_layout import REGION_POS, REGION_SHORT_LABELS


PALETTE = {
    "parchment": "#d8c49a",
    "ming": "#2f6f9f",
    "houjin": "#3f7f4f",
    "guanning": "#386f9d",
    "dongjiang": "#4d7f88",
    "rebel": "#a3332a",
    "small_rebel": "#d07a2d",
    "misery": "#d4a72c",
    "devastation": "#9b8061",
    "eunuch": "#8c5aa4",
    "border": "#3b2d1f",
    "battle_border": "#cc4125",
}

RICH_REGION_MARKERS = ("江南/南直隶", "湖广", "江淮")
FORTRESS_REGION_MARKERS = ("山海关", "蓟镇", "宣大", "辽东", "东江", "frontier", "fortress")
ENEMY_CAMP_MARKERS = ("沈阳", "盛京", "赫图阿拉", "建州", "houjin homeland")
OWNER_BANNERS = {
    "ming": "banner_ming",
    "guanning": "banner_ming",
    "dongjiang_command": "banner_ming",
    "houjin": "banner_houjin",
    "rebels": "banner_rebel",
}


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _number(value: Any, default: float | None = None) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _text(value: Any) -> str:
    return "" if value is None else str(value)


def _contains_any(value: str, markers: tuple[str, ...]) -> bool:
    lowered = value.lower()
    return any(marker in value or marker.lower() in lowered for marker in markers)


def _region_ids(regions: Mapping[str, Any], meta_regions: Mapping[str, Any]) -> list[str]:
    known = set(regions) | set(meta_regions)
    ordered = [region_id for region_id in REGION_POS if region_id in known]
    ordered.extend(sorted(str(region_id) for region_id in known if region_id not in REGION_POS))
    return ordered


def _merged_region(
    region_id: str,
    regions: Mapping[str, Any],
    meta_regions: Mapping[str, Any],
) -> dict[str, Any]:
    merged: dict[str, Any] = {}
    merged.update(_mapping(meta_regions.get(region_id)))
    merged.update(_mapping(regions.get(region_id)))
    return merged


def icon_id_for_region(region_id: str, region: Mapping[str, Any] | None = None) -> str:
    """Pick a painterly place-type icon id from a region_id (+ optional kind/type/note).

    Public because both the debug 形势图 renderer and the command-room map
    reuse this classification (single source: don't re-derive icon choice
    per consumer).
    """
    region = region or {}
    haystack = " ".join(
        [
            region_id,
            _text(region.get("kind")),
            _text(region.get("type")),
            _text(region.get("note")),
        ]
    )
    if "京师" in haystack or "capital" in haystack.lower():
        return "place_capital"
    if _contains_any(haystack, ENEMY_CAMP_MARKERS):
        return "place_enemy_camp"
    if _contains_any(haystack, FORTRESS_REGION_MARKERS):
        return "place_fortress"
    if _contains_any(haystack, RICH_REGION_MARKERS):
        return "place_rich_city"
    return "place_city"


def _plate_color(region: Mapping[str, Any]) -> str:
    controller = _text(region.get("controller_id") or region.get("owner_id"))
    garrison = _text(region.get("garrison_power_id"))
    if region.get("control_note") == "occupied" or controller == "houjin":
        return PALETTE["houjin"]
    if "rebel" in controller:
        return PALETTE["rebel"]
    if controller == "guanning" or garrison == "guanning":
        return PALETTE["guanning"]
    if controller == "dongjiang_command" or garrison == "dongjiang_command":
        return PALETTE["dongjiang"]
    return PALETTE["ming"]


def _has_serious_rebels(region: Mapping[str, Any]) -> bool:
    return _contains_any(_text(region.get("rebel_band")), SERIOUS_REBEL_BANDS)


def _has_severe_suffering(region: Mapping[str, Any]) -> bool:
    misery = _text(region.get("misery_band"))
    devastation = _text(region.get("devastation_band"))
    return _contains_any(misery, SEVERE_MISERY_BANDS) or _contains_any(
        devastation, SEVERE_DEVASTATION_BANDS
    )


def _badges(region: Mapping[str, Any]) -> list[str]:
    badges: list[str] = []
    if region.get("control_note") == "occupied":
        badges.append("badge_enemy_flag")
    if region.get("mode") == "contested":
        badges.append("badge_battle")
    if _has_serious_rebels(region):
        badges.append("badge_rebel_fire")
    if _has_severe_suffering(region):
        badges.append("badge_misery")
    return badges


def _tokens(region: Mapping[str, Any]) -> list[str]:
    tokens = [str(token) for token in region.get("tokens", ()) if str(token)]
    controller = _text(region.get("controller_id") or region.get("owner_id"))
    if "rebel" in controller and "banner_rebel" not in tokens:
        tokens.append("banner_rebel")
    elif controller in OWNER_BANNERS and OWNER_BANNERS[controller] not in tokens:
        tokens.append(OWNER_BANNERS[controller])
    return tokens


def _region_links(region_ids: set[str], rows_by_id: Mapping[str, Mapping[str, Any]]) -> list[dict[str, str]]:
    links: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for region_id in sorted(region_ids):
        row = rows_by_id.get(region_id, {})
        for neighbor in row.get("neighbors", ()) or ():
            target = str(neighbor)
            if target not in region_ids or target not in REGION_POS:
                continue
            key = tuple(sorted((region_id, target)))
            if key in seen:
                continue
            seen.add(key)
            links.append({"source": key[0], "target": key[1]})
    return links


def build_formation_model(snapshot: Mapping[str, Any], view: str = "debug") -> dict[str, Any]:
    """Build a pure formation-map model from an already-provided snapshot."""

    regions = _mapping(snapshot.get("regions"))
    meta_regions = _mapping(snapshot.get("regions_meta"))
    region_rows: list[dict[str, Any]] = []
    rows_by_id: dict[str, dict[str, Any]] = {}

    for region_id in _region_ids(regions, meta_regions):
        region = _merged_region(region_id, regions, meta_regions)
        x, y = REGION_POS.get(region_id, (None, None))
        row = {
            "region_id": region_id,
            "x": x,
            "y": y,
            "icon_id": icon_id_for_region(region_id, region),
            "plate_color": _plate_color(region),
            "badges": _badges(region),
            "tokens": _tokens(region),
            "control_note": region.get("control_note", ""),
            "mode": region.get("mode", ""),
            "observed_unrest": _number(region.get("observed_unrest")),
            "rebel_band": region.get("rebel_band", ""),
            "misery_band": region.get("misery_band", ""),
            "devastation_band": region.get("devastation_band", ""),
            "neighbors": tuple(str(neighbor) for neighbor in region.get("neighbors", ()) or ()),
        }
        rows_by_id[region_id] = row
        region_rows.append(row)

    region_ids = {row["region_id"] for row in region_rows}
    return {
        "kind": "formation_map",
        "view": view,
        "regions": region_rows,
        "links": _region_links(region_ids, rows_by_id),
        "palette": dict(PALETTE),
    }


def _asset(assets: Mapping[str, str], asset_id: str) -> str:
    return escape(str(assets.get(asset_id, "")), quote=True)


def _attr(value: Any) -> str:
    return escape(str(value), quote=True)


def _region_id(index: int) -> str:
    return f"formation-region-{index}"


def _image(asset_path: str, x: float, y: float, width: float, height: float, extra: str = "") -> str:
    if not asset_path:
        return ""
    suffix = f" {extra}" if extra else ""
    return (
        f'<image href="{asset_path}" x="{x:.2f}" y="{y:.2f}" '
        f'width="{width:.2f}" height="{height:.2f}"{suffix} />'
    )


def _region_position(row: Mapping[str, Any]) -> tuple[float, float] | None:
    x = _number(row.get("x"))
    y = _number(row.get("y"))
    if x is None or y is None:
        return None
    return x, y


def _rows_by_id(model: Mapping[str, Any]) -> dict[str, Mapping[str, Any]]:
    rows: dict[str, Mapping[str, Any]] = {}
    for row in model.get("regions", ()) or ():
        if isinstance(row, Mapping):
            rows[str(row.get("region_id", ""))] = row
    return rows


def render_formation_svg(model: Mapping[str, Any], assets: Mapping[str, str]) -> str:
    """Render a formation-map model to an SVG string."""

    rows_by_id = _rows_by_id(model)
    lines = [
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100" role="img" '
        'aria-label="formation map">',
        _image(_asset(assets, "formation_base"), 0, 0, 100, 100, 'preserveAspectRatio="none"'),
        _image(_asset(assets, "great_wall_strip"), 34, 30, 36, 8, 'opacity="0.65"'),
        '<g class="formation-links" stroke="#3b2d1f" stroke-width="0.35" opacity="0.55">',
    ]

    for link in model.get("links", ()) or ():
        if not isinstance(link, Mapping):
            continue
        source = rows_by_id.get(str(link.get("source", "")))
        target = rows_by_id.get(str(link.get("target", "")))
        if source is None or target is None:
            continue
        source_pos = _region_position(source)
        target_pos = _region_position(target)
        if source_pos is None or target_pos is None:
            continue
        lines.append(
            f'<line data-source="{_attr(link.get("source", ""))}" '
            f'data-target="{_attr(link.get("target", ""))}" '
            f'x1="{source_pos[0]:.2f}" y1="{source_pos[1]:.2f}" '
            f'x2="{target_pos[0]:.2f}" y2="{target_pos[1]:.2f}" />'
        )
    lines.append("</g>")

    # 圆盘半径缩到 3.3（原 4.85 太大，16 节点在 100x100 里挤成一团）；图标/徽章/
    # 旗帜按同一比例（3.3/4.85≈0.68）缩小，保持相对构图不变。
    node_r = 3.3
    icon_half = 2.05
    icon_size = 4.1
    badge_offsets = ((-3.3, -3.3), (2.0, -3.3), (-3.3, 2.0), (2.0, 2.0))
    badge_size = 1.85
    token_size_w = 1.77
    token_size_h = 1.22
    token_step = 1.5
    token_start = -2.05
    token_y = 2.9
    for index, row in enumerate(model.get("regions", ()) or ()):
        if not isinstance(row, Mapping):
            continue
        position = _region_position(row)
        if position is None:
            continue
        x, y = position
        region_id = row.get("region_id", "")
        border = PALETTE["battle_border"] if row.get("mode") == "contested" else PALETTE["border"]
        plate = _attr(row.get("plate_color", PALETTE["ming"]))
        icon_path = _asset(assets, str(row.get("icon_id", "place_city")))
        label = _attr(REGION_SHORT_LABELS.get(str(region_id), str(region_id)))
        lines.extend(
            [
                f'<g id="{_region_id(index)}" class="formation-region" data-region="{_attr(region_id)}">',
                f"<title>{escape(str(region_id))}</title>",
                f'<circle cx="{x:.2f}" cy="{y:.2f}" r="{node_r}" fill="{plate}" '
                f'stroke="{border}" stroke-width="0.6" />',
                _image(icon_path, x - icon_half, y - icon_half, icon_size, icon_size),
            ]
        )
        for badge_index, badge_id in enumerate(row.get("badges", ()) or ()):
            dx, dy = badge_offsets[badge_index % len(badge_offsets)]
            lines.append(_image(_asset(assets, str(badge_id)), x + dx, y + dy, badge_size, badge_size))
        for token_index, token_id in enumerate(row.get("tokens", ()) or ()):
            lines.append(
                _image(
                    _asset(assets, str(token_id)),
                    x + token_start + token_index * token_step,
                    y + token_y,
                    token_size_w,
                    token_size_h,
                )
            )
        lines.append(
            f'<text x="{x:.2f}" y="{y - node_r - 1.1:.2f}" text-anchor="middle" '
            f'font-size="2.5" font-weight="700" fill="#2f1f13" stroke="#f5ead0" '
            f'stroke-width="0.5" paint-order="stroke" style="font-family:sans-serif">'
            f"{label}</text>"
        )
        lines.append("</g>")

    lines.extend(
        [
            _image(_asset(assets, "wall_gate"), 58.5, 38.0, 4.0, 4.0),
            _image(_asset(assets, "scroll_panel"), 2.0, 84.5, 23.0, 12.0, 'opacity="0.75"'),
            _image(_asset(assets, "compass"), 89.0, 5.0, 7.0, 7.0),
            _image(_asset(assets, "frame"), 0, 0, 100, 100, 'preserveAspectRatio="none" opacity="0.5"'),
            "</svg>",
        ]
    )
    return "".join(part for part in lines if part)


__all__ = ["PALETTE", "build_formation_model", "icon_id_for_region", "render_formation_svg"]
