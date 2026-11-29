from __future__ import annotations

import random

from ming_world_engine.rules._shared import clamp
from ming_world_engine.rules.dushi import (
    LIAO_PAYROLL_RECOVERY_ARREARS,
    liaodong_debt_accounts,
    run_dushi_budget,
)
from ming_world_engine.rules.personnel import capable_agent
from ming_world_engine.rules.region_control import (
    fiscal_remit_factor,
    is_ming_administerable,
)


CENTRAL_ADMIN_UPKEEP = 90.0   # 行政+常备军
LIAO_START_MONTH = 6
LIAO_BASE = 12.0
LIAO_FUNDED_PRESSURE_RECOVERY = 1.5
LIAO_PRESSURE_COST = 35.0  # pressure 满格(100)时叠加的辽饷分量
HOUJIN_IMPULSES = {12: 15.0, 24: 20.0, 36: 25.0}  # 后金大举进攻：在这些月离散推高辽东压力

COMMERCIAL_RATE = 0.07   # 商业税率：让商业税 ≈ 田税×0.45 = 明显但次要的出路（非财政主力）。糙值待 playtest。


# 设施对商业税的乘子（刀4b 建造后生效；4a 各区 facilities 为空 → 1.0）。
_COMMERCIAL_FACILITY_BONUS = {"市舶司": 0.5, "钞关": 0.4}


def _commercial_facility_mult(province: dict) -> float:
    return 1.0 + sum(
        _COMMERCIAL_FACILITY_BONUS.get(fac, 0.0) for fac in province.get("facilities", ())
    )


def _trade_route_income(world: dict) -> float:
    """商道关税：每条 enabled 商道，两端皆 ming 控制才通；按端点残破折损。"""
    regions = world.get("regions", {})
    inc = 0.0
    for route in world.get("trade_routes", ()):
        ends = route.get("endpoints", ())
        if not route.get("enabled", True) or not ends:
            continue
        dev_sum = 0.0
        if all(
            isinstance(regions.get(r), dict) and regions[r].get("controller_id") == "ming"
            for r in ends
        ):
            dev_sum = sum(float(regions[r].get("devastation", 0.0)) for r in ends)
            inc += float(route.get("value", 0.0)) * max(0.0, 1.0 - dev_sum / len(ends) / 150.0)
    return inc


def _collect_commercial_tax(world: dict) -> float:
    """商业税 = Σ administerable 省(commercial_base×率×残破折损×隐流×设施) + 商道关税。"""
    total = 0.0
    for name, province in world["provinces"].items():
        base = float(province.get("commercial_base", 0.0))
        if base <= 0.0 or not is_ming_administerable(world, name):
            continue
        dev_penalty = max(0.40, 1.0 - float(province.get("devastation", 0.0)) / 200.0)
        dark = float(province.get("dark_flow", 0.0))
        total += base * COMMERCIAL_RATE * dev_penalty * (1.0 - 0.4 * dark) * _commercial_facility_mult(province)
    return total + _trade_route_income(world)


# PR-022 漏损泵（只算不搬）：projected_leakage = leakage_pressure × registered_base × 此系数。
# PR-022 默认【不真实搬移】register→hidden（避免在没有清丈动作前再造一个只下滑的死亡螺旋）；
# 真正搬移留 PR-023 与清丈同批上。
LEAKAGE_PROJECT_COEF = 0.01


def _update_reserve_ledger(world: dict, central_due: float) -> None:
    """PR-022 储备账（只读）：刷新 register/hidden/lost 总量 + 漏损诊断。

    漏损泵【只算不搬】：本 PR 不把 registered 搬进 hidden（留 PR-023 与清丈同批），故各省储备 stock
    本月不变、last_reserve_delta=0。遵存量-流量纪律：储备 stock 只能经命名 channel（清丈/逃亡，PR-023+）
    变动；这里只做诊断读数，绝不改 stock。
    """
    provinces = world["provinces"]
    reg_total = hid_total = lost_total = 0.0
    pressure_sum = projected_total = effective_reg = 0.0
    n = 0
    for province in provinces.values():
        reg = float(province.get("registered_base", province.get("tax_base", 0.0)))
        hid = float(province.get("hidden_base", 0.0))
        lost = float(province.get("lost_base", 0.0))
        dark = float(province.get("dark_flow", 0.0))
        # 漏损压力 0~1：册内逃税率 + 失序 + 民困 越高，越多册田被挤向投献/脱册。
        pressure = max(0.0, min(1.0,
            0.55 * (dark / 0.60)
            + 0.25 * (float(province.get("unrest", 0.0)) / 100.0)
            + 0.20 * (float(province.get("misery", 0.0)) / 100.0)
        ))
        province["leakage_pressure"] = pressure
        # PR-024：last_reserve_delta 由 step 月初清零、清丈在 apply_action 里累加；这里只读不清。
        reg_total += reg
        hid_total += hid
        lost_total += lost
        pressure_sum += pressure
        projected_total += pressure * reg * LEAKAGE_PROJECT_COEF
        effective_reg += reg * (1.0 - dark)
        n += 1
    liao_cost = float(world.get("liao", {}).get("cost", 0.0))
    f = world.get("last_fiscal", {})
    world["last_reserve_ledger"] = {
        "registered_base_total": reg_total,
        "hidden_base_total": hid_total,
        "lost_base_total": lost_total,
        "leakage_pressure_avg": (pressure_sum / n) if n else 0.0,
        "projected_leakage": projected_total,
        # 固定索取 ÷ 有效册田 = 摊派压力指数（死亡螺旋指标，只读）。
        "taxpayer_burden_index": (central_due + liao_cost) / max(effective_reg, 1e-9),
        "zonglu_due": f.get("zonglu_due", 0.0),
        "zonglu_paid": f.get("zonglu_paid", 0.0),
        "zonglu_shortfall": f.get("zonglu_shortfall", 0.0),
    }


def run_economy(world: dict, rng: random.Random) -> None:
    provinces = world["provinces"]
    officials = world["officials"]

    for province in provinces.values():
        province.pop("_fired_this_month", None)

    regional_remit_total = 0.0
    for name, province in provinces.items():
        # 地方自给自足、上缴盈余：产出(税基×收得上来的比例×战乱折损)先扣本省开销(民困/剿乱/残破都吃钱)，
        # 剩下的才上缴中央。乱省上缴趋零，需中央倒贴（玩家用赈济/增饷出）。
        # A4：capture_rate 随 capture_bonus 抬高（长期财政改革有斜率、封顶防无限提款）。
        # A5：devastation 既压低产出(dev_penalty)，又抬高本省开销(残破要赈)。
        dev_penalty = max(0.50, 1.0 - province["devastation"] / 200.0)
        gross = province["tax_base"] * (1.0 - province["dark_flow"]) * dev_penalty
        capture_rate = 0.10 + province["capture_bonus"]
        local_need = (
            province["misery"] * 0.15
            + province["rebel_power"] * 0.20
            + province["devastation"] * 0.05
        )
        remit = max(0.0, gross * capture_rate - local_need)
        remit *= fiscal_remit_factor(world, name)
        world["treasury"] += remit
        regional_remit_total += remit

        administerable = is_ming_administerable(world, name)
        if not administerable:
            p_fire = min(0.90, (province["misery"] / 100.0) ** 1.5)
            if rng.random() < p_fire:
                province["unrest"] = clamp(province["unrest"] + 35.0)
                province["_fired_this_month"] = True

            dev_gain = 0.0
            if province["rebel_power"] > 20:
                dev_gain += min(3.0, province["rebel_power"] * 0.03)
            if province["unrest"] > 70:
                dev_gain += 0.8
            if province.get("_fired_this_month"):
                dev_gain += 1.0
            if dev_gain:
                province["devastation"] = clamp(province["devastation"] + dev_gain)
            continue

        # 隐流跟着治理走：乱(unrest>50)或困(misery>40)就助长逃税/隐田；安定下来则慢慢回正。
        if province["unrest"] > 50.0 or province["misery"] > 40.0:
            province["dark_flow"] = min(0.60, province["dark_flow"] + 0.006)
        else:
            province["dark_flow"] = max(0.05, province["dark_flow"] - 0.003)
        if province.get("eunuch"):  # 太监辖区私网渐长：隐流额外增加（侵蚀上缴）
            province["dark_flow"] = min(0.60, province["dark_flow"] + 0.02)
        province["unrest"] = clamp(province["unrest"] + province["dark_flow"] * 6.0)

        p_fire = min(0.90, (province["misery"] / 100.0) ** 1.5)
        if rng.random() < p_fire:
            province["unrest"] = clamp(province["unrest"] + 35.0)
            province["_fired_this_month"] = True

        # A5 战乱记忆增长：成势流寇、剧烈民变、本月点火，都会加深 devastation（地方残破）。
        dev_gain = 0.0
        if province["rebel_power"] > 20:
            dev_gain += min(3.0, province["rebel_power"] * 0.03)
        if province["unrest"] > 70:
            dev_gain += 0.8
        if province.get("_fired_this_month"):
            dev_gain += 1.0
        if dev_gain:
            province["devastation"] = clamp(province["devastation"] + dev_gain)

        # 民困被动恢复：安定的省能缓过来；A5：烧过的地方(devastation 高)恢复明显更慢。
        base_recovery = 1.0 + province["misery"] * 0.01
        dev_factor = max(0.35, 1.0 - province["devastation"] / 120.0)
        province["misery"] = max(0.0, province["misery"] - base_recovery * dev_factor)

        # A5 战乱记忆恢复：只有真正安定(无流寇/不乱/不困)的省才慢慢复原；经手人越得力恢复越快。
        if (
            province["rebel_power"] < 5
            and province["unrest"] < 40
            and province["misery"] < 30
        ):
            agent = capable_agent(world, name)
            recovery = 0.4 + {"官": 0.4, "太监": 0.2, "吏": 0.15}.get(agent, 0.0)
            province["devastation"] = max(0.0, province["devastation"] - recovery)

        for official in officials.values():
            if official["province"] == name and official["role"] == "弹压":
                province["unrest"] = clamp(
                    province["unrest"] - official["loyalty"] * 0.04
                )

        if province["unrest"] > 60 and world["treasury"] < 200:
            for official in officials.values():
                if official["province"] == name:
                    official["loyalty"] = max(0.0, official["loyalty"] - 1.5)

    # 刀4 商业税（真实层出路）：江南/运河等商业 + 商道关税 → 先入库，再付中央开支。
    commercial_tax_total = _collect_commercial_tax(world)
    world["treasury"] += commercial_tax_total

    # 中央拿地方上缴去办公共服务（常备军/行政）+ 宗禄。太平年景 上缴≈开支 → 库银收敛到稳态。
    # 银不为负：付不起就只付到 0（中央开支不像辽饷那样累积欠款）。
    # PR-022：把原 CENTRAL_UPKEEP 拆成 行政(90) + 宗禄(30) 两笔，初始总额不变 → 库银轨迹与拆账前逐位相等。
    # 付不起时【行政先付、宗禄后欠】（崇祯朝宗禄长期拖欠的史实）；宗禄欠付累积进 arrears（命名 channel）。
    zonglu = world["fixed_claims"]["zonglu"]
    zonglu_due = zonglu["due"]
    central_due = CENTRAL_ADMIN_UPKEEP + zonglu_due
    upkeep_before = world["treasury"]
    world["treasury"] = max(0.0, world["treasury"] - central_due)
    central_upkeep_paid = upkeep_before - world["treasury"]
    central_admin_paid = min(central_upkeep_paid, CENTRAL_ADMIN_UPKEEP)
    zonglu_paid = max(0.0, central_upkeep_paid - central_admin_paid)
    zonglu_shortfall = zonglu_due - zonglu_paid
    zonglu["arrears"] += zonglu_shortfall

    # 辽饷（外力，PR-003；Balance Pass A · A2：pressure-driven，不再随月份无限上涨）。
    # 付不起 → 欠饷累积 → 辽东军心/忠诚垮、压力升 → 边报告急 → 顶满则哗变（后金乘势、surge 骤增）。
    liao = world["liao"]
    liao["mutiny"] = False
    if world.get("liao_cost_enabled", False):
        # 后金"大举进攻"离散 impulse：仅在特定月推高辽东压力（而非每月自动无限加压）。
        if world["month"] in HOUJIN_IMPULSES:
            liao["pressure"] = min(100.0, liao["pressure"] + HOUJIN_IMPULSES[world["month"]])
        # cost = 基数 + 压力分量 + 哗变 surge。压力低则辽饷轻、可控；压力高才贵。
        if world["month"] >= LIAO_START_MONTH:
            liao["cost"] = (
                LIAO_BASE + LIAO_PRESSURE_COST * (liao["pressure"] / 100.0) + liao["surge"]
            )
        else:
            liao["cost"] = 0.0

        due = liao["cost"]
        pay = min(world["treasury"], due)
        world["treasury"] -= pay
        shortfall = due - pay
        liao["arrears"] += shortfall

        if due > 0:
            if shortfall > 0:  # 欠饷：欠得越多垮得越快（A2 调缓系数，实验阶段可控）
                liao["morale"] = max(0.0, liao["morale"] - (1.0 + shortfall * 0.12))
                liao["loyalty"] = max(0.0, liao["loyalty"] - (0.6 + shortfall * 0.08))
                liao["pressure"] = min(100.0, liao["pressure"] + (2.0 + shortfall * 0.10))
            else:  # 足饷：军心缓复、压力缓降（arrears 存量仍在，须靠增饷/核账辽东另清）
                liao["morale"] = min(100.0, liao["morale"] + 1.0)
                liao["loyalty"] = min(100.0, liao["loyalty"] + 0.7)
                liao["pressure"] = max(0.0, liao["pressure"] - LIAO_FUNDED_PRESSURE_RECOVERY)

        if liao["pressure"] >= 100.0:  # 哗变（牙）：边军索饷哗溃、后金乘势 → 辽饷需索骤增
            liao["mutiny"] = True
            liao["surge"] += 15.0
            liao["pressure"] = 50.0
            liao["morale"] = 30.0
            liao["loyalty"] = 30.0
    else:
        # PR：辽饷抽象先【归 0】——停止那笔 void 扣款 + 与军队层的双重计费。
        # 刀9：重建为「督师预算」管道(见下),不再走这条旧 liao.cost 扣款。
        liao["cost"] = 0.0
        due = pay = shortfall = 0.0

    # 刀9 督师预算（辽饷还魂）：国库→督师→边军单次扣费。接行政/宗禄之后、空转判定之前。
    # 付不起 → 国库见底 + 欠饷累积 → 边军 arrears 升 → liao bridge 派生压力/哗变 → standoff 饿溃。
    dushi_summary = {"due": 0.0, "paid": 0.0, "shortfall": 0.0, "arrears": 0.0,
                     "efficiency": 0.0, "funding_ratio": 1.0}
    if world.get("dushi_budget_enabled", True):
        dushi_summary = run_dushi_budget(world)
        if (
            not world.get("liao_cost_enabled", False)
            and dushi_summary["due"] > 0.0
            and dushi_summary["shortfall"] == 0.0
            and dushi_summary["arrears"] <= LIAO_PAYROLL_RECOVERY_ARREARS
        ):
            frontier_arrears = liaodong_debt_accounts(world)["frontier_army"]["arrears"]
            if frontier_arrears is not None and frontier_arrears <= LIAO_PAYROLL_RECOVERY_ARREARS:
                # 本月足饷使存量压力回落，随后按实际战备与敌情设下限。
                liao["pressure"] = max(
                    0.0, liao["pressure"] - LIAO_FUNDED_PRESSURE_RECOVERY
                )

    # A6 财政空转：连续府库见底累计 streak，回到 >30 才逐月消解。空转伤官僚/共识/地方隐流。
    if world["treasury"] <= 1.0:
        world["bankruptcy_streak"] += 1
    elif world["treasury"] > 30.0:
        world["bankruptcy_streak"] = max(0, world["bankruptcy_streak"] - 1)
    streak = world["bankruptcy_streak"]
    if streak > 0:
        loyalty_loss = min(2.0, 0.25 * streak)
        orthodoxy_loss = min(1.0, 0.15 * streak)
        dark_gain = min(0.006, 0.001 * streak)
        for official in officials.values():
            official["loyalty"] = max(0.0, official["loyalty"] - loyalty_loss)
        world["consensus"]["orthodoxy"] = clamp(
            world["consensus"]["orthodoxy"] - orthodoxy_loss
        )
        for province in provinces.values():
            province["dark_flow"] = min(0.60, province["dark_flow"] + dark_gain)

    # A1 财政分解定稿：把本月各项写进 last_fiscal（供 Debug 仪表盘 / history 曲线），清工作区。
    work = world.pop("_fiscal_work", {})
    world["last_fiscal"] = {
        "regional_remit": regional_remit_total,
        "commercial_tax": commercial_tax_total,       # 刀4：商业税（江南/运河 + 商道关税）
        "central_upkeep": central_upkeep_paid,        # = 行政 + 宗禄实付（向后兼容口径）
        "central_admin_upkeep": central_admin_paid,   # PR-022 拆账：行政
        "zonglu_due": zonglu_due,                     # PR-022 拆账：宗禄应付
        "zonglu_paid": zonglu_paid,                   # PR-022 拆账：宗禄实付
        "zonglu_shortfall": zonglu_shortfall,         # PR-022 拆账：宗禄欠付
        "liao_due": due,
        "liao_paid": pay,
        "liao_shortfall": shortfall,
        # 刀9 督师预算分解（供 Debug 仪表盘）：
        "dushi_due": dushi_summary["due"],
        "dushi_paid": dushi_summary["paid"],
        "dushi_shortfall": dushi_summary["shortfall"],
        "dushi_arrears": dushi_summary["arrears"],
        "dushi_efficiency": dushi_summary["efficiency"],
        "action_spending": work.get("action_spending", 0.0),
        "tax_pulse_income": work.get("tax_pulse_income", 0.0),
        "spending_cuts": work.get("spending_cuts", 0.0),
        "rule_effects": 0.0,
        "ending_treasury": world["treasury"],
    }

    # PR-022 储备账（只读诊断）：刷新 register/hidden/lost 总量 + 漏损压力。漏损泵【只算不搬】——
    # projected_leakage 是"若 pump 开下月将搬走多少"，但 PR-022 不真实搬移 registered→hidden
    # （防在无清丈动作时再造死亡螺旋）。各省 stock 本月不变 → last_reserve_delta 恒为 0。
    _update_reserve_ledger(world, central_due)

__all__ = [
    "CENTRAL_ADMIN_UPKEEP",
    "COMMERCIAL_RATE",
    "HOUJIN_IMPULSES",
    "LEAKAGE_PROJECT_COEF",
    "LIAO_BASE",
    "LIAO_PRESSURE_COST",
    "LIAO_START_MONTH",
    "_COMMERCIAL_FACILITY_BONUS",
    "_collect_commercial_tax",
    "_commercial_facility_mult",
    "_trade_route_income",
    "_update_reserve_ledger",
    "run_economy",
]
