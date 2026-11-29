"""设计债 B1（Wave 3）：藩镇/军镇（关宁/东江）自己的金库——收入侧。

现状（本模块要填的坑）：`domain/powers.py` 的 guanning/dongjiang_command PowerState 早有
`treasury` 字段，但从未被写过——它们的军事开销走 `_military_payer`/`_power_side`（视同
"ming"）从明中央出，从未真正动过自己这笔账，`treasury` 恒为 0。这不是要改支出侧的路由
（那条路已经通、且刻意保守不动——支出侧改动风险大、牵动既有测试与平衡，超出本条目范围），
是给这两处藩镇一条真实、独立增长的收入线——为将来"辽东督师=代理/藩镇预算"方向打地基
（现在只是让这笔账真的活起来、可读、可用协饷），不是让它们自给自足。

两条收入：
1. **本地截留**：驻地（辽东/关宁 for 关宁、东江/皮岛 for 东江）税基里一小笔不经明中央走账，
   留镇自用（糙值，参照 `power_ai.run_houjin_economy` 的 forage/tax 模式，量级刻意压低——
   这是"薄收入相"）。驻地若已失守(controller_id != "ming")则本月无此收入(丢本土月入缩水，
   同后金模型的对称逻辑)。
2. **协饷**：明中央显式旨意转移（`拨饷 关宁|东江 <额>`，扩展既有 `拨饷 督师 <额>` 命令）——
   **不自动增长**，只在玩家显式拨付时发生（刹车，同督师预算"额度=显式旨意"的既有纪律）。
"""

from __future__ import annotations

from typing import Any

from ming_world_engine.config import feature_enabled
from ming_world_engine.rules.fiscal_accounting import _next_transfer_id, _record_treasury_flow

FRONTIER_COMMAND_HOME_REGION: dict[str, str] = {
    "guanning": "辽东/关宁",
    "dongjiang_command": "东江/皮岛",
}
FRONTIER_COMMAND_NAMES: dict[str, str] = {
    "guanning": "关宁军镇",
    "dongjiang_command": "东江镇",
}
FRONTIER_LOCAL_RETENTION_RATE = 0.05  # 本地截留率(糙值待 sweep)——薄，不是自给


def run_frontier_command_economy(world: dict[str, Any]) -> None:
    """月度本地截留：驻地税基的一小笔留镇自用，进 power 自己的 treasury(命名 channel)。

    这笔钱从没进过明中央的账（`run_economy` 的税收核算不读这个 channel），谈不上"截走"，
    是纯新增收入，不影响既有财政基线。
    """

    if not feature_enabled(world, "frontier_fiscal"):
        return

    powers = world.get("powers", {})
    regions = world.get("regions", {})
    for power_id, home_region_id in FRONTIER_COMMAND_HOME_REGION.items():
        power = powers.get(power_id)
        region = regions.get(home_region_id)
        if not isinstance(power, dict) or not isinstance(region, dict):
            continue
        if region.get("controller_id") != "ming":  # 丢本土 → 本月无此收入
            continue
        income = float(region.get("tax_base", 0.0)) * FRONTIER_LOCAL_RETENTION_RATE
        if income <= 0.0:
            continue
        power["treasury"] = float(power.get("treasury", 0.0)) + income
        _record_treasury_flow(
            world,
            account=f"power:{power_id}",
            channel="frontier_local_retention",
            delta=income,
            source_kind="rule",
            source_id="frontier_command_economy",
            region_id=home_region_id,
        )


def allocate_frontier_subsidy(world: dict[str, Any], power_id: str, amount: float) -> str:
    """玩家 `拨饷 关宁|东江 <额>`：明中央显式协饷，单次从国库转进该藩镇自己的金库。"""

    amount = float(amount)
    if amount <= 0.0:
        return "拨饷数额必须大于 0。"
    power = world.get("powers", {}).get(power_id)
    if not isinstance(power, dict):
        return f"未知藩镇：{power_id}。"
    treasury = float(world.get("treasury", 0.0))
    if amount > treasury + 1e-9:
        return f"库银不足，拨饷未能办（需 {round(amount)}，库银仅 {round(treasury)}）。"
    transfer_id = _next_transfer_id(world, "frontier_subsidy")
    world["treasury"] = treasury - amount
    power["treasury"] = float(power.get("treasury", 0.0)) + amount
    _record_treasury_flow(
        world,
        account="ming",
        channel="frontier_subsidy",
        delta=-amount,
        source_kind="player_action",
        source_id="拨饷",
        transfer_id=transfer_id,
        counterparty_account=f"power:{power_id}",
        counterparty_delta=amount,
        ledger_key="action_spending",
    )
    name = FRONTIER_COMMAND_NAMES.get(power_id, power_id)
    return f"已拨协饷 {round(amount)} 予{name}，其自有金库增至 {round(power['treasury'])}。"


__all__ = [
    "FRONTIER_COMMAND_HOME_REGION",
    "FRONTIER_COMMAND_NAMES",
    "FRONTIER_LOCAL_RETENTION_RATE",
    "allocate_frontier_subsidy",
    "run_frontier_command_economy",
]
