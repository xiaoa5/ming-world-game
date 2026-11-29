"""己巳之变 day-script data (T2c: multi-day decision chain).

设计约束（与 docs/r6_event_playable_and_tactical_mvp_plan.md §2-T2 对齐）:

- **历史选项分解守恒**: 三天各自 historical 选项的 effects 之和 == 原 lump 包
  ``JISI_LUBIAN_DEFAULT_HISTORY_EFFECTS``（rules/historical_events.py），由
  tests 逐字段锁死。day-0 直接选「默认历史」仍走 lump 包（headless/回归路径），
  逐日历史路径与它 parity。
- **历史选项永不打战斗**（纯脚本 effect）——这样 parity 才能精确成立；
  ``resolve_battle`` 只挂在非历史的主动选项上（emergent 结果）。
- **入塞偏师** ``jisi_raiders`` 是战役作用域军队: 「亲自指挥」时 spawn，
  结算时移除（北返出塞）。皇太极绕道蒙古的走廊在地图邻接里不存在，
  所以偏师按剧本移动（raider_setup），不走战略层机动。
- 节点存进 ``world["active_campaign"]["pending_decision"]`` 的只有展示字段
  （id/label/summary）; effects/battle 由驱动按 (day, choice_id) 从本表反查，
  避免把 dataclass 塞进 world。
- 每个 day-3 选项都带 ``SetFlagEffect("jisi_lubian")``——旗标闸住 once 语义
  与袁崇焕下狱链（yuan_xialing gate）。
"""

from __future__ import annotations

from dataclasses import asdict

from ming_world_engine.domain.armies import ArmyState
from ming_world_engine.rules.events import (
    ModifyArmyEffect,
    ModifyConsensusEffect,
    ModifyLiaoEffect,
    ModifyPowerEffect,
    ModifyRegionEffect,
    SetFlagEffect,
)

JISI_RAIDERS_ID = "jisi_raiders"
JISI_ATTACKER_ID = "guanning_army"

# campaign 注册表元数据（day-0 指挥选择节点；day_script/scoped_army 见文件末尾 + __init__.py
# 的 post-hoc 赋值——jisi_raider_army 定义在后面，字典字面量里引用不到）。
JISI_CAMPAIGN: dict = {
    "campaign_id": "jisi_lubian",
    "title": "己巳之变",
    "command_prompt": "己巳之变已触发：是否亲自指挥？",
    "command_options": (
        {
            "id": "default_history",
            "label": "默认历史",
            "summary": "按史实路线自动结算全役，保持历史锚点链。",
            "historical": True,
        },
        {
            "id": "human_command",
            "label": "亲自指挥",
            "summary": "进入战役沙盘，按日决断（三日决策链）。",
        },
    ),
}


def jisi_raider_army() -> dict:
    """入塞偏师（战役作用域）——骑兵重、无火炮、破口后锐气正盛。"""

    return asdict(
        ArmyState(
            id=JISI_RAIDERS_ID,
            name="入塞偏师",
            power_id="houjin",
            location="蓟镇",
            commander_id="huangtaiji",
            manpower=30.0,
            training=75.0,
            equipment=60.0,
            supply=70.0,
            morale=85.0,
            loyalty=90.0,
            mobility=85.0,
            unit_mix={"骑兵": 0.7, "步兵": 0.3},
            tags=("houjin", "raid"),
        )
    )


# 行军 = 走 C2 ModifyArmyEffect：改 location、加疲劳；cannon_lag=1 表示红夷炮
# 未随军到场（刀5c 语义：本役野战不计炮火力——历史上炮在宁远/关城头）。
def _march(region_id: str, fatigue: float) -> ModifyArmyEffect:
    return ModifyArmyEffect(
        JISI_ATTACKER_ID,
        fields={"location": region_id, "cannon_lag": 1},
        deltas={"fatigue": fatigue},
    )


JISI_DAY_SCRIPT: tuple[dict, ...] = (
    {
        "day": 1,
        "prompt": "己巳之变 · 第一日：喜峰口已破，遵化告急，虏骑直趋蓟镇。督师如何处置？",
        # 偏师破口，屯于蓟镇（spawn 已在蓟镇，无需移动）。
        "raider_setup": (),
        "options": (
            {
                "id": "rush_jizhen",
                "label": "驰援蓟镇",
                "summary": "史实：赵率教星夜驰援，边镇得援但损耗惨重，京师暂安。",
                "historical": True,
                "effects": (
                    ModifyRegionEffect("蓟镇", {"unrest": 10.0, "devastation": 4.0}),
                    ModifyLiaoEffect({"pressure": 5.0}),
                ),
                "battle": None,
            },
            {
                "id": "defend_capital",
                "label": "退保京师",
                "summary": "收缩兵力先固京师，蓟镇失救更受蹂躏，朝野已有闲话。",
                "historical": False,
                "effects": (
                    ModifyRegionEffect("蓟镇", {"unrest": 13.0, "devastation": 6.0}),
                    ModifyRegionEffect("北直隶/京师", {"unrest": 2.0}),
                    ModifyLiaoEffect({"pressure": 4.0}),
                    ModifyPowerEffect("houjin", {"leverage": 2.0}),
                ),
                "battle": None,
            },
            {
                "id": "field_zunhua",
                "label": "野战遵化",
                "summary": "亲率关宁军出关野战——锐气正盛的八旗，红夷炮又来不及随行。",
                "historical": False,
                "effects": (
                    _march("蓟镇", 8.0),
                    ModifyRegionEffect("蓟镇", {"unrest": 8.0, "devastation": 3.0}),
                    ModifyLiaoEffect({"pressure": 5.0}),
                ),
                "battle": {"attacker_id": JISI_ATTACKER_ID, "region_id": "蓟镇"},
            },
        ),
    },
    {
        "day": 2,
        "prompt": "己巳之变 · 第二日：虏骑越蓟镇而西，兵薄京师，九门戒严。督师如何处置？",
        # 偏师薄京师城下。
        "raider_setup": (
            ModifyArmyEffect(JISI_RAIDERS_ID, fields={"location": "北直隶/京师"}),
        ),
        "options": (
            {
                "id": "guangqumen",
                "label": "广渠门迎敌",
                "summary": "史实：背城列阵接战，挫其锋而不能歼，京畿仍遭劫掠。",
                "historical": True,
                "effects": (
                    ModifyRegionEffect("北直隶/京师", {"unrest": 10.0, "devastation": 4.0}),
                    ModifyLiaoEffect({"pressure": 5.0}),
                    ModifyPowerEffect("houjin", {"leverage": 3.0}),
                ),
                "battle": None,
            },
            {
                "id": "close_gates",
                "label": "闭门坚壁",
                "summary": "坚壁不出保全兵力，任虏骑蹂躏京畿外郭——朝野哗然，讥督师拥兵。",
                "historical": False,
                "effects": (
                    ModifyRegionEffect("北直隶/京师", {"unrest": 7.0, "devastation": 2.0}),
                    ModifyRegionEffect("蓟镇", {"unrest": 3.0, "devastation": 1.0}),
                    ModifyRegionEffect("宣大", {"unrest": 2.0, "devastation": 1.0}),
                    ModifyLiaoEffect({"pressure": 6.0}),
                    ModifyPowerEffect("houjin", {"leverage": 5.0}),
                    ModifyConsensusEffect({"orthodoxy": -1.0}),
                ),
                "battle": None,
            },
            {
                "id": "decisive_field",
                "label": "倾力决战",
                "summary": "尽起入卫之师城下决战（京营协同），胜负难料，师老兵疲。",
                "historical": False,
                "effects": (
                    _march("北直隶/京师", 6.0),
                    ModifyRegionEffect("北直隶/京师", {"unrest": 8.0, "devastation": 3.0}),
                    ModifyLiaoEffect({"pressure": 5.0}),
                ),
                "battle": {"attacker_id": JISI_ATTACKER_ID, "region_id": "北直隶/京师"},
            },
        ),
    },
    {
        "day": 3,
        "prompt": "己巳之变 · 第三日：虏骑饱掠，取道蓟镇北返出塞。督师如何处置？",
        # 满载北返：人困马乏、辎重拖累、分兵护掠获先行出塞——归师最虚弱的一刻
        # （殿后之师单薄 = manpower 减员，走 C2 脚本 effect，非凭空掉兵）。
        "raider_setup": (
            ModifyArmyEffect(
                JISI_RAIDERS_ID,
                fields={"location": "蓟镇"},
                deltas={
                    "manpower": -6.0,
                    "supply": -30.0,
                    "fatigue": 26.0,
                    "morale": -18.0,
                    "mobility": -35.0,
                },
            ),
        ),
        "options": (
            {
                "id": "let_slip",
                "label": "纵敌出塞",
                "summary": "史实：谨守要隘礼送出境，宣大沿边仍被扰掠，朝野疑惧交加。",
                "historical": True,
                "effects": (
                    ModifyRegionEffect("宣大", {"unrest": 5.0, "devastation": 2.0}),
                    ModifyLiaoEffect({"pressure": 5.0}),
                    ModifyPowerEffect("houjin", {"leverage": 2.0}),
                    SetFlagEffect("jisi_lubian"),
                ),
                "battle": None,
            },
            {
                "id": "pursue_retreat",
                "label": "尾击北返之敌",
                "summary": "衔尾追击辎重满载之敌——其人困马乏，或可挫其归师。",
                "historical": False,
                "effects": (
                    _march("蓟镇", 6.0),
                    ModifyRegionEffect("宣大", {"unrest": 5.0, "devastation": 2.0}),
                    ModifyLiaoEffect({"pressure": 4.0}),
                    SetFlagEffect("jisi_lubian"),
                ),
                "battle": {"attacker_id": JISI_ATTACKER_ID, "region_id": "蓟镇"},
            },
        ),
    },
)
