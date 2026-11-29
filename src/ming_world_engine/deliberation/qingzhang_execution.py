"""Compatibility facade for the R2 land-survey execution surface.

Sprint 01 moved authoritative execution into the action-generic coordinator.
The frozen R2 Player projection still imports these names, so this module keeps
their call shape without restoring the old policy/local coupling.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from ming_world_engine.domain.actions import PlayerAction

from .governed_action_execution import (
    CoreApply,
    FiscalSnapshot,
    RecordFiscalEffect,
    execute_governed_action_transaction,
    preview_governed_action_execution,
)


CENTRAL_AUTHORIZATION_REQUIRED_MESSAGE = "清丈属大政，须先廷议通过，或另下中旨强推。"
# Deprecated compatibility constants.  Active central/local sessions are no
# longer execution gates under the R3 orthogonality contract.
CENTRAL_DELIBERATION_ACTIVE_MESSAGE = "中央廷议尚未完成，清丈须待廷议终结。"
LOCAL_COOPERATION_ACTIVE_MESSAGE = "地方协作尚未完成，请先请行或放弃，再执行清丈。"


def preview_qingzhang_execution(
    world: Mapping[str, Any], action: PlayerAction
) -> dict[str, Any]:
    """Return the generic plan through the historical land-survey API."""

    if action.kind != "清丈":
        raise ValueError("qingzhang transaction only accepts a land-survey action")
    plan = dict(preview_governed_action_execution(world, action))
    # The R2 preview exposed this retired one-shot-grant field.  Policy
    # authorization is now persistent, but the frozen caller shape remains.
    plan["central_grant_id"] = None
    if not plan["authorized"]:
        # Frozen R2 fixture/UI wording.  Authoritative queue/execution errors
        # come from PolicyLockedError and use the R3 policy-lock message.
        plan["blocked_message"] = CENTRAL_AUTHORIZATION_REQUIRED_MESSAGE
    return plan


def execute_qingzhang_transaction(
    world: dict[str, Any],
    action: PlayerAction,
    factor: float,
    blockaded: frozenset[str],
    *,
    core_apply: CoreApply,
    fiscal_snapshot: FiscalSnapshot,
    record_fiscal_effect: RecordFiscalEffect,
) -> str:
    """Execute land survey through the action-generic atomic transaction."""

    if action.kind != "清丈":
        raise ValueError("qingzhang transaction only accepts a land-survey action")
    return execute_governed_action_transaction(
        world,
        action,
        factor,
        blockaded,
        core_apply=core_apply,
        fiscal_snapshot=fiscal_snapshot,
        record_fiscal_effect=record_fiscal_effect,
    )


__all__ = [
    "CENTRAL_AUTHORIZATION_REQUIRED_MESSAGE",
    "CENTRAL_DELIBERATION_ACTIVE_MESSAGE",
    "LOCAL_COOPERATION_ACTIVE_MESSAGE",
    "execute_qingzhang_transaction",
    "preview_qingzhang_execution",
]
