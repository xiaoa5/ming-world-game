"""刀10 占领转化:占领的反作用力(维持费/抵抗/控制衰减/编户转正)。

修补"横扫内地却管不住"的缺口——此前只设计了"明朝失去"(沦陷省上缴归零、政令
不达),没设计"占领者得到/付出"。本模块给占领加三道账,让扩张不再是零成本纯收益:

1. 维持费:占领者每月按驻军规模从自家 treasury 付钱;付不起→驻军衰减。
2. 抵抗:沦陷省 misery/unrest 折算 resistance,驻军压不住则累积;到阈值→义军夺回
   (控制权回 owner,不需明军到场)。
3. 编户转正:占领者花钱+N 月把 controlled→owner;转化期抵抗加倍(risky);转正后
   才吃全额经济(run_houjin_economy 对 owned vs 仅 controlled 区别对待)。

**省级聚合缝(刀14)**:本模块只读省级控制/驻军/民困(occupied_regions + region 字段),
不读据点图。刀14 把省态变成据点聚合后,这里的读取语义不变、无需重写。

人心归附/剃发易服 = ③共识层,不在此做,留 CONVERSION_* 系数为缝。
"""

from __future__ import annotations

from typing import Any

from ming_world_engine.domain import are_hostile_camps
from ming_world_engine.rules.presence import active_armies_in_region
from ming_world_engine.rules.region_control import (
    MIN_OCCUPATION_GARRISON,
    MAX_OCCUPATION_GARRISON,
    controller_camp,
    owner_camp,
    _sync_power_controlled_regions,
)

# ── 糙值(待 sweep 校准) ──────────────────────────────────────
OCCUPATION_UPKEEP_RATE = 0.6        # 银/驻军/月:占领维持费率
GARRISON_DECAY_UNPAID = 0.75        # 付不起维持费 → 驻军 ×此(枯萎)
RESISTANCE_FROM_MISERY = 0.5        # 沦陷省 misery → 抵抗
RESISTANCE_FROM_UNREST = 0.3        # 沦陷省 unrest → 抵抗
GARRISON_SUPPRESS = 6.0             # 每驻军压制的抵抗量
CONVERSION_RESISTANCE_MULT = 2.0    # 转化期抵抗加倍
RESISTANCE_RECLAIM_MONTHS = 6       # 抵抗压不住累计达此 → 义军夺回
CONVERSION_MONTHS = 12              # 编户转正所需月数
CONVERSION_COST_PER_MONTH = 3.0     # 转化月度投入(从占领者库)
# 驻军要真有兵在:大军在则驻军随之厚,大军开走则只剩留守 token、逐月衰减。
GARRISON_FROM_ARMY = 0.15          # 占领者活跃军 × 此 = 可维系的驻军上限
GARRISON_ABSENT_DECAY = 0.7        # 占领区无占领者军 → 驻军 ×此(留守自然消减)
# 占领本身生怨(①物理:异族驻军/抢掠/差役,非③归附):占而不化则民怨逐月涨,逼出抵抗。
OCCUPATION_UNREST_GROWTH = 5.0     # 敌占且未转正 → unrest 每月 +此
OCCUPATION_UNREST_CAP = 100.0

# 设计债 B3(原 PR-027 残余)：编户转正是"控制权改判"的瞬间动作，但新占之地不会立刻
# 像本土一样出产——转正当月起步打折，此后 CONVERSION_FRICTION_MONTHS 个月内线性爬升
# 到满额(同转化期本身 12 月对称，糙值待 sweep)。未曾走过占领→转正流程的区域
# (`conversion_month` 缺省——原生本土/明境)恒为 1.0，不受影响。
CONVERSION_FRICTION_MONTHS = 12
CONVERSION_FRICTION_INITIAL = 0.5


def conversion_friction_multiplier(region: dict[str, Any], month: int) -> float:
    """转正后经济产出的摩擦折扣(1.0=满额)。挂在 `run_houjin_economy` 的编户转正税基项——
    这是转正后唯一还在跑的"占领后遗症"读面(占领期的抵抗/维持费循环在转正那一刻已经
    `_clear_occupation_state`、且区域不再落在 `occupied_regions()` 里，摩擦曲线接的
    正是这段真空)。"""

    conversion_month = region.get("conversion_month")
    if conversion_month is None:
        return 1.0
    elapsed = month - int(conversion_month)
    if elapsed >= CONVERSION_FRICTION_MONTHS:
        return 1.0
    if elapsed <= 0:
        return CONVERSION_FRICTION_INITIAL
    progress = elapsed / CONVERSION_FRICTION_MONTHS
    return CONVERSION_FRICTION_INITIAL + (1.0 - CONVERSION_FRICTION_INITIAL) * progress


def occupied_regions(world: dict[str, Any]) -> list[str]:
    """敌占区(owner 与 controller 阵营敌对)。省级读取 = 刀14 聚合缝。"""

    out: list[str] = []
    for region_id, region in world.get("regions", {}).items():
        if not isinstance(region, dict):
            continue
        o_camp = owner_camp(world, region_id)
        c_camp = controller_camp(world, region_id)
        if o_camp and c_camp and are_hostile_camps(o_camp, c_camp):
            out.append(region_id)
    return out


def _power_treasury(world: dict[str, Any], power_id: str | None) -> float:
    power = world.get("powers", {}).get(power_id)
    return float(power.get("treasury", 0.0)) if isinstance(power, dict) else 0.0


def _spend_power(world: dict[str, Any], power_id: str | None, amount: float) -> bool:
    """从占领者库扣 amount,够则扣并返 True,不够返 False(不扣负)。"""
    power = world.get("powers", {}).get(power_id)
    if not isinstance(power, dict):
        return False
    treasury = float(power.get("treasury", 0.0))
    if treasury + 1e-9 < amount:
        return False
    power["treasury"] = treasury - amount
    return True


def _clear_occupation_state(region: dict[str, Any]) -> None:
    region["occupation_unrest_months"] = 0
    region["occupation_conversion"] = 0.0
    region["occupation_converting"] = False


def _reclaim_to_owner(world: dict[str, Any], region_id: str, region: dict[str, Any]) -> dict[str, Any]:
    """义军夺回:控制权回法理 owner(不需明军到场)。占领者若仍有军在,下月可再夺
    (= 占领者必须把军队钉在此地才守得住,牵制其野战兵力 = 历史上的占不住)。"""
    owner_id = region.get("owner_id")
    region["controller_id"] = owner_id
    region["garrison_power_id"] = owner_id
    region["fiscal_owner_id"] = owner_id
    region["garrison_manpower"] = MIN_OCCUPATION_GARRISON
    region["mode"] = "administered"
    _clear_occupation_state(region)
    _sync_power_controlled_regions(world, region_id, owner_id)
    return {"type": "resistance_reclaim", "region_id": region_id, "to_controller": owner_id}


def _convert_to_owner(world: dict[str, Any], region_id: str, region: dict[str, Any], controller_id: str) -> dict[str, Any]:
    """编户转正:法理 owner 改判占领者,沦陷区变占领者真领土(转正才吃全税)。

    盖 `conversion_month` 戳(设计债 B3)——`run_houjin_economy` 拿它算摩擦衰减折扣，
    转正瞬间不是"从零到满"，是"打折起步、慢慢爬满"。
    """
    region["owner_id"] = controller_id
    region["fiscal_owner_id"] = controller_id
    region["mode"] = "administered"
    region["conversion_month"] = int(world.get("month", 0))
    _clear_occupation_state(region)
    return {"type": "occupation_converted", "region_id": region_id, "to_owner": controller_id}


def run_occupation_tick(world: dict[str, Any]) -> list[dict[str, Any]]:
    """月底占领动态:维持费 → 抵抗累积/夺回 → 编户转正。接在 run_region_control_tick 之后。"""

    month = int(world.get("month", 0))
    log = world.setdefault("occupation_log", [])
    changes: list[dict[str, Any]] = []

    for region_id in occupied_regions(world):
        region = world["regions"][region_id]
        controller_id = region.get("controller_id")

        # 0) 驻军随兵在/兵走升降:占领者有活跃军在 → 驻军厚(army×0.15,封顶);
        #    大军开走 → 只剩留守 token,逐月衰减 → 抛荒的占领守不住(刀10 修"扫过即据"退化)。
        garrison = float(region.get("garrison_manpower", 0.0))
        occupier_force = max(
            (float(a.get("manpower", 0.0)) for a in active_armies_in_region(world, region_id)
             if a.get("power_id") == controller_id),
            default=0.0,
        )
        if occupier_force > 0.0:
            garrison = min(MAX_OCCUPATION_GARRISON, max(garrison, occupier_force * GARRISON_FROM_ARMY))
        else:
            garrison = max(MIN_OCCUPATION_GARRISON, garrison * GARRISON_ABSENT_DECAY)
        region["garrison_manpower"] = round(garrison, 3)

        misery = float(region.get("misery", 0.0))
        unrest = float(region.get("unrest", 0.0))
        converting = bool(region.get("occupation_converting", False))

        # 1) 维持费:按驻军规模扣占领者库;付不起 → 驻军枯萎。
        upkeep = garrison * OCCUPATION_UPKEEP_RATE
        paid_upkeep = _spend_power(world, controller_id, upkeep)
        if not paid_upkeep:
            # 扣光残库、驻军衰减(占领者无力维系)。
            power = world.get("powers", {}).get(controller_id)
            if isinstance(power, dict):
                power["treasury"] = 0.0
            garrison = max(MIN_OCCUPATION_GARRISON, garrison * GARRISON_DECAY_UNPAID)
            region["garrison_manpower"] = round(garrison, 3)

        # 2) 占领生怨 + 抵抗:占而不化则民怨逐月涨;怨气折算 resistance,驻军压制;转化期加倍。
        unrest = min(OCCUPATION_UNREST_CAP, unrest + OCCUPATION_UNREST_GROWTH)
        region["unrest"] = unrest
        resistance = misery * RESISTANCE_FROM_MISERY + unrest * RESISTANCE_FROM_UNREST
        if converting:
            resistance *= CONVERSION_RESISTANCE_MULT
        net_resistance = resistance - garrison * GARRISON_SUPPRESS

        months = int(region.get("occupation_unrest_months", 0))
        if net_resistance > 0:
            months += 1
        else:
            months = max(0, months - 1)  # 压住了 → 冷却
        region["occupation_unrest_months"] = months

        if months >= RESISTANCE_RECLAIM_MONTHS:
            entry = {"month": month, **_reclaim_to_owner(world, region_id, region)}
            log.append(entry)
            changes.append(entry)
            continue

        # 3) 编户转正:仅在压得住(net_resistance<=0)且付得起转化费时推进。
        #    v1 自动推进(后金无玩家);L052 将把它做成显式 affordance。转化期抵抗加倍 = 风险。
        if net_resistance <= 0 and paid_upkeep and _spend_power(world, controller_id, CONVERSION_COST_PER_MONTH):
            region["occupation_converting"] = True
            progress = float(region.get("occupation_conversion", 0.0)) + 1.0
            region["occupation_conversion"] = progress
            if progress >= CONVERSION_MONTHS:
                entry = {"month": month, **_convert_to_owner(world, region_id, region, str(controller_id))}
                log.append(entry)
                changes.append(entry)
        else:
            region["occupation_converting"] = False

    return changes
