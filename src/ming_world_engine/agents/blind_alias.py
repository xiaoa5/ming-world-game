"""Deterministic blind aliases for future decision LLM contexts.

The alias map deliberately preserves canonical names only inside the trusted
de-anonymizer. Blind decision contexts must expose aliases such as R00/P00/A00,
not the map itself.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
import random
from typing import Any

from ming_world_engine.domain.armies import canonical_army_reference
from ming_world_engine.domain.offices import OFFICE_ORDER
from ming_world_engine.domain.regions import canonical_region_id
from ming_world_engine.agents.blind_tokens import FORBIDDEN_HISTORICAL_TOKENS


@dataclass(frozen=True)
class BlindAliasMap:
    run_id: str
    seed: int
    region_to_alias: dict[str, str]
    alias_to_region: dict[str, str]
    power_to_alias: dict[str, str]
    alias_to_power: dict[str, str]
    army_to_alias: dict[str, str]
    alias_to_army: dict[str, str]
    character_to_alias: dict[str, str]
    alias_to_character: dict[str, str]
    weapon_to_alias: dict[str, str]
    alias_to_weapon: dict[str, str]
    office_to_alias: dict[str, str]
    alias_to_office: dict[str, str]


def _shuffled(items: list[str], *, seed: int, salt: str) -> list[str]:
    ordered = sorted(str(item) for item in items if str(item))
    rng = random.Random(f"{seed}:{salt}")
    rng.shuffle(ordered)
    return ordered


def _alias_pairs(items: list[str], *, seed: int, salt: str, prefix: str) -> tuple[dict[str, str], dict[str, str]]:
    values = _shuffled(items, seed=seed, salt=salt)
    forward = {item: f"{prefix}{index:02d}" for index, item in enumerate(values)}
    reverse = {alias: item for item, alias in forward.items()}
    return forward, reverse


def _collect_weapon_ids(world: dict) -> list[str]:
    weapons: set[str] = set()
    for army in world.get("armies", {}).values():
        if not isinstance(army, dict):
            continue
        unit_mix = army.get("unit_mix")
        if isinstance(unit_mix, dict):
            weapons.update(str(key) for key in unit_mix if str(key))
    tech = world.get("tech")
    if isinstance(tech, dict):
        weapons.update(str(key) for key in tech if str(key))
    unit_tier = world.get("unit_tier")
    if isinstance(unit_tier, dict):
        for tier_map in unit_tier.values():
            if isinstance(tier_map, dict):
                weapons.update(str(key) for key in tier_map if str(key))
    try:
        from ming_sketch import UNIT_UPGRADES

        weapons.update(str(key) for key in UNIT_UPGRADES if str(key))
    except Exception:
        pass
    return sorted(weapons)


def build_blind_alias_map(world: dict, *, seed: int = 0, run_id: str = "default") -> dict[str, Any]:
    """Build a deterministic alias map for trusted projection/de-anonymization."""

    region_to_alias, alias_to_region = _alias_pairs(
        list(world.get("regions", {}).keys()),
        seed=seed,
        salt="regions",
        prefix="R",
    )
    power_to_alias, alias_to_power = _alias_pairs(
        list(world.get("powers", {}).keys()),
        seed=seed,
        salt="powers",
        prefix="P",
    )
    army_ids = list(world.get("armies", {}).keys())
    army_id_to_alias, alias_to_army = _alias_pairs(army_ids, seed=seed, salt="armies", prefix="A")
    army_to_alias = dict(army_id_to_alias)
    for army_id, army in world.get("armies", {}).items():
        if isinstance(army, dict):
            name = str(army.get("name", "")).strip()
            if name and army_id in army_id_to_alias:
                army_to_alias[name] = army_id_to_alias[army_id]

    character_ids = list(world.get("characters", {}).keys())
    character_id_to_alias, alias_to_character = _alias_pairs(
        character_ids,
        seed=seed,
        salt="characters",
        prefix="O",
    )
    character_to_alias = dict(character_id_to_alias)
    for character_id, character in world.get("characters", {}).items():
        if isinstance(character, dict):
            name = str(character.get("name", "")).strip()
            if name and character_id in character_id_to_alias:
                character_to_alias[name] = character_id_to_alias[character_id]

    weapon_to_alias, alias_to_weapon = _alias_pairs(
        _collect_weapon_ids(world),
        seed=seed,
        salt="weapons",
        prefix="W",
    )
    # 官职作为第五类实体进每局洗牌别名(R1):静态 OFFICE_ORDER 为源,与 region/power/army/char/weapon 同模式,
    # 堵住"OFF## 跨局恒定"的洞——决策面看到的 OFF## 每 seed 重排。
    office_to_alias, alias_to_office = _alias_pairs(
        list(OFFICE_ORDER),
        seed=seed,
        salt="offices",
        prefix="OFF",
    )
    alias_map = BlindAliasMap(
        run_id=str(run_id),
        seed=int(seed),
        region_to_alias=region_to_alias,
        alias_to_region=alias_to_region,
        power_to_alias=power_to_alias,
        alias_to_power=alias_to_power,
        army_to_alias=army_to_alias,
        alias_to_army=alias_to_army,
        character_to_alias=character_to_alias,
        alias_to_character=alias_to_character,
        weapon_to_alias=weapon_to_alias,
        alias_to_weapon=alias_to_weapon,
        office_to_alias=office_to_alias,
        alias_to_office=alias_to_office,
    )
    return asdict(alias_map)


def _public_run_id(run_id: object) -> str:
    value = str(run_id or "")
    lower_value = value.lower()
    for token in FORBIDDEN_HISTORICAL_TOKENS:
        if token.isascii():
            if token.lower() in lower_value:
                return "redacted"
        elif token in value:
            return "redacted"
    return value


def _aliases(alias_map: dict, key: str) -> list[str]:
    mapping = alias_map.get(key, {})
    if not isinstance(mapping, dict):
        return []
    return sorted(str(alias) for alias in mapping if str(alias))


def blind_alias_public_view(alias_map: dict) -> dict[str, Any]:
    """Return decision-visible alias inventory without canonical mappings.

    The internal alias map must retain canonical reverse mappings for trusted
    de-anonymization. This public view is the safe summary that may be displayed
    in debug previews or passed near decision contexts.
    """

    regions = _aliases(alias_map, "alias_to_region")
    powers = _aliases(alias_map, "alias_to_power")
    armies = _aliases(alias_map, "alias_to_army")
    characters = _aliases(alias_map, "alias_to_character")
    weapons = _aliases(alias_map, "alias_to_weapon")
    offices = _aliases(alias_map, "alias_to_office")
    return {
        "run_id": _public_run_id(alias_map.get("run_id", "")),
        "seed": int(alias_map.get("seed", 0)),
        "counts": {
            "regions": len(regions),
            "powers": len(powers),
            "armies": len(armies),
            "characters": len(characters),
            "weapons": len(weapons),
            "offices": len(offices),
        },
        "aliases": {
            "regions": regions,
            "powers": powers,
            "armies": armies,
            "characters": characters,
            "weapons": weapons,
            "offices": offices,
        },
    }


def _unknown(kind: str, value: str, fallback: str | None) -> str:
    if fallback is not None:
        return fallback
    raise ValueError(f"unknown {kind}: {value}")


def alias_region(alias_map: dict, region_id: str, *, fallback: str | None = None) -> str:
    canonical = canonical_region_id(str(region_id))
    return alias_map.get("region_to_alias", {}).get(canonical) or _unknown("region", region_id, fallback)


def unalias_region(alias_map: dict, alias: str, *, fallback: str | None = None) -> str:
    return alias_map.get("alias_to_region", {}).get(str(alias)) or _unknown("region alias", alias, fallback)


def alias_power(alias_map: dict, power_id: str, *, fallback: str | None = None) -> str:
    return alias_map.get("power_to_alias", {}).get(str(power_id)) or _unknown("power", power_id, fallback)


def unalias_power(alias_map: dict, alias: str, *, fallback: str | None = None) -> str:
    return alias_map.get("alias_to_power", {}).get(str(alias)) or _unknown("power alias", alias, fallback)


def alias_army(alias_map: dict, army_id_or_name: str, *, fallback: str | None = None) -> str:
    clean = canonical_army_reference(str(army_id_or_name).strip())
    return alias_map.get("army_to_alias", {}).get(clean) or _unknown("army", army_id_or_name, fallback)


def unalias_army(alias_map: dict, alias: str, *, fallback: str | None = None) -> str:
    return alias_map.get("alias_to_army", {}).get(str(alias)) or _unknown("army alias", alias, fallback)


def alias_character(alias_map: dict, character_id_or_name: str, *, fallback: str | None = None) -> str:
    clean = str(character_id_or_name).strip()
    return alias_map.get("character_to_alias", {}).get(clean) or _unknown("character", character_id_or_name, fallback)


def unalias_character(alias_map: dict, alias: str, *, fallback: str | None = None) -> str:
    return alias_map.get("alias_to_character", {}).get(str(alias)) or _unknown("character alias", alias, fallback)


def alias_weapon(alias_map: dict, weapon_id: str, *, fallback: str | None = None) -> str:
    clean = str(weapon_id).strip()
    return alias_map.get("weapon_to_alias", {}).get(clean) or _unknown("weapon", weapon_id, fallback)


def unalias_weapon(alias_map: dict, alias: str, *, fallback: str | None = None) -> str:
    return alias_map.get("alias_to_weapon", {}).get(str(alias)) or _unknown("weapon alias", alias, fallback)


def alias_office(alias_map: dict, office_id: str, *, fallback: str | None = None) -> str:
    """官职正名 → 本局洗牌别名 OFF##。office_person_context 应改用此函数替代自建顺序编号。"""
    return alias_map.get("office_to_alias", {}).get(str(office_id)) or _unknown("office", office_id, fallback)


def unalias_office(alias_map: dict, alias: str, *, fallback: str | None = None) -> str:
    return alias_map.get("alias_to_office", {}).get(str(alias)) or _unknown("office alias", alias, fallback)


__all__ = [
    "BlindAliasMap",
    "alias_army",
    "alias_character",
    "alias_office",
    "alias_power",
    "alias_region",
    "alias_weapon",
    "blind_alias_public_view",
    "build_blind_alias_map",
    "unalias_army",
    "unalias_character",
    "unalias_office",
    "unalias_power",
    "unalias_region",
    "unalias_weapon",
]
