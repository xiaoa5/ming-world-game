"""Pure command decisions, event evolution, and replay for the bureau kernel."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace

from .ledger import spec_digest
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
    VoteTally,
)
from .validation import (
    BureauErrorCode,
    BureauValidationError,
    CommandRejected,
    validate_command,
    validate_event,
    validate_initial_seats,
    validate_procedure_spec,
    validate_state,
)


_REPLACE_PHASES = frozenset(
    {DeliberationPhase.PROPOSED, DeliberationPhase.LOBBYING}
)
_SHELVE_PHASES = frozenset(
    {
        DeliberationPhase.PROPOSED,
        DeliberationPhase.LOBBYING,
        DeliberationPhase.CONVENED,
    }
)
_BYPASS_PHASES = frozenset(
    {
        DeliberationPhase.PROPOSED,
        DeliberationPhase.LOBBYING,
        DeliberationPhase.CONVENED,
        DeliberationPhase.REJECTED,
    }
)
_DUPLICATE_COMMAND_MESSAGE = "command_id was already accepted in this session"


def _reject(code: BureauErrorCode, message: str) -> None:
    raise CommandRejected(code, message)


def _invalid_event(code: BureauErrorCode, message: str) -> None:
    raise BureauValidationError(code, message)


def stance_to_vote(stance: Stance) -> Vote:
    if not isinstance(stance, Stance):
        raise BureauValidationError(
            BureauErrorCode.INVALID_SEAT,
            "stance_to_vote requires Stance",
        )
    if stance >= Stance.SUPPORT:
        return Vote.SUPPORT
    if stance <= Stance.OPPOSE:
        return Vote.OPPOSE
    return Vote.ABSTAIN


def _seat_index(seats: tuple[SeatState, ...], seat_id: str) -> int:
    for index, seat in enumerate(seats):
        if seat.seat_id == seat_id:
            return index
    _reject(BureauErrorCode.UNKNOWN_SEAT, f"unknown seat_id: {seat_id}")


def _replace_seat(
    seats: tuple[SeatState, ...], index: int, seat: SeatState
) -> tuple[SeatState, ...]:
    return (*seats[:index], seat, *seats[index + 1 :])


def _require_phase(
    state: DeliberationState,
    allowed: frozenset[DeliberationPhase],
    command: DeliberationCommand,
) -> None:
    if state.phase not in allowed:
        _reject(
            BureauErrorCode.INVALID_PHASE,
            f"{type(command).__name__} is not legal in {state.phase.value}",
        )


def _require_unresolved_council(state: DeliberationState) -> None:
    if state.votes or state.vote_tally is not None:
        _reject(
            BureauErrorCode.INVALID_PHASE,
            "a partially or fully resolved council cannot take this command",
        )


def _vote_records(seats: tuple[SeatState, ...]) -> tuple[VoteRecord, ...]:
    return tuple(
        VoteRecord(
            ordinal=ordinal,
            seat_id=seat.seat_id,
            holder_id=seat.holder_id,
            stance=seat.stance,
            present=seat.present,
            vote=stance_to_vote(seat.stance) if seat.present else None,
        )
        for ordinal, seat in enumerate(seats)
    )


def _tally_votes(
    votes: tuple[VoteRecord, ...], spec: ProcedureSpec
) -> VoteTally:
    present = tuple(record for record in votes if record.present)
    support_count = sum(record.vote is Vote.SUPPORT for record in present)
    oppose_count = sum(record.vote is Vote.OPPOSE for record in present)
    abstain_count = sum(record.vote is Vote.ABSTAIN for record in present)
    present_by_seat = {record.seat_id: record.present for record in votes}
    vote_by_seat = {record.seat_id: record.vote for record in votes}
    rule = spec.vote_rule

    if rule.threshold_mode is ThresholdMode.STRICT_MAJORITY:
        threshold_met = support_count * 2 > len(present)
    elif rule.threshold_mode is ThresholdMode.AT_LEAST:
        if rule.minimum_support is None:
            raise BureauValidationError(
                BureauErrorCode.INVALID_VOTE_RULE,
                "AT_LEAST requires minimum_support",
            )
        threshold_met = support_count >= rule.minimum_support
    elif rule.threshold_mode is ThresholdMode.NO_OPPOSITION:
        threshold_met = oppose_count == 0
    else:  # pragma: no cover - validation rejects foreign enum values
        raise BureauValidationError(
            BureauErrorCode.INVALID_VOTE_RULE,
            "unknown threshold mode",
        )

    return VoteTally(
        present_count=len(present),
        support_count=support_count,
        oppose_count=oppose_count,
        abstain_count=abstain_count,
        quorum_met=len(present) >= rule.quorum,
        required_present_met=all(
            present_by_seat[seat_id] for seat_id in rule.required_present
        ),
        veto_triggered=any(
            present_by_seat[seat_id] and vote_by_seat[seat_id] is Vote.OPPOSE
            for seat_id in rule.veto_if_opposed
        ),
        threshold_met=threshold_met,
    )


def _tally_passed(tally: VoteTally) -> bool:
    return (
        tally.quorum_met
        and tally.required_present_met
        and not tally.veto_triggered
        and tally.threshold_met
    )


def _grant(
    state: DeliberationState,
    spec: ProcedureSpec,
    *,
    mode: GrantMode,
    issued_tick: int,
) -> AuthorizationGrant:
    return AuthorizationGrant(
        grant_id=state.reserved_grant_id,
        session_id=state.session_id,
        procedure_id=state.procedure_id,
        procedure_version=state.procedure_version,
        spec_digest=state.spec_digest,
        capability=spec.grant.capability,
        scope=state.grant_scope,
        mode=mode,
        issued_tick=issued_tick,
        expires_tick=issued_tick + spec.grant.ttl_ticks,
        max_uses=spec.grant.max_uses,
    )


def _check_state_spec(state: DeliberationState, spec: ProcedureSpec) -> None:
    digest = spec_digest(spec)
    if (
        state.procedure_id != spec.procedure_id
        or state.procedure_version != spec.version
        or state.spec_digest != digest
    ):
        _reject(
            BureauErrorCode.SPEC_MISMATCH,
            "state was created under a different procedure spec",
        )
    if tuple(seat.seat_id for seat in state.seats) != spec.council_order:
        _reject(BureauErrorCode.SPEC_MISMATCH, "state seat order differs from spec")
    if any(seat.talks_used > spec.talks_per_seat for seat in state.seats):
        _reject(BureauErrorCode.SPEC_MISMATCH, "state exceeds spec talk budget")


def decide(
    state: DeliberationState | None,
    command: DeliberationCommand,
    spec: ProcedureSpec,
) -> tuple[DeliberationEvent, ...]:
    """Decide events without mutating state or consulting external resources."""

    validate_procedure_spec(spec)
    validate_command(command)
    digest = spec_digest(spec)

    if state is None:
        if not isinstance(command, ProposeSession):
            _reject(
                BureauErrorCode.INVALID_PHASE,
                "the first command must propose a session",
            )
        if (
            command.procedure_id != spec.procedure_id
            or command.procedure_version != spec.version
        ):
            _reject(BureauErrorCode.SPEC_MISMATCH, "proposal does not match spec")
        validate_initial_seats(command.seats, spec)
        return (
            SessionProposed(
                sequence=0,
                session_id=command.session_id,
                command_id=command.command_id,
                logical_tick=command.logical_tick,
                procedure_id=command.procedure_id,
                procedure_version=command.procedure_version,
                spec_digest=digest,
                seats=command.seats,
                reserved_grant_id=command.reserved_grant_id,
                grant_scope=command.grant_scope,
            ),
        )

    validate_state(state)
    _check_state_spec(state, spec)
    if isinstance(command, ProposeSession):
        _reject(BureauErrorCode.INVALID_PHASE, "session is already proposed")
    if command.session_id != state.session_id:
        _reject(BureauErrorCode.SESSION_MISMATCH, "command session_id is stale")
    if command.command_id in state.processed_command_ids:
        _reject(
            BureauErrorCode.DUPLICATE_COMMAND_ID,
            _DUPLICATE_COMMAND_MESSAGE,
        )
    if command.logical_tick <= state.logical_tick:
        _reject(
            BureauErrorCode.NON_MONOTONIC_TICK,
            "command logical_tick must advance",
        )

    sequence = state.event_count
    if isinstance(command, OpenLobbying):
        _require_phase(state, frozenset({DeliberationPhase.PROPOSED}), command)
        return (
            LobbyingOpened(
                sequence,
                state.session_id,
                command.command_id,
                command.logical_tick,
            ),
        )

    if isinstance(command, ApplyJudgment):
        _require_phase(state, frozenset({DeliberationPhase.LOBBYING}), command)
        index = _seat_index(state.seats, command.seat_id)
        seat = state.seats[index]
        if seat.holder_id != command.expected_holder_id:
            _reject(BureauErrorCode.STALE_HOLDER, "expected holder no longer holds seat")
        if seat.talks_used >= spec.talks_per_seat:
            _reject(
                BureauErrorCode.TALK_BUDGET_EXHAUSTED,
                "seat talk budget is exhausted",
            )
        delta = {
            JudgmentOutcome.SWAYED: 1,
            JudgmentOutcome.UNMOVED: 0,
            JudgmentOutcome.OFFENDED: -1,
        }[command.outcome]
        stance_after = Stance(max(-2, min(2, int(seat.stance) + delta)))
        return (
            JudgmentApplied(
                sequence=sequence,
                session_id=state.session_id,
                command_id=command.command_id,
                logical_tick=command.logical_tick,
                seat_id=seat.seat_id,
                holder_id=seat.holder_id,
                outcome=command.outcome,
                reason_code=command.reason_code,
                stance_before=seat.stance,
                stance_after=stance_after,
                talks_used_before=seat.talks_used,
                talks_used_after=seat.talks_used + 1,
                hardened_before=seat.hardened,
                hardened_after=(
                    seat.hardened or command.outcome is JudgmentOutcome.OFFENDED
                ),
            ),
        )

    if isinstance(command, ReplaceHolder):
        _require_phase(state, _REPLACE_PHASES, command)
        index = _seat_index(state.seats, command.seat_id)
        seat = state.seats[index]
        if seat.holder_id != command.expected_holder_id:
            _reject(BureauErrorCode.STALE_HOLDER, "expected holder no longer holds seat")
        return (
            HolderReplaced(
                sequence=sequence,
                session_id=state.session_id,
                command_id=command.command_id,
                logical_tick=command.logical_tick,
                seat_id=seat.seat_id,
                old_holder_id=seat.holder_id,
                new_holder_id=command.new_holder_id,
                old_stance=seat.stance,
                new_stance=command.initial_stance,
                old_talks_used=seat.talks_used,
                new_talks_used=0,
                old_hardened=seat.hardened,
                new_hardened=False,
            ),
        )

    if isinstance(command, ConveneCouncil):
        _require_phase(state, frozenset({DeliberationPhase.LOBBYING}), command)
        return (
            CouncilConvened(
                sequence,
                state.session_id,
                command.command_id,
                command.logical_tick,
            ),
        )

    if isinstance(command, ResolveVote):
        _require_phase(state, frozenset({DeliberationPhase.CONVENED}), command)
        _require_unresolved_council(state)
        votes = _vote_records(state.seats)
        tally = _tally_votes(votes, spec)
        passed = _tally_passed(tally)
        vote_events = tuple(
            VoteCast(
                sequence=sequence + ordinal,
                session_id=state.session_id,
                command_id=command.command_id,
                logical_tick=command.logical_tick,
                ordinal=record.ordinal,
                seat_id=record.seat_id,
                holder_id=record.holder_id,
                stance=record.stance,
                present=record.present,
                vote=record.vote,
            )
            for ordinal, record in enumerate(votes)
        )
        outcome = DeliberationPhase.PASSED if passed else DeliberationPhase.REJECTED
        resolved = VoteResolved(
            sequence=sequence + len(votes),
            session_id=state.session_id,
            command_id=command.command_id,
            logical_tick=command.logical_tick,
            outcome=outcome,
            tally=tally,
        )
        if not passed:
            return (*vote_events, resolved)
        grant = _grant(
            state,
            spec,
            mode=GrantMode.COUNCIL,
            issued_tick=command.logical_tick,
        )
        return (
            *vote_events,
            resolved,
            AuthorizationGranted(
                sequence=resolved.sequence + 1,
                session_id=state.session_id,
                command_id=command.command_id,
                logical_tick=command.logical_tick,
                grant=grant,
            ),
        )

    if isinstance(command, ShelveSession):
        _require_phase(state, _SHELVE_PHASES, command)
        if state.phase is DeliberationPhase.CONVENED:
            _require_unresolved_council(state)
        return (
            SessionShelved(
                sequence,
                state.session_id,
                command.command_id,
                command.logical_tick,
            ),
        )

    if isinstance(command, BypassProcedure):
        _require_phase(state, _BYPASS_PHASES, command)
        if not spec.bypass_allowed:
            _reject(BureauErrorCode.BYPASS_FORBIDDEN, "spec forbids bypass")
        if state.phase is DeliberationPhase.CONVENED:
            _require_unresolved_council(state)
        bypassed = ProcedureBypassed(
            sequence=sequence,
            session_id=state.session_id,
            command_id=command.command_id,
            logical_tick=command.logical_tick,
            after_rejection=state.rejected_once,
        )
        grant = _grant(
            state,
            spec,
            mode=GrantMode.BYPASS,
            issued_tick=command.logical_tick,
        )
        return (
            bypassed,
            AuthorizationGranted(
                sequence=sequence + 1,
                session_id=state.session_id,
                command_id=command.command_id,
                logical_tick=command.logical_tick,
                grant=grant,
            ),
        )

    raise AssertionError(f"unhandled command type: {type(command).__name__}")


def _event_precheck(state: DeliberationState, event: DeliberationEvent) -> None:
    if event.sequence != state.event_count:
        _invalid_event(
            BureauErrorCode.INVALID_EVENT_SEQUENCE,
            "event sequence is not contiguous",
        )
    if event.session_id != state.session_id:
        _invalid_event(BureauErrorCode.SESSION_MISMATCH, "event session mismatch")
    if event.logical_tick < state.logical_tick:
        _invalid_event(
            BureauErrorCode.NON_MONOTONIC_TICK,
            "event logical_tick regressed",
        )


def _advanced(
    state: DeliberationState,
    event: DeliberationEvent,
    **changes: object,
) -> DeliberationState:
    processed_command_ids = state.processed_command_ids
    if event.logical_tick == state.logical_tick:
        if event.command_id != processed_command_ids[-1]:
            _invalid_event(
                BureauErrorCode.NON_MONOTONIC_TICK,
                "two commands share one logical tick",
            )
    elif event.command_id in processed_command_ids:
        _invalid_event(
            BureauErrorCode.DUPLICATE_COMMAND_ID,
            _DUPLICATE_COMMAND_MESSAGE,
        )
    else:
        processed_command_ids = (*processed_command_ids, event.command_id)
    return replace(
        state,
        logical_tick=event.logical_tick,
        event_count=state.event_count + 1,
        processed_command_ids=processed_command_ids,
        **changes,
    )


def _validated(
    state: DeliberationState,
    *,
    allow_pending_grant: bool = False,
) -> DeliberationState:
    validate_state(state, allow_pending_grant=allow_pending_grant)
    return state


def evolve(
    state: DeliberationState | None,
    event: DeliberationEvent,
) -> DeliberationState:
    """Apply one typed event while checking its complete state transition."""

    validate_event(event)
    if state is None:
        if not isinstance(event, SessionProposed) or event.sequence != 0:
            _invalid_event(
                BureauErrorCode.INVALID_EVENT_SEQUENCE,
                "event stream must start with SessionProposed at sequence zero",
            )
        return _validated(
            DeliberationState(
                session_id=event.session_id,
                procedure_id=event.procedure_id,
                procedure_version=event.procedure_version,
                spec_digest=event.spec_digest,
                phase=DeliberationPhase.PROPOSED,
                logical_tick=event.logical_tick,
                seats=event.seats,
                reserved_grant_id=event.reserved_grant_id,
                grant_scope=event.grant_scope,
                processed_command_ids=(event.command_id,),
                event_count=1,
            )
        )

    _event_precheck(state, event)
    if isinstance(event, SessionProposed):
        _invalid_event(BureauErrorCode.INVALID_PHASE, "session is already proposed")

    if isinstance(event, LobbyingOpened):
        if state.phase is not DeliberationPhase.PROPOSED:
            _invalid_event(BureauErrorCode.INVALID_PHASE, "lobbying open is out of phase")
        return _validated(_advanced(state, event, phase=DeliberationPhase.LOBBYING))

    if isinstance(event, JudgmentApplied):
        if state.phase is not DeliberationPhase.LOBBYING:
            _invalid_event(BureauErrorCode.INVALID_PHASE, "judgment is out of phase")
        index = next(
            (i for i, seat in enumerate(state.seats) if seat.seat_id == event.seat_id),
            None,
        )
        if index is None:
            _invalid_event(BureauErrorCode.UNKNOWN_SEAT, "judgment seat is unknown")
        seat = state.seats[index]
        if (
            seat.holder_id != event.holder_id
            or seat.stance is not event.stance_before
            or seat.talks_used != event.talks_used_before
            or seat.hardened is not event.hardened_before
        ):
            _invalid_event(BureauErrorCode.INVALID_EVENT, "judgment before-state mismatch")
        updated = replace(
            seat,
            stance=event.stance_after,
            talks_used=event.talks_used_after,
            hardened=event.hardened_after,
        )
        return _validated(
            _advanced(state, event, seats=_replace_seat(state.seats, index, updated))
        )

    if isinstance(event, HolderReplaced):
        if state.phase not in _REPLACE_PHASES:
            _invalid_event(BureauErrorCode.INVALID_PHASE, "replacement is out of phase")
        index = next(
            (i for i, seat in enumerate(state.seats) if seat.seat_id == event.seat_id),
            None,
        )
        if index is None:
            _invalid_event(BureauErrorCode.UNKNOWN_SEAT, "replacement seat is unknown")
        seat = state.seats[index]
        if (
            seat.holder_id != event.old_holder_id
            or seat.stance is not event.old_stance
            or seat.talks_used != event.old_talks_used
            or seat.hardened is not event.old_hardened
        ):
            _invalid_event(BureauErrorCode.INVALID_EVENT, "replacement before-state mismatch")
        updated = replace(
            seat,
            holder_id=event.new_holder_id,
            stance=event.new_stance,
            talks_used=event.new_talks_used,
            hardened=event.new_hardened,
        )
        return _validated(
            _advanced(state, event, seats=_replace_seat(state.seats, index, updated))
        )

    if isinstance(event, CouncilConvened):
        if state.phase is not DeliberationPhase.LOBBYING:
            _invalid_event(BureauErrorCode.INVALID_PHASE, "council convene is out of phase")
        return _validated(_advanced(state, event, phase=DeliberationPhase.CONVENED))

    if isinstance(event, VoteCast):
        if state.phase is not DeliberationPhase.CONVENED or state.vote_tally is not None:
            _invalid_event(BureauErrorCode.INVALID_PHASE, "vote cast is out of phase")
        ordinal = len(state.votes)
        if event.ordinal != ordinal or ordinal >= len(state.seats):
            _invalid_event(BureauErrorCode.INVALID_EVENT_SEQUENCE, "vote order is invalid")
        seat = state.seats[ordinal]
        expected_vote = stance_to_vote(seat.stance) if seat.present else None
        if (
            event.seat_id != seat.seat_id
            or event.holder_id != seat.holder_id
            or event.stance is not seat.stance
            or event.present is not seat.present
            or event.vote is not expected_vote
        ):
            _invalid_event(BureauErrorCode.INVALID_EVENT, "vote does not match seat")
        record = VoteRecord(
            ordinal=event.ordinal,
            seat_id=event.seat_id,
            holder_id=event.holder_id,
            stance=event.stance,
            present=event.present,
            vote=event.vote,
        )
        return _validated(_advanced(state, event, votes=(*state.votes, record)))

    if isinstance(event, VoteResolved):
        if (
            state.phase is not DeliberationPhase.CONVENED
            or len(state.votes) != len(state.seats)
            or state.vote_tally is not None
        ):
            _invalid_event(BureauErrorCode.INVALID_PHASE, "vote resolve is out of phase")
        rejected = event.outcome is DeliberationPhase.REJECTED
        return _validated(
            _advanced(
                state,
                event,
                phase=event.outcome,
                vote_tally=event.tally,
                rejected_once=rejected,
            ),
            allow_pending_grant=not rejected,
        )

    if isinstance(event, SessionShelved):
        if state.phase not in _SHELVE_PHASES or state.votes:
            _invalid_event(BureauErrorCode.INVALID_PHASE, "shelve is out of phase")
        return _validated(_advanced(state, event, phase=DeliberationPhase.SHELVED))

    if isinstance(event, ProcedureBypassed):
        if state.phase not in _BYPASS_PHASES:
            _invalid_event(BureauErrorCode.INVALID_PHASE, "bypass is out of phase")
        if state.phase is DeliberationPhase.CONVENED and state.votes:
            _invalid_event(BureauErrorCode.INVALID_PHASE, "partial vote cannot bypass")
        if event.after_rejection is not state.rejected_once:
            _invalid_event(BureauErrorCode.INVALID_EVENT, "bypass provenance mismatch")
        return _validated(
            _advanced(state, event, phase=DeliberationPhase.BYPASSED),
            allow_pending_grant=True,
        )

    if isinstance(event, AuthorizationGranted):
        if state.phase not in {
            DeliberationPhase.PASSED,
            DeliberationPhase.BYPASSED,
        } or state.authorization_grant is not None:
            _invalid_event(BureauErrorCode.INVALID_PHASE, "grant is out of phase")
        grant = event.grant
        if (
            grant.grant_id != state.reserved_grant_id
            or grant.session_id != state.session_id
            or grant.procedure_id != state.procedure_id
            or grant.procedure_version != state.procedure_version
            or grant.spec_digest != state.spec_digest
            or grant.scope != state.grant_scope
            or grant.issued_tick != event.logical_tick
        ):
            _invalid_event(BureauErrorCode.INVALID_EVENT, "grant does not match state")
        expected_mode = (
            GrantMode.COUNCIL
            if state.phase is DeliberationPhase.PASSED
            else GrantMode.BYPASS
        )
        if grant.mode is not expected_mode:
            _invalid_event(BureauErrorCode.INVALID_EVENT, "grant mode is invalid")
        return _validated(_advanced(state, event, authorization_grant=grant))

    raise AssertionError(f"unhandled event type: {type(event).__name__}")


def _validate_state_against_spec(
    state: DeliberationState, spec: ProcedureSpec
) -> None:
    digest = spec_digest(spec)
    if (
        state.procedure_id != spec.procedure_id
        or state.procedure_version != spec.version
        or state.spec_digest != digest
        or tuple(seat.seat_id for seat in state.seats) != spec.council_order
    ):
        _invalid_event(BureauErrorCode.SPEC_MISMATCH, "event stream spec mismatch")
    if any(seat.talks_used > spec.talks_per_seat for seat in state.seats):
        _invalid_event(BureauErrorCode.INVALID_EVENT, "event stream exceeds talk budget")
    if state.vote_tally is not None:
        expected_tally = _tally_votes(state.votes, spec)
        if state.vote_tally != expected_tally:
            _invalid_event(BureauErrorCode.INVALID_EVENT, "vote tally differs from spec")
    grant = state.authorization_grant
    if grant is not None and (
        grant.capability != spec.grant.capability
        or grant.max_uses != spec.grant.max_uses
        or grant.expires_tick != grant.issued_tick + spec.grant.ttl_ticks
    ):
        _invalid_event(BureauErrorCode.INVALID_EVENT, "grant differs from spec")


def handle(
    state: DeliberationState | None,
    command: DeliberationCommand,
    spec: ProcedureSpec,
) -> tuple[DeliberationState, tuple[DeliberationEvent, ...]]:
    events = decide(state, command, spec)
    current = state
    for event in events:
        current = evolve(current, event)
        _validate_state_against_spec(current, spec)
    if current is None:  # pragma: no cover - every command emits at least one event
        raise AssertionError("command emitted no events")
    validate_state(current)
    return current, events


_SINGLE_EVENT_GROUP_TYPES = (
    SessionProposed,
    LobbyingOpened,
    JudgmentApplied,
    HolderReplaced,
    CouncilConvened,
    SessionShelved,
)


def _replay_groups(
    events: Sequence[DeliberationEvent],
) -> tuple[tuple[DeliberationEvent, ...], ...]:
    groups: list[tuple[DeliberationEvent, ...]] = []
    pending: list[DeliberationEvent] = []
    pending_key: tuple[int, str] | None = None
    for event in events:
        validate_event(event)
        key = (event.logical_tick, event.command_id)
        if pending and key != pending_key:
            groups.append(tuple(pending))
            pending = []
        pending.append(event)
        pending_key = key
    if pending:
        groups.append(tuple(pending))
    return tuple(groups)


def _validate_replay_group(
    group: tuple[DeliberationEvent, ...],
    spec: ProcedureSpec,
) -> None:
    first = group[0]
    if isinstance(first, _SINGLE_EVENT_GROUP_TYPES):
        if len(group) == 1:
            return
        _invalid_event(
            BureauErrorCode.INVALID_EVENT_SEQUENCE,
            "single-event command group contains extra events",
        )

    if isinstance(first, VoteCast):
        vote_count = len(spec.council_order)
        if (
            len(group) < vote_count + 1
            or not all(isinstance(event, VoteCast) for event in group[:vote_count])
            or not isinstance(group[vote_count], VoteResolved)
        ):
            _invalid_event(
                BureauErrorCode.INVALID_EVENT_SEQUENCE,
                "vote command group has invalid shape",
            )
        resolved = group[vote_count]
        expected_count = (
            vote_count + 2
            if resolved.outcome is DeliberationPhase.PASSED
            else vote_count + 1
        )
        if len(group) != expected_count or (
            resolved.outcome is DeliberationPhase.PASSED
            and not isinstance(group[-1], AuthorizationGranted)
        ):
            _invalid_event(
                BureauErrorCode.INVALID_EVENT_SEQUENCE,
                "vote command group has invalid shape",
            )
        return

    if isinstance(first, ProcedureBypassed):
        if len(group) == 2 and isinstance(group[1], AuthorizationGranted):
            return
        _invalid_event(
            BureauErrorCode.INVALID_EVENT_SEQUENCE,
            "bypass command group has invalid shape",
        )

    _invalid_event(
        BureauErrorCode.INVALID_EVENT_SEQUENCE,
        "command event group has an impossible first event",
    )


def replay(
    events: Sequence[DeliberationEvent],
    spec: ProcedureSpec,
) -> DeliberationState:
    """Rebuild state from typed events and reject incompatible or truncated logs."""

    validate_procedure_spec(spec)
    if not events:
        _invalid_event(BureauErrorCode.INVALID_EVENT_SEQUENCE, "event stream is empty")
    expected_digest = spec_digest(spec)
    first = events[0]
    if not isinstance(first, SessionProposed):
        _invalid_event(
            BureauErrorCode.INVALID_EVENT_SEQUENCE,
            "first event is not SessionProposed",
        )
    if (
        first.spec_digest != expected_digest
        or first.procedure_id != spec.procedure_id
        or first.procedure_version != spec.version
    ):
        _invalid_event(BureauErrorCode.SPEC_MISMATCH, "replay spec digest mismatch")

    groups = _replay_groups(events)
    last_tick = -1
    seen_command_ids: set[str] = set()
    for group in groups:
        group_first = group[0]
        if group_first.logical_tick < last_tick:
            _invalid_event(BureauErrorCode.NON_MONOTONIC_TICK, "replay tick regressed")
        if group_first.logical_tick == last_tick:
            _invalid_event(
                BureauErrorCode.NON_MONOTONIC_TICK,
                "two commands share one logical tick",
            )
        if group_first.command_id in seen_command_ids:
            _invalid_event(
                BureauErrorCode.DUPLICATE_COMMAND_ID,
                _DUPLICATE_COMMAND_MESSAGE,
            )
        seen_command_ids.add(group_first.command_id)
        last_tick = group_first.logical_tick

    state: DeliberationState | None = None
    for group in groups:
        _validate_replay_group(group, spec)
        for event in group:
            state = evolve(state, event)
            _validate_state_against_spec(state, spec)

    if state is None:  # pragma: no cover - guarded by non-empty events
        raise AssertionError("replay produced no state")
    validate_state(state)
    return state


__all__ = [
    "decide",
    "evolve",
    "handle",
    "replay",
    "stance_to_vote",
]
