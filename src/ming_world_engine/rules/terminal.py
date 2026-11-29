"""刀11 终局判定 + RunSummary。

此前 game_over 从没被设过(社稷不倒,只是欠饷→∞)。刀11 给三种结局判据,并产出
结构化 RunSummary —— **它的真实身份是优化回路的点火器**:有了胜负+终局指标,observer
对局才可计分,LLM-vs-greedy 才有胜率,R2 batch harness / R6 事件优化回路才有目标函数。

结局(check_terminal,每月 step 末判):
- **survived(社稷得保)**:撑过 X 月且京师(北直隶/京师)未失。
- **southern_ming(南渡偏安)**:撑过 X 月但国都已南迁(失北方、存续)。
- **fallen(社稷倾覆)**:继位链耗尽(无在位君主)= 真正的亡。

失北京本身不即亡(run_succession 自动南渡=软结局);亡 = 迁无可迁、链耗尽。
哗变崩盘走既有路径(欠饷→边军溃→后金破→失都),由上面结局间接捕获;直接哗变终局留作跟进。
"""

from __future__ import annotations

from typing import Any

from ming_world_engine.rules.occupation import occupied_regions

MING_CAPITAL_SEAT = "北直隶/京师"
SURVIVAL_TARGET_MONTHS = 96      # 撑过此 = 胜(8 年,熬过后金早期入塞窗口);可 world 覆盖
_MING_SIDE_IDS = {"ming", "guanning", "dongjiang_command"}


def _set_over(world: dict[str, Any], outcome: str, month: int, reason: str) -> dict[str, Any]:
    summary = run_summary(world, outcome=outcome, ended_month=month, reason=reason)
    world["game_over"] = summary
    return summary


def _ming_total_manpower(world: dict[str, Any]) -> float:
    total = 0.0
    for army in world.get("armies", {}).values():
        if isinstance(army, dict) and str(army.get("power_id", "")) in _MING_SIDE_IDS:
            if army.get("status") not in {"offstage", "destroyed"}:
                total += float(army.get("manpower", 0.0))
    return total


def _houjin_occupied_count(world: dict[str, Any]) -> int:
    return sum(
        1 for rid in occupied_regions(world)
        if world.get("regions", {}).get(rid, {}).get("controller_id") == "houjin"
    )


def run_summary(
    world: dict[str, Any],
    *,
    outcome: str = "ongoing",
    ended_month: int | None = None,
    reason: str = "",
) -> dict[str, Any]:
    """结构化对局摘要(随时可取;终局时存进 game_over)。供 batch harness / observer 计分。"""
    powers = world.get("powers", {})
    ming = powers.get("ming", {})
    capital = world.get("capital", {}).get("ming", MING_CAPITAL_SEAT)
    dushi = world.get("fixed_claims", {}).get("dushi_liaodong", {})
    liao = world.get("liao", {})
    month = int(world.get("month", 0))
    return {
        "outcome": outcome,
        "survival_months": int(ended_month if ended_month is not None else month),
        "reason": reason,
        "capital": capital,
        "capital_held": capital == MING_CAPITAL_SEAT,
        "treasury": round(float(world.get("treasury", 0.0)), 1),
        "houjin_occupied": _houjin_occupied_count(world),
        "ming_manpower": round(_ming_total_manpower(world), 1),
        "rebel_peak": round(float(world.get("rebel_peak", 0.0)), 1),
        "dushi_arrears": round(float(dushi.get("arrears", 0.0)), 1),
        "zonglu_arrears": round(float(world.get("fixed_claims", {}).get("zonglu", {}).get("arrears", 0.0)), 1),
        "frontier_mutiny": bool(liao.get("mutiny", False)),
        "leader": world.get("characters", {}).get(ming.get("leader_id"), {}).get("name", ""),
    }


def check_terminal(world: dict[str, Any]) -> dict[str, Any] | None:
    """判终局,首次满足时设 world['game_over'] 并返回摘要;已终局/未达则返回 None(已终局返回既有)。"""
    if world.get("game_over"):
        return None
    month = int(world.get("month", 0))
    ming = world.get("powers", {}).get("ming", {})
    leader = world.get("characters", {}).get(ming.get("leader_id"), {})
    leader_active = isinstance(leader, dict) and leader.get("status") == "active"
    capital = world.get("capital", {}).get("ming", MING_CAPITAL_SEAT)
    target = int(world.get("survival_target_months", SURVIVAL_TARGET_MONTHS))

    # 亡:继位链耗尽(无在位君主)。失北京本身不即亡(南渡续命)。
    if not leader_active:
        return _set_over(world, "fallen", month, "社稷倾覆:继位链耗尽,无君在位")
    # 撑过目标月:京师在=胜;已南渡=偏安。
    if month >= target:
        if capital == MING_CAPITAL_SEAT:
            return _set_over(world, "survived", month, f"大明撑过 {target} 月,京师未失,社稷得保")
        return _set_over(world, "southern_ming", month, f"撑过 {target} 月,已南渡{capital},偏安存续")
    return None
