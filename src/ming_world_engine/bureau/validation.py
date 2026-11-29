"""Stable structural validation for bureau values.

Validation is explicit rather than constructor magic so fixtures can construct
invalid frozen values and assert a stable machine-readable error code.
"""

from __future__ import annotations

from enum import StrEnum
import re

from .model import (
    ApplyJudgment,
    AuthorizationGrant,
    AuthorizationGranted,
    BypassProcedure,
    ConveneCouncil,
    CouncilConvened,
    DeliberationCommand,
    DeliberationEvent,
    DeliberationPhase,
    DeliberationState,
    GrantMode,
    GrantScope,
    GrantSpec,
    HolderReplaced,
    JudgmentApplied,
    JudgmentOutcome,
    LobbyingOpened,
    OpenLobbying,
    ProcedureBypassed,
    ProcedureSpec,
    ProposeSession,
    ReplaceHolder,
    ResolveVote,
    SeatState,
    SessionProposed,
    SessionShelved,
    ShelveSession,
    Stance,
    ThresholdMode,
    Vote,
    VoteCast,
    VoteRecord,
    VoteResolved,
    VoteRule,
    VoteTally,
)


class BureauErrorCode(StrEnum):
    INVALID_IDENTIFIER = "invalid_identifier"
    INVALID_REASON_CODE = "invalid_reason_code"
    INVALID_SPEC_DIGEST = "invalid_spec_digest"
    INVALID_SCOPE = "invalid_scope"
    INVALID_VOTE_RULE = "invalid_vote_rule"
    INVALID_GRANT_SPEC = "invalid_grant_spec"
    INVALID_GRANT = "invalid_grant"
    INVALID_PROCEDURE_SPEC = "invalid_procedure_spec"
    INVALID_SEAT = "invalid_seat"
    INVALID_INITIAL_SEATS = "invalid_initial_seats"
    INVALID_VOTE_RECORD = "invalid_vote_record"
    INVALID_VOTE_TALLY = "invalid_vote_tally"
    INVALID_COMMAND = "invalid_command"
    DUPLICATE_COMMAND_ID = "duplicate_command_id"
    INVALID_EVENT = "invalid_event"
    INVALID_STATE = "invalid_state"
    SPEC_MISMATCH = "spec_mismatch"
    SESSION_MISMATCH = "session_mismatch"
    INVALID_PHASE = "invalid_phase"
    UNKNOWN_SEAT = "unknown_seat"
    STALE_HOLDER = "stale_holder"
    TALK_BUDGET_EXHAUSTED = "talk_budget_exhausted"
    BYPASS_FORBIDDEN = "bypass_forbidden"
    NON_MONOTONIC_TICK = "non_monotonic_tick"
    INVALID_EVENT_SEQUENCE = "invalid_event_sequence"


class BureauValidationError(ValueError):
    """A malformed model, command, event, or state with a stable error code."""

    def __init__(self, code: BureauErrorCode, message: str) -> None:
        self.code = code
        super().__init__(message)


class CommandRejected(ValueError):
    """A structurally valid command rejected by deterministic state rules."""

    def __init__(self, code: BureauErrorCode, message: str) -> None:
        self.code = code
        super().__init__(message)


_IDENTIFIER_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}", re.ASCII)
_REASON_CODE_RE = re.compile(r"[a-z][a-z0-9_]{0,63}", re.ASCII)
_SPEC_DIGEST_RE = re.compile(r"[0-9a-f]{64}", re.ASCII)


def _invalid(code: BureauErrorCode, message: str) -> None:
    raise BureauValidationError(code, message)


def _require_identifier(
    value: object,
    *,
    label: str,
    code: BureauErrorCode = BureauErrorCode.INVALID_IDENTIFIER,
) -> str:
    if type(value) is not str or _IDENTIFIER_RE.fullmatch(value) is None:
        _invalid(code, f"{label} must be a bounded ASCII identifier")
    return value


def _require_reason_code(value: object) -> str:
    if type(value) is not str or _REASON_CODE_RE.fullmatch(value) is None:
        _invalid(
            BureauErrorCode.INVALID_REASON_CODE,
            "reason_code must be a bounded lowercase machine code",
        )
    return value


def _require_spec_digest(value: object) -> str:
    if type(value) is not str or _SPEC_DIGEST_RE.fullmatch(value) is None:
        _invalid(
            BureauErrorCode.INVALID_SPEC_DIGEST,
            "spec_digest must be 64 lowercase hexadecimal characters",
        )
    return value


def _require_int(
    value: object,
    *,
    label: str,
    minimum: int,
    code: BureauErrorCode,
) -> int:
    if type(value) is not int or value < minimum:
        _invalid(code, f"{label} must be an integer >= {minimum}")
    return value


def _require_bool(value: object, *, label: str, code: BureauErrorCode) -> bool:
    if type(value) is not bool:
        _invalid(code, f"{label} must be a bool")
    return value


def _require_tuple(value: object, *, label: str, code: BureauErrorCode) -> tuple[object, ...]:
    if type(value) is not tuple:
        _invalid(code, f"{label} must be a tuple")
    return value


def validate_grant_scope(scope: GrantScope) -> None:
    if not isinstance(scope, GrantScope):
        _invalid(BureauErrorCode.INVALID_SCOPE, "scope must be GrantScope")
    _require_identifier(scope.kind, label="scope.kind", code=BureauErrorCode.INVALID_SCOPE)
    _require_tuple(
        scope.target_ids,
        label="scope.target_ids",
        code=BureauErrorCode.INVALID_SCOPE,
    )
    if not scope.target_ids:
        _invalid(BureauErrorCode.INVALID_SCOPE, "scope.target_ids must not be empty")
    for target_id in scope.target_ids:
        _require_identifier(
            target_id,
            label="scope target id",
            code=BureauErrorCode.INVALID_SCOPE,
        )
    if len(set(scope.target_ids)) != len(scope.target_ids):
        _invalid(BureauErrorCode.INVALID_SCOPE, "scope target ids must be unique")
    if tuple(sorted(scope.target_ids)) != scope.target_ids:
        _invalid(
            BureauErrorCode.INVALID_SCOPE,
            "scope target ids must use canonical sorted order",
        )


def _validate_council_order(council_order: tuple[str, ...]) -> None:
    _require_tuple(
        council_order,
        label="council_order",
        code=BureauErrorCode.INVALID_PROCEDURE_SPEC,
    )
    if not council_order:
        _invalid(
            BureauErrorCode.INVALID_PROCEDURE_SPEC,
            "council_order must not be empty",
        )
    for seat_id in council_order:
        _require_identifier(
            seat_id,
            label="council seat id",
            code=BureauErrorCode.INVALID_PROCEDURE_SPEC,
        )
    if len(set(council_order)) != len(council_order):
        _invalid(
            BureauErrorCode.INVALID_PROCEDURE_SPEC,
            "council_order must contain unique seat ids",
        )


def _validate_ordered_seat_subset(
    values: tuple[str, ...],
    *,
    council_order: tuple[str, ...],
    label: str,
) -> None:
    _require_tuple(values, label=label, code=BureauErrorCode.INVALID_VOTE_RULE)
    for seat_id in values:
        _require_identifier(
            seat_id,
            label=f"{label} seat id",
            code=BureauErrorCode.INVALID_VOTE_RULE,
        )
    if len(set(values)) != len(values):
        _invalid(BureauErrorCode.INVALID_VOTE_RULE, f"{label} must be unique")
    unknown = set(values).difference(council_order)
    if unknown:
        _invalid(
            BureauErrorCode.INVALID_VOTE_RULE,
            f"{label} contains seats outside council_order: {sorted(unknown)!r}",
        )
    expected_order = tuple(seat_id for seat_id in council_order if seat_id in set(values))
    if values != expected_order:
        _invalid(
            BureauErrorCode.INVALID_VOTE_RULE,
            f"{label} must follow council_order",
        )


def validate_vote_rule(rule: VoteRule, *, council_order: tuple[str, ...]) -> None:
    if not isinstance(rule, VoteRule):
        _invalid(BureauErrorCode.INVALID_VOTE_RULE, "vote_rule must be VoteRule")
    if not isinstance(rule.threshold_mode, ThresholdMode):
        _invalid(
            BureauErrorCode.INVALID_VOTE_RULE,
            "threshold_mode must be ThresholdMode",
        )
    quorum = _require_int(
        rule.quorum,
        label="quorum",
        minimum=1,
        code=BureauErrorCode.INVALID_VOTE_RULE,
    )
    if quorum > len(council_order):
        _invalid(
            BureauErrorCode.INVALID_VOTE_RULE,
            "quorum cannot exceed the council size",
        )
    if rule.threshold_mode is ThresholdMode.AT_LEAST:
        minimum_support = _require_int(
            rule.minimum_support,
            label="minimum_support",
            minimum=1,
            code=BureauErrorCode.INVALID_VOTE_RULE,
        )
        if minimum_support > len(council_order):
            _invalid(
                BureauErrorCode.INVALID_VOTE_RULE,
                "minimum_support cannot exceed the council size",
            )
    elif rule.minimum_support is not None:
        _invalid(
            BureauErrorCode.INVALID_VOTE_RULE,
            "minimum_support is only valid for AT_LEAST",
        )
    _validate_ordered_seat_subset(
        rule.required_present,
        council_order=council_order,
        label="required_present",
    )
    _validate_ordered_seat_subset(
        rule.veto_if_opposed,
        council_order=council_order,
        label="veto_if_opposed",
    )


def validate_grant_spec(grant: GrantSpec) -> None:
    if not isinstance(grant, GrantSpec):
        _invalid(BureauErrorCode.INVALID_GRANT_SPEC, "grant must be GrantSpec")
    _require_identifier(
        grant.capability,
        label="grant capability",
        code=BureauErrorCode.INVALID_GRANT_SPEC,
    )
    _require_int(
        grant.ttl_ticks,
        label="grant ttl_ticks",
        minimum=1,
        code=BureauErrorCode.INVALID_GRANT_SPEC,
    )
    _require_int(
        grant.max_uses,
        label="grant max_uses",
        minimum=1,
        code=BureauErrorCode.INVALID_GRANT_SPEC,
    )


def validate_procedure_spec(spec: ProcedureSpec) -> None:
    if not isinstance(spec, ProcedureSpec):
        _invalid(
            BureauErrorCode.INVALID_PROCEDURE_SPEC,
            "spec must be ProcedureSpec",
        )
    _require_identifier(
        spec.procedure_id,
        label="procedure_id",
        code=BureauErrorCode.INVALID_PROCEDURE_SPEC,
    )
    _require_int(
        spec.version,
        label="procedure version",
        minimum=1,
        code=BureauErrorCode.INVALID_PROCEDURE_SPEC,
    )
    _validate_council_order(spec.council_order)
    validate_vote_rule(spec.vote_rule, council_order=spec.council_order)
    _require_int(
        spec.talks_per_seat,
        label="talks_per_seat",
        minimum=1,
        code=BureauErrorCode.INVALID_PROCEDURE_SPEC,
    )
    _require_bool(
        spec.bypass_allowed,
        label="bypass_allowed",
        code=BureauErrorCode.INVALID_PROCEDURE_SPEC,
    )
    validate_grant_spec(spec.grant)


def validate_seat_state(seat: SeatState) -> None:
    if not isinstance(seat, SeatState):
        _invalid(BureauErrorCode.INVALID_SEAT, "seat must be SeatState")
    _require_identifier(seat.seat_id, label="seat_id", code=BureauErrorCode.INVALID_SEAT)
    _require_identifier(
        seat.holder_id,
        label="holder_id",
        code=BureauErrorCode.INVALID_SEAT,
    )
    if not isinstance(seat.stance, Stance):
        _invalid(BureauErrorCode.INVALID_SEAT, "seat stance must be Stance")
    _require_bool(seat.present, label="seat present", code=BureauErrorCode.INVALID_SEAT)
    _require_bool(seat.hardened, label="seat hardened", code=BureauErrorCode.INVALID_SEAT)
    _require_int(
        seat.talks_used,
        label="seat talks_used",
        minimum=0,
        code=BureauErrorCode.INVALID_SEAT,
    )


def _validate_seat_tuple(
    seats: tuple[SeatState, ...],
    *,
    code: BureauErrorCode,
    require_initial: bool,
) -> None:
    _require_tuple(seats, label="seats", code=code)
    if not seats:
        _invalid(code, "seats must not be empty")
    for seat in seats:
        validate_seat_state(seat)
        if require_initial and (seat.talks_used != 0 or seat.hardened):
            _invalid(code, "initial seats must have zero talks and not be hardened")
    seat_ids = tuple(seat.seat_id for seat in seats)
    if len(set(seat_ids)) != len(seat_ids):
        _invalid(code, "seat ids must be unique")


def validate_initial_seats(
    seats: tuple[SeatState, ...],
    spec: ProcedureSpec,
) -> None:
    validate_procedure_spec(spec)
    _validate_seat_tuple(
        seats,
        code=BureauErrorCode.INVALID_INITIAL_SEATS,
        require_initial=True,
    )
    if tuple(seat.seat_id for seat in seats) != spec.council_order:
        _invalid(
            BureauErrorCode.INVALID_INITIAL_SEATS,
            "initial seats must exactly match council_order",
        )


def validate_vote_record(record: VoteRecord) -> None:
    if not isinstance(record, VoteRecord):
        _invalid(
            BureauErrorCode.INVALID_VOTE_RECORD,
            "vote record must be VoteRecord",
        )
    _require_int(
        record.ordinal,
        label="vote ordinal",
        minimum=0,
        code=BureauErrorCode.INVALID_VOTE_RECORD,
    )
    _require_identifier(
        record.seat_id,
        label="vote seat_id",
        code=BureauErrorCode.INVALID_VOTE_RECORD,
    )
    _require_identifier(
        record.holder_id,
        label="vote holder_id",
        code=BureauErrorCode.INVALID_VOTE_RECORD,
    )
    if not isinstance(record.stance, Stance):
        _invalid(
            BureauErrorCode.INVALID_VOTE_RECORD,
            "vote stance must be Stance",
        )
    _require_bool(
        record.present,
        label="vote present",
        code=BureauErrorCode.INVALID_VOTE_RECORD,
    )
    if record.present and not isinstance(record.vote, Vote):
        _invalid(
            BureauErrorCode.INVALID_VOTE_RECORD,
            "a present seat must cast a Vote",
        )
    if not record.present and record.vote is not None:
        _invalid(
            BureauErrorCode.INVALID_VOTE_RECORD,
            "an absent seat must have vote=None",
        )


def validate_vote_tally(tally: VoteTally) -> None:
    if not isinstance(tally, VoteTally):
        _invalid(BureauErrorCode.INVALID_VOTE_TALLY, "tally must be VoteTally")
    for label, value in (
        ("present_count", tally.present_count),
        ("support_count", tally.support_count),
        ("oppose_count", tally.oppose_count),
        ("abstain_count", tally.abstain_count),
    ):
        _require_int(
            value,
            label=label,
            minimum=0,
            code=BureauErrorCode.INVALID_VOTE_TALLY,
        )
    if tally.present_count != (
        tally.support_count + tally.oppose_count + tally.abstain_count
    ):
        _invalid(
            BureauErrorCode.INVALID_VOTE_TALLY,
            "present_count must equal support + oppose + abstain",
        )
    for label, value in (
        ("quorum_met", tally.quorum_met),
        ("required_present_met", tally.required_present_met),
        ("veto_triggered", tally.veto_triggered),
        ("threshold_met", tally.threshold_met),
    ):
        _require_bool(value, label=label, code=BureauErrorCode.INVALID_VOTE_TALLY)


def _tally_passed(tally: VoteTally) -> bool:
    return (
        tally.quorum_met
        and tally.required_present_met
        and not tally.veto_triggered
        and tally.threshold_met
    )


def validate_authorization_grant(grant: AuthorizationGrant) -> None:
    if not isinstance(grant, AuthorizationGrant):
        _invalid(
            BureauErrorCode.INVALID_GRANT,
            "grant must be AuthorizationGrant",
        )
    for label, value in (
        ("grant_id", grant.grant_id),
        ("grant session_id", grant.session_id),
        ("grant procedure_id", grant.procedure_id),
        ("grant capability", grant.capability),
    ):
        _require_identifier(value, label=label, code=BureauErrorCode.INVALID_GRANT)
    _require_int(
        grant.procedure_version,
        label="grant procedure_version",
        minimum=1,
        code=BureauErrorCode.INVALID_GRANT,
    )
    _require_spec_digest(grant.spec_digest)
    validate_grant_scope(grant.scope)
    if not isinstance(grant.mode, GrantMode):
        _invalid(BureauErrorCode.INVALID_GRANT, "grant mode must be GrantMode")
    issued_tick = _require_int(
        grant.issued_tick,
        label="grant issued_tick",
        minimum=0,
        code=BureauErrorCode.INVALID_GRANT,
    )
    expires_tick = _require_int(
        grant.expires_tick,
        label="grant expires_tick",
        minimum=1,
        code=BureauErrorCode.INVALID_GRANT,
    )
    if expires_tick <= issued_tick:
        _invalid(
            BureauErrorCode.INVALID_GRANT,
            "grant expires_tick must be after issued_tick",
        )
    _require_int(
        grant.max_uses,
        label="grant max_uses",
        minimum=1,
        code=BureauErrorCode.INVALID_GRANT,
    )


def is_grant_valid(
    grant: AuthorizationGrant,
    *,
    tick: int,
    capability: str,
    scope: GrantScope,
) -> bool:
    """Check the unconsumed WP07A grant contract using a half-open lifetime."""

    validate_authorization_grant(grant)
    checked_tick = _require_int(
        tick,
        label="tick",
        minimum=0,
        code=BureauErrorCode.INVALID_GRANT,
    )
    checked_capability = _require_identifier(
        capability,
        label="capability",
        code=BureauErrorCode.INVALID_GRANT,
    )
    validate_grant_scope(scope)
    return (
        grant.issued_tick <= checked_tick < grant.expires_tick
        and grant.capability == checked_capability
        and grant.scope == scope
        and grant.max_uses > 0
    )


def _validate_command_envelope(command: DeliberationCommand) -> None:
    _require_identifier(
        command.session_id,
        label="command session_id",
        code=BureauErrorCode.INVALID_COMMAND,
    )
    _require_identifier(
        command.command_id,
        label="command_id",
        code=BureauErrorCode.INVALID_COMMAND,
    )
    _require_int(
        command.logical_tick,
        label="command logical_tick",
        minimum=0,
        code=BureauErrorCode.INVALID_COMMAND,
    )


def validate_command(command: object) -> None:
    if not isinstance(
        command,
        (
            ProposeSession,
            OpenLobbying,
            ApplyJudgment,
            ReplaceHolder,
            ConveneCouncil,
            ResolveVote,
            ShelveSession,
            BypassProcedure,
        ),
    ):
        _invalid(BureauErrorCode.INVALID_COMMAND, "unknown command type")
    _validate_command_envelope(command)
    if isinstance(command, ProposeSession):
        _require_identifier(
            command.procedure_id,
            label="command procedure_id",
            code=BureauErrorCode.INVALID_COMMAND,
        )
        _require_int(
            command.procedure_version,
            label="command procedure_version",
            minimum=1,
            code=BureauErrorCode.INVALID_COMMAND,
        )
        _validate_seat_tuple(
            command.seats,
            code=BureauErrorCode.INVALID_COMMAND,
            require_initial=True,
        )
        _require_identifier(
            command.reserved_grant_id,
            label="reserved_grant_id",
            code=BureauErrorCode.INVALID_COMMAND,
        )
        validate_grant_scope(command.grant_scope)
    elif isinstance(command, ApplyJudgment):
        _require_identifier(
            command.seat_id,
            label="judgment seat_id",
            code=BureauErrorCode.INVALID_COMMAND,
        )
        _require_identifier(
            command.expected_holder_id,
            label="expected_holder_id",
            code=BureauErrorCode.INVALID_COMMAND,
        )
        if not isinstance(command.outcome, JudgmentOutcome):
            _invalid(
                BureauErrorCode.INVALID_COMMAND,
                "judgment outcome must be JudgmentOutcome",
            )
        _require_reason_code(command.reason_code)
    elif isinstance(command, ReplaceHolder):
        for label, value in (
            ("replacement seat_id", command.seat_id),
            ("expected_holder_id", command.expected_holder_id),
            ("new_holder_id", command.new_holder_id),
        ):
            _require_identifier(value, label=label, code=BureauErrorCode.INVALID_COMMAND)
        if command.new_holder_id == command.expected_holder_id:
            _invalid(
                BureauErrorCode.INVALID_COMMAND,
                "replacement holder must differ from expected holder",
            )
        if not isinstance(command.initial_stance, Stance):
            _invalid(
                BureauErrorCode.INVALID_COMMAND,
                "replacement initial_stance must be Stance",
            )


def _validate_event_envelope(event: DeliberationEvent) -> None:
    _require_int(
        event.sequence,
        label="event sequence",
        minimum=0,
        code=BureauErrorCode.INVALID_EVENT,
    )
    _require_identifier(
        event.session_id,
        label="event session_id",
        code=BureauErrorCode.INVALID_EVENT,
    )
    _require_identifier(
        event.command_id,
        label="event command_id",
        code=BureauErrorCode.INVALID_EVENT,
    )
    _require_int(
        event.logical_tick,
        label="event logical_tick",
        minimum=0,
        code=BureauErrorCode.INVALID_EVENT,
    )


def _validate_judgment_event(event: JudgmentApplied) -> None:
    for label, value in (
        ("judgment seat_id", event.seat_id),
        ("judgment holder_id", event.holder_id),
    ):
        _require_identifier(value, label=label, code=BureauErrorCode.INVALID_EVENT)
    if not isinstance(event.outcome, JudgmentOutcome):
        _invalid(BureauErrorCode.INVALID_EVENT, "event outcome must be JudgmentOutcome")
    _require_reason_code(event.reason_code)
    if not isinstance(event.stance_before, Stance) or not isinstance(
        event.stance_after, Stance
    ):
        _invalid(BureauErrorCode.INVALID_EVENT, "judgment stances must be Stance")
    before = int(event.stance_before)
    delta = {
        JudgmentOutcome.SWAYED: 1,
        JudgmentOutcome.UNMOVED: 0,
        JudgmentOutcome.OFFENDED: -1,
    }[event.outcome]
    expected_stance = Stance(max(-2, min(2, before + delta)))
    if event.stance_after is not expected_stance:
        _invalid(BureauErrorCode.INVALID_EVENT, "judgment stance transition is invalid")
    talks_before = _require_int(
        event.talks_used_before,
        label="talks_used_before",
        minimum=0,
        code=BureauErrorCode.INVALID_EVENT,
    )
    talks_after = _require_int(
        event.talks_used_after,
        label="talks_used_after",
        minimum=1,
        code=BureauErrorCode.INVALID_EVENT,
    )
    if talks_after != talks_before + 1:
        _invalid(BureauErrorCode.INVALID_EVENT, "judgment must consume exactly one talk")
    _require_bool(
        event.hardened_before,
        label="hardened_before",
        code=BureauErrorCode.INVALID_EVENT,
    )
    _require_bool(
        event.hardened_after,
        label="hardened_after",
        code=BureauErrorCode.INVALID_EVENT,
    )
    expected_hardened = (
        event.hardened_before or event.outcome is JudgmentOutcome.OFFENDED
    )
    if event.hardened_after is not expected_hardened:
        _invalid(BureauErrorCode.INVALID_EVENT, "judgment hardened transition is invalid")


def _validate_holder_replaced_event(event: HolderReplaced) -> None:
    for label, value in (
        ("replacement seat_id", event.seat_id),
        ("old_holder_id", event.old_holder_id),
        ("new_holder_id", event.new_holder_id),
    ):
        _require_identifier(value, label=label, code=BureauErrorCode.INVALID_EVENT)
    if event.old_holder_id == event.new_holder_id:
        _invalid(BureauErrorCode.INVALID_EVENT, "replacement holder must change")
    if not isinstance(event.old_stance, Stance) or not isinstance(
        event.new_stance, Stance
    ):
        _invalid(BureauErrorCode.INVALID_EVENT, "replacement stances must be Stance")
    _require_int(
        event.old_talks_used,
        label="old_talks_used",
        minimum=0,
        code=BureauErrorCode.INVALID_EVENT,
    )
    if type(event.new_talks_used) is not int or event.new_talks_used != 0:
        _invalid(BureauErrorCode.INVALID_EVENT, "replacement must reset talks to zero")
    _require_bool(
        event.old_hardened,
        label="old_hardened",
        code=BureauErrorCode.INVALID_EVENT,
    )
    if type(event.new_hardened) is not bool or event.new_hardened:
        _invalid(BureauErrorCode.INVALID_EVENT, "replacement must clear hardened")


def validate_event(event: object) -> None:
    if not isinstance(
        event,
        (
            SessionProposed,
            LobbyingOpened,
            JudgmentApplied,
            HolderReplaced,
            CouncilConvened,
            VoteCast,
            VoteResolved,
            SessionShelved,
            ProcedureBypassed,
            AuthorizationGranted,
        ),
    ):
        _invalid(BureauErrorCode.INVALID_EVENT, "unknown event type")
    _validate_event_envelope(event)
    if isinstance(event, SessionProposed):
        _require_identifier(
            event.procedure_id,
            label="event procedure_id",
            code=BureauErrorCode.INVALID_EVENT,
        )
        _require_int(
            event.procedure_version,
            label="event procedure_version",
            minimum=1,
            code=BureauErrorCode.INVALID_EVENT,
        )
        _require_spec_digest(event.spec_digest)
        _validate_seat_tuple(
            event.seats,
            code=BureauErrorCode.INVALID_EVENT,
            require_initial=True,
        )
        _require_identifier(
            event.reserved_grant_id,
            label="event reserved_grant_id",
            code=BureauErrorCode.INVALID_EVENT,
        )
        validate_grant_scope(event.grant_scope)
    elif isinstance(event, JudgmentApplied):
        _validate_judgment_event(event)
    elif isinstance(event, HolderReplaced):
        _validate_holder_replaced_event(event)
    elif isinstance(event, VoteCast):
        validate_vote_record(
            VoteRecord(
                ordinal=event.ordinal,
                seat_id=event.seat_id,
                holder_id=event.holder_id,
                stance=event.stance,
                present=event.present,
                vote=event.vote,
            )
        )
    elif isinstance(event, VoteResolved):
        if event.outcome not in {
            DeliberationPhase.PASSED,
            DeliberationPhase.REJECTED,
        }:
            _invalid(
                BureauErrorCode.INVALID_EVENT,
                "vote outcome must be PASSED or REJECTED",
            )
        validate_vote_tally(event.tally)
        if (event.outcome is DeliberationPhase.PASSED) != _tally_passed(event.tally):
            _invalid(
                BureauErrorCode.INVALID_EVENT,
                "vote outcome does not match its tally",
            )
    elif isinstance(event, ProcedureBypassed):
        _require_bool(
            event.after_rejection,
            label="after_rejection",
            code=BureauErrorCode.INVALID_EVENT,
        )
    elif isinstance(event, AuthorizationGranted):
        validate_authorization_grant(event.grant)
        if event.grant.session_id != event.session_id:
            _invalid(BureauErrorCode.INVALID_EVENT, "grant event session mismatch")
        if event.grant.issued_tick != event.logical_tick:
            _invalid(BureauErrorCode.INVALID_EVENT, "grant event tick mismatch")


def _validate_votes_against_seats(state: DeliberationState) -> None:
    _require_tuple(
        state.votes,
        label="state votes",
        code=BureauErrorCode.INVALID_STATE,
    )
    if len(state.votes) > len(state.seats):
        _invalid(BureauErrorCode.INVALID_STATE, "state has too many vote records")
    for ordinal, record in enumerate(state.votes):
        validate_vote_record(record)
        if record.ordinal != ordinal:
            _invalid(BureauErrorCode.INVALID_STATE, "vote ordinals must be contiguous")
        seat = state.seats[ordinal]
        if (
            record.seat_id != seat.seat_id
            or record.holder_id != seat.holder_id
            or record.stance is not seat.stance
            or record.present is not seat.present
        ):
            _invalid(
                BureauErrorCode.INVALID_STATE,
                "vote records must follow the current ordered seats",
            )


def _validate_tally_against_votes(state: DeliberationState) -> None:
    if state.vote_tally is None:
        return
    validate_vote_tally(state.vote_tally)
    present = tuple(record for record in state.votes if record.present)
    expected = (
        len(present),
        sum(record.vote is Vote.SUPPORT for record in present),
        sum(record.vote is Vote.OPPOSE for record in present),
        sum(record.vote is Vote.ABSTAIN for record in present),
    )
    actual = (
        state.vote_tally.present_count,
        state.vote_tally.support_count,
        state.vote_tally.oppose_count,
        state.vote_tally.abstain_count,
    )
    if actual != expected:
        _invalid(BureauErrorCode.INVALID_STATE, "vote tally does not match vote records")


def _validate_state_grant(
    state: DeliberationState,
    *,
    allow_pending_grant: bool,
) -> None:
    grant = state.authorization_grant
    grants_required = state.phase in {
        DeliberationPhase.PASSED,
        DeliberationPhase.BYPASSED,
    }
    if grant is None:
        if grants_required and not allow_pending_grant:
            _invalid(BureauErrorCode.INVALID_STATE, "terminal authorization is missing")
        return
    if not grants_required:
        _invalid(BureauErrorCode.INVALID_STATE, "this phase cannot hold a grant")
    validate_authorization_grant(grant)
    if (
        grant.grant_id != state.reserved_grant_id
        or grant.session_id != state.session_id
        or grant.procedure_id != state.procedure_id
        or grant.procedure_version != state.procedure_version
        or grant.spec_digest != state.spec_digest
        or grant.scope != state.grant_scope
        or grant.issued_tick != state.logical_tick
    ):
        _invalid(BureauErrorCode.INVALID_STATE, "grant does not match its session")
    expected_mode = (
        GrantMode.COUNCIL
        if state.phase is DeliberationPhase.PASSED
        else GrantMode.BYPASS
    )
    if grant.mode is not expected_mode:
        _invalid(BureauErrorCode.INVALID_STATE, "grant mode does not match phase")


def validate_state(
    state: DeliberationState,
    *,
    allow_pending_grant: bool = False,
) -> None:
    if not isinstance(state, DeliberationState):
        _invalid(BureauErrorCode.INVALID_STATE, "state must be DeliberationState")
    for label, value in (
        ("state session_id", state.session_id),
        ("state procedure_id", state.procedure_id),
        ("state reserved_grant_id", state.reserved_grant_id),
    ):
        _require_identifier(value, label=label, code=BureauErrorCode.INVALID_STATE)
    _require_int(
        state.procedure_version,
        label="state procedure_version",
        minimum=1,
        code=BureauErrorCode.INVALID_STATE,
    )
    _require_spec_digest(state.spec_digest)
    if not isinstance(state.phase, DeliberationPhase):
        _invalid(BureauErrorCode.INVALID_STATE, "state phase must be DeliberationPhase")
    _require_int(
        state.logical_tick,
        label="state logical_tick",
        minimum=0,
        code=BureauErrorCode.INVALID_STATE,
    )
    _require_int(
        state.event_count,
        label="state event_count",
        minimum=0,
        code=BureauErrorCode.INVALID_STATE,
    )
    processed_command_ids = _require_tuple(
        state.processed_command_ids,
        label="processed_command_ids",
        code=BureauErrorCode.INVALID_STATE,
    )
    if not processed_command_ids:
        _invalid(
            BureauErrorCode.INVALID_STATE,
            "processed_command_ids must not be empty",
        )
    for command_id in processed_command_ids:
        _require_identifier(
            command_id,
            label="processed command_id",
            code=BureauErrorCode.INVALID_STATE,
        )
    if len(set(processed_command_ids)) != len(processed_command_ids):
        _invalid(
            BureauErrorCode.INVALID_STATE,
            "processed_command_ids must be unique",
        )
    if len(processed_command_ids) > state.event_count:
        _invalid(
            BureauErrorCode.INVALID_STATE,
            "processed_command_ids cannot exceed event_count",
        )
    _validate_seat_tuple(
        state.seats,
        code=BureauErrorCode.INVALID_STATE,
        require_initial=False,
    )
    validate_grant_scope(state.grant_scope)
    _require_bool(
        state.rejected_once,
        label="state rejected_once",
        code=BureauErrorCode.INVALID_STATE,
    )
    _validate_votes_against_seats(state)
    _validate_tally_against_votes(state)

    if state.phase in {
        DeliberationPhase.PROPOSED,
        DeliberationPhase.LOBBYING,
        DeliberationPhase.SHELVED,
    }:
        if state.votes or state.vote_tally is not None or state.rejected_once:
            _invalid(BureauErrorCode.INVALID_STATE, "pre-vote phase has vote residue")
    elif state.phase is DeliberationPhase.CONVENED:
        if state.vote_tally is not None or state.rejected_once:
            _invalid(BureauErrorCode.INVALID_STATE, "convened phase cannot be resolved")
    elif state.phase in {DeliberationPhase.PASSED, DeliberationPhase.REJECTED}:
        if len(state.votes) != len(state.seats) or state.vote_tally is None:
            _invalid(BureauErrorCode.INVALID_STATE, "resolved vote must cover every seat")
        passed = _tally_passed(state.vote_tally)
        if (state.phase is DeliberationPhase.PASSED) != passed:
            _invalid(BureauErrorCode.INVALID_STATE, "state phase does not match vote tally")
        if state.rejected_once is (state.phase is not DeliberationPhase.REJECTED):
            _invalid(BureauErrorCode.INVALID_STATE, "rejected_once does not match vote phase")
    elif state.phase is DeliberationPhase.BYPASSED:
        if state.rejected_once:
            if len(state.votes) != len(state.seats) or state.vote_tally is None:
                _invalid(
                    BureauErrorCode.INVALID_STATE,
                    "bypass after rejection must preserve the rejected vote",
                )
            if _tally_passed(state.vote_tally):
                _invalid(
                    BureauErrorCode.INVALID_STATE,
                    "bypass after rejection cannot preserve a passing tally",
                )
        elif state.votes or state.vote_tally is not None:
            _invalid(
                BureauErrorCode.INVALID_STATE,
                "direct bypass cannot contain a resolved vote",
            )

    _validate_state_grant(state, allow_pending_grant=allow_pending_grant)


__all__ = [
    "BureauErrorCode",
    "BureauValidationError",
    "CommandRejected",
    "is_grant_valid",
    "validate_authorization_grant",
    "validate_command",
    "validate_event",
    "validate_grant_scope",
    "validate_grant_spec",
    "validate_initial_seats",
    "validate_procedure_spec",
    "validate_seat_state",
    "validate_state",
    "validate_vote_record",
    "validate_vote_rule",
    "validate_vote_tally",
]
