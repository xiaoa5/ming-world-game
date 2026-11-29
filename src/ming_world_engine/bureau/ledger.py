"""Canonical records and SHA-256 digests for bureau values.

Serialization is deliberately explicit.  Adding a dataclass field does not
silently alter the wire form, and no generic object fallback is accepted.
"""

from __future__ import annotations

from collections.abc import Sequence
from hashlib import sha256
import json
from math import isfinite
from typing import TypeAlias

from .model import (
    ApplyJudgment,
    AuthorizationGrant,
    AuthorizationGranted,
    BypassProcedure,
    ConveneCouncil,
    CouncilConvened,
    DeliberationCommand,
    DeliberationEvent,
    DeliberationState,
    GrantScope,
    GrantSpec,
    HolderReplaced,
    JudgmentApplied,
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
    VoteCast,
    VoteRecord,
    VoteResolved,
    VoteRule,
    VoteTally,
)


JSONScalar: TypeAlias = None | bool | int | float | str
JSONValue: TypeAlias = JSONScalar | list["JSONValue"] | dict[str, "JSONValue"]


class CanonicalizationError(ValueError):
    """Raised when a value cannot be represented as canonical JSON."""


def _validate_json_value(value: JSONValue, *, path: str = "$") -> None:
    if value is None or type(value) in (bool, int, str):
        return
    if type(value) is float:
        if not isfinite(value):
            raise CanonicalizationError(f"non-finite float at {path}")
        return
    if type(value) is list:
        for index, item in enumerate(value):
            _validate_json_value(item, path=f"{path}[{index}]")
        return
    if type(value) is dict:
        for key, item in value.items():
            if type(key) is not str:
                raise CanonicalizationError(f"non-string key at {path}")
            _validate_json_value(item, path=f"{path}.{key}")
        return
    raise CanonicalizationError(
        f"unsupported canonical value {type(value).__name__} at {path}"
    )


def canonical_json_bytes(value: JSONValue) -> bytes:
    """Return the task-locked canonical UTF-8 representation of ``value``."""

    _validate_json_value(value)
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def _scope_record(scope: GrantScope) -> dict[str, JSONValue]:
    return {"kind": scope.kind, "target_ids": list(scope.target_ids)}


def _seat_record(seat: SeatState) -> dict[str, JSONValue]:
    return {
        "hardened": seat.hardened,
        "holder_id": seat.holder_id,
        "present": seat.present,
        "seat_id": seat.seat_id,
        "stance": int(seat.stance),
        "talks_used": seat.talks_used,
    }


def _vote_rule_record(rule: VoteRule) -> dict[str, JSONValue]:
    return {
        "minimum_support": rule.minimum_support,
        "quorum": rule.quorum,
        "required_present": list(rule.required_present),
        "threshold_mode": rule.threshold_mode.value,
        "veto_if_opposed": list(rule.veto_if_opposed),
    }


def _grant_spec_record(grant: GrantSpec) -> dict[str, JSONValue]:
    return {
        "capability": grant.capability,
        "max_uses": grant.max_uses,
        "ttl_ticks": grant.ttl_ticks,
    }


def _vote_record(vote: VoteRecord) -> dict[str, JSONValue]:
    return {
        "holder_id": vote.holder_id,
        "ordinal": vote.ordinal,
        "present": vote.present,
        "seat_id": vote.seat_id,
        "stance": int(vote.stance),
        "vote": None if vote.vote is None else vote.vote.value,
    }


def _tally_record(tally: VoteTally) -> dict[str, JSONValue]:
    return {
        "abstain_count": tally.abstain_count,
        "oppose_count": tally.oppose_count,
        "present_count": tally.present_count,
        "quorum_met": tally.quorum_met,
        "required_present_met": tally.required_present_met,
        "support_count": tally.support_count,
        "threshold_met": tally.threshold_met,
        "veto_triggered": tally.veto_triggered,
    }


def _grant_record(grant: AuthorizationGrant) -> dict[str, JSONValue]:
    return {
        "capability": grant.capability,
        "expires_tick": grant.expires_tick,
        "grant_id": grant.grant_id,
        "issued_tick": grant.issued_tick,
        "max_uses": grant.max_uses,
        "mode": grant.mode.value,
        "procedure_id": grant.procedure_id,
        "procedure_version": grant.procedure_version,
        "scope": _scope_record(grant.scope),
        "session_id": grant.session_id,
        "spec_digest": grant.spec_digest,
    }


def spec_to_record(spec: ProcedureSpec) -> dict[str, JSONValue]:
    return {
        "bypass_allowed": spec.bypass_allowed,
        "council_order": list(spec.council_order),
        "grant": _grant_spec_record(spec.grant),
        "kind": "procedure_spec",
        "procedure_id": spec.procedure_id,
        "record_type": "spec",
        "record_version": 1,
        "talks_per_seat": spec.talks_per_seat,
        "version": spec.version,
        "vote_rule": _vote_rule_record(spec.vote_rule),
    }


def spec_digest(spec: ProcedureSpec) -> str:
    return sha256(canonical_json_bytes(spec_to_record(spec))).hexdigest()


def _command_base(kind: str, command: DeliberationCommand) -> dict[str, JSONValue]:
    return {
        "command_id": command.command_id,
        "kind": kind,
        "logical_tick": command.logical_tick,
        "record_type": "command",
        "record_version": 1,
        "session_id": command.session_id,
    }


def command_to_record(command: DeliberationCommand) -> dict[str, JSONValue]:
    if isinstance(command, ProposeSession):
        record = _command_base("propose_session", command)
        record.update(
            {
                "grant_scope": _scope_record(command.grant_scope),
                "procedure_id": command.procedure_id,
                "procedure_version": command.procedure_version,
                "reserved_grant_id": command.reserved_grant_id,
                "seats": [_seat_record(seat) for seat in command.seats],
            }
        )
        return record
    if isinstance(command, OpenLobbying):
        return _command_base("open_lobbying", command)
    if isinstance(command, ApplyJudgment):
        record = _command_base("apply_judgment", command)
        record.update(
            {
                "expected_holder_id": command.expected_holder_id,
                "outcome": command.outcome.value,
                "reason_code": command.reason_code,
                "seat_id": command.seat_id,
            }
        )
        return record
    if isinstance(command, ReplaceHolder):
        record = _command_base("replace_holder", command)
        record.update(
            {
                "expected_holder_id": command.expected_holder_id,
                "initial_stance": int(command.initial_stance),
                "new_holder_id": command.new_holder_id,
                "seat_id": command.seat_id,
            }
        )
        return record
    if isinstance(command, ConveneCouncil):
        return _command_base("convene_council", command)
    if isinstance(command, ResolveVote):
        return _command_base("resolve_vote", command)
    if isinstance(command, ShelveSession):
        return _command_base("shelve_session", command)
    if isinstance(command, BypassProcedure):
        return _command_base("bypass_procedure", command)
    raise TypeError(f"unsupported deliberation command: {type(command).__name__}")


def _event_base(kind: str, event: DeliberationEvent) -> dict[str, JSONValue]:
    return {
        "command_id": event.command_id,
        "kind": kind,
        "logical_tick": event.logical_tick,
        "record_type": "event",
        "record_version": 1,
        "sequence": event.sequence,
        "session_id": event.session_id,
    }


def event_to_record(event: DeliberationEvent) -> dict[str, JSONValue]:
    if isinstance(event, SessionProposed):
        record = _event_base("session_proposed", event)
        record.update(
            {
                "grant_scope": _scope_record(event.grant_scope),
                "procedure_id": event.procedure_id,
                "procedure_version": event.procedure_version,
                "reserved_grant_id": event.reserved_grant_id,
                "seats": [_seat_record(seat) for seat in event.seats],
                "spec_digest": event.spec_digest,
            }
        )
        return record
    if isinstance(event, LobbyingOpened):
        return _event_base("lobbying_opened", event)
    if isinstance(event, JudgmentApplied):
        record = _event_base("judgment_applied", event)
        record.update(
            {
                "hardened_after": event.hardened_after,
                "hardened_before": event.hardened_before,
                "holder_id": event.holder_id,
                "outcome": event.outcome.value,
                "reason_code": event.reason_code,
                "seat_id": event.seat_id,
                "stance_after": int(event.stance_after),
                "stance_before": int(event.stance_before),
                "talks_used_after": event.talks_used_after,
                "talks_used_before": event.talks_used_before,
            }
        )
        return record
    if isinstance(event, HolderReplaced):
        record = _event_base("holder_replaced", event)
        record.update(
            {
                "new_hardened": event.new_hardened,
                "new_holder_id": event.new_holder_id,
                "new_stance": int(event.new_stance),
                "new_talks_used": event.new_talks_used,
                "old_hardened": event.old_hardened,
                "old_holder_id": event.old_holder_id,
                "old_stance": int(event.old_stance),
                "old_talks_used": event.old_talks_used,
                "seat_id": event.seat_id,
            }
        )
        return record
    if isinstance(event, CouncilConvened):
        return _event_base("council_convened", event)
    if isinstance(event, VoteCast):
        record = _event_base("vote_cast", event)
        record.update(
            {
                "holder_id": event.holder_id,
                "ordinal": event.ordinal,
                "present": event.present,
                "seat_id": event.seat_id,
                "stance": int(event.stance),
                "vote": None if event.vote is None else event.vote.value,
            }
        )
        return record
    if isinstance(event, VoteResolved):
        record = _event_base("vote_resolved", event)
        record.update(
            {"outcome": event.outcome.value, "tally": _tally_record(event.tally)}
        )
        return record
    if isinstance(event, SessionShelved):
        return _event_base("session_shelved", event)
    if isinstance(event, ProcedureBypassed):
        record = _event_base("procedure_bypassed", event)
        record["after_rejection"] = event.after_rejection
        return record
    if isinstance(event, AuthorizationGranted):
        record = _event_base("authorization_granted", event)
        record["grant"] = _grant_record(event.grant)
        return record
    raise TypeError(f"unsupported deliberation event: {type(event).__name__}")


def state_to_record(state: DeliberationState) -> dict[str, JSONValue]:
    return {
        "authorization_grant": (
            None
            if state.authorization_grant is None
            else _grant_record(state.authorization_grant)
        ),
        "event_count": state.event_count,
        "grant_scope": _scope_record(state.grant_scope),
        "kind": "deliberation_state",
        "logical_tick": state.logical_tick,
        "phase": state.phase.value,
        "processed_command_ids": list(state.processed_command_ids),
        "procedure_id": state.procedure_id,
        "procedure_version": state.procedure_version,
        "record_type": "state",
        "record_version": 1,
        "rejected_once": state.rejected_once,
        "reserved_grant_id": state.reserved_grant_id,
        "seats": [_seat_record(seat) for seat in state.seats],
        "session_id": state.session_id,
        "spec_digest": state.spec_digest,
        "vote_tally": (
            None if state.vote_tally is None else _tally_record(state.vote_tally)
        ),
        "votes": [_vote_record(vote) for vote in state.votes],
    }


def ledger_digest(events: Sequence[DeliberationEvent]) -> str:
    records: list[JSONValue] = [event_to_record(event) for event in events]
    return sha256(canonical_json_bytes(records)).hexdigest()


__all__ = [
    "CanonicalizationError",
    "JSONScalar",
    "JSONValue",
    "canonical_json_bytes",
    "command_to_record",
    "event_to_record",
    "ledger_digest",
    "spec_digest",
    "spec_to_record",
    "state_to_record",
]
