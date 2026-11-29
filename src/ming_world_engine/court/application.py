"""Atomic application seams for validated Court ticket proposals."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
import math
from typing import Any

from ming_world_engine.player.actions import (
    StructuredPlayerAction,
    validate_structured_player_action,
)
from ming_world_engine.player.session import (
    PlayerSession,
    build_player_queue_item,
)

from ._session_snapshot import PlayerSessionSnapshot


MIN_PROPOSAL_ACTIONS = 1
MAX_PROPOSAL_ACTIONS = 3


@dataclass(frozen=True, slots=True)
class CourtQueueResult:
    """Public-safe outcome of one atomic Court proposal queue transaction."""

    accepted: bool
    error_code: str | None
    message: str
    queue_ids: tuple[str, ...]
    revision_before: int
    revision_after: int


def _result(
    session: PlayerSession,
    *,
    revision_before: int,
    accepted: bool,
    error_code: str | None,
    message: str,
    queue_ids: Sequence[str] = (),
) -> CourtQueueResult:
    return CourtQueueResult(
        accepted=accepted,
        error_code=error_code,
        message=message,
        queue_ids=tuple(queue_ids),
        revision_before=revision_before,
        revision_after=session.revision,
    )


def _rollback_rejection(
    snapshot: PlayerSessionSnapshot,
    session: PlayerSession,
    *,
    revision_before: int,
    error_code: str,
    message: str,
) -> CourtQueueResult:
    if snapshot.changed(session):
        snapshot.restore(session)
    return _result(
        session,
        revision_before=revision_before,
        accepted=False,
        error_code=error_code,
        message=message,
    )


def _validate_source(source: Any) -> bool:
    return (
        isinstance(source, str)
        and bool(source.strip())
        and len(source.strip()) <= 128
        and not any(ord(char) < 32 for char in source.strip())
    )


def _validate_actions(
    session: PlayerSession,
    actions: Sequence[Mapping[str, Any]],
) -> list[StructuredPlayerAction]:
    validated: list[StructuredPlayerAction] = []
    for payload in actions:
        validated.append(
            validate_structured_player_action(
                session.world,
                session.debug,
                session.observed,
                payload,
            )
        )
    return validated


def queue_structured_actions_atomically(
    session: PlayerSession,
    actions: Sequence[Mapping[str, Any]],
    *,
    source: str,
) -> CourtQueueResult:
    """Validate one 1--3 action proposal, then append it in one transaction.

    The ``source`` label authenticates the application seam's caller but is
    deliberately absent from canonical Player queue rows.  Validation and row
    construction complete before the sole commit point.  Any rejected or
    exceptional path restores the complete ``PlayerSession`` while preserving
    the identities of its world, RNG and mutable session containers.
    """

    revision_before = session.revision
    if not _validate_source(source):
        return _result(
            session,
            revision_before=revision_before,
            accepted=False,
            error_code="invalid_source",
            message="入列来源无效。",
        )
    if isinstance(actions, (str, bytes)) or not isinstance(actions, Sequence):
        return _result(
            session,
            revision_before=revision_before,
            accepted=False,
            error_code="invalid_action_count",
            message="一份票拟必须包含一至三项行动。",
        )

    snapshot = PlayerSessionSnapshot.capture(session)
    try:
        raw_actions = list(actions)
    except Exception:
        return _rollback_rejection(
            snapshot,
            session,
            revision_before=revision_before,
            error_code="atomic_queue_failed",
            message="票拟入列失败，游戏状态未改变。",
        )
    if not MIN_PROPOSAL_ACTIONS <= len(raw_actions) <= MAX_PROPOSAL_ACTIONS:
        return _rollback_rejection(
            snapshot,
            session,
            revision_before=revision_before,
            error_code="invalid_action_count",
            message="一份票拟必须包含一至三项行动。",
        )
    if isinstance(session.world.get("active_campaign"), Mapping):
        return _rollback_rejection(
            snapshot,
            session,
            revision_before=revision_before,
            error_code="active_campaign",
            message="战役未处理完，当前不能从票拟加入旨意。",
        )
    if bool(session.world.get("game_over")):
        return _rollback_rejection(
            snapshot,
            session,
            revision_before=revision_before,
            error_code="game_over",
            message="完整长局已经结束，不能再加入旨意。",
        )

    try:
        validated = _validate_actions(session, raw_actions)
    except ValueError:
        return _rollback_rejection(
            snapshot,
            session,
            revision_before=revision_before,
            error_code="action_validation_failed",
            message="票拟行动未通过后端校验。",
        )
    except Exception:
        return _rollback_rejection(
            snapshot,
            session,
            revision_before=revision_before,
            error_code="atomic_queue_failed",
            message="票拟入列失败，游戏状态未改变。",
        )
    if snapshot.changed(session):
        return _rollback_rejection(
            snapshot,
            session,
            revision_before=revision_before,
            error_code="atomic_queue_failed",
            message="票拟校验改变了游戏状态，已完整恢复。",
        )

    try:
        total_cost = sum(float(action.estimated_cost) for action in validated)
        treasury = float(session.world.get("treasury", 0.0) or 0.0)
        if (
            not math.isfinite(total_cost)
            or total_cost < 0.0
            or not math.isfinite(treasury)
        ):
            raise ValueError("invalid backend budget value")
    except Exception:
        return _rollback_rejection(
            snapshot,
            session,
            revision_before=revision_before,
            error_code="atomic_queue_failed",
            message="票拟预算校验失败，游戏状态未改变。",
        )
    if total_cost > treasury + 1e-9:
        return _rollback_rejection(
            snapshot,
            session,
            revision_before=revision_before,
            error_code="budget_exceeded",
            message="票拟预计总开销超过当前国库，未加入队列。",
        )

    first_queue_number = session.next_queue_number
    queue_ids = tuple(
        f"q-{first_queue_number + offset:04d}"
        for offset in range(len(validated))
    )
    try:
        queue_items = [
            build_player_queue_item(action, queue_id=queue_id)
            for action, queue_id in zip(validated, queue_ids, strict=True)
        ]
        if snapshot.changed(session):
            raise RuntimeError("queue item builder changed PlayerSession")

        # Sole commit point.  No world execution, observation refresh, receipt,
        # history, feedback or Player nonce work is permitted in this seam.
        session.pending_orders.extend(queue_items)
        session.next_queue_number = first_queue_number + len(queue_items)
        session.revision = revision_before + 1
    except Exception:
        return _rollback_rejection(
            snapshot,
            session,
            revision_before=revision_before,
            error_code="atomic_queue_failed",
            message="票拟入列失败，游戏状态未改变。",
        )

    return _result(
        session,
        revision_before=revision_before,
        accepted=True,
        error_code=None,
        message=f"票拟所含 {len(queue_items)} 项行动已加入本月旨意。",
        queue_ids=queue_ids,
    )


__all__ = [
    "CourtQueueResult",
    "MAX_PROPOSAL_ACTIONS",
    "MIN_PROPOSAL_ACTIONS",
    "queue_structured_actions_atomically",
]
