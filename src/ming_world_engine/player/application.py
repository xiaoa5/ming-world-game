"""Streamlit-free application transactions for the human player loop.

This module owns the orchestration seam between player input and the existing
gameplay engine.  It deliberately contains no presentation/session concerns:
callers decide how to cache snapshots, append UI history, or serialize the
returned receipts.
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
import random
from collections.abc import Callable, Collection
from typing import Any, Sequence

from ming_sketch import parse_action, plan_orders, split_orders, step as _step
from ming_world_engine.agents.edict_delivery import consume_due_edicts, due_edicts
from ming_world_engine.agents.messages import deliver_due_messages
from ming_world_engine.rules.delegated_command import (
    DelegatedCommandActiveError,
    require_direct_imperial_control_available,
)
from ming_world_engine.rules.transport import transport_cut_receipts
from ming_world_engine.tactical import campaign_step


@dataclass(frozen=True)
class PlayerApplicationError:
    """A stable, presentation-neutral application error."""

    code: str
    message: str


@dataclass(frozen=True)
class PlayerMonthResult:
    """Receipt for one attempted player month transaction."""

    execution_month: int
    commands_submitted: tuple[str, ...]
    confirmations: tuple[str, ...]
    fired_cards: tuple[str, ...]
    fired_events: tuple[Any, ...]
    spent: float
    executed_edicts: tuple[dict[str, Any], ...]
    delivered_messages: tuple[dict[str, Any], ...]
    month_after: int
    active_campaign: bool
    transport_cut_receipts: tuple[dict[str, Any], ...] = ()
    error: PlayerApplicationError | None = None

    @property
    def succeeded(self) -> bool:
        return self.error is None


@dataclass(frozen=True)
class PlayerCampaignResult:
    """Receipt for one existing tactical campaign step."""

    choice_id: str
    execution_month: int
    month_after: int
    step_result: dict[str, Any]
    active_campaign: bool
    error: PlayerApplicationError | None = None

    @property
    def month_advanced(self) -> bool:
        return self.month_after != self.execution_month

    @property
    def resolved(self) -> bool:
        return bool(self.step_result.get("resolved", False))


def _submitted_segments(commands: str | Sequence[str]) -> tuple[str, ...]:
    raw_commands = (commands,) if isinstance(commands, str) else tuple(commands)
    return tuple(
        segment
        for raw in raw_commands
        for segment in split_orders(str(raw))
    )


def _due_edicts_without_mutation(world: dict[str, Any], month: int) -> list[dict[str, Any]]:
    """Read due records through the canonical helper without normalizing world."""

    probe = {
        "month": month,
        "edict_queue": deepcopy(world.get("edict_queue", [])),
        "edict_log": deepcopy(world.get("edict_log", [])),
    }
    return due_edicts(probe, month)


def _error_month_result(
    world: dict[str, Any],
    *,
    execution_month: int,
    commands_submitted: tuple[str, ...],
    code: str,
    message: str,
) -> PlayerMonthResult:
    return PlayerMonthResult(
        execution_month=execution_month,
        commands_submitted=commands_submitted,
        confirmations=(),
        fired_cards=(),
        fired_events=(),
        spent=0.0,
        executed_edicts=(),
        delivered_messages=(),
        month_after=int(world.get("month", execution_month)),
        active_campaign=isinstance(world.get("active_campaign"), dict),
        error=PlayerApplicationError(code=code, message=message),
    )


def execute_player_month(
    world: dict[str, Any],
    rng: random.Random,
    commands: str | Sequence[str],
    *,
    power_phase_hook: Callable[[dict], Collection[str]] | None = None,
) -> PlayerMonthResult:
    """Parse, plan, and execute exactly one human-player month transaction.

    Due edicts are prepended once.  Parsing and planning happen before any
    mutation.  Expected execution-time ``ValueError`` failures are rolled back
    together with RNG state so callers always receive an atomic transaction.
    """

    execution_month = int(world.get("month", 0))
    submitted = _submitted_segments(commands)

    if isinstance(world.get("active_campaign"), dict):
        return _error_month_result(
            world,
            execution_month=execution_month,
            commands_submitted=submitted,
            code="active_campaign",
            message="战役未处理完，不能执行下一月。",
        )

    due_records = _due_edicts_without_mutation(world, execution_month)
    segments = tuple(
        [*(str(record["command"]).strip() for record in due_records), *submitted]
        or ["空过"]
    )
    try:
        actions = []
        for segment in segments:
            action = parse_action(segment)
            if action.kind in {"help", "quit"}:
                raise ValueError("help / quit 在 Player App 无意义——请直接使用界面控制。")
            require_direct_imperial_control_available(world, action)
            actions.append(action)
        planned = plan_orders(actions)
    except DelegatedCommandActiveError as exc:
        return _error_month_result(
            world,
            execution_month=execution_month,
            commands_submitted=submitted,
            code=exc.code,
            message=str(exc),
        )
    except ValueError as exc:
        return _error_month_result(
            world,
            execution_month=execution_month,
            commands_submitted=submitted,
            code="invalid_commands",
            message=str(exc),
        )

    world_before_step = deepcopy(world)
    rng_state = rng.getstate()
    try:
        transport_receipt_count_before = len(transport_cut_receipts(world))
        if power_phase_hook is None:
            # Keep the default call shape unchanged for deterministic parity
            # and for existing embedders that replace the four-argument seam.
            confirmations, fired, fired_events, spent = _step(
                world,
                execution_month,
                planned,
                rng,
            )
        else:
            confirmations, fired, fired_events, spent = _step(
                world,
                execution_month,
                planned,
                rng,
                power_phase_hook=power_phase_hook,
            )
        executed_edicts = consume_due_edicts(
            world,
            [str(record["id"]) for record in due_records],
            month=execution_month,
        )
        delivered_messages = deliver_due_messages(world)
        transport_receipts = transport_cut_receipts(world)[
            transport_receipt_count_before:
        ]
    except Exception as exc:
        world.clear()
        world.update(world_before_step)
        rng.setstate(rng_state)
        expected = isinstance(exc, ValueError)
        return _error_month_result(
            world,
            execution_month=execution_month,
            commands_submitted=submitted,
            code="execution_failed" if expected else "internal_execution_error",
            message=(
                str(exc)
                if expected
                else f"player month transaction failed: {type(exc).__name__}"
            ),
        )
    return PlayerMonthResult(
        execution_month=execution_month,
        commands_submitted=submitted,
        confirmations=tuple(confirmations),
        fired_cards=tuple(fired),
        fired_events=tuple(fired_events),
        spent=float(spent),
        executed_edicts=tuple(executed_edicts),
        delivered_messages=tuple(delivered_messages),
        month_after=int(world.get("month", execution_month)),
        active_campaign=isinstance(world.get("active_campaign"), dict),
        transport_cut_receipts=transport_receipts,
    )


def resolve_player_campaign_choice(
    world: dict[str, Any],
    choice_id: str,
) -> PlayerCampaignResult:
    """Apply one human campaign choice through the canonical campaign seam."""

    choice = str(choice_id).strip()
    execution_month = int(world.get("month", 0))
    world_before_step = deepcopy(world)
    try:
        step_result = campaign_step(world, {"choice": choice})
    except Exception as exc:
        world.clear()
        world.update(world_before_step)
        step_result = {
            "status": "error",
            "resolved": False,
            "error": f"campaign transaction failed: {type(exc).__name__}",
        }
        return PlayerCampaignResult(
            choice_id=choice,
            execution_month=execution_month,
            month_after=int(world.get("month", execution_month)),
            step_result=step_result,
            active_campaign=isinstance(world.get("active_campaign"), dict),
            error=PlayerApplicationError(
                code="internal_campaign_error",
                message=step_result["error"],
            ),
        )
    status = str(step_result.get("status", ""))
    if status == "idle":
        error = PlayerApplicationError(
            code="no_active_campaign",
            message="当前没有进行中的战役。",
        )
    elif status == "error":
        world.clear()
        world.update(world_before_step)
        error = PlayerApplicationError(
            code="campaign_choice_rejected",
            message=str(step_result.get("error", "战役选择未被接受。")),
        )
    else:
        error = None
    return PlayerCampaignResult(
        choice_id=choice,
        execution_month=execution_month,
        month_after=int(world.get("month", execution_month)),
        step_result=step_result,
        active_campaign=isinstance(world.get("active_campaign"), dict),
        error=error,
    )


__all__ = [
    "PlayerApplicationError",
    "PlayerCampaignResult",
    "PlayerMonthResult",
    "execute_player_month",
    "resolve_player_campaign_choice",
]
