"""Symbolic CoreID adapters for the historical-skin migration.

The active world still uses canonical historical keys during this migration.
This module only provides deterministic adapters so agent-facing layers can
refer to symbolic IDs without changing gameplay state.
"""

from __future__ import annotations

from typing import Any

from ming_world_engine.domain.armies import canonical_army_reference
from ming_world_engine.domain.offices import OFFICE_ORDER
from ming_world_engine.domain.regions import canonical_region_id


REGION_CORE_IDS: dict[str, str] = {
    "北直隶/京师": "R00",
    "山海关": "R01",
    "辽东/关宁": "R02",
    "东江/皮岛": "R03",
    "山东": "R04",
    "河南": "R05",
    "山西": "R06",
    "陕西": "R07",
    "四川": "R08",
    "湖广": "R09",
    "江南/南直隶": "R10",
    "江淮/淮扬": "R11",
    "蓟镇": "R12",
    "宣大": "R13",
    "沈阳/盛京": "R14",
    "赫图阿拉/建州": "R15",
    "福建": "R16",
    "两广": "R17",
}
CORE_REGION_IDS = {core: canonical for canonical, core in REGION_CORE_IDS.items()}

POWER_CORE_IDS: dict[str, str] = {
    "ming": "P00",
    "houjin": "P01",
    "guanning": "P02",
    "dongjiang_command": "P03",
    "rebels_shaanxi": "P04",
    "rebels_li_zicheng": "P05",
}
CORE_POWER_IDS = {core: canonical for canonical, core in POWER_CORE_IDS.items()}

ARMY_CORE_IDS: dict[str, str] = {
    "jingying": "A00",
    "dongjiang_garrison": "A01",
    "houjin_main": "A02",
    "guanning_army": "A03",
    "li_zicheng_band": "A04",
}
ARMY_NAME_CORE_IDS: dict[str, str] = {
    "京营": "A00",
    "东江镇兵": "A01",
    "后金主力": "A02",
    "关宁军": "A03",
    "李自成部": "A04",
}
CORE_ARMY_IDS = {core: canonical for canonical, core in ARMY_CORE_IDS.items()}

CHARACTER_CORE_IDS: dict[str, str] = {
    "chongzhen": "O00",
    "yuan_chonghuan": "O01",
    "mao_wenlong": "O02",
    "sun_chuanting": "O03",
    "zu_dashou": "O04",
    "huangtaiji": "O05",
    "li_zicheng": "O06",
    "zhang_xianzhong": "O07",
    "bi_ziyan": "O08",
    "han_kuang": "O09",
    "wang_chengen": "O10",
    "xu_guangqi": "O11",
    "sun_chengzong": "O12",
}
CHARACTER_NAME_CORE_IDS: dict[str, str] = {
    "崇祯": "O00",
    "袁崇焕": "O01",
    "毛文龙": "O02",
    "孙传庭": "O03",
    "祖大寿": "O04",
    "皇太极": "O05",
    "李自成": "O06",
    "张献忠": "O07",
    "毕自严": "O08",
    "韩爌": "O09",
    "王承恩": "O10",
    "徐光启": "O11",
    "孙承宗": "O12",
}
CORE_CHARACTER_IDS = {core: canonical for canonical, core in CHARACTER_CORE_IDS.items()}

ACTION_CORE_IDS: dict[str, str] = {
    "赈济": "relief",
    "剿匪": "suppress_rebels",
    "招抚": "pacify",
    "招安": "pacify",
    "加税": "raise_tax",
    "增饷": "frontier_pay",
    "核账": "audit",
    "整顿财税": "fiscal_reform",
    "财税": "fiscal_reform",
    "封锁": "blockade",
    "军事封锁": "blockade",
    "裁驿": "cut_transport",
    "募兵": "recruit",
    "练兵": "train",
    "配械": "equip",
    "补给": "resupply",
    "进军": "march",
    "攻击": "attack",
    "清丈": "land_survey",
    "核优免": "audit_exemption",
    "拨饷": "frontier_budget_extra",
    "裁宗禄": "cut_stipends",
    "空过": "pass",
    "派官": "dispatch_official",
    "调任": "transfer_official",
    "督师": "appoint_theater_commander",
    "任命": "appoint_office",
    "罢免": "dismiss_office",
    "召回": "recall_person",
    "派将": "assign_army_officer",
    "卸将": "remove_army_officer",
    "派太监": "dispatch_eunuch",
    "迁都": "relocate_capital",
    "建造": "build_facility",
    "升级": "upgrade_unit",
    "分兵": "split_army",
    "合兵": "merge_army",
}
CORE_ACTION_IDS: dict[str, str] = {
    "relief": "赈济",
    "suppress_rebels": "剿匪",
    "pacify": "招抚",
    "raise_tax": "加税",
    "frontier_pay": "增饷",
    "audit": "核账",
    "fiscal_reform": "整顿财税",
    "blockade": "封锁",
    "cut_transport": "裁驿",
    "recruit": "募兵",
    "train": "练兵",
    "equip": "配械",
    "resupply": "补给",
    "march": "进军",
    "attack": "攻击",
    "land_survey": "清丈",
    "audit_exemption": "核优免",
    "frontier_budget_extra": "拨饷",
    "cut_stipends": "裁宗禄",
    "pass": "空过",
    "dispatch_official": "派官",
    "transfer_official": "调任",
    "appoint_theater_commander": "督师",
    "appoint_office": "任命",
    "dismiss_office": "罢免",
    "recall_person": "召回",
    "assign_army_officer": "派将",
    "remove_army_officer": "卸将",
    "dispatch_eunuch": "派太监",
    "relocate_capital": "迁都",
    "build_facility": "建造",
    "upgrade_unit": "升级",
    "split_army": "分兵",
    "merge_army": "合兵",
}

WEAPON_CORE_IDS: dict[str, str] = {
    "红衣大炮": "heavy_cannon",
    "红夷大炮": "heavy_cannon",
    "大炮": "heavy_cannon",
    "火炮": "field_artillery",
    "佛郎机": "field_artillery",
    "火器": "firearm",
    "骑兵": "cavalry",
    "步兵": "infantry",
    "水师": "naval",
}
CORE_WEAPON_IDS: dict[str, str] = {
    "heavy_cannon": "红衣大炮",
    "field_artillery": "佛郎机",
    "firearm": "火器",
    "cavalry": "骑兵",
    "infantry": "步兵",
    "naval": "水师",
}

# 刀7 官职进符号核(R1):官职正名 → 稳定 CoreID F00..F17(跨局不变,= 第五类实体)。
# 与每局洗牌的 BlindAlias「OFF##」不同层:CoreID 稳定供 agent-facing 存储,盲名供决策 prompt。
OFFICE_CORE_IDS: dict[str, str] = {
    office_id: f"F{index:02d}" for index, office_id in enumerate(OFFICE_ORDER)
}
CORE_OFFICE_IDS: dict[str, str] = {core: office_id for office_id, core in OFFICE_CORE_IDS.items()}


def _lookup(mapping: dict[str, str], value: str, *, kind: str) -> str:
    clean = str(value or "").strip()
    if clean in mapping:
        return mapping[clean]
    raise ValueError(f"unknown {kind}: {value}")


def to_core_region_id(canonical_region: str) -> str:
    return _lookup(REGION_CORE_IDS, canonical_region_id(str(canonical_region)), kind="region")


def from_core_region_id(core_region_id: str) -> str:
    return _lookup(CORE_REGION_IDS, core_region_id, kind="core region")


def to_core_power_id(canonical_power: str) -> str:
    return _lookup(POWER_CORE_IDS, canonical_power, kind="power")


def from_core_power_id(core_power_id: str) -> str:
    return _lookup(CORE_POWER_IDS, core_power_id, kind="core power")


def to_core_army_id(canonical_army: str) -> str:
    clean = canonical_army_reference(str(canonical_army).strip())
    if clean in ARMY_CORE_IDS:
        return ARMY_CORE_IDS[clean]
    if clean in ARMY_NAME_CORE_IDS:
        return ARMY_NAME_CORE_IDS[clean]
    raise ValueError(f"unknown army: {canonical_army}")


def from_core_army_id(core_army_id: str) -> str:
    return _lookup(CORE_ARMY_IDS, core_army_id, kind="core army")


def to_core_character_id(canonical_character: str) -> str:
    clean = str(canonical_character or "").strip()
    if clean == "emperor":
        clean = "chongzhen"
    if clean in CHARACTER_CORE_IDS:
        return CHARACTER_CORE_IDS[clean]
    if clean in CHARACTER_NAME_CORE_IDS:
        return CHARACTER_NAME_CORE_IDS[clean]
    raise ValueError(f"unknown character: {canonical_character}")


def from_core_character_id(core_character_id: str) -> str:
    return _lookup(CORE_CHARACTER_IDS, core_character_id, kind="core character")


def to_core_action_kind(real_action_kind: str) -> str:
    return _lookup(ACTION_CORE_IDS, real_action_kind, kind="action")


def from_core_action_kind(core_action_kind: str) -> str:
    return _lookup(CORE_ACTION_IDS, core_action_kind, kind="core action")


def to_core_weapon_kind(canonical_weapon: str) -> str:
    return _lookup(WEAPON_CORE_IDS, canonical_weapon, kind="weapon")


def from_core_weapon_kind(core_weapon_kind: str) -> str:
    return _lookup(CORE_WEAPON_IDS, core_weapon_kind, kind="core weapon")


def to_core_office_id(office_id: str) -> str:
    return _lookup(OFFICE_CORE_IDS, office_id, kind="office")


def from_core_office_id(core_office_id: str) -> str:
    return _lookup(CORE_OFFICE_IDS, core_office_id, kind="core office")


def to_core_entity_id(value: str) -> tuple[str | None, str | None]:
    """Best-effort conversion from a canonical entity reference to CoreID.

    Returns ``(core_id, kind)`` where kind is one of region/power/army/character.
    Unknown or non-entity values return ``(None, None)``.
    """

    clean = str(value or "").strip()
    if not clean:
        return None, None
    if clean.startswith("region:"):
        clean = clean.split(":", 1)[1]
        try:
            return to_core_region_id(clean), "region"
        except ValueError:
            return None, None
    if clean.startswith("power:"):
        clean = clean.split(":", 1)[1]
        try:
            return to_core_power_id(clean), "power"
        except ValueError:
            return None, None
    if clean.startswith("official:"):
        clean = clean.split(":", 1)[1]
    if clean.startswith("character:"):
        clean = clean.split(":", 1)[1]
    if clean.startswith("army:"):
        clean = clean.split(":", 1)[1]
    for func, kind in (
        (to_core_region_id, "region"),
        (to_core_power_id, "power"),
        (to_core_army_id, "army"),
        (to_core_character_id, "character"),
    ):
        try:
            return func(clean), kind
        except ValueError:
            continue
    return None, None


def _registry_rows(ids: dict[str, str], *, kind: str, semantic_type: str, tags: list[str]) -> dict[str, dict[str, Any]]:
    return {
        core_id: {
            "kind": kind,
            "semantic_type": semantic_type,
            "tags": list(tags),
        }
        for core_id in sorted(ids.values())
    }


def build_core_entity_registry(world: dict | None = None) -> dict[str, Any]:
    """Return a JSON-serializable symbolic registry without skin labels."""

    del world
    return {
        "regions": {
            **_registry_rows(REGION_CORE_IDS, kind="region", semantic_type="region", tags=["spatial"]),
            "R02": {"kind": "region", "semantic_type": "frontier_region", "tags": ["frontier", "military"]},
            "R07": {"kind": "region", "semantic_type": "interior_region", "tags": ["interior", "unrest_prone"]},
        },
        "powers": {
            "P00": {"kind": "power", "semantic_type": "central_state", "tags": ["central"]},
            "P01": {"kind": "power", "semantic_type": "external_state", "tags": ["external", "hostile"]},
            "P02": {"kind": "power", "semantic_type": "frontier_command", "tags": ["frontier", "semi_autonomous"]},
            "P03": {"kind": "power", "semantic_type": "frontier_command", "tags": ["maritime", "semi_autonomous"]},
            "P04": {"kind": "power", "semantic_type": "rebel_power", "tags": ["rebel", "local"]},
            "P05": {"kind": "power", "semantic_type": "rebel_power", "tags": ["rebel", "mobile"]},
        },
        "armies": {
            "A00": {"kind": "army", "semantic_type": "capital_force", "tags": ["capital", "state"]},
            "A01": {"kind": "army", "semantic_type": "maritime_frontier_force", "tags": ["frontier", "maritime"]},
            "A02": {"kind": "army", "semantic_type": "external_main_force", "tags": ["external", "mobile"]},
            "A03": {"kind": "army", "semantic_type": "frontier_force", "tags": ["frontier", "semi_autonomous"]},
            "A04": {"kind": "army", "semantic_type": "rebel_band", "tags": ["rebel", "mobile"]},
        },
        "characters": {
            core_id: {"kind": "character", "semantic_type": "person", "tags": ["actor"]}
            for core_id in sorted(CHARACTER_CORE_IDS.values())
        },
        "weapons": {
            "heavy_cannon": {"kind": "weapon", "semantic_type": "siege_artillery", "tags": ["heavy", "artillery"]},
            "field_artillery": {"kind": "weapon", "semantic_type": "field_artillery", "tags": ["artillery"]},
            "firearm": {"kind": "weapon", "semantic_type": "firearm", "tags": ["ranged"]},
            "cavalry": {"kind": "weapon", "semantic_type": "cavalry", "tags": ["mobile"]},
            "infantry": {"kind": "weapon", "semantic_type": "infantry", "tags": ["line"]},
            "naval": {"kind": "weapon", "semantic_type": "naval", "tags": ["water"]},
        },
        "actions": {
            core_id: {"kind": "action", "semantic_type": "policy_action", "tags": ["order"]}
            for core_id in sorted(CORE_ACTION_IDS)
        },
    }


__all__ = [
    "ACTION_CORE_IDS",
    "ARMY_CORE_IDS",
    "CHARACTER_CORE_IDS",
    "CORE_ACTION_IDS",
    "CORE_ARMY_IDS",
    "CORE_CHARACTER_IDS",
    "CORE_POWER_IDS",
    "CORE_REGION_IDS",
    "CORE_WEAPON_IDS",
    "POWER_CORE_IDS",
    "REGION_CORE_IDS",
    "WEAPON_CORE_IDS",
    "build_core_entity_registry",
    "from_core_action_kind",
    "from_core_army_id",
    "from_core_character_id",
    "from_core_power_id",
    "from_core_region_id",
    "from_core_weapon_kind",
    "to_core_action_kind",
    "to_core_army_id",
    "to_core_character_id",
    "to_core_entity_id",
    "to_core_power_id",
    "to_core_region_id",
    "to_core_weapon_kind",
]
