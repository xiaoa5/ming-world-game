from __future__ import annotations

from ming_world_engine.rules._shared import clamp
from ming_world_engine.rules.region_control import (
    controller_camp,
    is_hostile_controlled_ming_region,
)


# PR-002 甲方案：unrest 是"火苗/民怨水位"，rebel_power 是"已成军的火势"。
# 民怨水位漫过 IGNITE 这条线，溢出的部分就结晶成 rebel_power。糙阈值，待跑出来再调。
IGNITE = 85.0

# 核心不变量（覆盖全部 rebel_power 增减通道，含设计债 A5 新增的 army_absorption）：
# rebel_power 没有任何外生/时间衰减；它只能经【明确命名的通道】变动——
# 饿损 starvation / 逃散 desertion / 封锁绞断 blockade(仅围堵成功) / 进剿 combat /
# 招抚 amnesty / 流寇实体化裹挟 army_absorption(rules/rebel_entification.py，转入具名军队
# manpower，转移不复制)。

# ── 流寇内生动力学（Rebel endogenous dynamics）──────────────────────────────
# 原则：rebel_power 没有任何外生/时间衰减。它只能经【明确命名的损耗通道】下降：
#   饿损 starvation / 逃散 desertion / 封锁绞断 blockade(仅围堵成功时) / 进剿 combat / 招抚 amnesty。
# 承载上限来自【粮食】——内生：一地能就食供养的流寇有限。封锁压低机动 → 粮道窄 → 饿损；
# 围堵不足只削机动、绝不直接砍火势（大寇破弱围）。糙系数，待 playtest 调。
REBEL_FOOD_NEED = 1.0           # 每点 rebel_power 每月口粮
REBEL_FORAGE_FRAC = 0.95        # 一地可供流寇就食的产出比例上限（× 支持度 × 机动度）
REBEL_FOOD_STOCK_MONTHS = 2.0   # 余粮最多囤几个月
REBEL_STARVE_FRAC = 0.5         # 当月粮食缺口比例 → 饿损/溃散的最大比例
REBEL_DESERT_FRAC = 0.25        # 缺粮 ∧ 涣散 ∧ 被困 三者俱劣时的最大逃散比例
REBEL_LOOT_RATE = 0.04          # 机动且有民众支持时，劫掠裹挟壮大（× 机动 × 支持）
REBEL_RECRUIT_CONV = 0.25       # 每月新兵池转为成军的比例
REBEL_POOL_COOL = 1.0           # 形势缓和时欲反之人每月散去（作用于 pool，非 rebel_power）
REBEL_MOBILITY_RECOVER = 0.25   # 未被封锁时机动度每月回升
REBEL_SPREAD_THRESHOLD = 30.0   # 火势超过此值才向邻省裹挟外溢
REBEL_SPREAD_RATE = 0.05        # 外溢比例（× 源省机动度）
BLOCKADE_CAP_PER_EFF = 1.0       # 每点封锁有效力度折算的"围堵容量"
BLOCKADE_CHOKE_FRAC = 0.12       # 围堵成功(容量 ≥ 火势)时，绞断补给的直接损耗比例
BLOCKADE_CONTAINED_MOBILITY = 0.05  # 围堵成功时机动度压到几乎为零（粮道近断 → 就食锐减 → 饿损）
BLOCKADE_PARTIAL_FLOOR = 0.30    # 围堵不足时机动度的下限（弱围困不住大寇）

# 地形难度：山险/边外难以合围（封锁容量打折），平原易围。
REBEL_TERRAIN = {
    "陕西": 0.80, "四川": 0.75, "宣大": 0.85, "蓟镇": 0.85,
    "山海关": 0.85, "辽东/关宁": 0.80, "东江/皮岛": 0.70,
}

# rebel_delta 账目通道（debug 核账；net_delta = Σ增益 − Σ损耗）。
REBEL_CHANNELS = (
    "recruitment", "neighbor_inflow", "loot_gain", "event_gain",
    "starvation_loss", "desertion_loss", "blockade_effect",
    "combat_loss", "army_absorption", "amnesty_absorption", "event_loss", "net_delta",
)


def _new_rebel_delta() -> dict:
    return {key: 0.0 for key in REBEL_CHANNELS}


def _rebel_add(province: dict, channel: str, amount: float) -> None:
    """把一笔 rebel_power 增减记入该省当月账目（step() 已在月初重置 rebel_delta；此处兜底）。"""
    bd = province.setdefault("rebel_delta", _new_rebel_delta())
    bd[channel] = bd.get(channel, 0.0) + amount


def _account_event_rebel_deltas(world: dict, before: dict[str, float]) -> None:
    """Record rebel_power changes caused by event effects into explicit channels."""

    for name, province in world["provinces"].items():
        current = province["rebel_power"]
        delta = current - before.get(name, current)
        if abs(delta) < 1e-9:
            continue

        bd = province.setdefault("rebel_delta", _new_rebel_delta())
        if delta > 0:
            bd["event_gain"] += delta
        else:
            bd["event_loss"] += -delta
        bd["net_delta"] = current - province.get("_rp_start", before.get(name, current))


def _has_fuel(province: dict) -> bool:
    # "流寇起"要有燃料才点得着：民困高、或已有成军的流寇。治好基本面(misery低、rebel清)的省点不着。
    return province["misery"] > 30 or province["rebel_power"] > 5


def fire_bandit(world: dict) -> None:
    for province in world["provinces"].values():
        if province["unrest"] > 65 and _has_fuel(province):
            province["unrest"] = clamp(province["unrest"] + 8)


def fire_spread(world: dict) -> None:
    provinces = world["provinces"]
    spread_targets: set[str] = set()
    for province in provinces.values():
        if province["unrest"] > 75:
            spread_targets.update(province["neighbors"])
    for target in spread_targets:
        if target in provinces:  # 跨阵营邻接（后金本土）不参与大明民变蔓延
            provinces[target]["unrest"] = clamp(provinces[target]["unrest"] + 6)


def fire_defect(world: dict) -> None:
    provinces = world["provinces"]
    for official in world["officials"].values():
        home = provinces[official["province"]]
        if official["loyalty"] < 40 and home["unrest"] > 50:
            official["loyalty"] = max(0.0, official["loyalty"] - 5.0)


def terrain_blockade_mult(name: str) -> float:
    """地形对封锁容量的折扣（<1 难围）。"""
    return REBEL_TERRAIN.get(name, 1.0)


# 流寇裹挟兵(manpower_model=="unrest"，如 li_zicheng_band)一旦作为真实军队上场，真实战斗的
# 损失之前完全不回流province级的抽象 rebel_power/rebel_org——两套表示各算各的，被打残的
# 具名军队跟"这省流寇有多强"的数字毫不相关。现在打通：真实战损复用既有 combat_loss 记账通道
# （跟省级"剿匪"旨意共用同一账目，核账口径一致），并让组织度也随真实战败下降（呼应
# run_rebellion 里挨饿→涣散的同款逻辑，"打输了也会涣散"）。
REBEL_ARMY_COMBAT_LOSS_ORG_PENALTY = 0.05


def record_rebel_army_combat_loss(world: dict, army: dict, losses: float) -> None:
    """把 manpower_model=="unrest" 军队的真实战损，按其当前 location 记回该省的
    rebel_power/rebel_org（无对应省份时安全 no-op，比如军队不在任何 province 里）。"""

    if losses <= 0.0:
        return
    if str(army.get("manpower_model", "cash")) != "unrest":
        return
    province = world.get("provinces", {}).get(str(army.get("location", "")))
    if not isinstance(province, dict):
        return
    rp = float(province.get("rebel_power", 0.0))
    reduced = min(rp, losses)
    if reduced <= 0.0:
        return
    province["rebel_power"] = rp - reduced
    _rebel_add(province, "combat_loss", reduced)
    province["rebel_org"] = max(0.0, float(province.get("rebel_org", 0.2)) - REBEL_ARMY_COMBAT_LOSS_ORG_PENALTY)


def run_rebellion(world: dict) -> None:
    """流寇内生动力学：rebel_power 无任何外生/时间衰减，只经【明确命名的损耗通道】下降。

    损耗：饿损 starvation（粮不足）/ 逃散 desertion（缺粮∧涣散∧被困）/
          封锁绞断 blockade_effect（仅围堵成功）/ 进剿 combat_loss / 招抚 amnesty_absorption。
    增益：招募 recruitment / 邻省裹挟 neighbor_inflow / 劫掠 loot_gain。
    承载上限内生于【粮食】：一地可就食供养的流寇有限；封锁压低机动 → 粮道窄 → 饿损。
    每省把当月各通道记入 province['rebel_delta']（net_delta = Σ增益 − Σ损耗）；
    combat_loss/amnesty_absorption/赈济 loot 已在 apply_action 记入同一账目。
    """
    provinces = world["provinces"]

    for name, province in provinces.items():
        bd = province.setdefault("rebel_delta", _new_rebel_delta())
        misery = province["misery"]
        dev = province["devastation"]
        P = province["rebel_power"]
        # 兜底：保证流寇内生状态存在（正常由 initial_world 设；防御测试里构造的部分 world）。
        province.setdefault("rebel_food", 0.0)
        province.setdefault("rebel_mobility", 1.0)
        province.setdefault("rebel_org", 0.2)
        province.setdefault("rebel_support", max(0.0, min(1.0, misery / 100.0)))
        province.setdefault("recruit_pool", 0.0)

        if (
            is_hostile_controlled_ming_region(world, name)
            and controller_camp(world, name) != "rebel_camp"
        ):
            bd["net_delta"] = 0.0
            continue

        # —— 民众向背：高民困→高支持；战乱残破折损支持。平滑收敛。——
        support_target = max(0.0, min(1.0, misery / 100.0 - dev / 300.0))
        province["rebel_support"] += (support_target - province["rebel_support"]) * 0.3
        support = province["rebel_support"]

        # —— 机动度：未被封锁每月回升；封锁按【围堵容量 vs 火势】压低 ——
        province["rebel_mobility"] = min(
            1.0, province["rebel_mobility"] + REBEL_MOBILITY_RECOVER
        )
        cap = province.get("_blockade_capacity", 0.0)
        if cap > 0.0:
            if P <= 1e-9 or cap >= P:  # 围堵成功：封死机动 + 绞断补给的直接损耗
                province["rebel_mobility"] = min(
                    province["rebel_mobility"], BLOCKADE_CONTAINED_MOBILITY
                )
                if P > 0.0:
                    choke = BLOCKADE_CHOKE_FRAC * P
                    P -= choke
                    bd["blockade_effect"] += choke
            else:  # 围堵不足：只部分压低机动，绝不直接砍火势（大寇破弱围）
                ratio = cap / P
                province["rebel_mobility"] = min(
                    province["rebel_mobility"], max(BLOCKADE_PARTIAL_FLOOR, 1.0 - 0.7 * ratio)
                )
        mobility = province["rebel_mobility"]

        # —— 欲反新兵池：民困/民变积累；形势缓和则散去（作用于 pool，非 rebel_power）——
        pool = province["recruit_pool"] + max(0.0, misery - 20.0) * 0.5 * (0.3 + 0.7 * support)
        if province["unrest"] >= IGNITE and misery > 20.0:
            seed = (province["unrest"] - IGNITE) * 0.5 + 4.0
            pool += seed
            province["unrest"] = max(IGNITE - 10.0, province["unrest"] - seed * 0.6)
        pool = max(0.0, pool - REBEL_POOL_COOL)

        # —— 招募：新兵池转为成军（增益）——
        recruitment = pool * REBEL_RECRUIT_CONV * (0.4 + 0.6 * support)
        pool -= recruitment
        province["recruit_pool"] = pool
        if recruitment > 0.0:
            P += recruitment
            bd["recruitment"] += recruitment

        # —— 劫掠裹挟：机动且有民众支持时壮大（增益）——
        loot = P * REBEL_LOOT_RATE * mobility * support
        if loot > 0.0:
            P += loot
            bd["loot_gain"] += loot

        # —— 口粮：就食容量(税基×支持×机动) vs 消耗(P×口粮)；不足且无余粮 → 饿损（损耗）——
        need = P * REBEL_FOOD_NEED
        food_shortfall_ratio = 0.0
        if P <= 0.0:
            province["rebel_food"] = 0.0
        else:
            forage_cap = province["tax_base"] * REBEL_FORAGE_FRAC * (0.3 + 0.7 * support)
            available = province["rebel_food"] + forage_cap * mobility
            if available >= need:
                province["rebel_food"] = min(
                    need * REBEL_FOOD_STOCK_MONTHS, available - need
                )
            else:
                food_shortfall_ratio = (need - available) / need
                starvation = REBEL_STARVE_FRAC * food_shortfall_ratio * P
                province["rebel_food"] = 0.0
                P -= starvation
                bd["starvation_loss"] += starvation

        # —— 组织度：吃饱渐强、挨饿涣散 ——
        if food_shortfall_ratio > 0.0:
            province["rebel_org"] = max(0.0, province["rebel_org"] - 0.10)
        elif P > 0.0:
            province["rebel_org"] = min(1.0, province["rebel_org"] + 0.05)

        # —— 逃散：缺粮 ∧ 涣散 ∧ 被困（机动失败）三者俱劣才显著（损耗）——
        if P > 0.0:
            low_food = food_shortfall_ratio
            low_org = max(0.0, 1.0 - province["rebel_org"])
            low_mob = max(0.0, 1.0 - mobility)
            desertion = REBEL_DESERT_FRAC * P * low_food * low_org * low_mob
            if desertion > 0.0:
                P -= desertion
                bd["desertion_loss"] += desertion

        province["rebel_power"] = max(0.0, min(999.0, P))

    # —— 邻省裹挟外溢（neighbor_inflow，增益）：火势够大且尚能机动才外溢（源省不扣减）——
    spread: dict[str, float] = {}
    for name, province in provinces.items():
        if (
            is_hostile_controlled_ming_region(world, name)
            and controller_camp(world, name) != "rebel_camp"
        ):
            continue
        if province["rebel_power"] > REBEL_SPREAD_THRESHOLD:
            leak = province["rebel_power"] * REBEL_SPREAD_RATE * province["rebel_mobility"]
            if leak > 0.0:
                for neighbor in province["neighbors"]:
                    if neighbor in provinces:  # 跨阵营邻接（后金本土）不接收流寇蔓延
                        spread[neighbor] = spread.get(neighbor, 0.0) + leak
    for name, gained in spread.items():
        if (
            is_hostile_controlled_ming_region(world, name)
            and controller_camp(world, name) != "rebel_camp"
        ):
            continue
        prov = provinces[name]
        prov["rebel_power"] = min(999.0, prov["rebel_power"] + gained)
        prov.setdefault("rebel_delta", _new_rebel_delta())["neighbor_inflow"] += gained

    # —— 各省 net_delta 定稿（= Σ增益 − Σ损耗）——
    for province in provinces.values():
        bd = province["rebel_delta"]
        bd["net_delta"] = (
            bd["recruitment"] + bd["neighbor_inflow"] + bd["loot_gain"] + bd["event_gain"]
            - bd["starvation_loss"] - bd["desertion_loss"]
            - bd["blockade_effect"] - bd["combat_loss"] - bd["army_absorption"]
            - bd["amnesty_absorption"] - bd["event_loss"]
        )


__all__ = [
    "IGNITE",
    "REBEL_ARMY_COMBAT_LOSS_ORG_PENALTY",
    "record_rebel_army_combat_loss",
    "REBEL_FOOD_NEED",
    "REBEL_FORAGE_FRAC",
    "REBEL_FOOD_STOCK_MONTHS",
    "REBEL_STARVE_FRAC",
    "REBEL_DESERT_FRAC",
    "REBEL_LOOT_RATE",
    "REBEL_RECRUIT_CONV",
    "REBEL_POOL_COOL",
    "REBEL_MOBILITY_RECOVER",
    "REBEL_SPREAD_THRESHOLD",
    "REBEL_SPREAD_RATE",
    "BLOCKADE_CAP_PER_EFF",
    "BLOCKADE_CHOKE_FRAC",
    "BLOCKADE_CONTAINED_MOBILITY",
    "BLOCKADE_PARTIAL_FLOOR",
    "REBEL_TERRAIN",
    "REBEL_CHANNELS",
    "_new_rebel_delta",
    "_rebel_add",
    "_account_event_rebel_deltas",
    "_has_fuel",
    "fire_bandit",
    "fire_spread",
    "fire_defect",
    "terrain_blockade_mult",
    "run_rebellion",
]
