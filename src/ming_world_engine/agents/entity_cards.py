"""Small entity cards used by LLM context packets."""

from __future__ import annotations

from typing import Any

from ming_world_engine.domain.regions import canonical_region_id

from .advisors import ADVISORS
from .offices import office_card_for_advisor, office_card_for_character


ADVISOR_BIAS: dict[str, list[str]] = {
    "hubu": ["prioritizes treasury constraints", "tracks Liaodong pay pressure"],
    "bingbu": ["prioritizes logistics and army readiness", "worries about frontier collapse"],
    "neige": ["prioritizes consensus and institutional friction", "balances reform against legitimacy"],
    "silijian": ["prioritizes inner-court execution", "accepts harder measures with political cost"],
}

CHARACTER_BIAS: dict[str, list[str]] = {
    "sun_chuanting": ["重视剿抚并用", "厌恶空谈", "倾向先稳住陕西"],
    "xuan_mo": ["谨慎守成", "重视中原民情", "倾向小步奏报"],
    "xu_dingchen": ["重视边内联动", "偏好先保驿路与财政秩序"],
    "yuan_chonghuan": ["重视辽东战区判断", "倾向以边防全局说话"],
    "mao_wenlong": ["重视东江孤悬处境", "倾向强调海上与敌后牵制"],
}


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


def _resolve_character(debug: dict, character_id_or_name: str) -> tuple[str | None, dict | None]:
    characters = debug.get("characters", {})
    if character_id_or_name in characters and isinstance(characters[character_id_or_name], dict):
        return character_id_or_name, characters[character_id_or_name]
    for character_id, character in characters.items():
        if isinstance(character, dict) and character.get("name") == character_id_or_name:
            return character_id, character
    officials = debug.get("officials", {})
    official = officials.get(character_id_or_name)
    if isinstance(official, dict):
        character_id = official.get("character_id")
        character = characters.get(character_id)
        if isinstance(character, dict):
            return character_id, character
    return None, None


def build_character_card(debug: dict, character_id_or_official_name: str) -> dict[str, Any]:
    """Return a stable speaker/person card without full world truth."""

    if character_id_or_official_name.startswith("advisor:"):
        advisor_id = character_id_or_official_name.split(":", 1)[1]
        advisor = ADVISORS.get(advisor_id)
        if advisor is None:
            return {"id": character_id_or_official_name, "missing": True}
        return {
            "id": f"advisor:{advisor.id}",
            "name": advisor.title,
            "office": advisor.title,
            "office_id": office_card_for_advisor(f"advisor:{advisor.id}")["office_id"],
            "role": "court_advisor",
            "faction": "ming",
            "status": "active",
            "location": "北直隶/京师",
            "authority_scope": ["court"],
            "loyalty": None,
            "ability": None,
            "known_bias": list(ADVISOR_BIAS.get(advisor.id, ())),
        }

    if character_id_or_official_name.startswith("power:"):
        power_id = character_id_or_official_name.split(":", 1)[1]
        office = office_card_for_character(debug, character_id_or_official_name)
        return {
            "id": character_id_or_official_name,
            "name": power_id,
            "office": office["title"],
            "office_id": office["office_id"],
            "role": "power_agent",
            "faction": power_id,
            "status": "active" if power_id in debug.get("powers", {}) else "unknown",
            "location": "",
            "authority_scope": list(office.get("authority_scope", [])),
            "loyalty": None,
            "ability": None,
            "known_bias": [],
        }

    character_id, character = _resolve_character(debug, character_id_or_official_name)
    if character_id is None or character is None:
        return {"id": character_id_or_official_name, "missing": True}

    return {
        "id": character_id,
        "name": character.get("name", character_id),
        "office": character.get("office", ""),
        "office_id": office_card_for_character(debug, character_id)["office_id"],
        "office_type": character.get("office_type", ""),
        "role": "local_official" if "local_official" in tuple(character.get("tags", ())) else character.get("office_type", ""),
        "faction": character.get("faction", ""),
        "status": character.get("status", ""),
        "location": character.get("location", ""),
        "authority_scope": _jsonable(character.get("authority_scope", ())),
        "loyalty": _jsonable(character.get("loyalty")),
        "ability": _jsonable(character.get("ability")),
        "known_bias": list(CHARACTER_BIAS.get(character_id, ())),
    }


def build_region_card(
    debug: dict,
    observed: dict,
    region_id: str,
    visibility: str = "filtered",
) -> dict[str, Any]:
    """Return a region card respecting observed/filtered visibility."""

    canonical = canonical_region_id(region_id)
    observed_region = dict(observed.get("regions", {}).get(canonical, {}))
    meta = dict(debug.get("regions_meta", {}).get(canonical, {}))
    card = {
        "region_id": canonical,
        "visibility": visibility,
        "owner_id": meta.get("owner_id"),
        "controller_id": meta.get("controller_id", observed_region.get("controller_id", "")),
        "mode": meta.get("mode", observed_region.get("mode", "")),
        "control_note": observed_region.get("control_note", ""),
        "observed": _jsonable(observed_region),
        "contested": bool(meta.get("contested")),
        "contested_camps": _jsonable(meta.get("contested_camps", [])),
        "active_armies_here_count": (
            len(meta.get("active_armies", ()))
            if isinstance(meta.get("active_armies"), (list, tuple))
            else 0
        ),
    }
    return _jsonable(card)


def build_power_card(debug: dict, power_id: str, visibility: str = "filtered") -> dict[str, Any]:
    """Return a minimal power card.

    Current debug snapshots do not expose full power internals, so this card is
    deliberately small until a filtered power snapshot exists.
    """

    return {
        "power_id": power_id,
        "visibility": visibility,
        "known_from_debug_snapshot": power_id in debug.get("powers", {}),
    }


__all__ = [
    "ADVISOR_BIAS",
    "CHARACTER_BIAS",
    "build_character_card",
    "build_power_card",
    "build_region_card",
]
