"""设计债 A5：流寇实体化——raw_rebels 军队 + 装备率战力惩罚。

流寇裹挟兵(`manpower_model=="unrest"`，如 `li_zicheng_band`)出场后，此前只在
`LI_ZICHENG_SPAWN` 那一次性转移一笔存量（陕西 rebel_power → 军队 manpower），此后军队
manpower 就与所在省份 rebel_power 的后续消长完全脱钩——像一支"一次性铸模、此后自己
过日子"的正规军，跟设计稿 §6.4"农民军免费获得的是人，不是正规军"的原则不符。

这里补上持续的转移通道：只要这类军队仍是 active 且驻在某省，每月再从该省当月
rebel_power 里抽一部分裹挟进军队 manpower（转移，不复制——跟 A3 同样的存量-流量纪律，
走同一账目体系的新通道 `army_absorption`，方向与 `combat_loss` 相反）。

抽来的都是"生瓠子"(raw_rebels)——没有甲胄/训练，所以装备/训练读数按新旧兵力加权平均
被摊薄（复用 `army_actions.recruit_army` 已有的同款摊薄写法），直接压低
`effective_combat_power`（装备率战力惩罚——不需要新公式，现有 combat formula 已经把
equipment/training 算在内，这里只是让新增兵源不再"免费自带满编装备"）。

刹车：吸纳比例固定封顶（不随时间/规模累加），且只吃驻地本省当月 rebel_power——大股流寇
想靠这个吃满全国不安，得真的把军队开过去、一个省一个省吸，跟"进军"本身的月度节奏一样慢。
"""

from __future__ import annotations

from typing import Any

from ming_world_engine.config import feature_enabled
from ming_world_engine.rules.rebellion import _rebel_add

REBEL_ARMY_ABSORPTION_RATE = 0.20  # 每月从驻地省份当月 rebel_power 里转化进军队 manpower 的比例
RAW_REBEL_EQUIPMENT = 5.0          # 新裹挟兵自带装备水平(0-100 尺度)——几乎赤手，远低于任何正规军
RAW_REBEL_TRAINING = 15.0          # 新裹挟兵自带训练水平——乌合之众，但好歹能被裹挟着跟队跑


def run_rebel_army_absorption(world: dict[str, Any]) -> None:
    """月度：`manpower_model=="unrest"` 且 active 的军队，从驻地省份吸纳当月 rebel_power
    转入 manpower（存量转移，随之摊薄装备/训练读数）。需在 `run_rebellion` 定稿 net_delta
    之前调用（`ming_sketch.step()` 已排好序），使 `army_absorption` 计入当月账目。"""

    if not feature_enabled(world, "rebel_army_absorption"):
        return

    provinces = world.get("provinces", {})
    for army in world.get("armies", {}).values():
        if not isinstance(army, dict):
            continue
        if str(army.get("manpower_model", "cash")) != "unrest":
            continue
        if army.get("status") != "active":
            continue
        province = provinces.get(str(army.get("location", "")))
        if not isinstance(province, dict):
            continue
        rp = float(province.get("rebel_power", 0.0))
        if rp <= 0.0:
            continue

        absorbed = rp * REBEL_ARMY_ABSORPTION_RATE
        if absorbed <= 0.0:
            continue
        province["rebel_power"] = rp - absorbed
        _rebel_add(province, "army_absorption", absorbed)

        old_manpower = float(army.get("manpower", 0.0))
        new_manpower = old_manpower + absorbed
        if new_manpower > 0.0:
            army["equipment"] = (
                float(army.get("equipment", 0.0)) * old_manpower + RAW_REBEL_EQUIPMENT * absorbed
            ) / new_manpower
            army["training"] = (
                float(army.get("training", 0.0)) * old_manpower + RAW_REBEL_TRAINING * absorbed
            ) / new_manpower
        army["manpower"] = new_manpower


__all__ = [
    "REBEL_ARMY_ABSORPTION_RATE",
    "RAW_REBEL_EQUIPMENT",
    "RAW_REBEL_TRAINING",
    "run_rebel_army_absorption",
]
