"""Trace-only Imperial Audience signals (PR-L049).

An audience signal records that the ruler/player has put explicit attention on a
person, an office, or a court issue. It is a salience hint, not an order and not
verified truth.

Core semantics::

    An audience is not an appointment.
    An audience is not a command.
    An audience is not a fact rewrite.
    An audience is only explicit ruler/player attention.

The only state this module writes is ``world["audience_signals"]`` (an append
ledger). It never touches seats, characters, armies, regions, the edict queue,
or the treasury. Stored rows keep canonical ids internally; the provider-facing
context exposes aliases and safe tags only, aliased at read time (aliases reshuffle
per turn, so storing them at write time would go stale).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

from ming_world_engine.agents.blind_alias import alias_character, alias_office


@dataclass(frozen=True)
class ImperialAudienceSignal:
    """Provider-facing (aliased) projection of one audience signal."""

    signal_id: str
    month: int
    person_alias: str | None
    office_alias: str | None
    issue_id: str | None
    tone: str
    emphasis_tags: tuple[str, ...]
    source_kind: str = "player_claim"
    system_verified: bool = False
    trace_only: bool = True


def _strings(values: Any) -> tuple[str, ...]:
    if not isinstance(values, (list, tuple)):
        return ()
    return tuple(str(value) for value in values if str(value))


def append_audience_signal(
    world: dict[str, Any],
    alias_map: dict[str, Any],
    *,
    person_id: str | None = None,
    office_id: str | None = None,
    issue_id: str | None = None,
    tone: str = "consult",
    emphasis_tags: tuple[str, ...] = (),
    source_kind: str = "player_claim",
    system_verified: bool = False,
) -> dict[str, Any]:
    """Append a ruler/player audience signal to ``world["audience_signals"]``.

    Returns the appended canonical row. This is the ONLY world mutation: it does
    not change seats, characters, armies, regions, the edict queue, or treasury,
    and it executes no action. ``alias_map`` is accepted for API symmetry with
    :func:`build_audience_signal_context`; aliasing happens at read time, so the
    stored row keeps canonical ids.
    """

    del alias_map  # aliasing is a read-time concern (see build_audience_signal_context)
    signals = world.setdefault("audience_signals", [])
    if not isinstance(signals, list):
        signals = []
        world["audience_signals"] = signals
    row = {
        "signal_id": f"AUD{len(signals) + 1:03d}",
        "month": int(world.get("month", 0) or 0),
        "person_id": str(person_id) if person_id else None,
        "office_id": str(office_id) if office_id else None,
        "issue_id": str(issue_id) if issue_id else None,
        "tone": str(tone or "consult"),
        "emphasis_tags": list(_strings(emphasis_tags)),
        "source_kind": str(source_kind or "player_claim"),
        "system_verified": bool(system_verified),
        "trace_only": True,
    }
    signals.append(row)
    return row


def _project_signal(row: dict[str, Any], alias_map: dict[str, Any]) -> ImperialAudienceSignal:
    person_id = row.get("person_id")
    office_id = row.get("office_id")
    issue_id = row.get("issue_id")
    return ImperialAudienceSignal(
        signal_id=str(row.get("signal_id", "")),
        month=int(row.get("month", 0) or 0),
        person_alias=alias_character(alias_map, str(person_id), fallback="O_UNKNOWN") if person_id else None,
        office_alias=alias_office(alias_map, str(office_id), fallback="OFF_UNKNOWN") if office_id else None,
        issue_id=str(issue_id) if issue_id else None,
        tone=str(row.get("tone", "consult")),
        emphasis_tags=_strings(row.get("emphasis_tags")),
        source_kind=str(row.get("source_kind", "player_claim")),
        system_verified=bool(row.get("system_verified", False)),
        trace_only=True,
    )


def _signal_to_dict(signal: ImperialAudienceSignal) -> dict[str, Any]:
    data = asdict(signal)
    data["emphasis_tags"] = list(data["emphasis_tags"])
    return data


def projected_audience_signals(world: dict[str, Any], alias_map: dict[str, Any]) -> list[ImperialAudienceSignal]:
    """Return all stored signals as alias-safe projections (for integrators)."""

    rows = world.get("audience_signals", [])
    return [_project_signal(row, alias_map) for row in rows if isinstance(row, dict)]


def build_audience_signal_context(
    world: dict[str, Any],
    alias_map: dict[str, Any],
    *,
    limit: int = 6,
) -> dict[str, Any]:
    """Build the trace-only, alias-only audience signal context for blind prompts."""

    rows = [row for row in world.get("audience_signals", []) if isinstance(row, dict)]
    keep = max(0, int(limit))
    recent = rows[-keep:] if keep else []
    signals = [_signal_to_dict(_project_signal(row, alias_map)) for row in recent]
    return {
        "trace_only": True,
        "signals": signals,
        "rules": [
            "audience signals are salience hints, not orders",
            "audience signals do not mutate truth",
            "system_verified=false means player-originated or unverified emphasis",
        ],
    }


__all__ = [
    "ImperialAudienceSignal",
    "append_audience_signal",
    "build_audience_signal_context",
    "projected_audience_signals",
]
