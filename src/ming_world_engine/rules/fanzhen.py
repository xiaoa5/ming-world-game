"""设计债 B4（Wave 3，`ignorance/ming_military_development_plan.md` §10.3 Fanzhen）：
藩镇可用兵力 + 倒戈风险——确定性层只做**公式与读数**（危险度仪表），不触发实际倒戈。

护栏（同护栏 3 的精神）：倒戈本质是"人心"，实际触发（真的倒戈、真的勤王）留给
事件层/③共识层去判断要不要、什么时候把这个读数变成后果；①层只负责把这两个数算对、
算得出来，不负责替玩家做"倒不倒"的决定。

公式原样照抄设计稿：

    UsableFanzhenForce = LocalObligationForce × Loyalty × CallToArmsStrength
    DefectionRisk = Autonomy × ExternalPressure × LeaderAmbition × (1 − CourtPrestige)

字段映射（设计稿概念 → 现有真值面，没有引入新的"地基"概念，只读既有信号）：

    LocalObligationForce = 该藩镇军队现有 manpower（guanning_army / dongjiang_garrison）
    Loyalty              = PowerState.loyalty_to_overlord / 100
    CallToArmsStrength    = PowerState.call_to_arms_strength（新字段，静态基线；未来"勤王"
                            旨意可临时抬升它——那道旨意本身不在本条目范围内）
    Autonomy              = PowerState.autonomy_military / 100
    ExternalPressure      = world["liao"]["pressure"] / 100（关宁/东江共享同一辽东外患信号——
                            两镇都在同一辽东战区，共用一个"边患烈度"读数是合理简化）
    LeaderAmbition        = PowerState.ambition（新字段，静态基线，各镇按史实取值不同）
    CourtPrestige         = world["consensus"]["orthodoxy"] / 100
"""

from __future__ import annotations

from typing import Any

FANZHEN_HOME_ARMY: dict[str, str] = {
    "guanning": "guanning_army",
    "dongjiang_command": "dongjiang_garrison",
}


def _clamp01(value: float) -> float:
    return max(0.0, min(1.0, value))


def usable_fanzhen_force(world: dict[str, Any], power_id: str) -> float:
    """这个藩镇此刻实际能拉出来用的兵力——忠诚不够/朝廷没真正号召，兵再多也拉不动。"""

    power = world.get("powers", {}).get(power_id)
    army_id = FANZHEN_HOME_ARMY.get(power_id)
    if not isinstance(power, dict) or army_id is None:
        return 0.0
    army = world.get("armies", {}).get(army_id)
    local_force = float(army.get("manpower", 0.0)) if isinstance(army, dict) else 0.0
    loyalty = _clamp01(float(power.get("loyalty_to_overlord", 0.0)) / 100.0)
    call_to_arms = _clamp01(float(power.get("call_to_arms_strength", 0.0)))
    return local_force * loyalty * call_to_arms


def defection_risk(world: dict[str, Any], power_id: str) -> float:
    """0~1 倒戈风险读数——自治度高 + 外患大 + 野心强 + 朝廷威望低，四者相乘才危险
    （任一项趋零，风险就趋零：忠顺的藩镇、太平的边境、恭顺的将领、强势的朝廷都各自
    是一道防火墙)。纯读数，不在这里触发任何效果。"""

    power = world.get("powers", {}).get(power_id)
    if not isinstance(power, dict):
        return 0.0
    autonomy = _clamp01(float(power.get("autonomy_military", 0.0)) / 100.0)
    external_pressure = _clamp01(float(world.get("liao", {}).get("pressure", 0.0)) / 100.0)
    ambition = _clamp01(float(power.get("ambition", 0.0)))
    court_prestige = _clamp01(float(world.get("consensus", {}).get("orthodoxy", 0.0)) / 100.0)
    return autonomy * external_pressure * ambition * (1.0 - court_prestige)


def fanzhen_risk_gauge(world: dict[str, Any]) -> dict[str, dict[str, float]]:
    """所有藩镇的读数一览（debug_snapshot 用的诊断面）。"""

    return {
        power_id: {
            "usable_force": round(usable_fanzhen_force(world, power_id), 3),
            "defection_risk": round(defection_risk(world, power_id), 4),
        }
        for power_id in FANZHEN_HOME_ARMY
    }


__all__ = [
    "FANZHEN_HOME_ARMY",
    "defection_risk",
    "fanzhen_risk_gauge",
    "usable_fanzhen_force",
]
