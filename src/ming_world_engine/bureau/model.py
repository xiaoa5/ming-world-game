"""Strongly typed values for the deterministic bureau kernel.

The module is deliberately data-only.  It has no game-domain imports and all
containers held by the core models are tuples of frozen values.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import IntEnum, StrEnum
from typing import TypeAlias


class DeliberationPhase(StrEnum):
    PROPOSED = "proposed"
    LOBBYING = "lobbying"
    CONVENED = "convened"
    PASSED = "passed"
    REJECTED = "rejected"
    SHELVED = "shelved"
    BYPASSED = "bypassed"


class Stance(IntEnum):
    STRONGLY_OPPOSE = -2
    OPPOSE = -1
    NEUTRAL = 0
    SUPPORT = 1
    STRONGLY_SUPPORT = 2


class Vote(StrEnum):
    SUPPORT = "support"
    OPPOSE = "oppose"
    ABSTAIN = "abstain"


class JudgmentOutcome(StrEnum):
    SWAYED = "swayed"
    UNMOVED = "unmoved"
    OFFENDED = "offended"


class GrantMode(StrEnum):
    COUNCIL = "council"
    BYPASS = "bypass"


class ThresholdMode(StrEnum):
    STRICT_MAJORITY = "strict_majority"
    AT_LEAST = "at_least"
    NO_OPPOSITION = "no_opposition"


@dataclass(frozen=True, slots=True)
class GrantScope:
    """Canonical scope selected by the caller when a session is proposed."""

    kind: str
    target_ids: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class VoteRule:
    quorum: int
    threshold_mode: ThresholdMode
    minimum_support: int | None = None
    required_present: tuple[str, ...] = ()
    veto_if_opposed: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class GrantSpec:
    capability: str
    ttl_ticks: int
    max_uses: int


@dataclass(frozen=True, slots=True)
class ProcedureSpec:
    procedure_id: str
    version: int
    council_order: tuple[str, ...]
    vote_rule: VoteRule
    talks_per_seat: int
    bypass_allowed: bool
    grant: GrantSpec


@dataclass(frozen=True, slots=True)
class SeatState:
    seat_id: str
    holder_id: str
    stance: Stance
    present: bool
    hardened: bool = False
    talks_used: int = 0


@dataclass(frozen=True, slots=True)
class VoteRecord:
    ordinal: int
    seat_id: str
    holder_id: str
    stance: Stance
    present: bool
    vote: Vote | None


@dataclass(frozen=True, slots=True)
class VoteTally:
    present_count: int
    support_count: int
    oppose_count: int
    abstain_count: int
    quorum_met: bool
    required_present_met: bool
    veto_triggered: bool
    threshold_met: bool


@dataclass(frozen=True, slots=True)
class AuthorizationGrant:
    grant_id: str
    session_id: str
    procedure_id: str
    procedure_version: int
    spec_digest: str
    capability: str
    scope: GrantScope
    mode: GrantMode
    issued_tick: int
    expires_tick: int
    max_uses: int


@dataclass(frozen=True, slots=True)
class DeliberationState:
    session_id: str
    procedure_id: str
    procedure_version: int
    spec_digest: str
    phase: DeliberationPhase
    logical_tick: int
    seats: tuple[SeatState, ...]
    reserved_grant_id: str
    grant_scope: GrantScope
    processed_command_ids: tuple[str, ...]
    votes: tuple[VoteRecord, ...] = ()
    vote_tally: VoteTally | None = None
    authorization_grant: AuthorizationGrant | None = None
    rejected_once: bool = False
    event_count: int = 0


# Commands.  Common envelope fields are repeated intentionally: the public
# constructor for every command visibly requires its session, id, and tick.


@dataclass(frozen=True, slots=True)
class ProposeSession:
    session_id: str
    command_id: str
    logical_tick: int
    procedure_id: str
    procedure_version: int
    seats: tuple[SeatState, ...]
    reserved_grant_id: str
    grant_scope: GrantScope


@dataclass(frozen=True, slots=True)
class OpenLobbying:
    session_id: str
    command_id: str
    logical_tick: int


@dataclass(frozen=True, slots=True)
class ApplyJudgment:
    session_id: str
    command_id: str
    logical_tick: int
    seat_id: str
    expected_holder_id: str
    outcome: JudgmentOutcome
    reason_code: str


@dataclass(frozen=True, slots=True)
class ReplaceHolder:
    session_id: str
    command_id: str
    logical_tick: int
    seat_id: str
    expected_holder_id: str
    new_holder_id: str
    initial_stance: Stance


@dataclass(frozen=True, slots=True)
class ConveneCouncil:
    session_id: str
    command_id: str
    logical_tick: int


@dataclass(frozen=True, slots=True)
class ResolveVote:
    session_id: str
    command_id: str
    logical_tick: int


@dataclass(frozen=True, slots=True)
class ShelveSession:
    session_id: str
    command_id: str
    logical_tick: int


@dataclass(frozen=True, slots=True)
class BypassProcedure:
    session_id: str
    command_id: str
    logical_tick: int


DeliberationCommand: TypeAlias = (
    ProposeSession
    | OpenLobbying
    | ApplyJudgment
    | ReplaceHolder
    | ConveneCouncil
    | ResolveVote
    | ShelveSession
    | BypassProcedure
)


# Events.  ``sequence`` is the zero-based global event position.  Events
# emitted by one command share its logical tick and command id.


@dataclass(frozen=True, slots=True)
class SessionProposed:
    sequence: int
    session_id: str
    command_id: str
    logical_tick: int
    procedure_id: str
    procedure_version: int
    spec_digest: str
    seats: tuple[SeatState, ...]
    reserved_grant_id: str
    grant_scope: GrantScope


@dataclass(frozen=True, slots=True)
class LobbyingOpened:
    sequence: int
    session_id: str
    command_id: str
    logical_tick: int


@dataclass(frozen=True, slots=True)
class JudgmentApplied:
    sequence: int
    session_id: str
    command_id: str
    logical_tick: int
    seat_id: str
    holder_id: str
    outcome: JudgmentOutcome
    reason_code: str
    stance_before: Stance
    stance_after: Stance
    talks_used_before: int
    talks_used_after: int
    hardened_before: bool
    hardened_after: bool


@dataclass(frozen=True, slots=True)
class HolderReplaced:
    sequence: int
    session_id: str
    command_id: str
    logical_tick: int
    seat_id: str
    old_holder_id: str
    new_holder_id: str
    old_stance: Stance
    new_stance: Stance
    old_talks_used: int
    new_talks_used: int
    old_hardened: bool
    new_hardened: bool


@dataclass(frozen=True, slots=True)
class CouncilConvened:
    sequence: int
    session_id: str
    command_id: str
    logical_tick: int


@dataclass(frozen=True, slots=True)
class VoteCast:
    sequence: int
    session_id: str
    command_id: str
    logical_tick: int
    ordinal: int
    seat_id: str
    holder_id: str
    stance: Stance
    present: bool
    vote: Vote | None


@dataclass(frozen=True, slots=True)
class VoteResolved:
    sequence: int
    session_id: str
    command_id: str
    logical_tick: int
    outcome: DeliberationPhase
    tally: VoteTally


@dataclass(frozen=True, slots=True)
class SessionShelved:
    sequence: int
    session_id: str
    command_id: str
    logical_tick: int


@dataclass(frozen=True, slots=True)
class ProcedureBypassed:
    sequence: int
    session_id: str
    command_id: str
    logical_tick: int
    after_rejection: bool


@dataclass(frozen=True, slots=True)
class AuthorizationGranted:
    sequence: int
    session_id: str
    command_id: str
    logical_tick: int
    grant: AuthorizationGrant


DeliberationEvent: TypeAlias = (
    SessionProposed
    | LobbyingOpened
    | JudgmentApplied
    | HolderReplaced
    | CouncilConvened
    | VoteCast
    | VoteResolved
    | SessionShelved
    | ProcedureBypassed
    | AuthorizationGranted
)


__all__ = [
    "ApplyJudgment",
    "AuthorizationGrant",
    "AuthorizationGranted",
    "BypassProcedure",
    "ConveneCouncil",
    "CouncilConvened",
    "DeliberationCommand",
    "DeliberationEvent",
    "DeliberationPhase",
    "DeliberationState",
    "GrantMode",
    "GrantScope",
    "GrantSpec",
    "HolderReplaced",
    "JudgmentApplied",
    "JudgmentOutcome",
    "LobbyingOpened",
    "OpenLobbying",
    "ProcedureBypassed",
    "ProcedureSpec",
    "ProposeSession",
    "ReplaceHolder",
    "ResolveVote",
    "SeatState",
    "SessionProposed",
    "SessionShelved",
    "ShelveSession",
    "Stance",
    "ThresholdMode",
    "Vote",
    "VoteCast",
    "VoteRecord",
    "VoteResolved",
    "VoteRule",
    "VoteTally",
]
