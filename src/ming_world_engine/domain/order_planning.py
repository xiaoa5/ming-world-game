from __future__ import annotations

from ming_world_engine.domain.actions import (
    MAX_SLOTS,
    NON_SLOT_ACTIONS,
    PlayerAction,
    SLOT_FACTORS,
)


def plan_orders(
    actions: list[PlayerAction],
) -> list[tuple[PlayerAction, float]]:
    """Assign same-region action slots and effectiveness factors."""

    used: dict[str, int] = {}
    planned: list[tuple[PlayerAction, float]] = []
    for action in actions:
        province_name = action.province
        if action.kind in NON_SLOT_ACTIONS or province_name is None:
            planned.append((action, 1.0))
            continue
        slot = used.get(province_name, 0)
        if slot >= MAX_SLOTS:
            raise ValueError(f"{province_name} 本月旨意已达上限 {MAX_SLOTS} 道。")
        planned.append((action, SLOT_FACTORS[slot]))
        used[province_name] = slot + 1
    return planned


__all__ = [
    "plan_orders",
]
