"""First deterministic historical anchor events for the late-Ming timeline."""

from __future__ import annotations

from ming_world_engine.rules.events import (
    AppointTheaterCommanderEffect,
    EventRule,
    LaunchCampaignEffect,
    ModifyCharacterEffect,
    ModifyConsensusEffect,
    ModifyLiaoEffect,
    ModifyPowerEffect,
    ModifyRegionEffect,
    PredicateRef,
    PredicateTree,
    ReleasePersonSeatEffect,
    RemoveOfficialEffect,
    SetFlagEffect,
    TimeWindow,
)


YUAN_LIAODONG_APPOINTMENT = EventRule(
    id="yuan_liaodong_appointment",
    title="袁崇焕受命督师蓟辽",
    kind="历史锚点",
    event_type="appointment",
    once=True,
    time_window=TimeWindow(1628, 1, 1628, 12),
    gate=PredicateTree(
        all=(
            PredicateRef("character.yuan_chonghuan.status", "==active"),
            PredicateRef("character.yuan_chonghuan.location", "==北直隶/京师"),
            PredicateRef("character.yuan_chonghuan.office", "!=蓟辽督师"),
            PredicateRef("flag.liaodong_commander_assigned", "==0"),
        ),
    ),
    effects=(
        AppointTheaterCommanderEffect("yuan_chonghuan", "辽东/关宁"),
        ModifyRegionEffect("辽东/关宁", {"unrest": -2.0}),
        SetFlagEffect("yuan_liaodong_appointment"),
    ),
    summary="袁崇焕出镇蓟辽，暂时压住关宁军心，并取得东江牵制线的节制名义。",
)


# 斩毛文龙的史实结算包（= 改挂 LaunchCampaignEffect 前的原 effects，逐项原样搬移；
# headless / 默认历史路径 parity 由测试锁死）。
MAO_WENLONG_DEFAULT_HISTORY_EFFECTS = (
    ModifyCharacterEffect(
        "mao_wenlong",
        {
            "status": "dead",
            "office": "身死东江",
            "location": "东江/皮岛",
            "authority_scope": (),
        },
    ),
    RemoveOfficialEffect("mao_wenlong"),
    ModifyRegionEffect(
        "东江/皮岛",
        {"unrest": 12.0, "devastation": 5.0, "bureaucracy": -0.05},
    ),
    ModifyPowerEffect("houjin", {"leverage": 5.0}),
    ModifyPowerEffect("guanning", {"cohesion": -3.0}),
    SetFlagEffect("mao_wenlong_killed"),
)


MAO_WENLONG_EVENT = EventRule(
    id="mao_wenlong",
    title="袁崇焕斩毛文龙",
    kind="历史锚点",
    event_type="execution",
    once=True,
    time_window=TimeWindow(1629, 6, 1629, 12),
    gate=PredicateTree(
        all=(
            PredicateRef("character.yuan_chonghuan.status", "==active"),
            PredicateRef("character.yuan_chonghuan.office", "==蓟辽督师"),
            PredicateRef("flag.yuan_has_dongjiang_authority", ">=1"),
            PredicateRef("character.mao_wenlong.status", "==active"),
            PredicateRef("character.mao_wenlong.location", "==东江/皮岛"),
        ),
    ),
    effects=(LaunchCampaignEffect("mao_wenlong"),),
    summary="东江镇失其主帅，牵制线震动，后金在辽东周边的战略余地上升。",
)


JISI_LUBIAN_DEFAULT_HISTORY_EFFECTS = (
    ModifyRegionEffect("北直隶/京师", {"unrest": 10.0, "devastation": 4.0}),
    ModifyRegionEffect("蓟镇", {"unrest": 10.0, "devastation": 4.0}),
    ModifyRegionEffect("宣大", {"unrest": 5.0, "devastation": 2.0}),
    ModifyLiaoEffect({"pressure": 15.0}),
    ModifyPowerEffect("houjin", {"leverage": 5.0}),
    SetFlagEffect("jisi_lubian"),
)


# Sprint 08D keeps these identifiers deliberately event-specific.  They are
# consumed by the pure debug/playtest diagnostic in ``rules.events``; they are
# not a generic event-DSL extension and never enter the Player projection.
JISI_LUBIAN_WHY_NOT_CODES = {
    "military_strength": "houjin_military_strength_insufficient",
    "main_destroyed": "houjin_main_destroyed",
    "main_routed": "houjin_main_routed",
    "main_not_active": "houjin_main_not_active",
    "manpower": "houjin_raid_force_depleted",
    "supply": "houjin_raid_logistics_unready",
    "morale": "houjin_raid_morale_unready",
    "mobility": "houjin_raid_mobility_unready",
    "already_occurred": "jisi_already_occurred",
}


JISI_LUBIAN_EVENT = EventRule(
    id="jisi_lubian",
    title="己巳之变",
    kind="历史锚点",
    event_type="raid",
    once=True,
    time_window=TimeWindow(1629, 11, 1630, 2),
    gate=PredicateTree(
        all=(
            PredicateRef("power.houjin.military_strength", ">=70"),
            PredicateRef("army.houjin_main.status", "==active"),
            PredicateRef("army.houjin_main.manpower", ">=20"),
            PredicateRef("army.houjin_main.supply", ">=40"),
            PredicateRef("army.houjin_main.morale", ">=40"),
            PredicateRef("army.houjin_main.mobility", ">=50"),
            PredicateRef("flag.jisi_lubian", "==0"),
        ),
    ),
    effects=(LaunchCampaignEffect("jisi_lubian"),),
    summary="后金绕道入塞，京畿震动，辽东压力与朝野疑惧同时抬升。",
)


# 袁崇焕下狱的史实结算包（同上：原 effects 原样搬移，parity 测试锁死）。
YUAN_XIALING_DEFAULT_HISTORY_EFFECTS = (
    ReleasePersonSeatEffect("yuan_chonghuan"),
    ModifyCharacterEffect(
        "yuan_chonghuan",
        {
            "status": "imprisoned",
            "office": "诏狱待审",
            "location": "北直隶/京师",
            "authority_scope": (),
        },
    ),
    RemoveOfficialEffect("yuan_chonghuan"),
    ModifyPowerEffect("guanning", {"cohesion": -8.0, "military_strength": -3.0}),
    ModifyRegionEffect("辽东/关宁", {"unrest": 5.0}),
    ModifyConsensusEffect({"orthodoxy": -2.0}),
    SetFlagEffect("yuan_chonghuan_imprisoned"),
)


YUAN_XIALING_EVENT = EventRule(
    id="yuan_xialing",
    title="袁崇焕下狱",
    kind="历史锚点",
    event_type="purge",
    once=True,
    time_window=TimeWindow(1629, 12, 1630, 3),
    gate=PredicateTree(
        all=(
            PredicateRef("flag.jisi_lubian", ">=1"),
            PredicateRef("character.yuan_chonghuan.status", "==active"),
            PredicateRef("character.yuan_chonghuan.office", "==蓟辽督师"),
        ),
    ),
    effects=(LaunchCampaignEffect("yuan_xialing"),),
    summary="己巳之后，袁崇焕被逮下狱，关宁军心受挫，朝廷合法性再受损。",
)


DEFAULT_HISTORICAL_EVENT_RULES = (
    YUAN_LIAODONG_APPOINTMENT,
    MAO_WENLONG_EVENT,
    JISI_LUBIAN_EVENT,
    YUAN_XIALING_EVENT,
)
