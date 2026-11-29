"""Shared formal-UI helpers for the private Player Court runtime."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from ming_world_engine.court.projection import build_player_court_state_v2
from ming_world_engine.court.runtime import PlayerCourtRuntimeSession
from ming_world_engine.court.ticketing import CourtTicketSession, public_court_ticket
from ming_world_engine.player.session import PlayerSession


def build_player_court_component_state(
    session: PlayerSession,
    court_runtime: PlayerCourtRuntimeSession,
) -> dict[str, Any]:
    """Return the public Court projection with ticket staleness recomputed."""

    ticket = (
        public_court_ticket(session, court_runtime.ticket_private)
        if isinstance(court_runtime.ticket_private, CourtTicketSession)
        else court_runtime.ticket_public
    )
    return build_player_court_state_v2(
        session,
        selected_office_id=court_runtime.selected_office_id,
        conversations=court_runtime.conversation_rows(),
        ticket=ticket,
        ticket_history=court_runtime.ticket_history_rows(),
        feedback=court_runtime.feedback,
    )


def component_callback_fingerprint(value: Any) -> str:
    """Hash a complete retained component value without storing its contents."""

    try:
        serialized = json.dumps(
            value,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        kind = "json"
    except (TypeError, ValueError, OverflowError):
        serialized = repr(value)
        kind = "repr"
    digest = hashlib.sha256(
        serialized.encode("utf-8", errors="replace")
    ).hexdigest()
    return f"{kind}:{digest}"


__all__ = [
    "build_player_court_component_state",
    "component_callback_fingerprint",
]
