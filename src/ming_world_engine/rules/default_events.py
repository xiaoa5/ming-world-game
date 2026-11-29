"""Default package-level event rules used to prove the event layer."""

from __future__ import annotations

from ming_world_engine.rules.events import (
    EventRule,
    ModifyArmyEffect,
    ModifyCharacterEffect,
    ModifyPowerEffect,
    ModifyRegionEffect,
    PredicateRef,
    PredicateTree,
    SetFlagEffect,
)
from ming_world_engine.rules.historical_events import DEFAULT_HISTORICAL_EVENT_RULES
from ming_world_engine.rules.whatif_events import TAIWAN_EXPEDITION_EVENT


NORTH_THREE_UPRISING = EventRule(
    id="north_three_uprising",
    title="陕晋豫三省同起",
    kind="民变",
    event_type="pulse",
    once=True,
    gate=PredicateTree(
        all=(
            PredicateRef("region.shaanxi|shanxi|henan.unrest.min", ">=65"),
        ),
    ),
    effects=(SetFlagEffect("north_three_uprising"),),
    summary="陕西、山西、河南三地民变同时成势。",
)


LI_ZICHENG_SPAWN = EventRule(
    id="li_zicheng_spawn",
    title="李自成入伙",
    kind="流寇",
    event_type="spawn",
    once=True,
    gate=PredicateTree(
        all=(
            PredicateRef("character.li_zicheng.status", "==offstage"),
            PredicateRef("region.shaanxi.unrest", ">=70"),
            PredicateRef("region.shaanxi.misery", ">=45"),
            PredicateRef("region.shaanxi.rebel_power", ">=15"),
        ),
        any=(
            PredicateRef("region.shanxi.unrest", ">=55"),
            PredicateRef("region.henan.unrest", ">=55"),
        ),
    ),
    effects=(
        ModifyCharacterEffect(
            "li_zicheng",
            {"status": "active", "location": "陕西", "faction": "rebels"},
        ),
        # rebel_org 是"有名头目带队更齐整"的独立定性加成（不是存量转移，故仍为正）；
        # rebel_power 是转移进 li_zicheng_band 的燃料本体 —— 之前这里是 +8.0（跟军队层
        # +8.0 manpower 同时发生 = 无中生兵，总"流寇强度"凭空翻倍）。改成 -8.0，与
        # ModifyArmyEffect 的 +8.0 manpower 严格对应：陕西燃料转移进军队层，而非复制
        # （补上原注释里说"PR-020 再做"、之后一直没做的存量-流量账本）。
        ModifyRegionEffect("陕西", {"rebel_org": 0.10, "rebel_power": -8.0}),
        ModifyPowerEffect(
            "rebels_shaanxi",
            {"cohesion": 10.0, "military_strength": 8.0},
        ),
        ModifyArmyEffect(
            "li_zicheng_band",
            fields={
                "status": "active",
                "commander_id": "li_zicheng",
                "location": "陕西",
                "power_id": "rebels_li_zicheng",
            },
            deltas={"manpower": 8.0, "morale": 5.0},
        ),
    ),
    summary="陕西流寇火势成形，李自成作为具名头目出场。",
)


DEFAULT_EVENT_RULES = (
    NORTH_THREE_UPRISING,
    LI_ZICHENG_SPAWN,
    *DEFAULT_HISTORICAL_EVENT_RULES,
    TAIWAN_EXPEDITION_EVENT,
)
