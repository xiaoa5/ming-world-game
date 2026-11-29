"""R7 M3：军事行动月度产能上限（设计债 A2 收编）。

现状：募兵/练兵/配械只受库银限制（`action_execution.apply_military_action` 只查
`cost > balance`），一个月可无限堆额度（军令是 NON_SLOT，不吃民政 slot 递减）。招兵机构/
工坊一个月就那么大吞吐量，不是钱到位就能无限出货——本模块给部分势力设产能天花板。

风格对称 `rules/obligation.py`：未列出的势力 = 不限（absent-by-default，新势力/测试 world
不受影响）；月份变化即重置，不用改 step()（读到旧月份的 used 块就当没花过）。
"""

from __future__ import annotations

from typing import Any

from ming_world_engine.config import feature_enabled

# 糙值待 sweep：明本部产能最大，后金次之，两藩镇（关宁/东江）小而独立。
MONTHLY_CAPACITY: dict[str, dict[str, float]] = {
    "ming": {"募兵": 200.0, "练兵": 150.0, "配械": 150.0},
    "houjin": {"募兵": 120.0, "练兵": 80.0, "配械": 80.0},
    "guanning": {"募兵": 60.0, "练兵": 50.0, "配械": 50.0},
    "dongjiang_command": {"募兵": 40.0, "练兵": 30.0, "配械": 30.0},
}


def capacity_remaining(world: dict[str, Any], power_id: str, kind: str) -> float | None:
    """本月该势力此 kind 还剩多少产能；None = 不限（该势力未列在 MONTHLY_CAPACITY 里）。"""

    if not feature_enabled(world, "capacity_caps"):
        return None
    cap = MONTHLY_CAPACITY.get(power_id, {}).get(kind)
    if cap is None:
        return None
    power = world.get("powers", {}).get(power_id, {})
    used_block = power.get("capacity_used") if isinstance(power, dict) else None
    current_month = int(world.get("month", 0))
    if not isinstance(used_block, dict) or int(used_block.get("_month", -1)) != current_month:
        return cap
    return max(0.0, cap - float(used_block.get(kind, 0.0)))


def consume_capacity(world: dict[str, Any], power_id: str, kind: str, amount: float) -> None:
    """记这个月已经用掉的产能；月份变化即重置。未设产能的势力/非正数 amount 都 no-op。"""

    if (
        not feature_enabled(world, "capacity_caps")
        or power_id not in MONTHLY_CAPACITY
        or amount <= 0.0
    ):
        return
    powers = world.setdefault("powers", {})
    power = powers.setdefault(power_id, {})
    current_month = int(world.get("month", 0))
    used_block = power.get("capacity_used")
    if not isinstance(used_block, dict) or int(used_block.get("_month", -1)) != current_month:
        used_block = {"_month": current_month}
        power["capacity_used"] = used_block
    used_block[kind] = float(used_block.get(kind, 0.0)) + amount


__all__ = ["MONTHLY_CAPACITY", "capacity_remaining", "consume_capacity"]
