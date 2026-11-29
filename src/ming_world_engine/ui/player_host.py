"""Thin formal-UI host boundary over the PlayerEventV1 service."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from ming_world_engine.player.session import (
    MonthExecutor,
    PLAYER_EVENT_RESULT_SCHEMA,
    PlayerSession,
    apply_player_event,
    create_player_session,
)

from .player_contracts import build_player_state_v1


@dataclass(frozen=True, slots=True)
class PlayerHostDispatchOutcome:
    """Pure result of handling one formal component callback."""

    session: PlayerSession
    event_result: Mapping[str, Any] | None
    last_component_nonce: str | None
    handled: bool
    rerun_required: bool
    wiring_error: str = ""


def _host_rejection(
    session: PlayerSession,
    *,
    code: str,
    message: str,
) -> dict[str, Any]:
    """Build a schema-compatible rejection without mutating the old session."""

    return {
        "schema": dict(PLAYER_EVENT_RESULT_SCHEMA),
        "accepted": False,
        "duplicate": False,
        "revision_before": session.revision,
        "revision_after": session.revision,
        "error_code": code,
        "message": message,
        "state": build_player_state_v1(session),
    }


def dispatch_player_component_event(
    session: PlayerSession,
    event: Any,
    *,
    last_event_result: Mapping[str, Any] | None = None,
    last_component_nonce: str | None = None,
    month_executor: MonthExecutor | None = None,
) -> PlayerHostDispatchOutcome:
    """Apply one component callback without duplicating PlayerSession rules.

    Ordinary events are forwarded unchanged to :func:`apply_player_event`.
    ``new_game`` first passes through that same strict validator and is created
    by the host only when the service returns its explicit host-boundary code.
    """

    if not isinstance(event, dict):
        return PlayerHostDispatchOutcome(
            session=session,
            event_result=last_event_result,
            last_component_nonce=last_component_nonce,
            handled=False,
            rerun_required=False,
        )

    raw_nonce = event.get("nonce")
    if not isinstance(raw_nonce, str) or not raw_nonce.strip():
        return PlayerHostDispatchOutcome(
            session=session,
            event_result=last_event_result,
            last_component_nonce=last_component_nonce,
            handled=False,
            rerun_required=False,
            wiring_error="正式 Player UI 返回的事件缺少非空 nonce。",
        )
    nonce = raw_nonce.strip()
    if nonce == last_component_nonce:
        return PlayerHostDispatchOutcome(
            session=session,
            event_result=last_event_result,
            last_component_nonce=last_component_nonce,
            handled=True,
            rerun_required=False,
        )

    if event.get("event") != "new_game":
        result = apply_player_event(
            session,
            event,
            month_executor=month_executor,
        )
        return PlayerHostDispatchOutcome(
            session=session,
            event_result=result,
            last_component_nonce=nonce,
            handled=True,
            rerun_required=True,
        )

    validation_result = apply_player_event(
        session,
        event,
        month_executor=month_executor,
    )
    if validation_result.get("error_code") != "host_new_game_required":
        return PlayerHostDispatchOutcome(
            session=session,
            event_result=validation_result,
            last_component_nonce=nonce,
            handled=True,
            rerun_required=True,
        )

    payload = dict(event["payload"])
    try:
        replacement = create_player_session(
            **payload,
            feature_overrides=session.feature_overrides,
        )
    except (KeyError, ValueError) as exc:
        result = _host_rejection(
            session,
            code="invalid_new_game",
            message=f"无法按请求创建新局：{exc}",
        )
        return PlayerHostDispatchOutcome(
            session=session,
            event_result=result,
            last_component_nonce=nonce,
            handled=True,
            rerun_required=True,
        )

    return PlayerHostDispatchOutcome(
        session=replacement,
        event_result=None,
        last_component_nonce=nonce,
        handled=True,
        rerun_required=True,
    )


__all__ = ["PlayerHostDispatchOutcome", "dispatch_player_component_event"]
