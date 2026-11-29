"""Deterministic observed-policy autoplay smoke runner.

``run_autoplay`` mutates the passed-in world, matching the behavior of
``ming_sketch.step``. Callers that need fresh observer memory should reset the
observer before invoking the runner.
"""

from __future__ import annotations

from collections.abc import Sequence
import random
from typing import Any

from ming_sketch import observed_snapshot, parse_action, plan_orders, step
from ming_world_engine.policies import choose_observed_greedy_actions


def _round_number(value: Any) -> float:
    try:
        return round(float(value), 2)
    except (TypeError, ValueError):
        return 0.0


def _total_rebel_power(world: dict) -> float:
    provinces = world.get("provinces", {})
    if not isinstance(provinces, dict):
        return 0.0
    return round(
        sum(
            float(province.get("rebel_power", 0.0) or 0.0)
            for province in provinces.values()
            if isinstance(province, dict)
        ),
        2,
    )


def _event_ids(fired_events: Sequence[Any]) -> list[str]:
    return [str(getattr(event, "event_id", "")) for event in fired_events]


def summarize_autoplay_tick(
    *,
    month_start: int,
    month_end: int,
    commands: tuple[str, ...],
    confirmations: list[str],
    fired: list[str],
    fired_events: list[Any],
    spent: float,
    world: dict,
) -> dict:
    """Return a compact deterministic trace row for one autoplay tick."""

    return {
        "month_start": int(month_start),
        "month_end": int(month_end),
        "commands": list(commands),
        "confirmations": list(confirmations),
        "fired": list(fired),
        "fired_events": _event_ids(fired_events),
        "spent": round(float(spent), 2),
        "treasury": _round_number(world.get("treasury", 0.0)),
        "total_rebel_power": _total_rebel_power(world),
        "liao_pressure": _round_number(world.get("liao", {}).get("pressure", 0.0)),
        "game_over": world.get("game_over"),
    }


def run_autoplay(world: dict, months: int, seed: int = 0) -> list[dict]:
    """Run observed-snapshot -> greedy-policy -> step for ``months`` ticks."""

    if months <= 0:
        return []

    rng = random.Random(seed)
    trace: list[dict] = []
    for _ in range(int(months)):
        month_start = int(world["month"])
        observed = observed_snapshot(world)
        commands = tuple(choose_observed_greedy_actions(observed))
        actions = [parse_action(command) for command in commands]
        planned = plan_orders(actions)
        confirmations, fired, fired_events, spent = step(world, month_start, planned, rng)
        month_end = int(world["month"])
        trace.append(
            summarize_autoplay_tick(
                month_start=month_start,
                month_end=month_end,
                commands=commands,
                confirmations=confirmations,
                fired=fired,
                fired_events=fired_events,
                spent=spent,
                world=world,
            )
        )
    return trace


__all__ = ["run_autoplay", "summarize_autoplay_tick"]
