from __future__ import annotations

from collections.abc import Collection

from ming_world_engine.config import feature_enabled
from ming_world_engine.domain.actions import PlayerAction
from ming_world_engine.rules._shared import _power_side
from ming_world_engine.rules.action_execution import apply_military_action
from ming_world_engine.rules.army_actions import is_sea_edge
from ming_world_engine.rules.occupation import conversion_friction_multiplier


HOUJIN_FORAGE_RATE = 0.15      # 仅占领(controlled)区:抢掠级薄收
HOUJIN_OWNED_TAX_RATE = 0.08   # 刀10：编户转正(owner=houjin)后才吃的全额税基收益


def run_houjin_economy(world: dict) -> None:
    """PR-026 slice A：后金简单经济——本土/占领区 forage → 后金库（八旗就地自给、低 shadow、效率高）。
    刀10：仅占领区只得抢掠级 forage×0.15；编户转正成本土(owner=houjin)后才吃 tax_base 全额——
    给"转正"一个真实回报，也让"占而不化"始终是薄利。后金越守住/扩张本土钱越多；丢本土则月入缩水。"""
    houjin = world.get("powers", {}).get("houjin")
    if not isinstance(houjin, dict):
        return
    month = int(world.get("month", 0))
    friction_enabled = feature_enabled(world, "conversion_friction")
    income = 0.0
    for region in world.get("regions", {}).values():
        if not isinstance(region, dict) or region.get("controller_id") != "houjin":
            continue
        income += float(region.get("forage_base", 0.0)) * HOUJIN_FORAGE_RATE
        if region.get("owner_id") == "houjin":  # 本土/已转正 → 加吃税基
            # 设计债 B3：新转正之地不会立刻像本土一样出产，摩擦折扣随时间平滑爬满
            # （原生本土从未走过占领→转正流程，`conversion_month` 缺省，折扣恒 1.0）。
            income += (
                float(region.get("tax_base", 0.0))
                * HOUJIN_OWNED_TAX_RATE
                * (
                    conversion_friction_multiplier(region, month)
                    if friction_enabled
                    else 1.0
                )
            )
    houjin["treasury"] = float(houjin.get("treasury", 0.0)) + income


# ── PR-026 slice B：势力 greedy 脑子（control_power policy seam + 回合行动相）─────────────
# 这道 control_power 缝就是将来 LLM 代理势力要插的同一口；现在填 greedy 规则。
def _houjin_controls(world: dict, region_id: str) -> bool:
    return world.get("regions", {}).get(region_id, {}).get("controller_id") == "houjin"


def _ming_army_in_region(world: dict, region_id: str) -> str | None:
    """该区内可被攻击的明方孤军（active），返回军名供 attack_army 解析。"""
    for army in world.get("armies", {}).values():
        if (
            isinstance(army, dict)
            and army.get("location") == region_id
            and army.get("status") == "active"
            and _power_side(str(army.get("power_id", ""))) == "ming"
        ):
            return str(army.get("name") or army.get("id"))
    return None


def _weakest_ming_neighbor(world: dict, region_id: str, has_navy: bool = False) -> str | None:
    """region_id 的明控邻区里最虚的一个（按 fortification + 驻军 估），供后金推进。
    无船(has_navy=False)则跳过海路边/岛屿——后金困陆地，不会再"游"去东江/皮岛。"""
    regions = world.get("regions", {})
    best, best_score = None, None
    for nb in regions.get(region_id, {}).get("neighbors", ()):
        if is_sea_edge(region_id, nb) and not has_navy:
            continue  # 无船不走海路/登岛
        region = regions.get(nb, {})
        if region.get("controller_id") == "houjin":
            continue
        if _power_side(str(region.get("controller_id", "ming"))) != "ming":
            continue
        score = float(region.get("fortification", 0.0)) + float(region.get("garrison_manpower", 0.0)) * 5.0
        if best_score is None or score < best_score:
            best, best_score = nb, score
    return best


HOUJIN_REINFORCE_THRESHOLD = 40.0  # 八旗兵力低于此 → 从本土募兵续力
HOUJIN_REINFORCE_AMOUNT = 80       # 募兵额（cost=额、gain=额/10=8 兵）；仅库银够时
HOUJIN_SIEGE_PATIENCE = 3          # 攻坚累计 >此 月仍未下 → 撤军（宁远红夷大炮硬骨头，别死磕）


def _houjin_greedy_policy(world: dict) -> list[PlayerAction]:
    """皇太极 greedy：溃军重整 → 续力 → 攻坚3月不下则撤 → 反扑孤军 → 补给 → 朝最虚陆地边镇推进。糙策略，待 playtest。"""
    main = world.get("armies", {}).get("houjin_main")
    if not isinstance(main, dict) or main.get("status") == "destroyed":
        return []
    loc = str(main.get("location", ""))
    status = main.get("status")
    treasury = float(world.get("powers", {}).get("houjin", {}).get("treasury", 0.0))
    actions: list[PlayerAction] = []

    if status == "routed":  # 溃军：不在后金控制区就撤回后金邻区重整；在控制区则原地整（不下命令）
        if not _houjin_controls(world, loc):
            for nb in world.get("regions", {}).get(loc, {}).get("neighbors", ()):
                if _houjin_controls(world, nb):
                    actions.append(PlayerAction("进军", actor="后金主力", province=nb))
                    break
        return actions
    if status != "active":
        return actions

    # 续力：八旗兵力掉了且后金库银够 → 从本土募兵（保持是个真威胁、不再枯死）。
    if float(main.get("manpower", 0.0)) < HOUJIN_REINFORCE_THRESHOLD and treasury >= HOUJIN_REINFORCE_AMOUNT:
        actions.append(PlayerAction("募兵", actor="后金主力", amount=HOUJIN_REINFORCE_AMOUNT))

    # 攻坚耐心：在未占下的敌区累计月数；占下则清零。>耐心月还没下（宁远）→ 撤回后金邻区、回头再来。
    if _houjin_controls(world, loc):
        main["siege_months"] = 0
    else:
        main["siege_months"] = int(main.get("siege_months", 0)) + 1
    if int(main.get("siege_months", 0)) > HOUJIN_SIEGE_PATIENCE:
        main["siege_months"] = 0
        for nb in world.get("regions", {}).get(loc, {}).get("neighbors", ()):
            if _houjin_controls(world, nb):
                actions.append(PlayerAction("进军", actor="后金主力", province=nb))  # 撤
                return actions
        return actions  # 无后金邻区可退（罕见）：本月仅续力，下月再议

    enemy = _ming_army_in_region(world, loc)  # 同区明军 → 攻它
    if enemy:
        actions.append(PlayerAction("攻击", actor="后金主力", target=enemy))
        return actions

    if treasury >= 25.0 and float(main.get("supply", 0.0)) < 55.0:  # 有钱且补给低 → 补给
        actions.append(PlayerAction("补给", actor="后金主力", amount=20))

    has_navy = float((main.get("unit_mix") or {}).get("水师", 0.0)) > 0.0  # 后金无船 → 困陆地
    target = _weakest_ming_neighbor(world, loc, has_navy)  # 朝最虚明控陆地邻区推进（辽东→山海关→…→北京）
    if target:
        actions.append(PlayerAction("进军", actor="后金主力", province=target))
    return actions


# ── 设计债 A5（流寇实体化）：流寇 control_power——直接照后金抄同一道缝 ─────────────
# 流寇比皇太极朴素得多：没有本部可退（溃则原地整）、没有金库可补给（manpower 靠
# rules/rebel_entification.py 的月度裹挟通道续，不靠花钱募兵）。唯一决策 = 打谁/去哪，
# 复用 _ming_army_in_region/_weakest_ming_neighbor——这两个 houjin 时代写的 helper
# 本就不含 houjin 专属逻辑（只按"是否明方"筛选），可直接照抄不改。
REBEL_ARMY_BY_POWER: dict[str, str] = {"rebels_li_zicheng": "li_zicheng_band"}


def _rebel_greedy_policy(world: dict, power_id: str) -> list[PlayerAction]:
    """流寇 greedy：溃则原地整（不下命令）；活跃则同区遇明军就打，否则朝最虚明控陆地
    邻区裹挟推进（流寇无船，has_navy 恒 False）。"""
    army_id = REBEL_ARMY_BY_POWER.get(power_id)
    army = world.get("armies", {}).get(army_id) if army_id else None
    if not isinstance(army, dict) or army.get("status") != "active":
        return []
    loc = str(army.get("location", ""))
    actor_name = str(army.get("name") or army_id)

    enemy = _ming_army_in_region(world, loc)
    if enemy:
        return [PlayerAction("攻击", actor=actor_name, target=enemy)]

    target = _weakest_ming_neighbor(world, loc, has_navy=False)
    if target:
        return [PlayerAction("进军", actor=actor_name, province=target)]
    return []


def control_power(world: dict, power_id: str) -> list[PlayerAction]:
    """某势力本月要下的军事命令（greedy 规则；将来可换 *_llm_policy——同一道 seam，零结构改动）。"""
    if power_id == "houjin":
        return _houjin_greedy_policy(world)
    if power_id in REBEL_ARMY_BY_POWER:
        return _rebel_greedy_policy(world, power_id)
    return []


# 哪些势力由 AI 驱动（非玩家）。藩镇后续加；玩家方(ming)不在此。
AI_POWER_IDS: tuple[str, ...] = ("houjin", "rebels_li_zicheng")


def run_powers_act(
    world: dict,
    *,
    suppressed_power_ids: Collection[str] = (),
) -> None:
    """step 的「各势力行动」相：非玩家 greedy 势力各下其军事命令（替代旧 HOUJIN_IMPULSES 定时器）。"""
    if not world.get("ai_powers_enabled", True):  # 静态势力模式（测试 / 无对手沙盒）
        return
    for power_id in AI_POWER_IDS:
        # Suppression is deliberately checked before control_power(): the
        # Houjin greedy policy updates siege_months while deciding, so merely
        # discarding its returned actions would still leak a second turn.
        if power_id in suppressed_power_ids:
            continue
        for action in control_power(world, power_id):
            apply_military_action(world, action)


__all__ = [
    "HOUJIN_FORAGE_RATE",
    "HOUJIN_OWNED_TAX_RATE",
    "run_houjin_economy",
    "_houjin_controls",
    "_ming_army_in_region",
    "_weakest_ming_neighbor",
    "HOUJIN_REINFORCE_THRESHOLD",
    "HOUJIN_REINFORCE_AMOUNT",
    "HOUJIN_SIEGE_PATIENCE",
    "_houjin_greedy_policy",
    "REBEL_ARMY_BY_POWER",
    "_rebel_greedy_policy",
    "control_power",
    "AI_POWER_IDS",
    "run_powers_act",
]
