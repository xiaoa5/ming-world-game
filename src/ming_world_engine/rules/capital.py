from __future__ import annotations

from ming_world_engine.rules._shared import clamp
from ming_world_engine.rules.fiscal_accounting import _ledger_add


def relocate_capital(world: dict, dest: str) -> str:
    """迁都：把大明国都迁到 dest（须明控）。改 world["capital"]["ming"]→崇祯失北京也不殒（软结局主动版）。
    代价：弃祖宗陵寝=共识/orthodoxy 大跌 + 官员离心 + 迁都开销。战略=保江南弃北方（南宋模式）。"""
    region = world.get("regions", {}).get(dest)
    if region is None:
        return f"未知地区：{dest}。"
    if region.get("controller_id") != "ming":
        return f"{dest}不在大明控制下，不能迁都。"
    if world.get("capital", {}).get("ming") == dest:
        return f"国都已在{dest}。"
    cost = 60.0
    if cost > world["treasury"] + 1e-9:
        return f"库银不足，迁都未能办（需 {round(cost)}，库银仅 {round(world['treasury'])}）。"
    world["treasury"] -= cost
    _ledger_add(world, "action_spending", cost)
    world.setdefault("capital", {})["ming"] = dest
    chongzhen = world.get("characters", {}).get("chongzhen")
    if isinstance(chongzhen, dict):
        chongzhen["location"] = dest
    c = world["consensus"]
    c["orthodoxy"] = clamp(c["orthodoxy"] - 25.0)  # 弃陵寝、礼法大伤
    for official in world["officials"].values():
        official["loyalty"] = max(0.0, official["loyalty"] - 8.0)
    return f"已迁都{dest}（弃北方、守江南；祖宗陵寝委于敌手，朝野震动、礼法大伤）。"


__all__ = [
    "relocate_capital",
]
