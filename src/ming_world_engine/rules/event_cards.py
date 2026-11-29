from __future__ import annotations

from typing import Callable

from ming_world_engine.rules.rebellion import (
    _has_fuel,
    fire_bandit,
    fire_defect,
    fire_spread,
)


def card_pool() -> list[tuple[str, Callable[[dict], bool], Callable[[dict], None]]]:
    return [
        (
            "流寇起",
            lambda world: any(
                province["unrest"] > 65 and _has_fuel(province)
                for province in world["provinces"].values()
            ),
            fire_bandit,
        ),
        (
            "民变蔓延",
            lambda world: any(
                world["provinces"][neighbor]["unrest"] > 45
                for province in world["provinces"].values()
                if province["unrest"] > 75
                for neighbor in province["neighbors"]
                if neighbor in world["provinces"]  # 跨阵营邻接（后金本土）不算大明民变蔓延
            ),
            fire_spread,
        ),
        (
            "将领离心",
            lambda world: any(
                official["loyalty"] < 40
                and world["provinces"][official["province"]]["unrest"] > 50
                for official in world["officials"].values()
            ),
            fire_defect,
        ),
        (
            "瞒报",
            lambda world: any(
                province["dark_flow"] > 0.30
                for province in world["provinces"].values()
            ),
            lambda world: None,
        ),
    ]


def scan_cards(world: dict) -> list[str]:
    fired: list[str] = []
    for name, precondition, effect in card_pool():
        if precondition(world):
            effect(world)
            fired.append(name)
    return fired


__all__ = [
    "card_pool",
    "scan_cards",
]
