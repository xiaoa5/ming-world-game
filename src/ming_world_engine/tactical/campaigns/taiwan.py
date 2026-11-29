"""跨海远征台湾 day-script data (R7 E2)。

用户拍板的设计（对齐 己巳之变 的通用套路）：出征触发只看"军队在福建"（登陆
跳板/泉州出海），不像己巳那样是史实必发的锚点——台湾远征是纯 what-if，
**史实=没打**，所以 day-0「默认历史」= 单纯的"作罢"（真无事发生），不像
己巳/袁案那样对应一段真实发生过的历史结算包。

与 jisi.py 的关键差异（也是 campaign.py 本次泛化要接住的两点）：
- 没有战役专属偏师(scoped_army)——远征军是玩家既有的一支明军，登陆前后都还在，
  不是即生即灭。远征军 id 在「出征」那一刻才动态绑定（"resolve_army" 钩子，见
  `tactical/campaign.py` 的 `active["bound_army_id"]`），故 day_script 的
  effects/battle 里凡是指远征军的地方都用哨兵 `"$campaign_army"`
  （必须与 `tactical/campaign.py` 的 `CAMPAIGN_ARMY_TOKEN` 字面量一致）。
- 战斗对手是常驻的 `dutch_garrison`（E1），不是靠 scoped_army 兜底的隐含默认——
  battle spec 显式带 `"defender_id"`。
- 强攻(assault)是本战役的终局分支之一：无论输赢都当场结算，不进入 day-3
  （`"terminal": True`，campaign.py 泛化点）；赢/输走不同的追加 effects
  （`"battle_win_effects"` / `"battle_loss_effects"`，同一泛化点）。
- 劝降(parley)一律得到拒降并终止本次尝试：远征军返回福建，绝不进入 day-3
  受降或产生征服。只有围城后的受降、或强攻胜利可以征服台湾。
"""

from __future__ import annotations

from typing import Any

from ming_world_engine.rules.events import (
    AppendTradeRouteEffect,
    GrantUnitUpgradeEffect,
    ModifyArmyEffect,
    ModifyConsensusEffect,
    ModifyRegionEffect,
    ModifyWorldEffect,
    SetFlagEffect,
    UnlockTechEffect,
)
from ming_world_engine.rules.whatif_events import (
    taiwan_expedition_readiness,
    taiwan_expedition_ready_army_ids,
)

TAIWAN_REGION_ID = "台湾/大员"
DUTCH_GARRISON_ID = "dutch_garrison"

# 必须与 tactical/campaign.py 的 CAMPAIGN_ARMY_TOKEN 字面量一致（避免循环 import，
# 两处各自持有同一个字符串常量，而非互相 import）。
_CAMPAIGN_ARMY_TOKEN = "$campaign_army"

TRADE_ROUTE_FULL_VALUE = 8.0
ASSAULT_DISCOUNT = 0.9  # 强攻胜=全额奖励打 9 折（省下的是耐心围城不用打这一仗的代价）


def resolve_taiwan_expedition_army(world: dict[str, Any]) -> str | None:
    """Bind the first fully ready formation from the shared event helper.

    Rechecking the pure readiness fact prevents a stale campaign offer from
    binding ordinary infantry after its prerequisite world facts changed.
    """

    if not taiwan_expedition_readiness(world)["ready"]:
        return None
    candidates = taiwan_expedition_ready_army_ids(world)
    return candidates[0] if candidates else None


def _conquest_effects(discounted: bool) -> tuple[Any, ...]:
    """受降结算(全额或强攻 9 折)：台湾易手明廷(不进 provinces)、开商路、解锁西洋火器科技、
    赠法国炮升级、共识改革得势/正统受挫、旗标 taiwan_conquered。强攻多一笔风兵劫掠的 devastation。
    """

    trade_value = round(TRADE_ROUTE_FULL_VALUE * ASSAULT_DISCOUNT, 2) if discounted else TRADE_ROUTE_FULL_VALUE
    effects: list[Any] = [
        ModifyRegionEffect(
            TAIWAN_REGION_ID,
            {},
            fields={"owner_id": "ming", "controller_id": "ming", "fiscal_owner_id": "ming"},
        ),
        ModifyArmyEffect(DUTCH_GARRISON_ID, fields={"status": "offstage"}),
        AppendTradeRouteEffect(
            {
                "id": "dutch_route",
                "name": "荷兰商路",
                "kind": "sea",
                "value": trade_value,
                "enabled": True,
                "endpoints": ("江南/南直隶", "台湾/大员"),
            }
        ),
        UnlockTechEffect("西洋火器"),
        GrantUnitUpgradeEffect("ming", "法国炮"),
        ModifyConsensusEffect({"orthodoxy": -3.0, "reform": 2.0}),
        SetFlagEffect("taiwan_conquered"),
    ]
    if discounted:
        effects.append(ModifyRegionEffect(TAIWAN_REGION_ID, {"devastation": 4.0}))
    return tuple(effects)


_ASSAULT_LOSS_EFFECTS: tuple[Any, ...] = (
    # 远征军已被 resolve_battle 判 routed（自然结果，写进 battle_log/army 状态，此处不重复扣）；
    # 额外的是政治后果："祖宗成法不可违"得势。冷却复用 EventRule 原生 cooldown_months，
    # 不再额外区分"作罢"与"强攻败"的冷却时长(简化，糙值——差异只是节奏细节)。
    ModifyConsensusEffect({"orthodoxy": 2.0}),
)


TAIWAN_CAMPAIGN: dict = {
    "campaign_id": "taiwan_expedition",
    "title": "跨海远征台湾",
    "command_prompt": "荷兰人据台湾大员，福建已有兵马可渡。是否跨海远征？",
    "command_options": (
        {
            "id": "default_history",
            "label": "作罢",
            "summary": "终究没有跨海远征——荷兰人仍据台湾，商路未通(史实如此)。",
            "historical": True,
        },
        {
            "id": "human_command",
            "label": "出征台湾",
            "summary": "跨海远征台湾大员，逐日决断攻取热兰遮(what-if，无对应史实结算)。",
        },
    ),
    # 无 scoped_army：远征军是既有明军，登陆前后都还在，不即生即灭。
    "resolve_army": resolve_taiwan_expedition_army,
}


TAIWAN_DAY_SCRIPT: tuple[dict, ...] = (
    {
        "day": 1,
        "prompt": "跨海远征 · 第一日：大军自福建泉州扬帆东渡，直指台湾大员。",
        "raider_setup": (),  # 无战役作用域偏师
        "options": (
            {
                "id": "cross_sea",
                "label": "渡海",
                "summary": "跨海登陆台湾大员，逼近热兰遮城。",
                "historical": True,
                "effects": (
                    ModifyArmyEffect(
                        _CAMPAIGN_ARMY_TOKEN,
                        fields={"location": TAIWAN_REGION_ID},
                        deltas={"supply": -15.0, "fatigue": 10.0},
                    ),
                    ModifyWorldEffect(
                        {"treasury": -100.0},
                        fiscal_channel="taiwan_expedition_cost",
                        fiscal_source_kind="campaign",
                        fiscal_source_id="taiwan_expedition",
                        fiscal_ledger_key="action_spending",
                        fiscal_campaign_id="taiwan_expedition",
                        fiscal_day=1,
                        fiscal_choice="cross_sea",
                    ),
                ),
                "battle": None,
            },
        ),
    },
    {
        "day": 2,
        "prompt": "跨海远征 · 第二日：大军已抵台湾大员，热兰遮城下。荷兰人凭棱堡固守。督师如何处置？",
        "raider_setup": (),
        "options": (
            {
                "id": "siege",
                "label": "围而不攻",
                "summary": "长期围困，坐困荷军粮道——己方亦损耗，需耐心。",
                "historical": True,
                "effects": (
                    ModifyArmyEffect(_CAMPAIGN_ARMY_TOKEN, deltas={"supply": -20.0}),
                    ModifyArmyEffect(DUTCH_GARRISON_ID, deltas={"supply": -40.0}),
                    SetFlagEffect("taiwan_siege"),
                ),
                "battle": None,
            },
            {
                "id": "assault",
                "label": "炮击强攻",
                "summary": "径直炮击强攻热兰遮——胜则速下、败则师老兵疲，此役当场见分晓。",
                "historical": False,
                "effects": (),
                "battle": {
                    "attacker_id": _CAMPAIGN_ARMY_TOKEN,
                    "defender_id": DUTCH_GARRISON_ID,
                    "region_id": TAIWAN_REGION_ID,
                },
                "battle_win_effects": _conquest_effects(discounted=True),
                "battle_loss_effects": _ASSAULT_LOSS_EFFECTS,
                "terminal": True,
            },
            {
                "id": "parley",
                "label": "劝降",
                "summary": "遣使劝降——荷兰人恃棱堡拒降，远征军耗费供给后返回福建。",
                "historical": False,
                "effects": (
                    ModifyArmyEffect(
                        _CAMPAIGN_ARMY_TOKEN,
                        fields={"location": "福建"},
                        deltas={"supply": -10.0},
                    ),
                ),
                "battle": None,
                "terminal": True,
            },
        ),
    },
    {
        "day": 3,
        "prompt": "跨海远征 · 第三日：城中乏粮，荷兰守军难以为继，遣使请降。",
        "raider_setup": (),
        "options": (
            {
                "id": "accept_surrender",
                "label": "受降",
                "summary": "荷兰守军粮尽请降，热兰遮易手——多拖一月，己方亦有损耗。",
                "historical": True,
                "effects": (
                    (ModifyArmyEffect(_CAMPAIGN_ARMY_TOKEN, deltas={"supply": -10.0}),)
                    + _conquest_effects(discounted=False)
                ),
                "battle": None,
            },
        ),
    },
)


__all__ = [
    "DUTCH_GARRISON_ID",
    "TAIWAN_CAMPAIGN",
    "TAIWAN_DAY_SCRIPT",
    "TAIWAN_REGION_ID",
    "resolve_taiwan_expedition_army",
]
