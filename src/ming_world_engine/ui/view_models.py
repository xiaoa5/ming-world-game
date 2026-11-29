"""Historical-skin UI ViewModel builders.

ViewModels are deterministic, JSON-serializable display objects for UI and
debug surfaces. They may include historical labels. They must not be used as
Decision LLM context or retrieval payloads.
"""

from __future__ import annotations

from typing import Any

from ming_world_engine.domain.skins import late_ming_skin
from ming_world_engine.domain.symbols import (
    CORE_ARMY_IDS,
    CORE_CHARACTER_IDS,
    CORE_POWER_IDS,
    CORE_REGION_IDS,
    from_core_army_id,
    from_core_character_id,
    from_core_power_id,
    from_core_region_id,
    to_core_army_id,
    to_core_character_id,
    to_core_power_id,
    to_core_region_id,
)
from ming_world_engine.ui.skin_render import (
    ui_label_for_army,
    ui_label_for_character,
    ui_label_for_power,
    ui_label_for_region,
    ui_label_for_weapon,
)


def _skin(skin: dict | None) -> dict:
    return dict(skin or late_ming_skin())


def _float_value(value: object, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _round_value(value: object) -> float:
    return round(_float_value(value), 2)


def _region_ids(region_id: str) -> tuple[str | None, str]:
    clean = str(region_id or "").strip()
    if clean in CORE_REGION_IDS:
        return clean, from_core_region_id(clean)
    try:
        return to_core_region_id(clean), clean
    except ValueError:
        return None, clean


def _power_ids(power_id: str) -> tuple[str | None, str]:
    clean = str(power_id or "").strip()
    if clean in CORE_POWER_IDS:
        return clean, from_core_power_id(clean)
    try:
        return to_core_power_id(clean), clean
    except ValueError:
        return None, clean


def _army_ids(army_id: str) -> tuple[str | None, str]:
    clean = str(army_id or "").strip()
    if clean in CORE_ARMY_IDS:
        return clean, from_core_army_id(clean)
    try:
        return to_core_army_id(clean), clean
    except ValueError:
        return None, clean


def _character_ids(character_id: str) -> tuple[str | None, str]:
    clean = str(character_id or "").strip()
    if clean in CORE_CHARACTER_IDS:
        return clean, from_core_character_id(clean)
    try:
        return to_core_character_id(clean), clean
    except ValueError:
        return None, clean


def band_label(value: float, low: float, high: float, labels: tuple[str, str, str]) -> str:
    """Return low/mid/high label for a numeric UI band."""

    numeric = _float_value(value)
    if numeric < low:
        return labels[0]
    if numeric < high:
        return labels[1]
    return labels[2]


def _label_with_fallback(label: str, fallback: str) -> str:
    return label if label and label != fallback else fallback


def _power_label(power_id: object, *, skin: dict | None = None) -> str:
    clean = str(power_id or "").strip()
    return ui_label_for_power(clean, skin=skin) if clean else ""


def _region_label(region_id: object, *, skin: dict | None = None) -> str:
    clean = str(region_id or "").strip()
    return ui_label_for_region(clean, skin=skin) if clean else ""


def _army_label(army_id: object, army: dict[str, Any], *, skin: dict | None = None) -> str:
    clean = str(army_id or "").strip()
    label = ui_label_for_army(clean, skin=skin) if clean else ""
    return _label_with_fallback(label, str(army.get("name") or clean))


def _character_label(character_id: object, character: dict[str, Any], *, skin: dict | None = None) -> str:
    clean = str(character_id or "").strip()
    label = ui_label_for_character(clean, skin=skin) if clean else ""
    return _label_with_fallback(label, str(character.get("name") or clean))


def _unit_mix_label(unit_mix: object, *, skin: dict | None = None) -> str:
    if not isinstance(unit_mix, dict):
        return ""
    parts: list[str] = []
    for unit, share in sorted(unit_mix.items(), key=lambda item: str(item[0])):
        numeric = _float_value(share)
        if numeric <= 0.0:
            continue
        parts.append(f"{ui_label_for_weapon(str(unit), skin=skin)} {numeric:.0%}")
    return " / ".join(parts)


def build_region_view(world: dict, region_id: str, *, skin: dict | None = None) -> dict[str, Any]:
    """Build a display ViewModel for one region."""

    skin_data = _skin(skin)
    core_id, canonical_id = _region_ids(region_id)
    region = world.get("regions", {}).get(canonical_id, {})
    if not isinstance(region, dict):
        region = {}
    controller_id = str(region.get("controller_id") or region.get("owner_id") or "")
    controller_core_id, controller_canonical_id = _power_ids(controller_id) if controller_id else (None, "")
    unrest = _float_value(region.get("unrest"))
    misery = _float_value(region.get("misery"))
    devastation = _float_value(region.get("devastation"))
    unrest_label = band_label(unrest, 30.0, 60.0, ("民变低", "民变中", "民变高"))
    badges: list[str] = []
    if unrest >= 60.0:
        badges.append("民变高")
    if misery >= 60.0:
        badges.append("民困高")
    if devastation >= 40.0:
        badges.append("残破")
    if region.get("mode") == "contested":
        badges.append("交战")
    if controller_id and controller_id != region.get("owner_id"):
        badges.append("易手")
    label = _region_label(canonical_id, skin=skin_data)
    return {
        "kind": "region",
        "core_id": core_id,
        "canonical_id": canonical_id,
        "label": label,
        "controller_core_id": controller_core_id,
        "controller_id": controller_canonical_id,
        "controller_label": _power_label(controller_id, skin=skin_data),
        "owner_id": region.get("owner_id", ""),
        "mode": region.get("mode", ""),
        "unrest": _round_value(unrest),
        "unrest_label": unrest_label,
        "misery": _round_value(misery),
        "devastation": _round_value(devastation),
        "badges": badges,
        "tooltip": f"{label}: {unrest_label}; controller={_power_label(controller_id, skin=skin_data)}",
        "debug": {
            "core_id": core_id,
            "canonical_id": canonical_id,
            "source": "world.regions",
        },
    }


def build_army_view(world: dict, army_id: str, *, skin: dict | None = None) -> dict[str, Any]:
    """Build a display ViewModel for one army."""

    skin_data = _skin(skin)
    core_id, canonical_id = _army_ids(army_id)
    army = world.get("armies", {}).get(canonical_id, {})
    if not isinstance(army, dict):
        army = {}
    power_id = str(army.get("power_id") or "")
    power_core_id, power_canonical_id = _power_ids(power_id) if power_id else (None, "")
    location = str(army.get("location") or "")
    location_core_id, location_canonical_id = _region_ids(location) if location else (None, "")
    status = str(army.get("status") or "")
    status_label = {
        "active": "可行动",
        "offstage": "未登场",
        "routed": "溃散",
        "destroyed": "已毁",
        "mutiny": "哗变",
    }.get(status, status)
    supply = _float_value(army.get("supply"))
    supply_label = band_label(supply, 45.0, 70.0, ("补给偏低", "补给尚可", "补给充足"))
    label = _army_label(canonical_id, army, skin=skin_data)
    badges: list[str] = []
    if status and status != "active":
        badges.append(status_label)
    if supply < 45.0:
        badges.append("缺补给")
    if _float_value(army.get("arrears")) > 0.0:
        badges.append("欠饷")
    return {
        "kind": "army",
        "core_id": core_id,
        "canonical_id": canonical_id,
        "label": label,
        "power_core_id": power_core_id,
        "power_id": power_canonical_id,
        "power_label": _power_label(power_id, skin=skin_data),
        "location_core_id": location_core_id,
        "location_id": location_canonical_id,
        "location_label": _region_label(location, skin=skin_data),
        "status": status,
        "status_label": status_label,
        "manpower": _round_value(army.get("manpower")),
        "training": _round_value(army.get("training")),
        "equipment": _round_value(army.get("equipment")),
        "supply": _round_value(supply),
        "supply_label": supply_label,
        "unit_mix_label": _unit_mix_label(army.get("unit_mix"), skin=skin_data),
        "badges": badges,
        "tooltip": f"{label}: {status_label}; {supply_label}; location={_region_label(location, skin=skin_data)}",
        "debug": {
            "core_id": core_id,
            "canonical_id": canonical_id,
            "source": "world.armies",
        },
    }


def build_power_view(world: dict, power_id: str, *, skin: dict | None = None) -> dict[str, Any]:
    """Build a display ViewModel for one power."""

    skin_data = _skin(skin)
    core_id, canonical_id = _power_ids(power_id)
    power = world.get("powers", {}).get(canonical_id, {})
    if not isinstance(power, dict):
        power = {}
    label = _power_label(canonical_id, skin=skin_data)
    if label == canonical_id:
        label = str(power.get("name") or canonical_id)
    badges: list[str] = []
    if power.get("kind"):
        badges.append(str(power.get("kind")))
    if power.get("overlord_id"):
        badges.append(f"overlord:{power.get('overlord_id')}")
    return {
        "kind": "power",
        "core_id": core_id,
        "canonical_id": canonical_id,
        "label": label,
        "power_kind": power.get("kind", ""),
        "camp_id": power.get("camp_id", ""),
        "leader_id": power.get("leader_id", ""),
        "overlord_id": power.get("overlord_id", ""),
        "treasury": _round_value(power.get("treasury")),
        "cohesion": _round_value(power.get("cohesion")),
        "stance_to_ming": power.get("stance_to_ming", ""),
        "badges": badges,
        "tooltip": f"{label}: {power.get('kind', '')}; camp={power.get('camp_id', '')}",
        "debug": {
            "core_id": core_id,
            "canonical_id": canonical_id,
            "source": "world.powers",
        },
    }


def build_character_view(debug: dict, character_id: str, *, skin: dict | None = None) -> dict[str, Any]:
    """Build a display ViewModel for one character from a debug snapshot."""

    skin_data = _skin(skin)
    core_id, canonical_id = _character_ids(character_id)
    character = debug.get("characters", {}).get(canonical_id, {})
    if not isinstance(character, dict):
        character = {}
    location = str(character.get("location") or "")
    location_core_id, location_canonical_id = _region_ids(location) if location else (None, "")
    ability = _float_value(character.get("ability"))
    loyalty = _float_value(character.get("loyalty"))
    label = _character_label(canonical_id, character, skin=skin_data)
    status = str(character.get("status") or "")
    badges: list[str] = []
    if character.get("office_type"):
        badges.append(str(character.get("office_type")))
    if status and status != "active":
        badges.append(status)
    return {
        "kind": "character",
        "core_id": core_id,
        "canonical_id": canonical_id,
        "label": label,
        "faction": character.get("faction", ""),
        "office": character.get("office", ""),
        "office_type": character.get("office_type", ""),
        "location_core_id": location_core_id,
        "location_id": location_canonical_id,
        "location_label": _region_label(location, skin=skin_data),
        "status": status,
        "ability": _round_value(ability),
        "ability_label": band_label(ability, 40.0, 70.0, ("能力低", "能力中", "能力高")),
        "loyalty": _round_value(loyalty),
        "loyalty_label": band_label(loyalty, 40.0, 70.0, ("忠诚低", "忠诚中", "忠诚高")),
        "badges": badges,
        "tooltip": f"{label}: {character.get('office', '')}; location={_region_label(location, skin=skin_data)}",
        "debug": {
            "core_id": core_id,
            "canonical_id": canonical_id,
            "source": "debug.characters",
        },
    }


def build_map_view(world: dict, debug: dict | None = None, *, skin: dict | None = None) -> dict[str, Any]:
    """Build a compact historical-skin map ViewModel for UI/debug display."""

    skin_data = _skin(skin)
    debug_data = debug if isinstance(debug, dict) else {}
    characters = debug_data.get("characters", {}) if isinstance(debug_data.get("characters", {}), dict) else {}
    return {
        "kind": "map",
        "skin_id": skin_data.get("id", "late_ming"),
        "month": world.get("month", 0),
        "regions": [
            build_region_view(world, region_id, skin=skin_data)
            for region_id in sorted(world.get("regions", {}))
        ],
        "armies": [
            build_army_view(world, army_id, skin=skin_data)
            for army_id in sorted(world.get("armies", {}))
        ],
        "powers": [
            build_power_view(world, power_id, skin=skin_data)
            for power_id in sorted(world.get("powers", {}))
        ],
        "characters": [
            build_character_view(debug_data, character_id, skin=skin_data)
            for character_id in sorted(characters)
        ],
        "debug": {
            "source": "world/debug",
            "decision_context": False,
            "historical_skin": True,
        },
    }


__all__ = [
    "band_label",
    "build_army_view",
    "build_character_view",
    "build_map_view",
    "build_power_view",
    "build_region_view",
]
