"""World adapter for institution-bound central deliberation authorization.

The WP07A ``bureau`` package is intentionally frozen and game-domain agnostic.
This module adapts its immutable reducer and grant into the mutable Ming world
without putting domain knowledge back into the kernel.  All values persisted in
``world`` are JSON-shaped dictionaries, lists and scalars; typed bureau values
exist only while a command or replay is being validated.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass
from enum import StrEnum
from hashlib import sha256
from math import isfinite
from types import MappingProxyType
from typing import Any, TypeVar

from ming_world_engine.bureau import (
    ApplyJudgment,
    AuthorizationGrant,
    AuthorizationGranted,
    BypassProcedure,
    ConveneCouncil,
    CouncilConvened,
    DeliberationEvent,
    DeliberationPhase,
    DeliberationState,
    GrantMode,
    GrantScope,
    HolderReplaced,
    JudgmentApplied,
    JudgmentOutcome,
    LobbyingOpened,
    OpenLobbying,
    ProcedureBypassed,
    ProposeSession,
    ReplaceHolder,
    ResolveVote,
    SeatState,
    SessionProposed,
    SessionShelved,
    ShelveSession,
    Stance,
    Vote,
    VoteCast,
    VoteResolved,
    VoteTally,
    canonical_json_bytes,
    event_to_record,
    handle,
    ledger_digest,
    replay,
    spec_digest,
    state_to_record,
)
from ming_world_engine.domain.offices import OFFICE_SPECS
from ming_world_engine.rules.personnel import seat_holder

from .policy_authorization import (
    POLICY_AUTHORIZATIONS_KEY,
    activate_policy_authorization,
    ensure_policy_authorization_surfaces,
    policy_authorization_from_record,
    policy_is_authorized,
    validate_policy_authorization_world,
)
from .policy_registry import get_active_policy_authorization_spec
from .specs import (
    AUDIT_EXEMPTION_POLICY_PROCEDURE,
    CUT_STIPENDS_POLICY_PROCEDURE,
    LAND_SURVEY_POLICY_PROCEDURE,
    QINGZHANG_PROCEDURE,
    get_central_procedure,
)


ACTIVE_CENTRAL_KEY = "active_central_deliberation"
CENTRAL_HISTORY_KEY = "central_deliberation_history"
CENTRAL_GRANTS_KEY = "central_authorization_grants"
CENTRAL_COOLDOWNS_KEY = "central_deliberation_cooldowns"
PROCEDURAL_LEDGER_KEY = "procedural_legitimacy_ledger"
GRANT_CONSUMPTION_LEDGER_KEY = "grant_consumption_ledger"

CENTRAL_STREAM_KIND = "central_deliberation"
CENTRAL_GRANT_KIND = "central_authorization"

COUNCIL_PASS_PROCEDURAL_DELTA = 2.0
COUNCIL_REJECT_PROCEDURAL_DELTA = -1.0
DIRECT_BYPASS_PROCEDURAL_DELTA = -12.0
POST_REJECTION_BYPASS_PROCEDURAL_DELTA = -18.0

# The WP07B task requires a deterministic penalty but deliberately leaves its
# magnitude open.  Keeping it named and tested makes later tuning explicit.
BYPASS_OPPONENT_LOYALTY_PENALTY = 5.0

# The task requires a rejection cooldown but does not prescribe its length.
# One month prevents an immediate same-month retry while keeping the prototype
# easy to exercise on the following turn.
CENTRAL_REJECTION_COOLDOWN_MONTHS = 1


CENTRAL_SEAT_TO_OFFICE: Mapping[str, str] = {
    "office:grand_secretary": "内阁首辅",
    "office:revenue_minister": "户部尚书",
    "office:censor_in_chief": "左都御史",
}

DEFAULT_CENTRAL_STANCES: Mapping[str, Stance] = {
    "office:grand_secretary": Stance.SUPPORT,
    "office:revenue_minister": Stance.NEUTRAL,
    "office:censor_in_chief": Stance.NEUTRAL,
}

CUT_STIPENDS_CENTRAL_SEAT_TO_OFFICE: Mapping[str, str] = {
    "office:grand_secretary": "内阁首辅",
    "office:revenue_minister": "户部尚书",
    "office:rites_minister": "礼部尚书",
    "office:censor_in_chief": "左都御史",
}

CUT_STIPENDS_DEFAULT_CENTRAL_STANCES: Mapping[str, Stance] = {
    "office:grand_secretary": Stance.NEUTRAL,
    "office:revenue_minister": Stance.SUPPORT,
    "office:rites_minister": Stance.OPPOSE,
    "office:censor_in_chief": Stance.SUPPORT,
}


@dataclass(frozen=True, slots=True)
class CentralCouncilProfile:
    """Server-owned office and default-stance bindings for one policy."""

    policy_id: str
    procedure_id: str
    procedure_version: int
    seat_to_office: Mapping[str, str]
    default_stances: Mapping[str, Stance]


LAND_SURVEY_CENTRAL_COUNCIL_PROFILE = CentralCouncilProfile(
    policy_id="land_survey",
    procedure_id=LAND_SURVEY_POLICY_PROCEDURE.procedure_id,
    procedure_version=LAND_SURVEY_POLICY_PROCEDURE.version,
    seat_to_office=MappingProxyType(dict(CENTRAL_SEAT_TO_OFFICE)),
    default_stances=MappingProxyType(dict(DEFAULT_CENTRAL_STANCES)),
)

AUDIT_EXEMPTION_CENTRAL_COUNCIL_PROFILE = CentralCouncilProfile(
    policy_id="audit_exemption",
    procedure_id=AUDIT_EXEMPTION_POLICY_PROCEDURE.procedure_id,
    procedure_version=AUDIT_EXEMPTION_POLICY_PROCEDURE.version,
    seat_to_office=MappingProxyType(dict(CENTRAL_SEAT_TO_OFFICE)),
    default_stances=MappingProxyType(dict(DEFAULT_CENTRAL_STANCES)),
)

CUT_STIPENDS_CENTRAL_COUNCIL_PROFILE = CentralCouncilProfile(
    policy_id="cut_stipends",
    procedure_id=CUT_STIPENDS_POLICY_PROCEDURE.procedure_id,
    procedure_version=CUT_STIPENDS_POLICY_PROCEDURE.version,
    seat_to_office=MappingProxyType(dict(CUT_STIPENDS_CENTRAL_SEAT_TO_OFFICE)),
    default_stances=MappingProxyType(dict(CUT_STIPENDS_DEFAULT_CENTRAL_STANCES)),
)

POLICY_CENTRAL_COUNCIL_REGISTRY: Mapping[str, CentralCouncilProfile] = (
    MappingProxyType(
        {
            "land_survey": LAND_SURVEY_CENTRAL_COUNCIL_PROFILE,
            "cut_stipends": CUT_STIPENDS_CENTRAL_COUNCIL_PROFILE,
            "audit_exemption": AUDIT_EXEMPTION_CENTRAL_COUNCIL_PROFILE,
        }
    )
)

_CENTRAL_COUNCIL_BY_PROCEDURE: Mapping[
    tuple[str, int], CentralCouncilProfile
] = MappingProxyType(
    {
        (
            QINGZHANG_PROCEDURE.procedure_id,
            QINGZHANG_PROCEDURE.version,
        ): LAND_SURVEY_CENTRAL_COUNCIL_PROFILE,
        (
            LAND_SURVEY_POLICY_PROCEDURE.procedure_id,
            LAND_SURVEY_POLICY_PROCEDURE.version,
        ): LAND_SURVEY_CENTRAL_COUNCIL_PROFILE,
        (
            CUT_STIPENDS_POLICY_PROCEDURE.procedure_id,
            CUT_STIPENDS_POLICY_PROCEDURE.version,
        ): CUT_STIPENDS_CENTRAL_COUNCIL_PROFILE,
        (
            AUDIT_EXEMPTION_POLICY_PROCEDURE.procedure_id,
            AUDIT_EXEMPTION_POLICY_PROCEDURE.version,
        ): AUDIT_EXEMPTION_CENTRAL_COUNCIL_PROFILE,
    }
)

for policy_id, profile in POLICY_CENTRAL_COUNCIL_REGISTRY.items():
    policy = get_active_policy_authorization_spec(policy_id)
    procedure = get_central_procedure(
        profile.procedure_id,
        profile.procedure_version,
    )
    if (
        policy.procedure_id != profile.procedure_id
        or policy.procedure_version != profile.procedure_version
        or tuple(profile.seat_to_office) != procedure.council_order
        or tuple(profile.default_stances) != procedure.council_order
    ):
        raise RuntimeError("central policy council registry differs from its procedure")
    if (
        any(
            office_id not in OFFICE_SPECS
            or OFFICE_SPECS[office_id].kind != "court"
            for office_id in profile.seat_to_office.values()
        )
        or any(type(stance) is not Stance for stance in profile.default_stances.values())
    ):
        raise RuntimeError("central policy council registry contains invalid bindings")

if any(
    tuple(CENTRAL_SEAT_TO_OFFICE) != procedure.council_order
    for procedure in (QINGZHANG_PROCEDURE, LAND_SURVEY_POLICY_PROCEDURE)
):
    raise RuntimeError("land-survey central seats differ from their locked procedures")


class CentralAuthorizationErrorCode(StrEnum):
    INVALID_WORLD = "invalid_central_world"
    INVALID_RECORD = "invalid_central_record"
    INVALID_EVENT_RECORD = "invalid_central_event_record"
    INVALID_HISTORY = "invalid_central_history"
    INVALID_GRANT = "invalid_central_grant"
    INVALID_PHASE = "invalid_central_phase"
    NO_ACTIVE_SESSION = "no_active_central_session"
    ACTIVE_SESSION_EXISTS = "active_central_session_exists"
    UNKNOWN_SEAT = "unknown_central_seat"
    VACANT_SEAT = "vacant_central_seat"
    ROSTER_STALE = "roster_stale"
    NO_AUTHORIZATION = "no_valid_central_authorization"
    DUPLICATE_TRANSACTION_ID = "duplicate_transaction_id"
    COOLDOWN_ACTIVE = "central_rejection_cooldown"
    POLICY_ALREADY_ACTIVE = "policy_authorization_already_active"
    UNSUPPORTED_POLICY = "unsupported_policy_authorization"


class CentralAuthorizationError(ValueError):
    """Stable adapter error with a machine-readable code."""

    def __init__(self, code: CentralAuthorizationErrorCode | str, message: str) -> None:
        self.code = (
            code.value if isinstance(code, CentralAuthorizationErrorCode) else str(code)
        )
        super().__init__(message)


@dataclass(frozen=True, slots=True)
class CentralAuthorizationGrant:
    """Transient typed view of the institution-bound world grant record."""

    schema_version: int
    grant_id: str
    session_id: str
    procedure_id: str
    procedure_version: int
    spec_digest: str
    capability: str
    scope: GrantScope
    mode: GrantMode
    issued_month: int
    expires_month: int
    max_uses: int
    uses_remaining: int
    history_digest: str


def _fail(code: CentralAuthorizationErrorCode | str, message: str) -> None:
    raise CentralAuthorizationError(code, message)


def _require_dict(value: object, label: str) -> dict[str, Any]:
    if type(value) is not dict:
        _fail(CentralAuthorizationErrorCode.INVALID_RECORD, f"{label} must be a dict")
    return value  # type: ignore[return-value]


def _require_list(value: object, label: str) -> list[Any]:
    if type(value) is not list:
        _fail(CentralAuthorizationErrorCode.INVALID_RECORD, f"{label} must be a list")
    return value  # type: ignore[return-value]


def _require_exact_keys(
    record: Mapping[str, object], expected: set[str], label: str
) -> None:
    actual = set(record)
    if actual != expected:
        _fail(
            CentralAuthorizationErrorCode.INVALID_RECORD,
            f"{label} keys differ: missing={sorted(expected - actual)!r}, "
            f"extra={sorted(actual - expected)!r}",
        )


def _require_string(value: object, label: str) -> str:
    if type(value) is not str or not value:
        _fail(
            CentralAuthorizationErrorCode.INVALID_RECORD, f"{label} must be non-empty"
        )
    return value


def _require_int(value: object, label: str, *, minimum: int = 0) -> int:
    if type(value) is not int or value < minimum:
        _fail(
            CentralAuthorizationErrorCode.INVALID_RECORD,
            f"{label} must be an int >= {minimum}",
        )
    return value


def _require_bool(value: object, label: str) -> bool:
    if type(value) is not bool:
        _fail(CentralAuthorizationErrorCode.INVALID_RECORD, f"{label} must be a bool")
    return value


def _require_number(value: object, label: str) -> float:
    if type(value) not in (int, float) or not isfinite(float(value)):
        _fail(CentralAuthorizationErrorCode.INVALID_RECORD, f"{label} must be finite")
    return float(value)


def _digest(value: Any) -> str:
    return sha256(canonical_json_bytes(value)).hexdigest()


def _procedure(procedure_id: object, procedure_version: object):
    """Resolve a replay spec while translating registry errors to the adapter."""

    clean_id = _require_string(procedure_id, "procedure_id")
    clean_version = _require_int(procedure_version, "procedure_version", minimum=1)
    try:
        return get_central_procedure(clean_id, clean_version)
    except ValueError as exc:
        raise CentralAuthorizationError(
            CentralAuthorizationErrorCode.INVALID_HISTORY, str(exc)
        ) from exc


def get_policy_central_council_profile(policy_id: str) -> CentralCouncilProfile:
    """Return the immutable council bindings for one implemented policy."""

    try:
        profile = POLICY_CENTRAL_COUNCIL_REGISTRY[policy_id]
        policy = get_active_policy_authorization_spec(policy_id)
    except (KeyError, ValueError) as exc:
        raise ValueError(f"unsupported central policy council: {policy_id!r}") from exc
    if (
        profile.procedure_id != policy.procedure_id
        or profile.procedure_version != policy.procedure_version
    ):  # pragma: no cover - import-time validation locks this invariant
        raise RuntimeError("central policy council registry differs from policy")
    return profile


def _central_council_profile(
    procedure_id: object,
    procedure_version: object,
) -> CentralCouncilProfile:
    procedure = _procedure(procedure_id, procedure_version)
    try:
        return _CENTRAL_COUNCIL_BY_PROCEDURE[
            (procedure.procedure_id, procedure.version)
        ]
    except KeyError as exc:  # pragma: no cover - every procedure is import-validated
        raise CentralAuthorizationError(
            CentralAuthorizationErrorCode.INVALID_HISTORY,
            "central procedure has no council profile",
        ) from exc


def _scope_to_record(scope: GrantScope) -> dict[str, Any]:
    return {"kind": scope.kind, "target_ids": list(scope.target_ids)}


def _scope_from_record(value: object, label: str = "scope") -> GrantScope:
    record = _require_dict(value, label)
    _require_exact_keys(record, {"kind", "target_ids"}, label)
    targets = _require_list(record["target_ids"], f"{label}.target_ids")
    return GrantScope(
        kind=_require_string(record["kind"], f"{label}.kind"),
        target_ids=tuple(
            _require_string(item, f"{label}.target_ids[{index}]")
            for index, item in enumerate(targets)
        ),
    )


def _seat_from_record(value: object, label: str) -> SeatState:
    record = _require_dict(value, label)
    _require_exact_keys(
        record,
        {"seat_id", "holder_id", "stance", "present", "hardened", "talks_used"},
        label,
    )
    try:
        stance = Stance(_require_int(record["stance"], f"{label}.stance", minimum=-2))
    except ValueError as exc:
        _fail(CentralAuthorizationErrorCode.INVALID_EVENT_RECORD, str(exc))
    return SeatState(
        seat_id=_require_string(record["seat_id"], f"{label}.seat_id"),
        holder_id=_require_string(record["holder_id"], f"{label}.holder_id"),
        stance=stance,
        present=_require_bool(record["present"], f"{label}.present"),
        hardened=_require_bool(record["hardened"], f"{label}.hardened"),
        talks_used=_require_int(record["talks_used"], f"{label}.talks_used"),
    )


def _tally_from_record(value: object, label: str) -> VoteTally:
    record = _require_dict(value, label)
    _require_exact_keys(
        record,
        {
            "present_count",
            "support_count",
            "oppose_count",
            "abstain_count",
            "quorum_met",
            "required_present_met",
            "veto_triggered",
            "threshold_met",
        },
        label,
    )
    return VoteTally(
        present_count=_require_int(record["present_count"], f"{label}.present_count"),
        support_count=_require_int(record["support_count"], f"{label}.support_count"),
        oppose_count=_require_int(record["oppose_count"], f"{label}.oppose_count"),
        abstain_count=_require_int(record["abstain_count"], f"{label}.abstain_count"),
        quorum_met=_require_bool(record["quorum_met"], f"{label}.quorum_met"),
        required_present_met=_require_bool(
            record["required_present_met"], f"{label}.required_present_met"
        ),
        veto_triggered=_require_bool(
            record["veto_triggered"], f"{label}.veto_triggered"
        ),
        threshold_met=_require_bool(record["threshold_met"], f"{label}.threshold_met"),
    )


def _authorization_from_record(value: object, label: str) -> AuthorizationGrant:
    record = _require_dict(value, label)
    _require_exact_keys(
        record,
        {
            "grant_id",
            "session_id",
            "procedure_id",
            "procedure_version",
            "spec_digest",
            "capability",
            "scope",
            "mode",
            "issued_tick",
            "expires_tick",
            "max_uses",
        },
        label,
    )
    try:
        mode = GrantMode(_require_string(record["mode"], f"{label}.mode"))
    except ValueError as exc:
        _fail(CentralAuthorizationErrorCode.INVALID_EVENT_RECORD, str(exc))
    return AuthorizationGrant(
        grant_id=_require_string(record["grant_id"], f"{label}.grant_id"),
        session_id=_require_string(record["session_id"], f"{label}.session_id"),
        procedure_id=_require_string(record["procedure_id"], f"{label}.procedure_id"),
        procedure_version=_require_int(
            record["procedure_version"], f"{label}.procedure_version", minimum=1
        ),
        spec_digest=_require_string(record["spec_digest"], f"{label}.spec_digest"),
        capability=_require_string(record["capability"], f"{label}.capability"),
        scope=_scope_from_record(record["scope"], f"{label}.scope"),
        mode=mode,
        issued_tick=_require_int(record["issued_tick"], f"{label}.issued_tick"),
        expires_tick=_require_int(
            record["expires_tick"], f"{label}.expires_tick", minimum=1
        ),
        max_uses=_require_int(record["max_uses"], f"{label}.max_uses", minimum=1),
    )


_EVENT_BASE_KEYS = {
    "record_type",
    "record_version",
    "kind",
    "sequence",
    "session_id",
    "command_id",
    "logical_tick",
}


def decode_central_event_record(value: object) -> DeliberationEvent:
    """Strictly decode one canonical WP07A event record.

    Exact key checks are intentional: a loader must not silently normalize or
    ignore attacker-added fields before recomputing the digest.
    """

    try:
        record = _require_dict(value, "central event")
        kind = _require_string(record.get("kind"), "central event.kind")
        common = {
            "sequence": _require_int(record.get("sequence"), "event.sequence"),
            "session_id": _require_string(record.get("session_id"), "event.session_id"),
            "command_id": _require_string(record.get("command_id"), "event.command_id"),
            "logical_tick": _require_int(
                record.get("logical_tick"), "event.logical_tick"
            ),
        }
        if record.get("record_type") != "event" or record.get("record_version") != 1:
            _fail(
                CentralAuthorizationErrorCode.INVALID_EVENT_RECORD,
                "central event envelope is unsupported",
            )

        if kind == "session_proposed":
            _require_exact_keys(
                record,
                _EVENT_BASE_KEYS
                | {
                    "procedure_id",
                    "procedure_version",
                    "spec_digest",
                    "seats",
                    "reserved_grant_id",
                    "grant_scope",
                },
                kind,
            )
            seats = _require_list(record["seats"], "session_proposed.seats")
            return SessionProposed(
                **common,
                procedure_id=_require_string(record["procedure_id"], "procedure_id"),
                procedure_version=_require_int(
                    record["procedure_version"], "procedure_version", minimum=1
                ),
                spec_digest=_require_string(record["spec_digest"], "spec_digest"),
                seats=tuple(
                    _seat_from_record(item, f"seats[{index}]")
                    for index, item in enumerate(seats)
                ),
                reserved_grant_id=_require_string(
                    record["reserved_grant_id"], "reserved_grant_id"
                ),
                grant_scope=_scope_from_record(record["grant_scope"], "grant_scope"),
            )
        if kind == "lobbying_opened":
            _require_exact_keys(record, _EVENT_BASE_KEYS, kind)
            return LobbyingOpened(**common)
        if kind == "judgment_applied":
            _require_exact_keys(
                record,
                _EVENT_BASE_KEYS
                | {
                    "seat_id",
                    "holder_id",
                    "outcome",
                    "reason_code",
                    "stance_before",
                    "stance_after",
                    "talks_used_before",
                    "talks_used_after",
                    "hardened_before",
                    "hardened_after",
                },
                kind,
            )
            return JudgmentApplied(
                **common,
                seat_id=_require_string(record["seat_id"], "seat_id"),
                holder_id=_require_string(record["holder_id"], "holder_id"),
                outcome=JudgmentOutcome(_require_string(record["outcome"], "outcome")),
                reason_code=_require_string(record["reason_code"], "reason_code"),
                stance_before=Stance(
                    _require_int(record["stance_before"], "stance_before", minimum=-2)
                ),
                stance_after=Stance(
                    _require_int(record["stance_after"], "stance_after", minimum=-2)
                ),
                talks_used_before=_require_int(
                    record["talks_used_before"], "talks_used_before"
                ),
                talks_used_after=_require_int(
                    record["talks_used_after"], "talks_used_after"
                ),
                hardened_before=_require_bool(
                    record["hardened_before"], "hardened_before"
                ),
                hardened_after=_require_bool(
                    record["hardened_after"], "hardened_after"
                ),
            )
        if kind == "holder_replaced":
            _require_exact_keys(
                record,
                _EVENT_BASE_KEYS
                | {
                    "seat_id",
                    "old_holder_id",
                    "new_holder_id",
                    "old_stance",
                    "new_stance",
                    "old_talks_used",
                    "new_talks_used",
                    "old_hardened",
                    "new_hardened",
                },
                kind,
            )
            return HolderReplaced(
                **common,
                seat_id=_require_string(record["seat_id"], "seat_id"),
                old_holder_id=_require_string(record["old_holder_id"], "old_holder_id"),
                new_holder_id=_require_string(record["new_holder_id"], "new_holder_id"),
                old_stance=Stance(
                    _require_int(record["old_stance"], "old_stance", minimum=-2)
                ),
                new_stance=Stance(
                    _require_int(record["new_stance"], "new_stance", minimum=-2)
                ),
                old_talks_used=_require_int(record["old_talks_used"], "old_talks_used"),
                new_talks_used=_require_int(record["new_talks_used"], "new_talks_used"),
                old_hardened=_require_bool(record["old_hardened"], "old_hardened"),
                new_hardened=_require_bool(record["new_hardened"], "new_hardened"),
            )
        if kind == "council_convened":
            _require_exact_keys(record, _EVENT_BASE_KEYS, kind)
            return CouncilConvened(**common)
        if kind == "vote_cast":
            _require_exact_keys(
                record,
                _EVENT_BASE_KEYS
                | {"ordinal", "seat_id", "holder_id", "stance", "present", "vote"},
                kind,
            )
            vote_value = record["vote"]
            vote = (
                None
                if vote_value is None
                else Vote(_require_string(vote_value, "vote"))
            )
            return VoteCast(
                **common,
                ordinal=_require_int(record["ordinal"], "ordinal"),
                seat_id=_require_string(record["seat_id"], "seat_id"),
                holder_id=_require_string(record["holder_id"], "holder_id"),
                stance=Stance(_require_int(record["stance"], "stance", minimum=-2)),
                present=_require_bool(record["present"], "present"),
                vote=vote,
            )
        if kind == "vote_resolved":
            _require_exact_keys(record, _EVENT_BASE_KEYS | {"outcome", "tally"}, kind)
            return VoteResolved(
                **common,
                outcome=DeliberationPhase(
                    _require_string(record["outcome"], "vote_resolved.outcome")
                ),
                tally=_tally_from_record(record["tally"], "vote_resolved.tally"),
            )
        if kind == "session_shelved":
            _require_exact_keys(record, _EVENT_BASE_KEYS, kind)
            return SessionShelved(**common)
        if kind == "procedure_bypassed":
            _require_exact_keys(record, _EVENT_BASE_KEYS | {"after_rejection"}, kind)
            return ProcedureBypassed(
                **common,
                after_rejection=_require_bool(
                    record["after_rejection"], "after_rejection"
                ),
            )
        if kind == "authorization_granted":
            _require_exact_keys(record, _EVENT_BASE_KEYS | {"grant"}, kind)
            return AuthorizationGranted(
                **common,
                grant=_authorization_from_record(
                    record["grant"], "authorization grant"
                ),
            )
        _fail(
            CentralAuthorizationErrorCode.INVALID_EVENT_RECORD,
            f"unknown central event kind: {kind}",
        )
    except CentralAuthorizationError:
        raise
    except (KeyError, TypeError, ValueError) as exc:
        raise CentralAuthorizationError(
            CentralAuthorizationErrorCode.INVALID_EVENT_RECORD,
            f"invalid central event record: {exc}",
        ) from exc


def _decode_events(value: object) -> tuple[DeliberationEvent, ...]:
    records = _require_list(value, "events")
    return tuple(decode_central_event_record(record) for record in records)


_ACTIVE_KEYS = {
    "record_type",
    "record_version",
    "stream_kind",
    "session_id",
    "procedure_id",
    "procedure_version",
    "spec_digest",
    "events",
    "events_digest",
    "state",
    "state_digest",
}

_HISTORY_KEYS = _ACTIVE_KEYS | {"outcome", "finalized_month", "history_digest"}


def _active_record(
    state: DeliberationState, events: Sequence[DeliberationEvent]
) -> dict[str, Any]:
    event_tuple = tuple(events)
    event_records = [event_to_record(event) for event in event_tuple]
    state_record = state_to_record(state)
    return {
        "record_type": "active_central_deliberation",
        "record_version": 1,
        "stream_kind": CENTRAL_STREAM_KIND,
        "session_id": state.session_id,
        "procedure_id": state.procedure_id,
        "procedure_version": state.procedure_version,
        "spec_digest": state.spec_digest,
        "events": event_records,
        "events_digest": ledger_digest(event_tuple),
        "state": state_record,
        "state_digest": _digest(state_record),
    }


def _validate_record_envelope(
    record: Mapping[str, Any],
    state: DeliberationState,
    events: tuple[DeliberationEvent, ...],
) -> None:
    if (
        record["stream_kind"] != CENTRAL_STREAM_KIND
        or record["session_id"] != state.session_id
        or record["procedure_id"] != state.procedure_id
        or record["procedure_version"] != state.procedure_version
        or record["spec_digest"] != state.spec_digest
    ):
        _fail(
            CentralAuthorizationErrorCode.INVALID_HISTORY, "central envelope mismatch"
        )
    if record["events_digest"] != ledger_digest(events):
        _fail(
            CentralAuthorizationErrorCode.INVALID_HISTORY,
            "central event digest mismatch",
        )
    expected_state = state_to_record(state)
    if record["state"] != expected_state:
        _fail(
            CentralAuthorizationErrorCode.INVALID_HISTORY,
            "central state differs from replay",
        )
    if record["state_digest"] != _digest(expected_state):
        _fail(
            CentralAuthorizationErrorCode.INVALID_HISTORY,
            "central state digest mismatch",
        )


def validate_active_central_record(value: object) -> DeliberationState:
    record = _require_dict(value, "active central deliberation")
    _require_exact_keys(record, _ACTIVE_KEYS, "active central deliberation")
    if (
        record["record_type"] != "active_central_deliberation"
        or record["record_version"] != 1
    ):
        _fail(
            CentralAuthorizationErrorCode.INVALID_HISTORY, "unsupported active record"
        )
    try:
        events = _decode_events(record["events"])
        state = replay(
            events,
            _procedure(record["procedure_id"], record["procedure_version"]),
        )
    except CentralAuthorizationError:
        raise
    except (TypeError, ValueError) as exc:
        raise CentralAuthorizationError(
            CentralAuthorizationErrorCode.INVALID_HISTORY,
            f"active central replay failed: {exc}",
        ) from exc
    _validate_record_envelope(record, state, events)
    if state.phase not in {
        DeliberationPhase.PROPOSED,
        DeliberationPhase.LOBBYING,
        DeliberationPhase.CONVENED,
    }:
        _fail(CentralAuthorizationErrorCode.INVALID_HISTORY, "active phase is terminal")
    return state


def _history_payload(record: Mapping[str, Any]) -> dict[str, Any]:
    return {
        key: deepcopy(value) for key, value in record.items() if key != "history_digest"
    }


def central_history_digest(record: Mapping[str, Any]) -> str:
    """Return the envelope digest, excluding its self-referential field."""

    return _digest(_history_payload(record))


def _history_record(
    state: DeliberationState,
    events: Sequence[DeliberationEvent],
    *,
    finalized_month: int,
) -> dict[str, Any]:
    record = _active_record(state, events)
    record["record_type"] = "central_deliberation_history"
    record["outcome"] = state.phase.value
    record["finalized_month"] = finalized_month
    record["history_digest"] = central_history_digest(record)
    return record


def validate_central_history_record(value: object) -> DeliberationState:
    record = _require_dict(value, "central history")
    _require_exact_keys(record, _HISTORY_KEYS, "central history")
    if (
        record["record_type"] != "central_deliberation_history"
        or record["record_version"] != 1
    ):
        _fail(
            CentralAuthorizationErrorCode.INVALID_HISTORY, "unsupported history record"
        )
    _require_int(record["finalized_month"], "history.finalized_month")
    if record["history_digest"] != central_history_digest(record):
        _fail(
            CentralAuthorizationErrorCode.INVALID_HISTORY,
            "central history digest mismatch",
        )
    try:
        events = _decode_events(record["events"])
        state = replay(
            events,
            _procedure(record["procedure_id"], record["procedure_version"]),
        )
    except CentralAuthorizationError:
        raise
    except (TypeError, ValueError) as exc:
        raise CentralAuthorizationError(
            CentralAuthorizationErrorCode.INVALID_HISTORY,
            f"central history replay failed: {exc}",
        ) from exc
    _validate_record_envelope(record, state, events)
    if state.phase.value != record["outcome"] or state.phase not in {
        DeliberationPhase.PASSED,
        DeliberationPhase.REJECTED,
        DeliberationPhase.BYPASSED,
        DeliberationPhase.SHELVED,
    }:
        _fail(CentralAuthorizationErrorCode.INVALID_HISTORY, "history outcome mismatch")
    return state


def rebuild_central_history(value: object) -> DeliberationState:
    """Public replay entrypoint used by loaders and evidence tooling."""

    return validate_central_history_record(value)


def _character_is_active_ming(world: Mapping[str, Any], person_id: str) -> bool:
    character = world.get("characters", {}).get(person_id)
    return bool(
        isinstance(character, Mapping)
        and character.get("faction") == "ming"
        and character.get("status") == "active"
    )


def _resolved_holder(
    world: Mapping[str, Any],
    seat_id: str,
    *,
    seat_to_office: Mapping[str, str],
) -> str | None:
    office_id = seat_to_office[seat_id]
    holder = seat_holder(dict(world), office_id)
    if holder is None or not _character_is_active_ming(world, holder):
        return None
    return holder


def resolve_central_seats(
    world: Mapping[str, Any],
    stance_seeds: Mapping[str, Stance | int] | None = None,
    *,
    procedure_id: str = QINGZHANG_PROCEDURE.procedure_id,
    procedure_version: int = QINGZHANG_PROCEDURE.version,
) -> tuple[SeatState, ...]:
    """Resolve one procedure's real court offices and explicit vacancies."""

    profile = _central_council_profile(procedure_id, procedure_version)
    procedure = _procedure(procedure_id, procedure_version)
    supplied = dict(stance_seeds or {})
    unknown = set(supplied).difference(procedure.council_order)
    if unknown:
        _fail(
            CentralAuthorizationErrorCode.UNKNOWN_SEAT,
            f"unknown central stance seats: {sorted(unknown)!r}",
        )
    seats: list[SeatState] = []
    for seat_id in procedure.council_order:
        try:
            stance = Stance(
                supplied.get(seat_id, profile.default_stances[seat_id])
            )
        except (TypeError, ValueError) as exc:
            raise CentralAuthorizationError(
                CentralAuthorizationErrorCode.INVALID_RECORD,
                f"invalid stance for {seat_id}: {exc}",
            ) from exc
        holder = _resolved_holder(
            world,
            seat_id,
            seat_to_office=profile.seat_to_office,
        )
        seats.append(
            SeatState(
                seat_id=seat_id,
                holder_id=holder if holder is not None else f"vacant:{seat_id}",
                stance=stance,
                present=holder is not None,
            )
        )
    return tuple(seats)


def _ensure_world_surfaces(
    world: dict[str, Any], *, include_policy_authorizations: bool = False
) -> None:
    world.setdefault(ACTIVE_CENTRAL_KEY, None)
    world.setdefault(CENTRAL_HISTORY_KEY, [])
    world.setdefault(CENTRAL_GRANTS_KEY, [])
    world.setdefault(CENTRAL_COOLDOWNS_KEY, [])
    world.setdefault(PROCEDURAL_LEDGER_KEY, [])
    world.setdefault(GRANT_CONSUMPTION_LEDGER_KEY, [])
    legitimacy = world.setdefault("legitimacy", {})
    if type(legitimacy) is not dict:
        _fail(
            CentralAuthorizationErrorCode.INVALID_WORLD,
            "world legitimacy must be a dict",
        )
    legitimacy.setdefault("procedural", 0.0)
    if include_policy_authorizations:
        ensure_policy_authorization_surfaces(world)


def _assert_json_shaped(value: object, path: str) -> None:
    if value is None or type(value) in (str, bool, int):
        return
    if type(value) is float:
        if not isfinite(value):
            _fail(
                CentralAuthorizationErrorCode.INVALID_WORLD,
                f"non-finite value at {path}",
            )
        return
    if type(value) is list:
        for index, item in enumerate(value):
            _assert_json_shaped(item, f"{path}[{index}]")
        return
    if type(value) is dict:
        for key, item in value.items():
            if type(key) is not str:
                _fail(
                    CentralAuthorizationErrorCode.INVALID_WORLD,
                    f"non-string key at {path}",
                )
            _assert_json_shaped(item, f"{path}.{key}")
        return
    _fail(
        CentralAuthorizationErrorCode.INVALID_WORLD,
        f"non-plain persisted value at {path}: {type(value).__name__}",
    )


_CONSUMPTION_KEYS = {
    "record_type",
    "record_version",
    "grant_type",
    "grant_id",
    "transaction_id",
    "month",
    "capability",
    "scope",
    "uses_before",
    "uses_after",
}


def _central_consumptions(world: Mapping[str, Any]) -> list[dict[str, Any]]:
    raw = world.get(GRANT_CONSUMPTION_LEDGER_KEY, [])
    rows = _require_list(raw, GRANT_CONSUMPTION_LEDGER_KEY)
    result: list[dict[str, Any]] = []
    for index, value in enumerate(rows):
        if (
            not isinstance(value, Mapping)
            or value.get("grant_type") != CENTRAL_GRANT_KIND
        ):
            continue
        row = _require_dict(value, f"central consumption[{index}]")
        _require_exact_keys(row, _CONSUMPTION_KEYS, f"central consumption[{index}]")
        if row["record_type"] != "grant_consumption" or row["record_version"] != 1:
            _fail(
                CentralAuthorizationErrorCode.INVALID_GRANT,
                "unsupported consumption row",
            )
        for key in ("grant_id", "transaction_id", "capability"):
            _require_string(row[key], f"consumption.{key}")
        _scope_from_record(row["scope"], "consumption.scope")
        _require_int(row["month"], "consumption.month")
        _require_int(row["uses_before"], "consumption.uses_before", minimum=1)
        _require_int(row["uses_after"], "consumption.uses_after")
        if row["uses_after"] != row["uses_before"] - 1:
            _fail(
                CentralAuthorizationErrorCode.INVALID_GRANT,
                "invalid consumption decrement",
            )
        result.append(row)
    transaction_ids = [row["transaction_id"] for row in result]
    if len(transaction_ids) != len(set(transaction_ids)):
        _fail(
            CentralAuthorizationErrorCode.INVALID_GRANT,
            "duplicate central transaction id",
        )
    return result


_GRANT_KEYS = {
    "record_type",
    "record_version",
    "schema_version",
    "grant_id",
    "session_id",
    "procedure_id",
    "procedure_version",
    "spec_digest",
    "capability",
    "scope",
    "mode",
    "issued_month",
    "expires_month",
    "max_uses",
    "uses_remaining",
    "history_digest",
}


def central_grant_to_record(grant: CentralAuthorizationGrant) -> dict[str, Any]:
    return {
        "record_type": "central_authorization_grant",
        "record_version": 1,
        "schema_version": grant.schema_version,
        "grant_id": grant.grant_id,
        "session_id": grant.session_id,
        "procedure_id": grant.procedure_id,
        "procedure_version": grant.procedure_version,
        "spec_digest": grant.spec_digest,
        "capability": grant.capability,
        "scope": _scope_to_record(grant.scope),
        "mode": grant.mode.value,
        "issued_month": grant.issued_month,
        "expires_month": grant.expires_month,
        "max_uses": grant.max_uses,
        "uses_remaining": grant.uses_remaining,
        "history_digest": grant.history_digest,
    }


def central_grant_from_record(value: object) -> CentralAuthorizationGrant:
    """Strictly decode a persisted grant without consulting mutable holders."""

    record = _require_dict(value, "central grant")
    _require_exact_keys(record, _GRANT_KEYS, "central grant")
    if (
        record["record_type"] != "central_authorization_grant"
        or record["record_version"] != 1
        or record["schema_version"] != 1
    ):
        _fail(CentralAuthorizationErrorCode.INVALID_GRANT, "unsupported central grant")
    try:
        mode = GrantMode(_require_string(record["mode"], "grant.mode"))
    except ValueError as exc:
        raise CentralAuthorizationError(
            CentralAuthorizationErrorCode.INVALID_GRANT, str(exc)
        ) from exc
    return CentralAuthorizationGrant(
        schema_version=1,
        grant_id=_require_string(record["grant_id"], "central grant.grant_id"),
        session_id=_require_string(record["session_id"], "central grant.session_id"),
        procedure_id=_require_string(
            record["procedure_id"], "central grant.procedure_id"
        ),
        procedure_version=_require_int(
            record["procedure_version"], "grant.procedure_version", minimum=1
        ),
        spec_digest=_require_string(record["spec_digest"], "central grant.spec_digest"),
        capability=_require_string(record["capability"], "central grant.capability"),
        scope=_scope_from_record(record["scope"], "grant.scope"),
        mode=mode,
        issued_month=_require_int(record["issued_month"], "grant.issued_month"),
        expires_month=_require_int(
            record["expires_month"], "grant.expires_month", minimum=1
        ),
        max_uses=_require_int(record["max_uses"], "grant.max_uses", minimum=1),
        uses_remaining=_require_int(record["uses_remaining"], "grant.uses_remaining"),
        history_digest=_require_string(
            record["history_digest"], "central grant.history_digest"
        ),
    )


def _find_history_by_digest(world: Mapping[str, Any], digest: str) -> dict[str, Any]:
    histories = _require_list(world.get(CENTRAL_HISTORY_KEY, []), CENTRAL_HISTORY_KEY)
    matches = [
        value
        for value in histories
        if isinstance(value, Mapping) and value.get("history_digest") == digest
    ]
    if len(matches) != 1:
        _fail(
            CentralAuthorizationErrorCode.INVALID_GRANT,
            "grant history is missing or ambiguous",
        )
    return _require_dict(matches[0], "grant history")


def _validate_grant_integrity(
    world: Mapping[str, Any], value: object
) -> tuple[dict[str, Any], AuthorizationGrant]:
    record = _require_dict(value, "central grant")
    contract = central_grant_from_record(record)
    issued_month = contract.issued_month
    expires_month = contract.expires_month
    max_uses = contract.max_uses
    uses_remaining = contract.uses_remaining
    if uses_remaining > max_uses or expires_month <= issued_month:
        _fail(
            CentralAuthorizationErrorCode.INVALID_GRANT,
            "invalid grant lifetime or uses",
        )
    scope = contract.scope
    mode = contract.mode

    history = _find_history_by_digest(world, record["history_digest"])
    state = validate_central_history_record(history)
    source = state.authorization_grant
    if source is None:
        _fail(
            CentralAuthorizationErrorCode.INVALID_GRANT,
            "history issued no authorization",
        )
    expected = (
        source.grant_id,
        source.session_id,
        source.procedure_id,
        source.procedure_version,
        source.spec_digest,
        source.capability,
        source.scope,
        source.mode,
        source.max_uses,
    )
    actual = (
        record["grant_id"],
        record["session_id"],
        record["procedure_id"],
        record["procedure_version"],
        record["spec_digest"],
        record["capability"],
        scope,
        mode,
        max_uses,
    )
    if actual != expected:
        _fail(CentralAuthorizationErrorCode.INVALID_GRANT, "grant differs from history")
    ttl_months = source.expires_tick - source.issued_tick
    if (
        issued_month != history["finalized_month"]
        or expires_month != issued_month + ttl_months
    ):
        _fail(
            CentralAuthorizationErrorCode.INVALID_GRANT,
            "grant month lifetime is invalid",
        )

    consumptions = [
        row
        for row in _central_consumptions(world)
        if row["grant_id"] == record["grant_id"]
    ]
    if len(consumptions) != max_uses - uses_remaining:
        _fail(
            CentralAuthorizationErrorCode.INVALID_GRANT, "grant uses differ from ledger"
        )
    expected_before = max_uses
    for row in consumptions:
        if (
            row["uses_before"] != expected_before
            or row["uses_after"] != expected_before - 1
            or row["capability"] != source.capability
            or _scope_from_record(row["scope"], "consumption.scope") != source.scope
            or not (issued_month <= row["month"] < expires_month)
        ):
            _fail(
                CentralAuthorizationErrorCode.INVALID_GRANT,
                "consumption provenance mismatch",
            )
        expected_before -= 1
    return record, source


def central_grant_is_valid(
    world: Mapping[str, Any],
    value: object,
    *,
    month: int,
    capability: str,
    target_region_core_id: str,
) -> bool:
    """Validate integrity, then check the institution-bound eligibility axes."""

    record, source = _validate_grant_integrity(world, value)
    checked_month = _require_int(month, "month")
    expected_scope = GrantScope(kind="province", target_ids=(target_region_core_id,))
    return bool(
        record["issued_month"] <= checked_month < record["expires_month"]
        and record["uses_remaining"] > 0
        and source.capability == capability
        and source.scope == expected_scope
    )


def _validate_procedural_rows(world: Mapping[str, Any]) -> None:
    rows = _require_list(world.get(PROCEDURAL_LEDGER_KEY, []), PROCEDURAL_LEDGER_KEY)
    legitimacy = _require_dict(world.get("legitimacy"), "world.legitimacy")
    current_stock = _require_number(
        legitimacy.get("procedural"), "world.legitimacy.procedural"
    )
    histories = _require_list(world.get(CENTRAL_HISTORY_KEY, []), CENTRAL_HISTORY_KEY)
    political_histories: list[tuple[dict[str, Any], DeliberationState]] = []
    for value in histories:
        history = _require_dict(value, "central history")
        state = validate_central_history_record(history)
        if state.phase in {
            DeliberationPhase.PASSED,
            DeliberationPhase.REJECTED,
            DeliberationPhase.BYPASSED,
        }:
            political_histories.append((history, state))

    expected_keys = {
        "record_type",
        "record_version",
        "month",
        "session_id",
        "history_digest",
        "outcome",
        "delta",
        "before",
        "after",
        "penalized_holder_ids",
        "loyalty_penalty",
    }
    seen_history_digests: set[str] = set()
    row_history_digests: list[str] = []
    previous_after: float | None = None
    previous_month: int | None = None
    for index, value in enumerate(rows):
        row = _require_dict(value, f"procedural row[{index}]")
        _require_exact_keys(row, expected_keys, f"procedural row[{index}]")
        if row["record_type"] != "procedural_legitimacy" or row["record_version"] != 1:
            _fail(
                CentralAuthorizationErrorCode.INVALID_WORLD,
                "unsupported procedural row",
            )
        month = _require_int(row["month"], "procedural.month")
        for key in ("session_id", "history_digest", "outcome"):
            _require_string(row[key], f"procedural.{key}")
        history_digest_value = row["history_digest"]
        if history_digest_value in seen_history_digests:
            _fail(
                CentralAuthorizationErrorCode.INVALID_WORLD,
                "procedural history is referenced more than once",
            )
        seen_history_digests.add(history_digest_value)
        row_history_digests.append(history_digest_value)

        history = _find_history_by_digest(world, history_digest_value)
        state = validate_central_history_record(history)
        if (
            row["session_id"] != state.session_id
            or row["outcome"] != state.phase.value
            or month != history["finalized_month"]
        ):
            _fail(
                CentralAuthorizationErrorCode.INVALID_WORLD,
                "procedural history provenance mismatch",
            )

        before = _require_number(row["before"], "procedural.before")
        delta = _require_number(row["delta"], "procedural.delta")
        after = _require_number(row["after"], "procedural.after")
        if after != before + delta:
            _fail(
                CentralAuthorizationErrorCode.INVALID_WORLD,
                "procedural arithmetic mismatch",
            )
        if previous_after is not None and before != previous_after:
            _fail(
                CentralAuthorizationErrorCode.INVALID_WORLD,
                "procedural before/after chain is discontinuous",
            )
        if previous_month is not None and month < previous_month:
            _fail(
                CentralAuthorizationErrorCode.INVALID_WORLD,
                "procedural ledger month regressed",
            )

        expected_delta: float
        if state.phase is DeliberationPhase.PASSED:
            expected_delta = COUNCIL_PASS_PROCEDURAL_DELTA
        elif state.phase is DeliberationPhase.REJECTED:
            expected_delta = COUNCIL_REJECT_PROCEDURAL_DELTA
        elif state.phase is DeliberationPhase.BYPASSED:
            events = _decode_events(history["events"])
            bypass_events = [
                event for event in events if isinstance(event, ProcedureBypassed)
            ]
            if len(bypass_events) != 1:
                _fail(
                    CentralAuthorizationErrorCode.INVALID_WORLD,
                    "bypass history has no unique bypass provenance",
                )
            expected_delta = (
                POST_REJECTION_BYPASS_PROCEDURAL_DELTA
                if bypass_events[0].after_rejection
                else DIRECT_BYPASS_PROCEDURAL_DELTA
            )
        else:  # pragma: no cover - history association excludes shelved records
            _fail(
                CentralAuthorizationErrorCode.INVALID_WORLD,
                "non-political history has a procedural row",
            )
        if delta != expected_delta:
            _fail(
                CentralAuthorizationErrorCode.INVALID_WORLD,
                "procedural delta differs from its terminal outcome",
            )

        holders = _require_list(row["penalized_holder_ids"], "penalized_holder_ids")
        for holder in holders:
            _require_string(holder, "penalized holder")
        if len(holders) != len(set(holders)):
            _fail(
                CentralAuthorizationErrorCode.INVALID_WORLD,
                "duplicate penalized holder",
            )
        loyalty_penalty = _require_number(row["loyalty_penalty"], "loyalty_penalty")
        expected_penalty = BYPASS_OPPONENT_LOYALTY_PENALTY if holders else 0.0
        if loyalty_penalty != expected_penalty or (
            state.phase is not DeliberationPhase.BYPASSED and holders
        ):
            _fail(
                CentralAuthorizationErrorCode.INVALID_WORLD,
                "procedural loyalty penalty provenance mismatch",
            )

        if state.phase in {DeliberationPhase.PASSED, DeliberationPhase.BYPASSED}:
            matching_grants = [
                grant
                for grant in world.get(CENTRAL_GRANTS_KEY, [])
                if isinstance(grant, Mapping)
                and grant.get("history_digest") == history_digest_value
            ]
            if len(matching_grants) != 1:
                _fail(
                    CentralAuthorizationErrorCode.INVALID_WORLD,
                    "procedural authorization has no unique issued grant",
                )
            grant = _require_dict(matching_grants[0], "procedural grant")
            if (
                grant.get("issued_month") != month
                or grant.get("session_id") != state.session_id
            ):
                _fail(
                    CentralAuthorizationErrorCode.INVALID_WORLD,
                    "procedural grant month or session mismatch",
                )
        else:
            matching_cooldowns = [
                cooldown
                for cooldown in world.get(CENTRAL_COOLDOWNS_KEY, [])
                if isinstance(cooldown, Mapping)
                and cooldown.get("history_digest") == history_digest_value
            ]
            if len(matching_cooldowns) != 1:
                _fail(
                    CentralAuthorizationErrorCode.INVALID_WORLD,
                    "rejection has no unique cooldown provenance",
                )
            cooldown = _require_dict(matching_cooldowns[0], "procedural cooldown")
            if (
                cooldown.get("rejected_month") != month
                or cooldown.get("rejected_session_id") != state.session_id
            ):
                _fail(
                    CentralAuthorizationErrorCode.INVALID_WORLD,
                    "procedural cooldown month or session mismatch",
                )

        previous_after = after
        previous_month = month

    expected_history_digests = [
        history["history_digest"] for history, _ in political_histories
    ]
    if row_history_digests != expected_history_digests:
        _fail(
            CentralAuthorizationErrorCode.INVALID_WORLD,
            "procedural ledger does not cover terminal histories in order",
        )
    if rows and current_stock != previous_after:
        _fail(
            CentralAuthorizationErrorCode.INVALID_WORLD,
            "current procedural stock differs from the ledger tail",
        )


_COOLDOWN_KEYS = {
    "record_type",
    "record_version",
    "procedure_id",
    "capability",
    "scope",
    "rejected_session_id",
    "history_digest",
    "rejected_month",
    "available_month",
}


def _validate_cooldowns(world: Mapping[str, Any]) -> None:
    rows = _require_list(world.get(CENTRAL_COOLDOWNS_KEY, []), CENTRAL_COOLDOWNS_KEY)
    for index, value in enumerate(rows):
        row = _require_dict(value, f"central cooldown[{index}]")
        _require_exact_keys(row, _COOLDOWN_KEYS, f"central cooldown[{index}]")
        if (
            row["record_type"] != "central_deliberation_cooldown"
            or row["record_version"] != 1
        ):
            _fail(
                CentralAuthorizationErrorCode.INVALID_WORLD, "unsupported cooldown row"
            )
        for key in (
            "procedure_id",
            "capability",
            "rejected_session_id",
            "history_digest",
        ):
            _require_string(row[key], f"cooldown.{key}")
        scope = _scope_from_record(row["scope"], "cooldown.scope")
        rejected_month = _require_int(row["rejected_month"], "cooldown.rejected_month")
        available_month = _require_int(
            row["available_month"], "cooldown.available_month"
        )
        if available_month != rejected_month + CENTRAL_REJECTION_COOLDOWN_MONTHS:
            _fail(
                CentralAuthorizationErrorCode.INVALID_WORLD,
                "cooldown duration mismatch",
            )
        history = _find_history_by_digest(world, row["history_digest"])
        state = validate_central_history_record(history)
        procedure = _procedure(state.procedure_id, state.procedure_version)
        if (
            state.phase is not DeliberationPhase.REJECTED
            or state.session_id != row["rejected_session_id"]
            or state.procedure_id != row["procedure_id"]
            or procedure.grant.capability != row["capability"]
            or state.grant_scope != scope
            or history["finalized_month"] != rejected_month
        ):
            _fail(
                CentralAuthorizationErrorCode.INVALID_WORLD,
                "cooldown provenance mismatch",
            )


def _validate_policy_authorization_provenance(world: Mapping[str, Any]) -> None:
    validate_policy_authorization_world(world)
    raw = world.get(POLICY_AUTHORIZATIONS_KEY, {})
    active = _require_dict(raw, POLICY_AUTHORIZATIONS_KEY)
    consumptions = _central_consumptions(world)
    grants = _require_list(world.get(CENTRAL_GRANTS_KEY, []), CENTRAL_GRANTS_KEY)
    authorization_source_ids: set[str] = set()
    for policy_id, value in active.items():
        authorization = policy_authorization_from_record(value)
        authorization_source_ids.add(authorization.source_grant_id)
        history = _find_history_by_digest(world, authorization.history_digest)
        state = validate_central_history_record(history)
        matches = [
            _require_dict(grant, "policy source grant")
            for grant in grants
            if isinstance(grant, Mapping)
            and grant.get("grant_id") == authorization.source_grant_id
        ]
        if len(matches) != 1:
            _fail(
                CentralAuthorizationErrorCode.INVALID_GRANT,
                "policy authorization has no unique source grant",
            )
        grant_record, source = _validate_grant_integrity(world, matches[0])
        expected_mode = (
            GrantMode.COUNCIL
            if state.phase is DeliberationPhase.PASSED
            else GrantMode.BYPASS
        )
        expected_scope = GrantScope(kind="policy", target_ids=(policy_id,))
        if (
            state.phase not in {DeliberationPhase.PASSED, DeliberationPhase.BYPASSED}
            or source.scope != expected_scope
            or source.mode is not expected_mode
            or source.grant_id != authorization.source_grant_id
            or source.session_id != authorization.session_id
            or source.procedure_id != authorization.procedure_id
            or source.procedure_version != authorization.procedure_version
            or source.spec_digest != authorization.spec_digest
            or source.capability != authorization.capability
            or grant_record["uses_remaining"] != 0
            or grant_record["max_uses"] != 1
            or history["finalized_month"] != authorization.activated_month
        ):
            _fail(
                CentralAuthorizationErrorCode.INVALID_GRANT,
                "policy authorization source provenance mismatch",
            )
        matching_consumptions = [
            row
            for row in consumptions
            if row["grant_id"] == authorization.source_grant_id
        ]
        if len(matching_consumptions) != 1:
            _fail(
                CentralAuthorizationErrorCode.INVALID_GRANT,
                "policy source grant was not converted exactly once",
            )
        consumption = matching_consumptions[0]
        if (
            consumption["transaction_id"]
            != f"tx:policy-activation:{authorization.session_id}"
            or consumption["month"] != authorization.activated_month
            or consumption["scope"] != _scope_to_record(expected_scope)
            or consumption["capability"] != authorization.capability
            or consumption["uses_before"] != 1
            or consumption["uses_after"] != 0
        ):
            _fail(
                CentralAuthorizationErrorCode.INVALID_GRANT,
                "policy source grant conversion ledger mismatch",
            )
    if len(authorization_source_ids) != len(active):
        _fail(
            CentralAuthorizationErrorCode.INVALID_GRANT,
            "policy authorizations share one source grant",
        )
    for value in grants:
        grant = central_grant_from_record(value)
        if grant.scope.kind != "policy":
            continue
        if (
            len(grant.scope.target_ids) != 1
            or grant.grant_id not in authorization_source_ids
            or grant.uses_remaining != 0
        ):
            _fail(
                CentralAuthorizationErrorCode.INVALID_GRANT,
                "policy-scoped source grant has no active converted capability",
            )


def validate_central_world_state(world: Mapping[str, Any]) -> None:
    """Validate every persisted central record without mutating ``world``."""

    validate_policy_authorization_world(world)
    central_keys = {
        ACTIVE_CENTRAL_KEY,
        CENTRAL_HISTORY_KEY,
        CENTRAL_GRANTS_KEY,
        CENTRAL_COOLDOWNS_KEY,
        PROCEDURAL_LEDGER_KEY,
    }
    if not central_keys.intersection(world):
        active_policies = world.get(POLICY_AUTHORIZATIONS_KEY, {})
        if isinstance(active_policies, Mapping) and active_policies:
            _fail(
                CentralAuthorizationErrorCode.INVALID_WORLD,
                "policy authorization has no central provenance surfaces",
            )
        return
    missing = central_keys.difference(world)
    if missing:
        _fail(
            CentralAuthorizationErrorCode.INVALID_WORLD,
            f"partial central world surfaces: missing={sorted(missing)!r}",
        )
    active = world[ACTIVE_CENTRAL_KEY]
    if active is not None:
        validate_active_central_record(active)
    histories = _require_list(world[CENTRAL_HISTORY_KEY], CENTRAL_HISTORY_KEY)
    seen_history: set[str] = set()
    for history in histories:
        validate_central_history_record(history)
        digest = _require_dict(history, "history")["history_digest"]
        if digest in seen_history:
            _fail(
                CentralAuthorizationErrorCode.INVALID_HISTORY,
                "duplicate history digest",
            )
        seen_history.add(digest)
    grants = _require_list(world[CENTRAL_GRANTS_KEY], CENTRAL_GRANTS_KEY)
    seen_grants: set[str] = set()
    for grant in grants:
        record, _ = _validate_grant_integrity(world, grant)
        if record["grant_id"] in seen_grants:
            _fail(
                CentralAuthorizationErrorCode.INVALID_GRANT,
                "duplicate central grant id",
            )
        seen_grants.add(record["grant_id"])
    _central_consumptions(world)
    _validate_procedural_rows(world)
    _validate_cooldowns(world)
    _validate_policy_authorization_provenance(world)
    for key in (*central_keys, GRANT_CONSUMPTION_LEDGER_KEY):
        if key in world:
            _assert_json_shaped(world[key], f"world.{key}")


def _world_month(world: Mapping[str, Any]) -> int:
    return _require_int(world.get("month", 0), "world.month")


def _load_active(
    world: Mapping[str, Any],
) -> tuple[DeliberationState, tuple[DeliberationEvent, ...]]:
    value = world.get(ACTIVE_CENTRAL_KEY)
    if value is None:
        _fail(
            CentralAuthorizationErrorCode.NO_ACTIVE_SESSION,
            "no central session is active",
        )
    record = _require_dict(value, "active central deliberation")
    state = validate_active_central_record(record)
    return state, _decode_events(record["events"])


def _next_command_id(state: DeliberationState) -> str:
    session_ordinal = state.session_id.rsplit(":", 1)[-1]
    return f"cmd:central:{session_ordinal}:{len(state.processed_command_ids):04d}"


def _next_session_ordinal(world: Mapping[str, Any]) -> int:
    session_ids: set[str] = set()
    active = world.get(ACTIVE_CENTRAL_KEY)
    if isinstance(active, Mapping) and isinstance(active.get("session_id"), str):
        session_ids.add(active["session_id"])
    for history in world.get(CENTRAL_HISTORY_KEY, []):
        if isinstance(history, Mapping) and isinstance(history.get("session_id"), str):
            session_ids.add(history["session_id"])
    return len(session_ids) + 1


def _handle_and_store(
    world: dict[str, Any],
    state: DeliberationState | None,
    prior_events: tuple[DeliberationEvent, ...],
    command: Any,
) -> tuple[DeliberationState, tuple[DeliberationEvent, ...]]:
    procedure_id = (
        state.procedure_id
        if state is not None
        else getattr(command, "procedure_id", None)
    )
    procedure_version = (
        state.procedure_version
        if state is not None
        else getattr(command, "procedure_version", None)
    )
    procedure = _procedure(procedure_id, procedure_version)
    try:
        next_state, emitted = handle(state, command, procedure)
    except (TypeError, ValueError) as exc:
        code = getattr(getattr(exc, "code", None), "value", None) or getattr(
            exc, "code", CentralAuthorizationErrorCode.INVALID_PHASE
        )
        raise CentralAuthorizationError(str(code), str(exc)) from exc
    events = (*prior_events, *emitted)
    world[ACTIVE_CENTRAL_KEY] = _active_record(next_state, events)
    return next_state, events


def _assert_roster_current(world: Mapping[str, Any], state: DeliberationState) -> None:
    current = resolve_central_seats(
        world,
        {seat.seat_id: seat.stance for seat in state.seats},
        procedure_id=state.procedure_id,
        procedure_version=state.procedure_version,
    )
    stored_roster = tuple(
        (seat.seat_id, seat.holder_id, seat.present) for seat in state.seats
    )
    live_roster = tuple(
        (seat.seat_id, seat.holder_id, seat.present) for seat in current
    )
    if stored_roster != live_roster:
        _fail(
            CentralAuthorizationErrorCode.ROSTER_STALE,
            "central roster changed; shelve and reopen before voting",
        )


def _sync_roster(
    world: dict[str, Any],
    state: DeliberationState,
    events: tuple[DeliberationEvent, ...],
) -> tuple[DeliberationState, tuple[DeliberationEvent, ...]]:
    profile = _central_council_profile(
        state.procedure_id,
        state.procedure_version,
    )
    live = resolve_central_seats(
        world,
        procedure_id=state.procedure_id,
        procedure_version=state.procedure_version,
    )
    if state.phase is DeliberationPhase.CONVENED:
        _assert_roster_current(world, state)
        return state, events
    for old, new in zip(state.seats, live, strict=True):
        if old.holder_id == new.holder_id and old.present is new.present:
            continue
        # Frozen WP07A ReplaceHolder deliberately does not change attendance.
        # A vacancy transition therefore requires an explicit shelve/reopen.
        if old.present is not new.present:
            _fail(
                CentralAuthorizationErrorCode.ROSTER_STALE,
                "central vacancy changed; shelve and reopen",
            )
        state, events = _handle_and_store(
            world,
            state,
            events,
            ReplaceHolder(
                session_id=state.session_id,
                command_id=_next_command_id(state),
                logical_tick=state.logical_tick + 1,
                seat_id=old.seat_id,
                expected_holder_id=old.holder_id,
                new_holder_id=new.holder_id,
                initial_stance=profile.default_stances[old.seat_id],
            ),
        )
    return state, events


T = TypeVar("T")


def _atomic(world: dict[str, Any], operation: Callable[[dict[str, Any]], T]) -> T:
    candidate = deepcopy(world)
    result = operation(candidate)
    world.clear()
    world.update(candidate)
    return deepcopy(result)


def _append_history(
    world: dict[str, Any],
    state: DeliberationState,
    events: tuple[DeliberationEvent, ...],
) -> dict[str, Any]:
    history = _history_record(state, events, finalized_month=_world_month(world))
    _require_list(world[CENTRAL_HISTORY_KEY], CENTRAL_HISTORY_KEY).append(history)
    return history


def _record_rejection_cooldown(
    world: dict[str, Any],
    state: DeliberationState,
    history: Mapping[str, Any],
) -> None:
    rejected_month = _world_month(world)
    procedure = _procedure(state.procedure_id, state.procedure_version)
    _require_list(world[CENTRAL_COOLDOWNS_KEY], CENTRAL_COOLDOWNS_KEY).append(
        {
            "record_type": "central_deliberation_cooldown",
            "record_version": 1,
            "procedure_id": state.procedure_id,
            "capability": procedure.grant.capability,
            "scope": _scope_to_record(state.grant_scope),
            "rejected_session_id": state.session_id,
            "history_digest": history["history_digest"],
            "rejected_month": rejected_month,
            "available_month": rejected_month + CENTRAL_REJECTION_COOLDOWN_MONTHS,
        }
    )


def _assert_not_in_rejection_cooldown(
    world: Mapping[str, Any], scope: GrantScope, *, procedure_id: str, capability: str
) -> None:
    month = _world_month(world)
    for row in world.get(CENTRAL_COOLDOWNS_KEY, []):
        if not isinstance(row, Mapping):
            continue
        if (
            row.get("procedure_id") == procedure_id
            and row.get("capability") == capability
            and _scope_from_record(row.get("scope"), "cooldown.scope") == scope
            and month < _require_int(row.get("available_month"), "available_month")
        ):
            _fail(
                CentralAuthorizationErrorCode.COOLDOWN_ACTIVE,
                f"central rejection cooldown remains until month {row['available_month']}",
            )


def _world_grant(
    source: AuthorizationGrant, history: Mapping[str, Any]
) -> dict[str, Any]:
    issued_month = _require_int(history["finalized_month"], "history.finalized_month")
    ttl_months = source.expires_tick - source.issued_tick
    return central_grant_to_record(
        CentralAuthorizationGrant(
            schema_version=1,
            grant_id=source.grant_id,
            session_id=source.session_id,
            procedure_id=source.procedure_id,
            procedure_version=source.procedure_version,
            spec_digest=source.spec_digest,
            capability=source.capability,
            scope=source.scope,
            mode=source.mode,
            issued_month=issued_month,
            expires_month=issued_month + ttl_months,
            max_uses=source.max_uses,
            uses_remaining=source.max_uses,
            history_digest=str(history["history_digest"]),
        )
    )


def _store_source_grant_and_activate_policy(
    world: dict[str, Any],
    source: AuthorizationGrant,
    history: Mapping[str, Any],
) -> dict[str, Any]:
    """Persist a Bureau grant and convert policy scope in the same transaction."""

    grant = _world_grant(source, history)
    _require_list(world[CENTRAL_GRANTS_KEY], CENTRAL_GRANTS_KEY).append(grant)
    if source.scope.kind != "policy":
        # Historical province-scoped sessions remain replayable.  They retain
        # their original transient-grant behavior and install no capability.
        return grant
    if len(source.scope.target_ids) != 1:
        _fail(
            CentralAuthorizationErrorCode.INVALID_GRANT,
            "policy grant must target exactly one policy",
        )
    policy_id = source.scope.target_ids[0]
    consumed = _consume_grant_record(
        world,
        grant_id=source.grant_id,
        transaction_id=f"tx:policy-activation:{source.session_id}",
        current_month=_world_month(world),
        validate_world=False,
    )
    activate_policy_authorization(
        world,
        policy_id=policy_id,
        source_grant=consumed,
        history=history,
    )
    return consumed


def _record_legitimacy(
    world: dict[str, Any],
    history: Mapping[str, Any],
    *,
    delta: float,
    penalized_holder_ids: Sequence[str] = (),
) -> None:
    legitimacy = _require_dict(world["legitimacy"], "world.legitimacy")
    before = _require_number(legitimacy.get("procedural", 0.0), "legitimacy.procedural")
    after = before + delta
    legitimacy["procedural"] = after
    _require_list(world[PROCEDURAL_LEDGER_KEY], PROCEDURAL_LEDGER_KEY).append(
        {
            "record_type": "procedural_legitimacy",
            "record_version": 1,
            "month": _world_month(world),
            "session_id": history["session_id"],
            "history_digest": history["history_digest"],
            "outcome": history["outcome"],
            "delta": delta,
            "before": before,
            "after": after,
            "penalized_holder_ids": list(penalized_holder_ids),
            "loyalty_penalty": (
                BYPASS_OPPONENT_LOYALTY_PENALTY if penalized_holder_ids else 0.0
            ),
        }
    )


def _penalize_real_opponents(
    world: dict[str, Any], state: DeliberationState
) -> tuple[str, ...]:
    profile = _central_council_profile(
        state.procedure_id,
        state.procedure_version,
    )
    penalized: list[str] = []
    characters = world.get("characters", {})
    for seat in state.seats:
        if not seat.present or seat.stance >= Stance.NEUTRAL:
            continue
        if seat.holder_id.startswith("vacant:"):
            continue
        office_id = profile.seat_to_office[seat.seat_id]
        if seat_holder(world, office_id) != seat.holder_id:
            continue
        if not _character_is_active_ming(world, seat.holder_id):
            continue
        character = characters.get(seat.holder_id)
        if not isinstance(character, dict):
            continue
        loyalty = _require_number(character.get("loyalty", 0.0), "character.loyalty")
        character["loyalty"] = max(0.0, loyalty - BYPASS_OPPONENT_LOYALTY_PENALTY)
        penalized.append(seat.holder_id)
    return tuple(penalized)


def start_policy_deliberation(
    world: dict[str, Any],
    *,
    policy_id: str = "land_survey",
    stance_seeds: Mapping[str, Stance | int] | None = None,
) -> dict[str, Any]:
    """Start one policy-scoped session with no operation truth attached."""

    def operation(candidate: dict[str, Any]) -> dict[str, Any]:
        _ensure_world_surfaces(candidate, include_policy_authorizations=True)
        validate_central_world_state(candidate)
        if candidate[ACTIVE_CENTRAL_KEY] is not None:
            _fail(
                CentralAuthorizationErrorCode.ACTIVE_SESSION_EXISTS,
                "central session exists",
            )
        clean_policy_id = _require_string(policy_id, "policy_id")
        try:
            policy = get_active_policy_authorization_spec(clean_policy_id)
        except ValueError as exc:
            raise CentralAuthorizationError(
                CentralAuthorizationErrorCode.UNSUPPORTED_POLICY, str(exc)
            ) from exc
        if policy_is_authorized(candidate, clean_policy_id):
            _fail(
                CentralAuthorizationErrorCode.POLICY_ALREADY_ACTIVE,
                f"policy authorization is already active: {clean_policy_id!r}",
            )
        if policy.procedure_id is None or policy.procedure_version is None:
            _fail(
                CentralAuthorizationErrorCode.UNSUPPORTED_POLICY,
                f"policy has no central procedure: {clean_policy_id!r}",
            )
        procedure = _procedure(policy.procedure_id, policy.procedure_version)
        scope = GrantScope(kind="policy", target_ids=(clean_policy_id,))
        _assert_not_in_rejection_cooldown(
            candidate,
            scope,
            procedure_id=procedure.procedure_id,
            capability=procedure.grant.capability,
        )
        ordinal = _next_session_ordinal(candidate)
        session_id = f"central:policy:{clean_policy_id}:{ordinal:04d}"
        command = ProposeSession(
            session_id=session_id,
            command_id=f"cmd:central:{ordinal:04d}:0000",
            logical_tick=0,
            procedure_id=procedure.procedure_id,
            procedure_version=procedure.version,
            seats=resolve_central_seats(
                candidate,
                stance_seeds,
                procedure_id=procedure.procedure_id,
                procedure_version=procedure.version,
            ),
            reserved_grant_id=f"policy-grant:{clean_policy_id}:{ordinal:04d}",
            grant_scope=scope,
        )
        _handle_and_store(candidate, None, (), command)
        return _require_dict(candidate[ACTIVE_CENTRAL_KEY], "active central")

    return _atomic(world, operation)


def start_central_deliberation(
    world: dict[str, Any],
    *,
    target_region_core_id: str,
    stance_seeds: Mapping[str, Stance | int] | None = None,
) -> dict[str, Any]:
    """Historical province-scoped v1 entrypoint retained for locked evidence."""

    def operation(candidate: dict[str, Any]) -> dict[str, Any]:
        _ensure_world_surfaces(candidate)
        validate_central_world_state(candidate)
        if candidate[ACTIVE_CENTRAL_KEY] is not None:
            _fail(
                CentralAuthorizationErrorCode.ACTIVE_SESSION_EXISTS,
                "central session exists",
            )
        region_id = _require_string(target_region_core_id, "target_region_core_id")
        scope = GrantScope(kind="province", target_ids=(region_id,))
        _assert_not_in_rejection_cooldown(
            candidate,
            scope,
            procedure_id=QINGZHANG_PROCEDURE.procedure_id,
            capability=QINGZHANG_PROCEDURE.grant.capability,
        )
        ordinal = _next_session_ordinal(candidate)
        session_id = f"central:qingzhang:{ordinal:04d}"
        command = ProposeSession(
            session_id=session_id,
            command_id=f"cmd:central:{ordinal:04d}:0000",
            logical_tick=0,
            procedure_id=QINGZHANG_PROCEDURE.procedure_id,
            procedure_version=QINGZHANG_PROCEDURE.version,
            seats=resolve_central_seats(candidate, stance_seeds),
            reserved_grant_id=f"central-grant:{ordinal:04d}",
            grant_scope=scope,
        )
        _handle_and_store(candidate, None, (), command)
        return _require_dict(candidate[ACTIVE_CENTRAL_KEY], "active central")

    return _atomic(world, operation)


def sync_central_roster(world: dict[str, Any]) -> dict[str, Any]:
    def operation(candidate: dict[str, Any]) -> dict[str, Any]:
        state, events = _load_active(candidate)
        _sync_roster(candidate, state, events)
        return _require_dict(candidate[ACTIVE_CENTRAL_KEY], "active central")

    return _atomic(world, operation)


def open_central_lobbying(world: dict[str, Any]) -> dict[str, Any]:
    def operation(candidate: dict[str, Any]) -> dict[str, Any]:
        state, events = _load_active(candidate)
        state, events = _sync_roster(candidate, state, events)
        _handle_and_store(
            candidate,
            state,
            events,
            OpenLobbying(
                state.session_id,
                _next_command_id(state),
                state.logical_tick + 1,
            ),
        )
        return _require_dict(candidate[ACTIVE_CENTRAL_KEY], "active central")

    return _atomic(world, operation)


def apply_central_judgment(
    world: dict[str, Any],
    *,
    seat_id: str,
    outcome: JudgmentOutcome | str,
    reason_code: str,
) -> dict[str, Any]:
    def operation(candidate: dict[str, Any]) -> dict[str, Any]:
        state, events = _load_active(candidate)
        state, events = _sync_roster(candidate, state, events)
        seat = next((item for item in state.seats if item.seat_id == seat_id), None)
        if seat is None:
            _fail(CentralAuthorizationErrorCode.UNKNOWN_SEAT, "unknown central seat")
        if not seat.present:
            _fail(CentralAuthorizationErrorCode.VACANT_SEAT, "central seat is vacant")
        try:
            judged = JudgmentOutcome(outcome)
        except ValueError as exc:
            raise CentralAuthorizationError(
                CentralAuthorizationErrorCode.INVALID_RECORD, str(exc)
            ) from exc
        _handle_and_store(
            candidate,
            state,
            events,
            ApplyJudgment(
                session_id=state.session_id,
                command_id=_next_command_id(state),
                logical_tick=state.logical_tick + 1,
                seat_id=seat.seat_id,
                expected_holder_id=seat.holder_id,
                outcome=judged,
                reason_code=reason_code,
            ),
        )
        return _require_dict(candidate[ACTIVE_CENTRAL_KEY], "active central")

    return _atomic(world, operation)


def convene_central_council(world: dict[str, Any]) -> dict[str, Any]:
    def operation(candidate: dict[str, Any]) -> dict[str, Any]:
        state, events = _load_active(candidate)
        state, events = _sync_roster(candidate, state, events)
        _handle_and_store(
            candidate,
            state,
            events,
            ConveneCouncil(
                state.session_id,
                _next_command_id(state),
                state.logical_tick + 1,
            ),
        )
        return _require_dict(candidate[ACTIVE_CENTRAL_KEY], "active central")

    return _atomic(world, operation)


def resolve_central_vote(world: dict[str, Any]) -> dict[str, Any]:
    """Resolve, archive, and issue a council grant only when the tally passes."""

    def operation(candidate: dict[str, Any]) -> dict[str, Any]:
        state, events = _load_active(candidate)
        _assert_roster_current(candidate, state)
        state, events = _handle_and_store(
            candidate,
            state,
            events,
            ResolveVote(
                state.session_id,
                _next_command_id(state),
                state.logical_tick + 1,
            ),
        )
        history = _append_history(candidate, state, events)
        candidate[ACTIVE_CENTRAL_KEY] = None
        if state.phase is DeliberationPhase.PASSED:
            if state.authorization_grant is None:  # pragma: no cover - kernel invariant
                raise AssertionError("passed central state has no grant")
            _record_legitimacy(candidate, history, delta=COUNCIL_PASS_PROCEDURAL_DELTA)
            _store_source_grant_and_activate_policy(
                candidate, state.authorization_grant, history
            )
        else:
            _record_legitimacy(
                candidate, history, delta=COUNCIL_REJECT_PROCEDURAL_DELTA
            )
            _record_rejection_cooldown(candidate, state, history)
        validate_central_world_state(candidate)
        return history

    return _atomic(world, operation)


def _latest_unbypassed_rejection(
    world: Mapping[str, Any],
    *,
    expected_scope: GrantScope | None = None,
) -> tuple[DeliberationState, tuple[DeliberationEvent, ...]] | None:
    histories = _require_list(world.get(CENTRAL_HISTORY_KEY, []), CENTRAL_HISTORY_KEY)
    bypassed_sessions = {
        row.get("session_id")
        for row in histories
        if isinstance(row, Mapping)
        and row.get("outcome") == DeliberationPhase.BYPASSED.value
    }
    for value in reversed(histories):
        if (
            not isinstance(value, Mapping)
            or value.get("outcome") != DeliberationPhase.REJECTED.value
        ):
            continue
        if value.get("session_id") in bypassed_sessions:
            continue
        record = _require_dict(value, "rejected history")
        state = validate_central_history_record(record)
        if expected_scope is not None and state.grant_scope != expected_scope:
            continue
        return state, _decode_events(record["events"])
    return None


def bypass_central_procedure(world: dict[str, Any]) -> dict[str, Any]:
    """Issue an explicit bypass grant, including after the latest rejection."""

    def operation(candidate: dict[str, Any]) -> dict[str, Any]:
        _ensure_world_surfaces(candidate)
        validate_central_world_state(candidate)
        after_rejection = False
        if candidate[ACTIVE_CENTRAL_KEY] is None:
            recovered = _latest_unbypassed_rejection(candidate)
            if recovered is None:
                _fail(
                    CentralAuthorizationErrorCode.NO_ACTIVE_SESSION,
                    "no active or rejected central session can be bypassed",
                )
            state, events = recovered
            after_rejection = True
        else:
            state, events = _load_active(candidate)
            state, events = _sync_roster(candidate, state, events)
            if state.phase is DeliberationPhase.CONVENED:
                _assert_roster_current(candidate, state)
        before_bypass = state
        state, events = _handle_and_store(
            candidate,
            state,
            events,
            BypassProcedure(
                state.session_id,
                _next_command_id(state),
                state.logical_tick + 1,
            ),
        )
        history = _append_history(candidate, state, events)
        candidate[ACTIVE_CENTRAL_KEY] = None
        if state.authorization_grant is None:  # pragma: no cover - kernel invariant
            raise AssertionError("bypassed central state has no grant")
        penalized = _penalize_real_opponents(candidate, before_bypass)
        _record_legitimacy(
            candidate,
            history,
            delta=(
                POST_REJECTION_BYPASS_PROCEDURAL_DELTA
                if after_rejection
                else DIRECT_BYPASS_PROCEDURAL_DELTA
            ),
            penalized_holder_ids=penalized,
        )
        _store_source_grant_and_activate_policy(
            candidate, state.authorization_grant, history
        )
        validate_central_world_state(candidate)
        return history

    return _atomic(world, operation)


def bypass_policy_authorization(
    world: dict[str, Any], *, policy_id: str = "land_survey"
) -> dict[str, Any]:
    """Bypass exactly one policy-scoped session or its latest rejection."""

    def operation(candidate: dict[str, Any]) -> dict[str, Any]:
        _ensure_world_surfaces(candidate, include_policy_authorizations=True)
        validate_central_world_state(candidate)
        clean_policy_id = _require_string(policy_id, "policy_id")
        try:
            policy = get_active_policy_authorization_spec(clean_policy_id)
        except ValueError as exc:
            raise CentralAuthorizationError(
                CentralAuthorizationErrorCode.UNSUPPORTED_POLICY, str(exc)
            ) from exc
        if policy_is_authorized(candidate, clean_policy_id):
            _fail(
                CentralAuthorizationErrorCode.POLICY_ALREADY_ACTIVE,
                f"policy authorization is already active: {clean_policy_id!r}",
            )
        expected_scope = GrantScope(kind="policy", target_ids=(clean_policy_id,))
        after_rejection = False
        if candidate[ACTIVE_CENTRAL_KEY] is None:
            recovered = _latest_unbypassed_rejection(
                candidate, expected_scope=expected_scope
            )
            if recovered is None:
                _fail(
                    CentralAuthorizationErrorCode.NO_ACTIVE_SESSION,
                    "no active or rejected policy session can be bypassed",
                )
            state, events = recovered
            after_rejection = True
        else:
            state, events = _load_active(candidate)
            if (
                state.grant_scope != expected_scope
                or state.procedure_id != policy.procedure_id
                or state.procedure_version != policy.procedure_version
            ):
                _fail(
                    CentralAuthorizationErrorCode.ACTIVE_SESSION_EXISTS,
                    "active central session is for another authorization scope",
                )
            state, events = _sync_roster(candidate, state, events)
            if state.phase is DeliberationPhase.CONVENED:
                _assert_roster_current(candidate, state)
        before_bypass = state
        state, events = _handle_and_store(
            candidate,
            state,
            events,
            BypassProcedure(
                state.session_id,
                _next_command_id(state),
                state.logical_tick + 1,
            ),
        )
        history = _append_history(candidate, state, events)
        candidate[ACTIVE_CENTRAL_KEY] = None
        if state.authorization_grant is None:  # pragma: no cover - kernel invariant
            raise AssertionError("bypassed policy state has no grant")
        penalized = _penalize_real_opponents(candidate, before_bypass)
        _record_legitimacy(
            candidate,
            history,
            delta=(
                POST_REJECTION_BYPASS_PROCEDURAL_DELTA
                if after_rejection
                else DIRECT_BYPASS_PROCEDURAL_DELTA
            ),
            penalized_holder_ids=penalized,
        )
        _store_source_grant_and_activate_policy(
            candidate, state.authorization_grant, history
        )
        validate_central_world_state(candidate)
        return history

    return _atomic(world, operation)


def shelve_central_deliberation(world: dict[str, Any]) -> dict[str, Any]:
    """Shelve even a stale convened roster; this is its required recovery path."""

    def operation(candidate: dict[str, Any]) -> dict[str, Any]:
        state, events = _load_active(candidate)
        state, events = _handle_and_store(
            candidate,
            state,
            events,
            ShelveSession(
                state.session_id,
                _next_command_id(state),
                state.logical_tick + 1,
            ),
        )
        history = _append_history(candidate, state, events)
        candidate[ACTIVE_CENTRAL_KEY] = None
        validate_central_world_state(candidate)
        return history

    return _atomic(world, operation)


def find_valid_central_authorization(
    world: Mapping[str, Any],
    *,
    capability: str,
    target_region_core_id: str,
    month: int | None = None,
) -> dict[str, Any] | None:
    """Select deterministically; callers never provide a grant ID."""

    validate_central_world_state(world)
    checked_month = (
        _world_month(world) if month is None else _require_int(month, "month")
    )
    grants = _require_list(world.get(CENTRAL_GRANTS_KEY, []), CENTRAL_GRANTS_KEY)
    ordered = sorted(
        (_require_dict(grant, "central grant") for grant in grants),
        key=lambda row: (row["issued_month"], row["grant_id"]),
    )
    for grant in ordered:
        if central_grant_is_valid(
            world,
            grant,
            month=checked_month,
            capability=capability,
            target_region_core_id=target_region_core_id,
        ):
            return deepcopy(grant)
    return None


def select_valid_central_grant(
    world: Mapping[str, Any],
    *,
    capability: str,
    target_region_core_id: str,
    current_month: int,
) -> dict[str, Any] | None:
    """Integration-facing spelling with an explicit time input."""

    return find_valid_central_authorization(
        world,
        capability=capability,
        target_region_core_id=target_region_core_id,
        month=current_month,
    )


def _consume_grant_record(
    candidate: dict[str, Any],
    *,
    grant_id: str,
    transaction_id: str,
    current_month: int,
    validate_world: bool = True,
) -> dict[str, Any]:
    if validate_world:
        validate_central_world_state(candidate)
    if CENTRAL_GRANTS_KEY not in candidate:
        _fail(
            CentralAuthorizationErrorCode.NO_AUTHORIZATION, "central grant is missing"
        )
    clean_grant_id = _require_string(grant_id, "grant_id")
    clean_transaction = _require_string(transaction_id, "transaction_id")
    checked_month = _require_int(current_month, "current_month")
    if any(
        row["transaction_id"] == clean_transaction
        for row in _central_consumptions(candidate)
    ):
        _fail(
            CentralAuthorizationErrorCode.DUPLICATE_TRANSACTION_ID,
            "central transaction id was already consumed",
        )
    grants = _require_list(candidate[CENTRAL_GRANTS_KEY], CENTRAL_GRANTS_KEY)
    matches = [
        (index, _require_dict(value, "central grant"))
        for index, value in enumerate(grants)
        if isinstance(value, Mapping) and value.get("grant_id") == clean_grant_id
    ]
    if len(matches) != 1:
        _fail(
            CentralAuthorizationErrorCode.NO_AUTHORIZATION, "central grant is missing"
        )
    index, selected = matches[0]
    record, source = _validate_grant_integrity(candidate, selected)
    if not (
        record["issued_month"] <= checked_month < record["expires_month"]
        and record["uses_remaining"] > 0
    ):
        _fail(
            CentralAuthorizationErrorCode.NO_AUTHORIZATION,
            "central grant is not usable",
        )
    before = _require_int(record["uses_remaining"], "uses_remaining", minimum=1)
    after = before - 1
    updated = deepcopy(record)
    updated["uses_remaining"] = after
    grants[index] = updated
    _require_list(
        candidate[GRANT_CONSUMPTION_LEDGER_KEY], GRANT_CONSUMPTION_LEDGER_KEY
    ).append(
        {
            "record_type": "grant_consumption",
            "record_version": 1,
            "grant_type": CENTRAL_GRANT_KIND,
            "grant_id": record["grant_id"],
            "transaction_id": clean_transaction,
            "month": checked_month,
            "capability": source.capability,
            "scope": _scope_to_record(source.scope),
            "uses_before": before,
            "uses_after": after,
        }
    )
    if validate_world:
        validate_central_world_state(candidate)
    return updated


def consume_central_grant(
    world: dict[str, Any],
    *,
    grant_id: str,
    transaction_id: str,
    current_month: int,
) -> dict[str, Any]:
    """Consume a trusted server-selected grant by ID.

    Player-facing parsing must not expose ``grant_id``.  This lower-level API is
    for a transaction coordinator that first called ``select_valid_central_grant``.
    """

    return _atomic(
        world,
        lambda candidate: _consume_grant_record(
            candidate,
            grant_id=grant_id,
            transaction_id=transaction_id,
            current_month=current_month,
        ),
    )


def consume_central_authorization(
    world: dict[str, Any],
    *,
    capability: str,
    target_region_core_id: str,
    transaction_id: str,
) -> dict[str, Any]:
    """Consume one automatically selected valid grant exactly once."""

    def operation(candidate: dict[str, Any]) -> dict[str, Any]:
        validate_central_world_state(candidate)
        selected = find_valid_central_authorization(
            candidate,
            capability=capability,
            target_region_core_id=target_region_core_id,
        )
        if selected is None:
            _fail(
                CentralAuthorizationErrorCode.NO_AUTHORIZATION, "no valid central grant"
            )
        return _consume_grant_record(
            candidate,
            grant_id=selected["grant_id"],
            transaction_id=transaction_id,
            current_month=_world_month(candidate),
        )

    return _atomic(world, operation)


def _require_active_policy_session(world: Mapping[str, Any]) -> DeliberationState:
    state, _ = _load_active(world)
    if state.grant_scope.kind != "policy" or len(state.grant_scope.target_ids) != 1:
        _fail(
            CentralAuthorizationErrorCode.INVALID_PHASE,
            "active central session is not policy-scoped",
        )
    return state


def open_policy_lobbying(world: dict[str, Any]) -> dict[str, Any]:
    """Open lobbying only for the formal policy-scoped flow."""

    _require_active_policy_session(world)
    return open_central_lobbying(world)


def resolve_policy_vote(world: dict[str, Any]) -> dict[str, Any]:
    """Resolve and atomically install one persistent policy capability."""

    _require_active_policy_session(world)
    return resolve_central_vote(world)


def shelve_policy_deliberation(world: dict[str, Any]) -> dict[str, Any]:
    """Shelve only the formal policy-scoped flow."""

    _require_active_policy_session(world)
    return shelve_central_deliberation(world)


__all__ = [
    "ACTIVE_CENTRAL_KEY",
    "AUDIT_EXEMPTION_CENTRAL_COUNCIL_PROFILE",
    "BYPASS_OPPONENT_LOYALTY_PENALTY",
    "CENTRAL_COOLDOWNS_KEY",
    "CENTRAL_GRANTS_KEY",
    "CENTRAL_HISTORY_KEY",
    "CENTRAL_SEAT_TO_OFFICE",
    "CENTRAL_REJECTION_COOLDOWN_MONTHS",
    "COUNCIL_PASS_PROCEDURAL_DELTA",
    "COUNCIL_REJECT_PROCEDURAL_DELTA",
    "CUT_STIPENDS_CENTRAL_COUNCIL_PROFILE",
    "CUT_STIPENDS_CENTRAL_SEAT_TO_OFFICE",
    "CUT_STIPENDS_DEFAULT_CENTRAL_STANCES",
    "CentralCouncilProfile",
    "CentralAuthorizationError",
    "CentralAuthorizationErrorCode",
    "CentralAuthorizationGrant",
    "DIRECT_BYPASS_PROCEDURAL_DELTA",
    "GRANT_CONSUMPTION_LEDGER_KEY",
    "LAND_SURVEY_CENTRAL_COUNCIL_PROFILE",
    "POST_REJECTION_BYPASS_PROCEDURAL_DELTA",
    "POLICY_CENTRAL_COUNCIL_REGISTRY",
    "PROCEDURAL_LEDGER_KEY",
    "apply_central_judgment",
    "bypass_policy_authorization",
    "bypass_central_procedure",
    "central_grant_is_valid",
    "central_grant_from_record",
    "central_grant_to_record",
    "central_history_digest",
    "consume_central_authorization",
    "consume_central_grant",
    "convene_central_council",
    "decode_central_event_record",
    "find_valid_central_authorization",
    "get_policy_central_council_profile",
    "open_central_lobbying",
    "open_policy_lobbying",
    "rebuild_central_history",
    "resolve_central_seats",
    "resolve_central_vote",
    "resolve_policy_vote",
    "select_valid_central_grant",
    "shelve_central_deliberation",
    "shelve_policy_deliberation",
    "start_central_deliberation",
    "start_policy_deliberation",
    "sync_central_roster",
    "validate_active_central_record",
    "validate_central_history_record",
    "validate_central_world_state",
]
