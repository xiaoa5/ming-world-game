"""Deterministic local-official cooperation, separate from central voting.

This module owns a small, immutable state machine for asking the civil office
of one region to cooperate with an already-authorized policy.  It deliberately
does not model a council, a ballot, or policy authorization.  A local grant is
only a holder-bound implementation-cost modifier.

The state machine reads personnel authority from ``world["seats"]`` and
``world["characters"]`` but never mutates the world.  Callers decide when and
where to persist the returned plain-data state and events.
"""

from __future__ import annotations

from collections.abc import Mapping, MutableMapping, Sequence
from dataclasses import dataclass, replace
from enum import Enum
from hashlib import sha256
import json
from math import isfinite
from typing import TypeAlias

from ming_world_engine.bureau.model import JudgmentOutcome, Stance
from ming_world_engine.domain.offices import REGION_TO_CIVIL_OFFICE
from ming_world_engine.domain.regions import canonical_region_id
from ming_world_engine.domain.symbols import from_core_region_id, to_core_region_id

from .action_governance import get_local_assistance_spec
from .operation_binding import LAND_SURVEY_ACTION_ID, bind_operation


LOCAL_SCHEMA_VERSION = 1
LOCAL_OPERATION_SCHEMA_VERSION = 2
LOCAL_ASSISTANCE_SCHEMA_VERSION = 3


class LocalCooperationPhase(str, Enum):
    PENDING = "pending"
    CONSULTING = "consulting"
    ENDORSED = "endorsed"
    REFUSED = "refused"


class LocalCooperationErrorCode(str, Enum):
    INVALID_COMMAND = "invalid_command"
    INVALID_EVENT = "invalid_event"
    INVALID_LEDGER = "invalid_ledger"
    INVALID_GRANT = "invalid_grant"
    INVALID_PHASE = "invalid_phase"
    UNSUPPORTED_POLICY = "unsupported_policy"
    LOCAL_OFFICE_UNAVAILABLE = "local_office_unavailable"
    LOCAL_HOLDER_UNAVAILABLE = "local_holder_unavailable"
    LOCAL_HOLDER_INACTIVE = "local_holder_inactive"
    LOCAL_HOLDER_NOT_MING = "local_holder_not_ming"
    STALE_HOLDER = "stale_holder"
    UNKNOWN_ARGUMENT = "unknown_argument"
    TALK_BUDGET_EXHAUSTED = "talk_budget_exhausted"
    SESSION_MISMATCH = "session_mismatch"
    DUPLICATE_COMMAND_ID = "duplicate_command_id"
    NON_MONOTONIC_MONTH = "non_monotonic_month"


class LocalCooperationRejected(ValueError):
    """Stable failure returned by the local-cooperation domain boundary."""

    def __init__(self, code: LocalCooperationErrorCode, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True, slots=True)
class LocalCooperationSpec:
    policy_kind: str
    talks_per_session: int
    ttl_months: int
    max_uses: int
    cost_multiplier: float


LAND_SURVEY_LOCAL_COOPERATION = LocalCooperationSpec(
    policy_kind="land_survey",
    talks_per_session=2,
    ttl_months=3,
    max_uses=1,
    cost_multiplier=0.5,
)

LOCAL_COOPERATION_SPECS: Mapping[str, LocalCooperationSpec] = {
    LAND_SURVEY_LOCAL_COOPERATION.policy_kind: LAND_SURVEY_LOCAL_COOPERATION,
}

ARGUMENT_OUTCOMES: Mapping[str, JudgmentOutcome] = {
    "local_safeguards": JudgmentOutcome.SWAYED,
    "share_local_credit": JudgmentOutcome.SWAYED,
    "fiscal_emergency": JudgmentOutcome.UNMOVED,
    "anti_corruption": JudgmentOutcome.OFFENDED,
    "imperial_threat": JudgmentOutcome.OFFENDED,
}

LOCAL_CONCERN_CODES = frozenset(
    {
        "staffing_capacity",
        "local_unrest",
        "elite_backlash",
        "local_credit",
        "implementation_cost",
        "insufficient_evidence",
        "personal_offense",
    }
)


@dataclass(frozen=True, slots=True)
class LocalOfficeResolution:
    target_region_id: str
    target_region_core_id: str
    office_id: str
    holder_id: str


@dataclass(frozen=True, slots=True)
class StartLocalCooperation:
    """Start command; session and grant identifiers are not client fields."""

    command_id: str
    logical_month: int
    policy_kind: str
    target_region_id: str
    initial_stance: Stance
    operation_action_id: str | None = None
    operation_amount: int | None = None
    operation_fingerprint: str | None = None
    assistance_schema_version: int | None = None


@dataclass(frozen=True, slots=True)
class TalkToLocalOfficial:
    session_id: str
    command_id: str
    logical_month: int
    expected_holder_id: str
    argument_code: str


@dataclass(frozen=True, slots=True)
class ApplyLocalJudgment:
    """Apply one already-validated judgment through the local deterministic FSM."""

    session_id: str
    command_id: str
    logical_month: int
    expected_holder_id: str
    outcome: JudgmentOutcome
    concern_code: str


@dataclass(frozen=True, slots=True)
class RequestLocalCooperation:
    session_id: str
    command_id: str
    logical_month: int
    expected_holder_id: str


@dataclass(frozen=True, slots=True)
class AbandonLocalCooperation:
    session_id: str
    command_id: str
    logical_month: int
    expected_holder_id: str


@dataclass(frozen=True, slots=True)
class ArchiveLocalAssistanceAfterExecution:
    """Internal command closing an exact pending operation after core success."""

    session_id: str
    command_id: str
    logical_month: int
    expected_holder_id: str
    operation_fingerprint: str


LocalCooperationCommand: TypeAlias = (
    StartLocalCooperation
    | TalkToLocalOfficial
    | ApplyLocalJudgment
    | RequestLocalCooperation
    | AbandonLocalCooperation
    | ArchiveLocalAssistanceAfterExecution
)


@dataclass(frozen=True, slots=True)
class LocalCooperationGrant:
    schema_version: int
    grant_id: str
    session_id: str
    policy_kind: str
    target_region_core_id: str
    office_id: str
    holder_id: str
    issued_month: int
    expires_month: int
    uses_remaining: int
    cost_multiplier: float
    provenance_digest: str
    policy_id: str | None = None
    operation_action_id: str | None = None
    operation_amount: int | None = None
    operation_fingerprint: str | None = None
    action_id: str | None = None
    modifier_channel: str | None = None
    modifier_value: float | None = None


@dataclass(frozen=True, slots=True)
class LocalCooperationStarted:
    sequence: int
    session_id: str
    command_id: str
    logical_month: int
    policy_kind: str
    target_region_id: str
    target_region_core_id: str
    office_id: str
    holder_id: str
    initial_stance: Stance
    operation_action_id: str | None = None
    operation_amount: int | None = None
    operation_fingerprint: str | None = None
    assistance_schema_version: int | None = None


@dataclass(frozen=True, slots=True)
class LocalArgumentApplied:
    sequence: int
    session_id: str
    command_id: str
    logical_month: int
    office_id: str
    holder_id: str
    argument_code: str
    outcome: JudgmentOutcome
    stance_before: Stance
    stance_after: Stance
    talks_used_before: int
    talks_used_after: int
    hardened_before: bool
    hardened_after: bool


@dataclass(frozen=True, slots=True)
class LocalCooperationEndorsed:
    sequence: int
    session_id: str
    command_id: str
    logical_month: int
    office_id: str
    holder_id: str
    grant: LocalCooperationGrant


@dataclass(frozen=True, slots=True)
class LocalCooperationRefused:
    sequence: int
    session_id: str
    command_id: str
    logical_month: int
    office_id: str
    holder_id: str
    reason_code: str


LocalCooperationEvent: TypeAlias = (
    LocalCooperationStarted
    | LocalArgumentApplied
    | LocalCooperationEndorsed
    | LocalCooperationRefused
)


@dataclass(frozen=True, slots=True)
class LocalCooperationSession:
    schema_version: int
    session_id: str
    policy_kind: str
    target_region_id: str
    target_region_core_id: str
    office_id: str
    holder_id: str
    phase: LocalCooperationPhase
    stance: Stance
    talks_used: int
    hardened: bool
    events: tuple[LocalCooperationEvent, ...]
    processed_command_ids: tuple[str, ...]
    last_logical_month: int
    grant: LocalCooperationGrant | None = None
    operation_action_id: str | None = None
    operation_amount: int | None = None
    operation_fingerprint: str | None = None


JSONScalar: TypeAlias = None | bool | int | float | str
JSONValue: TypeAlias = JSONScalar | list["JSONValue"] | dict[str, "JSONValue"]


def _reject(code: LocalCooperationErrorCode, message: str) -> None:
    raise LocalCooperationRejected(code, message)


def _require_text(
    value: object,
    *,
    label: str,
    code: LocalCooperationErrorCode,
    maximum: int = 256,
) -> str:
    if type(value) is not str or not value or value.strip() != value or len(value) > maximum:
        _reject(code, f"{label} must be a non-empty trimmed string of at most {maximum} characters")
    return value


def _require_int(
    value: object,
    *,
    label: str,
    code: LocalCooperationErrorCode,
    minimum: int = 0,
) -> int:
    if type(value) is not int or value < minimum:
        _reject(code, f"{label} must be an integer >= {minimum}")
    return value


def _spec(policy_kind: str) -> LocalCooperationSpec:
    try:
        return LOCAL_COOPERATION_SPECS[policy_kind]
    except KeyError:
        _reject(
            LocalCooperationErrorCode.UNSUPPORTED_POLICY,
            f"local cooperation is not registered for policy {policy_kind!r}",
        )


def _formal_assistance_spec(action_id: str):
    try:
        return get_local_assistance_spec(action_id)
    except ValueError as exc:
        _reject(LocalCooperationErrorCode.UNSUPPORTED_POLICY, str(exc))


def _talk_budget(session: LocalCooperationSession) -> int:
    if session.schema_version == LOCAL_ASSISTANCE_SCHEMA_VERSION:
        _formal_assistance_spec(session.policy_kind)
        return 2
    return _spec(session.policy_kind).talks_per_session


def _grant_terms(
    policy_kind: str,
    *,
    schema_version: int,
) -> tuple[int, int, float, str]:
    if schema_version == LOCAL_ASSISTANCE_SCHEMA_VERSION:
        registered = _formal_assistance_spec(policy_kind)
        if registered.binding != "operation_payload":
            _reject(
                LocalCooperationErrorCode.UNSUPPORTED_POLICY,
                "formal local assistance must be operation-bound",
            )
        return (
            registered.ttl_months,
            registered.max_uses,
            registered.modifier_value,
            registered.modifier_channel,
        )
    if schema_version == LOCAL_OPERATION_SCHEMA_VERSION:
        # Import lazily so the historical V1 FSM remains independently
        # loadable while formal V2 terms come from the declarative registry.
        from .policy_registry import get_local_cooperation_spec

        try:
            registered = get_local_cooperation_spec(policy_kind)
        except ValueError as exc:
            _reject(LocalCooperationErrorCode.UNSUPPORTED_POLICY, str(exc))
        if registered.binding != "operation_payload":
            _reject(
                LocalCooperationErrorCode.UNSUPPORTED_POLICY,
                "formal local cooperation must be operation-bound",
            )
        return (
            registered.ttl_months,
            registered.max_uses,
            registered.cost_multiplier,
            "implementation_cost_multiplier",
        )
    legacy = _spec(policy_kind)
    return (
        legacy.ttl_months,
        legacy.max_uses,
        legacy.cost_multiplier,
        "implementation_cost_multiplier",
    )


def resolve_local_official(
    world: Mapping[str, object], target_region_id: str
) -> LocalOfficeResolution:
    """Resolve region -> civil office -> current active Ming holder."""

    requested = _require_text(
        target_region_id,
        label="target_region_id",
        code=LocalCooperationErrorCode.LOCAL_OFFICE_UNAVAILABLE,
    )
    canonical = canonical_region_id(requested)
    office_id = REGION_TO_CIVIL_OFFICE.get(canonical)
    if office_id is None:
        _reject(
            LocalCooperationErrorCode.LOCAL_OFFICE_UNAVAILABLE,
            f"no registered civil office for region {canonical!r}",
        )

    seats = world.get("seats")
    seat = seats.get(office_id) if isinstance(seats, Mapping) else None
    holder = seat.get("person_id") if isinstance(seat, Mapping) else None
    if type(holder) is not str or not holder:
        _reject(
            LocalCooperationErrorCode.LOCAL_HOLDER_UNAVAILABLE,
            f"civil office {office_id!r} is vacant or unavailable",
        )

    characters = world.get("characters")
    character = characters.get(holder) if isinstance(characters, Mapping) else None
    if not isinstance(character, Mapping):
        _reject(
            LocalCooperationErrorCode.LOCAL_HOLDER_UNAVAILABLE,
            f"holder {holder!r} has no authoritative character record",
        )
    if character.get("status") != "active":
        _reject(
            LocalCooperationErrorCode.LOCAL_HOLDER_INACTIVE,
            f"holder {holder!r} is not active",
        )
    if character.get("faction") != "ming":
        _reject(
            LocalCooperationErrorCode.LOCAL_HOLDER_NOT_MING,
            f"holder {holder!r} is not a Ming official",
        )

    try:
        core_id = to_core_region_id(canonical)
    except ValueError:
        _reject(
            LocalCooperationErrorCode.LOCAL_OFFICE_UNAVAILABLE,
            f"region {canonical!r} has no stable core identifier",
        )
    return LocalOfficeResolution(canonical, core_id, office_id, holder)


def _validate_json_value(value: JSONValue, *, path: str = "$") -> None:
    if value is None or type(value) in (bool, int, str):
        return
    if type(value) is float:
        if not isfinite(value):
            raise ValueError(f"non-finite float at {path}")
        return
    if type(value) is list:
        for index, item in enumerate(value):
            _validate_json_value(item, path=f"{path}[{index}]")
        return
    if type(value) is dict:
        for key, item in value.items():
            if type(key) is not str:
                raise ValueError(f"non-string key at {path}")
            _validate_json_value(item, path=f"{path}.{key}")
        return
    raise ValueError(f"unsupported canonical value {type(value).__name__} at {path}")


def canonical_local_json_bytes(value: JSONValue) -> bytes:
    _validate_json_value(value)
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def local_grant_to_record(grant: LocalCooperationGrant) -> dict[str, JSONValue]:
    if grant.schema_version == LOCAL_ASSISTANCE_SCHEMA_VERSION:
        return {
            "action_id": grant.action_id,
            "expires_month": grant.expires_month,
            "grant_id": grant.grant_id,
            "holder_id": grant.holder_id,
            "issued_month": grant.issued_month,
            "modifier_channel": grant.modifier_channel,
            "modifier_value": grant.modifier_value,
            "office_id": grant.office_id,
            "operation_amount": grant.operation_amount,
            "operation_fingerprint": grant.operation_fingerprint,
            "provenance_digest": grant.provenance_digest,
            "record_type": "local_assistance_grant",
            "record_version": LOCAL_ASSISTANCE_SCHEMA_VERSION,
            "schema_version": grant.schema_version,
            "session_id": grant.session_id,
            "target_region_core_id": grant.target_region_core_id,
            "uses_remaining": grant.uses_remaining,
        }
    record: dict[str, JSONValue] = {
        "cost_multiplier": grant.cost_multiplier,
        "expires_month": grant.expires_month,
        "grant_id": grant.grant_id,
        "holder_id": grant.holder_id,
        "issued_month": grant.issued_month,
        "office_id": grant.office_id,
        "policy_kind": grant.policy_kind,
        "provenance_digest": grant.provenance_digest,
        "record_type": "local_cooperation_grant",
        "record_version": 1,
        "schema_version": grant.schema_version,
        "session_id": grant.session_id,
        "target_region_core_id": grant.target_region_core_id,
        "uses_remaining": grant.uses_remaining,
    }
    if grant.schema_version == LOCAL_OPERATION_SCHEMA_VERSION:
        record.update(
            {
                "operation_action_id": grant.operation_action_id,
                "operation_amount": grant.operation_amount,
                "operation_fingerprint": grant.operation_fingerprint,
                "policy_id": grant.policy_id,
                "record_version": 2,
            }
        )
    return record


def _event_base(kind: str, event: LocalCooperationEvent) -> dict[str, JSONValue]:
    record_version = 1
    if isinstance(event, LocalCooperationStarted):
        if event.assistance_schema_version == LOCAL_ASSISTANCE_SCHEMA_VERSION:
            record_version = LOCAL_ASSISTANCE_SCHEMA_VERSION
        elif event.operation_fingerprint is not None:
            record_version = 2
    elif (
        isinstance(event, LocalCooperationEndorsed)
        and event.grant.schema_version
        in {LOCAL_OPERATION_SCHEMA_VERSION, LOCAL_ASSISTANCE_SCHEMA_VERSION}
    ):
        record_version = event.grant.schema_version
    return {
        "command_id": event.command_id,
        "kind": kind,
        "logical_month": event.logical_month,
        "record_type": "local_cooperation_event",
        "record_version": record_version,
        "sequence": event.sequence,
        "session_id": event.session_id,
    }


def local_event_to_record(event: LocalCooperationEvent) -> dict[str, JSONValue]:
    if isinstance(event, LocalCooperationStarted):
        record = _event_base("local_cooperation_started", event)
        record.update(
            {
                "holder_id": event.holder_id,
                "initial_stance": int(event.initial_stance),
                "office_id": event.office_id,
                "target_region_core_id": event.target_region_core_id,
                "target_region_id": event.target_region_id,
            }
        )
        if event.assistance_schema_version == LOCAL_ASSISTANCE_SCHEMA_VERSION:
            record.update(
                {
                    "action_id": event.policy_kind,
                    "operation_amount": event.operation_amount,
                    "operation_fingerprint": event.operation_fingerprint,
                }
            )
        else:
            record["policy_kind"] = event.policy_kind
        if (
            event.operation_fingerprint is not None
            and event.assistance_schema_version != LOCAL_ASSISTANCE_SCHEMA_VERSION
        ):
            record.update(
                {
                    "operation_action_id": event.operation_action_id,
                    "operation_amount": event.operation_amount,
                    "operation_fingerprint": event.operation_fingerprint,
                    "policy_id": event.policy_kind,
                }
            )
        return record
    if isinstance(event, LocalArgumentApplied):
        record = _event_base("local_argument_applied", event)
        record.update(
            {
                "argument_code": event.argument_code,
                "hardened_after": event.hardened_after,
                "hardened_before": event.hardened_before,
                "holder_id": event.holder_id,
                "office_id": event.office_id,
                "outcome": event.outcome.value,
                "stance_after": int(event.stance_after),
                "stance_before": int(event.stance_before),
                "talks_used_after": event.talks_used_after,
                "talks_used_before": event.talks_used_before,
            }
        )
        return record
    if isinstance(event, LocalCooperationEndorsed):
        record = _event_base("local_cooperation_endorsed", event)
        record.update(
            {
                "grant": local_grant_to_record(event.grant),
                "holder_id": event.holder_id,
                "office_id": event.office_id,
            }
        )
        return record
    if isinstance(event, LocalCooperationRefused):
        record = _event_base("local_cooperation_refused", event)
        record.update(
            {
                "holder_id": event.holder_id,
                "office_id": event.office_id,
                "reason_code": event.reason_code,
            }
        )
        return record
    raise TypeError(f"unsupported local event: {type(event).__name__}")


def local_session_to_record(session: LocalCooperationSession) -> dict[str, JSONValue]:
    record: dict[str, JSONValue] = {
        "events": [local_event_to_record(event) for event in session.events],
        "grant": None if session.grant is None else local_grant_to_record(session.grant),
        "hardened": session.hardened,
        "holder_id": session.holder_id,
        "last_logical_month": session.last_logical_month,
        "office_id": session.office_id,
        "phase": session.phase.value,
        "processed_command_ids": list(session.processed_command_ids),
        "record_type": "local_cooperation_session",
        "record_version": 1,
        "schema_version": session.schema_version,
        "session_id": session.session_id,
        "stance": int(session.stance),
        "talks_used": session.talks_used,
        "target_region_core_id": session.target_region_core_id,
        "target_region_id": session.target_region_id,
    }
    if session.schema_version == LOCAL_ASSISTANCE_SCHEMA_VERSION:
        record.update(
            {
                "action_id": session.policy_kind,
                "operation_amount": session.operation_amount,
                "operation_fingerprint": session.operation_fingerprint,
                "record_version": LOCAL_ASSISTANCE_SCHEMA_VERSION,
            }
        )
    else:
        record["policy_kind"] = session.policy_kind
    if session.schema_version == LOCAL_OPERATION_SCHEMA_VERSION:
        record.update(
            {
                "operation_action_id": session.operation_action_id,
                "operation_amount": session.operation_amount,
                "operation_fingerprint": session.operation_fingerprint,
                "policy_id": session.policy_kind,
                "record_version": 2,
            }
        )
    return record


def _digest_record(record_type: str, values: list[JSONValue]) -> str:
    return sha256(
        canonical_local_json_bytes(
            {
                "record_type": record_type,
                "record_version": 1,
                "values": values,
            }
        )
    ).hexdigest()


def local_ledger_digest(events: Sequence[LocalCooperationEvent]) -> str:
    return _digest_record(
        "local_cooperation_ledger",
        [local_event_to_record(event) for event in events],
    )


def local_session_digest(session: LocalCooperationSession) -> str:
    return sha256(canonical_local_json_bytes(local_session_to_record(session))).hexdigest()


def _records_digest(records: list[JSONValue]) -> str:
    return _digest_record("local_cooperation_ledger", records)


def _bound_operation(
    *,
    policy_kind: str,
    target_region_id: str,
    action_id: object,
    amount: object,
    fingerprint: object,
    schema_version: int,
    code: LocalCooperationErrorCode,
):
    values = (action_id, amount, fingerprint)
    if all(value is None for value in values):
        return None
    if any(value is None for value in values):
        _reject(code, "operation binding fields must be jointly present")
    if schema_version == LOCAL_ASSISTANCE_SCHEMA_VERSION:
        _formal_assistance_spec(policy_kind)
        expected_action_id = policy_kind
    else:
        if policy_kind != LAND_SURVEY_ACTION_ID:
            _reject(code, "legacy operation-bound local cooperation requires land_survey")
        expected_action_id = LAND_SURVEY_ACTION_ID
    try:
        binding = bind_operation(
            action_id=action_id,  # type: ignore[arg-type]
            region=target_region_id,
            amount=amount,  # type: ignore[arg-type]
        )
    except (TypeError, ValueError) as exc:
        _reject(code, f"operation binding is invalid: {exc}")
    if binding.action_id != expected_action_id:
        _reject(code, "operation action differs from the local assistance action")
    if fingerprint != binding.fingerprint:
        _reject(code, "operation fingerprint is not server-canonical")
    return binding


def _session_identity(
    command: StartLocalCooperation, resolution: LocalOfficeResolution
) -> str:
    binding = _bound_operation(
        policy_kind=command.policy_kind,
        target_region_id=resolution.target_region_id,
        action_id=command.operation_action_id,
        amount=command.operation_amount,
        fingerprint=command.operation_fingerprint,
        schema_version=(
            command.assistance_schema_version or LOCAL_OPERATION_SCHEMA_VERSION
        ),
        code=LocalCooperationErrorCode.INVALID_COMMAND,
    )
    formal_v3 = command.assistance_schema_version == LOCAL_ASSISTANCE_SCHEMA_VERSION
    identity: dict[str, JSONValue] = {
        "command_id": command.command_id,
        "holder_id": resolution.holder_id,
        "initial_stance": int(command.initial_stance),
        "logical_month": command.logical_month,
        "office_id": resolution.office_id,
        "record_type": "local_cooperation_session_identity",
        "record_version": 3 if formal_v3 else 1,
        "target_region_core_id": resolution.target_region_core_id,
    }
    if formal_v3:
        identity["action_id"] = command.policy_kind
    else:
        identity["policy_kind"] = command.policy_kind
    if binding is not None:
        if formal_v3:
            identity.update(
                {
                    "operation_amount": binding.amount,
                    "operation_fingerprint": binding.fingerprint,
                }
            )
        else:
            identity.update(
                {
                    "operation_action_id": binding.action_id,
                    "operation_amount": binding.amount,
                    "operation_fingerprint": binding.fingerprint,
                    "policy_id": command.policy_kind,
                    "record_version": 2,
                }
            )
    return "local-session:" + sha256(canonical_local_json_bytes(identity)).hexdigest()


def _session_identity_from_event(event: LocalCooperationStarted) -> str:
    command = StartLocalCooperation(
        command_id=event.command_id,
        logical_month=event.logical_month,
        policy_kind=event.policy_kind,
        target_region_id=event.target_region_id,
        initial_stance=event.initial_stance,
        operation_action_id=event.operation_action_id,
        operation_amount=event.operation_amount,
        operation_fingerprint=event.operation_fingerprint,
        assistance_schema_version=event.assistance_schema_version,
    )
    resolution = LocalOfficeResolution(
        event.target_region_id,
        event.target_region_core_id,
        event.office_id,
        event.holder_id,
    )
    return _session_identity(command, resolution)


def _grant_for(
    session: LocalCooperationSession,
    *,
    command_id: str,
    issued_month: int,
) -> LocalCooperationGrant:
    binding = _bound_operation(
        policy_kind=session.policy_kind,
        target_region_id=session.target_region_id,
        action_id=session.operation_action_id,
        amount=session.operation_amount,
        fingerprint=session.operation_fingerprint,
        schema_version=session.schema_version,
        code=LocalCooperationErrorCode.INVALID_EVENT,
    )
    ttl_months, max_uses, cost_multiplier, modifier_channel = _grant_terms(
        session.policy_kind,
        schema_version=session.schema_version,
    )
    provenance_digest = local_ledger_digest(session.events)
    identity: dict[str, JSONValue] = {
        "command_id": command_id,
        "holder_id": session.holder_id,
        "issued_month": issued_month,
        "office_id": session.office_id,
        "provenance_digest": provenance_digest,
        "record_type": "local_cooperation_grant_identity",
        "record_version": session.schema_version,
        "session_id": session.session_id,
        "target_region_core_id": session.target_region_core_id,
    }
    if session.schema_version == LOCAL_ASSISTANCE_SCHEMA_VERSION:
        identity.update(
            {
                "action_id": session.policy_kind,
                "modifier_channel": modifier_channel,
                "modifier_value": cost_multiplier,
                "operation_amount": binding.amount if binding is not None else None,
                "operation_fingerprint": (
                    binding.fingerprint if binding is not None else None
                ),
            }
        )
    else:
        identity["policy_kind"] = session.policy_kind
    if binding is not None and session.schema_version != LOCAL_ASSISTANCE_SCHEMA_VERSION:
        identity.update(
            {
                "operation_action_id": binding.action_id,
                "operation_amount": binding.amount,
                "operation_fingerprint": binding.fingerprint,
                "policy_id": session.policy_kind,
                "record_version": 2,
            }
        )
    grant_id = "local-grant:" + sha256(canonical_local_json_bytes(identity)).hexdigest()
    return LocalCooperationGrant(
        schema_version=session.schema_version,
        grant_id=grant_id,
        session_id=session.session_id,
        policy_kind=session.policy_kind,
        target_region_core_id=session.target_region_core_id,
        office_id=session.office_id,
        holder_id=session.holder_id,
        issued_month=issued_month,
        expires_month=issued_month + ttl_months,
        uses_remaining=max_uses,
        cost_multiplier=cost_multiplier,
        provenance_digest=provenance_digest,
        policy_id=(
            session.policy_kind
            if binding is not None
            and session.schema_version == LOCAL_OPERATION_SCHEMA_VERSION
            else None
        ),
        operation_action_id=binding.action_id if binding is not None else None,
        operation_amount=binding.amount if binding is not None else None,
        operation_fingerprint=binding.fingerprint if binding is not None else None,
        action_id=(
            session.policy_kind
            if session.schema_version == LOCAL_ASSISTANCE_SCHEMA_VERSION
            else None
        ),
        modifier_channel=(
            modifier_channel
            if session.schema_version == LOCAL_ASSISTANCE_SCHEMA_VERSION
            else None
        ),
        modifier_value=(
            cost_multiplier
            if session.schema_version == LOCAL_ASSISTANCE_SCHEMA_VERSION
            else None
        ),
    )


def _stance_after(
    stance: Stance, hardened: bool, outcome: JudgmentOutcome
) -> tuple[Stance, bool]:
    if outcome is JudgmentOutcome.UNMOVED:
        return stance, hardened
    if outcome is JudgmentOutcome.SWAYED:
        if hardened:
            return stance, hardened
        return Stance(min(int(Stance.STRONGLY_SUPPORT), int(stance) + 1)), hardened
    return Stance(max(int(Stance.STRONGLY_OPPOSE), int(stance) - 1)), True


def _llm_argument_outcome(
    argument_code: str,
    *,
    code: LocalCooperationErrorCode,
) -> JudgmentOutcome:
    """Validate and decode ``llm_<outcome>_<registered-local-concern>``."""

    for outcome in JudgmentOutcome:
        prefix = f"llm_{outcome.value}_"
        if argument_code.startswith(prefix):
            concern_code = argument_code[len(prefix) :]
            if concern_code not in LOCAL_CONCERN_CODES:
                _reject(code, "local judgment concern is not registered")
            return outcome
    _reject(code, "local judgment argument code has an invalid outcome prefix")


def _validate_event_base(
    event: LocalCooperationEvent,
    *,
    expected_sequence: int,
    session: LocalCooperationSession | None,
) -> None:
    code = LocalCooperationErrorCode.INVALID_EVENT
    if not isinstance(
        event,
        (
            LocalCooperationStarted,
            LocalArgumentApplied,
            LocalCooperationEndorsed,
            LocalCooperationRefused,
        ),
    ):
        _reject(code, f"unsupported local event {type(event).__name__}")
    _require_int(event.sequence, label="event sequence", code=code)
    _require_text(event.session_id, label="event session_id", code=code)
    _require_text(event.command_id, label="event command_id", code=code)
    _require_int(event.logical_month, label="event logical_month", code=code)
    if event.sequence != expected_sequence:
        _reject(code, "local event sequence is not contiguous")
    if session is not None:
        if event.session_id != session.session_id:
            _reject(code, "local event session does not match the ledger")
        if event.command_id in session.processed_command_ids:
            _reject(code, "local event reuses a processed command ID")
        if event.logical_month < session.last_logical_month:
            _reject(code, "local event month moves backwards")


def _advance(
    session: LocalCooperationSession,
    event: LocalCooperationEvent,
    **changes: object,
) -> LocalCooperationSession:
    return replace(
        session,
        events=(*session.events, event),
        processed_command_ids=(*session.processed_command_ids, event.command_id),
        last_logical_month=event.logical_month,
        **changes,
    )


def _validate_started(event: LocalCooperationStarted) -> LocalCooperationSession:
    code = LocalCooperationErrorCode.INVALID_EVENT
    action_key = _require_text(event.policy_kind, label="event action key", code=code)
    if event.assistance_schema_version == LOCAL_ASSISTANCE_SCHEMA_VERSION:
        _formal_assistance_spec(action_key)
    else:
        _spec(action_key)
    canonical = canonical_region_id(
        _require_text(event.target_region_id, label="event target_region_id", code=code)
    )
    if canonical != event.target_region_id:
        _reject(code, "start event target region is not canonical")
    if REGION_TO_CIVIL_OFFICE.get(canonical) != event.office_id:
        _reject(code, "start event office does not match the regional civil office")
    try:
        core_id = to_core_region_id(canonical)
    except ValueError:
        _reject(code, "start event region has no stable core identifier")
    if core_id != event.target_region_core_id:
        _reject(code, "start event region core ID is inconsistent")
    _require_text(event.office_id, label="event office_id", code=code)
    _require_text(event.holder_id, label="event holder_id", code=code)
    if type(event.initial_stance) is not Stance:
        _reject(code, "start event initial stance is invalid")
    binding = _bound_operation(
        policy_kind=event.policy_kind,
        target_region_id=event.target_region_id,
        action_id=event.operation_action_id,
        amount=event.operation_amount,
        fingerprint=event.operation_fingerprint,
        schema_version=(
            event.assistance_schema_version or LOCAL_OPERATION_SCHEMA_VERSION
        ),
        code=code,
    )
    if event.assistance_schema_version == LOCAL_ASSISTANCE_SCHEMA_VERSION and binding is None:
        _reject(code, "V3 local assistance requires an operation binding")
    if event.session_id != _session_identity_from_event(event):
        _reject(code, "start event session ID is not the server-derived ID")
    return LocalCooperationSession(
        schema_version=(
            LOCAL_ASSISTANCE_SCHEMA_VERSION
            if event.assistance_schema_version == LOCAL_ASSISTANCE_SCHEMA_VERSION
            else LOCAL_OPERATION_SCHEMA_VERSION
            if binding is not None
            else LOCAL_SCHEMA_VERSION
        ),
        session_id=event.session_id,
        policy_kind=event.policy_kind,
        target_region_id=event.target_region_id,
        target_region_core_id=event.target_region_core_id,
        office_id=event.office_id,
        holder_id=event.holder_id,
        phase=LocalCooperationPhase.PENDING,
        stance=event.initial_stance,
        talks_used=0,
        hardened=False,
        events=(event,),
        processed_command_ids=(event.command_id,),
        last_logical_month=event.logical_month,
        operation_action_id=binding.action_id if binding is not None else None,
        operation_amount=binding.amount if binding is not None else None,
        operation_fingerprint=binding.fingerprint if binding is not None else None,
    )


def _evolve_local(
    session: LocalCooperationSession, event: LocalCooperationEvent
) -> LocalCooperationSession:
    _validate_event_base(event, expected_sequence=len(session.events), session=session)
    code = LocalCooperationErrorCode.INVALID_EVENT
    if isinstance(event, LocalArgumentApplied):
        if session.phase not in {
            LocalCooperationPhase.PENDING,
            LocalCooperationPhase.CONSULTING,
        }:
            _reject(code, "argument event is not valid in the current phase")
        if session.talks_used >= _talk_budget(session):
            _reject(code, "argument event exceeds the talk budget")
        argument_code = _require_text(
            event.argument_code,
            label="event argument_code",
            code=code,
        )
        expected_outcome = ARGUMENT_OUTCOMES.get(argument_code)
        if expected_outcome is None:
            expected_outcome = _llm_argument_outcome(argument_code, code=code)
        if event.outcome is not expected_outcome:
            _reject(code, "argument event outcome does not match its code")
        after, hardened_after = _stance_after(
            session.stance, session.hardened, expected_outcome
        )
        if (
            event.office_id != session.office_id
            or event.holder_id != session.holder_id
            or event.stance_before is not session.stance
            or event.stance_after is not after
            or event.talks_used_before != session.talks_used
            or event.talks_used_after != session.talks_used + 1
            or event.hardened_before is not session.hardened
            or event.hardened_after is not hardened_after
        ):
            _reject(code, "argument event does not follow the prior local state")
        return _advance(
            session,
            event,
            phase=LocalCooperationPhase.CONSULTING,
            stance=after,
            talks_used=session.talks_used + 1,
            hardened=hardened_after,
        )

    if isinstance(event, LocalCooperationEndorsed):
        if session.phase is not LocalCooperationPhase.CONSULTING:
            _reject(code, "endorsement event requires a consulting session")
        if session.stance < Stance.SUPPORT:
            _reject(code, "endorsement event requires a supporting stance")
        expected = _grant_for(
            session,
            command_id=event.command_id,
            issued_month=event.logical_month,
        )
        if (
            event.office_id != session.office_id
            or event.holder_id != session.holder_id
            or event.grant != expected
        ):
            _reject(code, "endorsement event or grant provenance is inconsistent")
        return _advance(
            session,
            event,
            phase=LocalCooperationPhase.ENDORSED,
            grant=event.grant,
        )

    if isinstance(event, LocalCooperationRefused):
        if event.office_id != session.office_id or event.holder_id != session.holder_id:
            _reject(code, "refusal event holder does not match the local session")
        if event.reason_code == "stance_below_support":
            if (
                session.phase is not LocalCooperationPhase.CONSULTING
                or session.stance >= Stance.SUPPORT
            ):
                _reject(code, "stance refusal does not follow the prior local state")
        elif event.reason_code == "abandoned_by_player":
            if session.phase not in {
                LocalCooperationPhase.PENDING,
                LocalCooperationPhase.CONSULTING,
            }:
                _reject(code, "abandonment event is not valid in the current phase")
        elif event.reason_code == "stale_holder_recovery":
            if session.phase not in {
                LocalCooperationPhase.PENDING,
                LocalCooperationPhase.CONSULTING,
            }:
                _reject(code, "stale-holder recovery is not valid in the current phase")
        elif event.reason_code == "operation_executed_without_assistance":
            if session.phase not in {
                LocalCooperationPhase.PENDING,
                LocalCooperationPhase.CONSULTING,
            }:
                _reject(code, "execution archival is not valid in the current phase")
        else:
            _reject(code, "unknown local refusal reason")
        return _advance(
            session,
            event,
            phase=LocalCooperationPhase.REFUSED,
            grant=None,
        )

    _reject(code, f"unexpected local event {type(event).__name__}")


def rebuild_local_cooperation(
    events: Sequence[LocalCooperationEvent],
) -> LocalCooperationSession:
    """Rebuild one session from its independent typed local event stream."""

    if not events:
        _reject(LocalCooperationErrorCode.INVALID_LEDGER, "local event ledger is empty")
    first = events[0]
    _validate_event_base(first, expected_sequence=0, session=None)
    if not isinstance(first, LocalCooperationStarted):
        _reject(
            LocalCooperationErrorCode.INVALID_EVENT,
            "local event ledger must start with LocalCooperationStarted",
        )
    session = _validate_started(first)
    for event in events[1:]:
        if isinstance(event, LocalCooperationStarted):
            _reject(LocalCooperationErrorCode.INVALID_EVENT, "local session starts twice")
        session = _evolve_local(session, event)
    return session


def _validate_command_base(
    session: LocalCooperationSession, command: LocalCooperationCommand
) -> None:
    code = LocalCooperationErrorCode.INVALID_COMMAND
    _require_text(command.command_id, label="command_id", code=code)
    _require_int(command.logical_month, label="logical_month", code=code)
    if isinstance(command, StartLocalCooperation):
        _reject(LocalCooperationErrorCode.INVALID_PHASE, "a local session is already active")
    _require_text(command.session_id, label="session_id", code=code)
    _require_text(command.expected_holder_id, label="expected_holder_id", code=code)
    if command.session_id != session.session_id:
        _reject(LocalCooperationErrorCode.SESSION_MISMATCH, "local session ID mismatch")
    if command.command_id in session.processed_command_ids:
        _reject(
            LocalCooperationErrorCode.DUPLICATE_COMMAND_ID,
            "local command ID was already processed",
        )
    if command.logical_month < session.last_logical_month:
        _reject(
            LocalCooperationErrorCode.NON_MONOTONIC_MONTH,
            "local command month moves backwards",
        )
    if command.expected_holder_id != session.holder_id:
        _reject(LocalCooperationErrorCode.STALE_HOLDER, "command names a stale local holder")


def _require_current_holder(
    world: Mapping[str, object], session: LocalCooperationSession
) -> None:
    try:
        current = resolve_local_official(world, session.target_region_id)
    except LocalCooperationRejected as exc:
        _reject(
            LocalCooperationErrorCode.STALE_HOLDER,
            f"local holder is no longer authoritative: {exc.code.value}",
        )
    if current.office_id != session.office_id or current.holder_id != session.holder_id:
        _reject(LocalCooperationErrorCode.STALE_HOLDER, "local office holder changed")


def _has_current_holder(
    world: Mapping[str, object], session: LocalCooperationSession
) -> bool:
    try:
        current = resolve_local_official(world, session.target_region_id)
    except LocalCooperationRejected:
        return False
    return current.office_id == session.office_id and current.holder_id == session.holder_id


def handle_local_cooperation(
    world: Mapping[str, object],
    session: LocalCooperationSession | None,
    command: LocalCooperationCommand,
) -> tuple[LocalCooperationSession, tuple[LocalCooperationEvent, ...]]:
    """Handle one local command without mutating ``world`` or prior state."""

    if session is None:
        if not isinstance(command, StartLocalCooperation):
            _reject(LocalCooperationErrorCode.INVALID_PHASE, "no local session is active")
        code = LocalCooperationErrorCode.INVALID_COMMAND
        _require_text(command.command_id, label="command_id", code=code)
        _require_int(command.logical_month, label="logical_month", code=code)
        action_key = _require_text(command.policy_kind, label="action key", code=code)
        if command.assistance_schema_version == LOCAL_ASSISTANCE_SCHEMA_VERSION:
            _formal_assistance_spec(action_key)
        else:
            _spec(action_key)
        if type(command.initial_stance) is not Stance:
            _reject(code, "initial_stance must be a Stance")
        resolution = resolve_local_official(world, command.target_region_id)
        binding = _bound_operation(
            policy_kind=command.policy_kind,
            target_region_id=resolution.target_region_id,
            action_id=command.operation_action_id,
            amount=command.operation_amount,
            fingerprint=command.operation_fingerprint,
            schema_version=(
                command.assistance_schema_version or LOCAL_OPERATION_SCHEMA_VERSION
            ),
            code=code,
        )
        if command.assistance_schema_version == LOCAL_ASSISTANCE_SCHEMA_VERSION and binding is None:
            _reject(code, "V3 local assistance requires an operation binding")
        session_id = _session_identity(command, resolution)
        event = LocalCooperationStarted(
            sequence=0,
            session_id=session_id,
            command_id=command.command_id,
            logical_month=command.logical_month,
            policy_kind=command.policy_kind,
            target_region_id=resolution.target_region_id,
            target_region_core_id=resolution.target_region_core_id,
            office_id=resolution.office_id,
            holder_id=resolution.holder_id,
            initial_stance=command.initial_stance,
            operation_action_id=binding.action_id if binding is not None else None,
            operation_amount=binding.amount if binding is not None else None,
            operation_fingerprint=binding.fingerprint if binding is not None else None,
            assistance_schema_version=command.assistance_schema_version,
        )
        created = rebuild_local_cooperation((event,))
        return created, (event,)

    if rebuild_local_cooperation(session.events) != session:
        _reject(LocalCooperationErrorCode.INVALID_LEDGER, "local session state is not replayable")
    _validate_command_base(session, command)
    if session.phase in {LocalCooperationPhase.ENDORSED, LocalCooperationPhase.REFUSED}:
        _reject(LocalCooperationErrorCode.INVALID_PHASE, "local session is terminal")
    if not isinstance(
        command,
        (AbandonLocalCooperation, ArchiveLocalAssistanceAfterExecution),
    ):
        _require_current_holder(world, session)
    sequence = len(session.events)

    if isinstance(command, TalkToLocalOfficial):
        if session.phase not in {
            LocalCooperationPhase.PENDING,
            LocalCooperationPhase.CONSULTING,
        }:
            _reject(LocalCooperationErrorCode.INVALID_PHASE, "local talk is not available")
        if session.talks_used >= _talk_budget(session):
            _reject(
                LocalCooperationErrorCode.TALK_BUDGET_EXHAUSTED,
                "local talk budget is exhausted",
            )
        argument_code = _require_text(
            command.argument_code,
            label="argument_code",
            code=LocalCooperationErrorCode.INVALID_COMMAND,
        )
        outcome = ARGUMENT_OUTCOMES.get(argument_code)
        if outcome is None:
            _reject(
                LocalCooperationErrorCode.UNKNOWN_ARGUMENT,
                f"unknown local argument {argument_code!r}",
            )
        after, hardened_after = _stance_after(session.stance, session.hardened, outcome)
        event = LocalArgumentApplied(
            sequence=sequence,
            session_id=session.session_id,
            command_id=command.command_id,
            logical_month=command.logical_month,
            office_id=session.office_id,
            holder_id=session.holder_id,
            argument_code=argument_code,
            outcome=outcome,
            stance_before=session.stance,
            stance_after=after,
            talks_used_before=session.talks_used,
            talks_used_after=session.talks_used + 1,
            hardened_before=session.hardened,
            hardened_after=hardened_after,
        )
    elif isinstance(command, ApplyLocalJudgment):
        if session.phase not in {
            LocalCooperationPhase.PENDING,
            LocalCooperationPhase.CONSULTING,
        }:
            _reject(LocalCooperationErrorCode.INVALID_PHASE, "local talk is not available")
        if session.talks_used >= _talk_budget(session):
            _reject(
                LocalCooperationErrorCode.TALK_BUDGET_EXHAUSTED,
                "local talk budget is exhausted",
            )
        if type(command.outcome) is not JudgmentOutcome:
            _reject(
                LocalCooperationErrorCode.INVALID_COMMAND,
                "local judgment outcome must be a JudgmentOutcome",
            )
        concern_code = _require_text(
            command.concern_code,
            label="concern_code",
            code=LocalCooperationErrorCode.INVALID_COMMAND,
        )
        if concern_code not in LOCAL_CONCERN_CODES:
            _reject(
                LocalCooperationErrorCode.UNKNOWN_ARGUMENT,
                f"unknown local concern {concern_code!r}",
            )
        argument_code = f"llm_{command.outcome.value}_{concern_code}"
        after, hardened_after = _stance_after(
            session.stance,
            session.hardened,
            command.outcome,
        )
        event = LocalArgumentApplied(
            sequence=sequence,
            session_id=session.session_id,
            command_id=command.command_id,
            logical_month=command.logical_month,
            office_id=session.office_id,
            holder_id=session.holder_id,
            argument_code=argument_code,
            outcome=command.outcome,
            stance_before=session.stance,
            stance_after=after,
            talks_used_before=session.talks_used,
            talks_used_after=session.talks_used + 1,
            hardened_before=session.hardened,
            hardened_after=hardened_after,
        )
    elif isinstance(command, RequestLocalCooperation):
        if session.phase is not LocalCooperationPhase.CONSULTING:
            _reject(
                LocalCooperationErrorCode.INVALID_PHASE,
                "local cooperation can be requested only after consultation",
            )
        if session.stance >= Stance.SUPPORT:
            grant = _grant_for(
                session,
                command_id=command.command_id,
                issued_month=command.logical_month,
            )
            event = LocalCooperationEndorsed(
                sequence=sequence,
                session_id=session.session_id,
                command_id=command.command_id,
                logical_month=command.logical_month,
                office_id=session.office_id,
                holder_id=session.holder_id,
                grant=grant,
            )
        else:
            event = LocalCooperationRefused(
                sequence=sequence,
                session_id=session.session_id,
                command_id=command.command_id,
                logical_month=command.logical_month,
                office_id=session.office_id,
                holder_id=session.holder_id,
                reason_code="stance_below_support",
            )
    elif isinstance(command, ArchiveLocalAssistanceAfterExecution):
        fingerprint = _require_text(
            command.operation_fingerprint,
            label="operation_fingerprint",
            code=LocalCooperationErrorCode.INVALID_COMMAND,
        )
        if session.operation_fingerprint != fingerprint:
            _reject(
                LocalCooperationErrorCode.SESSION_MISMATCH,
                "local session is bound to another operation",
            )
        event = LocalCooperationRefused(
            sequence=sequence,
            session_id=session.session_id,
            command_id=command.command_id,
            logical_month=command.logical_month,
            office_id=session.office_id,
            holder_id=session.holder_id,
            reason_code="operation_executed_without_assistance",
        )
    elif isinstance(command, AbandonLocalCooperation):
        event = LocalCooperationRefused(
            sequence=sequence,
            session_id=session.session_id,
            command_id=command.command_id,
            logical_month=command.logical_month,
            office_id=session.office_id,
            holder_id=session.holder_id,
            reason_code=(
                "abandoned_by_player"
                if _has_current_holder(world, session)
                else "stale_holder_recovery"
            ),
        )
    else:  # pragma: no cover - the union and earlier start branch are exhaustive
        _reject(LocalCooperationErrorCode.INVALID_COMMAND, "unsupported local command")

    evolved = _evolve_local(session, event)
    return evolved, (event,)


def start_local_cooperation(
    world: Mapping[str, object], command: StartLocalCooperation
) -> tuple[LocalCooperationSession, tuple[LocalCooperationEvent, ...]]:
    return handle_local_cooperation(world, None, command)


def export_local_cooperation(session: LocalCooperationSession) -> dict[str, JSONValue]:
    if rebuild_local_cooperation(session.events) != session:
        _reject(LocalCooperationErrorCode.INVALID_LEDGER, "cannot export unreplayable state")
    events = [local_event_to_record(event) for event in session.events]
    state = local_session_to_record(session)
    return {
        "event_digest": _records_digest(events),
        "events": events,
        "record_type": "local_cooperation_bundle",
        "record_version": session.schema_version,
        "state": state,
        "state_digest": sha256(canonical_local_json_bytes(state)).hexdigest(),
    }


def _exact_keys(record: Mapping[str, object], expected: set[str], *, label: str) -> None:
    if set(record) != expected:
        _reject(
            LocalCooperationErrorCode.INVALID_LEDGER,
            f"{label} has unexpected fields: {sorted(set(record) ^ expected)!r}",
        )


def _record_int(record: Mapping[str, object], key: str) -> int:
    return _require_int(
        record.get(key),
        label=key,
        code=LocalCooperationErrorCode.INVALID_LEDGER,
    )


def _record_text(record: Mapping[str, object], key: str) -> str:
    return _require_text(
        record.get(key),
        label=key,
        code=LocalCooperationErrorCode.INVALID_LEDGER,
    )


def _record_stance(record: Mapping[str, object], key: str) -> Stance:
    value = record.get(key)
    if type(value) is not int:
        _reject(LocalCooperationErrorCode.INVALID_LEDGER, f"{key} is not an integer stance")
    try:
        return Stance(value)
    except ValueError:
        _reject(LocalCooperationErrorCode.INVALID_LEDGER, f"{key} is not a valid stance")


def _grant_from_record(record: Mapping[str, object]) -> LocalCooperationGrant:
    if record.get("record_version") == LOCAL_ASSISTANCE_SCHEMA_VERSION:
        expected_v3 = {
            "action_id",
            "expires_month",
            "grant_id",
            "holder_id",
            "issued_month",
            "modifier_channel",
            "modifier_value",
            "office_id",
            "operation_amount",
            "operation_fingerprint",
            "provenance_digest",
            "record_type",
            "record_version",
            "schema_version",
            "session_id",
            "target_region_core_id",
            "uses_remaining",
        }
        _exact_keys(record, expected_v3, label="local assistance grant record")
        if (
            record.get("record_type") != "local_assistance_grant"
            or record.get("schema_version") != LOCAL_ASSISTANCE_SCHEMA_VERSION
        ):
            _reject(
                LocalCooperationErrorCode.INVALID_LEDGER,
                "invalid local assistance grant header",
            )
        modifier_value = record.get("modifier_value")
        if type(modifier_value) is not float or not isfinite(modifier_value):
            _reject(LocalCooperationErrorCode.INVALID_LEDGER, "invalid local modifier")
        action_id = _record_text(record, "action_id")
        modifier_channel = _record_text(record, "modifier_channel")
        try:
            declared = get_local_assistance_spec(action_id)
        except ValueError as exc:
            _reject(LocalCooperationErrorCode.INVALID_LEDGER, str(exc))
        if (
            modifier_channel != declared.modifier_channel
            or modifier_value != declared.modifier_value
        ):
            _reject(
                LocalCooperationErrorCode.INVALID_LEDGER,
                "local modifier differs from action governance",
            )
        return LocalCooperationGrant(
            schema_version=LOCAL_ASSISTANCE_SCHEMA_VERSION,
            grant_id=_record_text(record, "grant_id"),
            session_id=_record_text(record, "session_id"),
            policy_kind=action_id,
            target_region_core_id=_record_text(record, "target_region_core_id"),
            office_id=_record_text(record, "office_id"),
            holder_id=_record_text(record, "holder_id"),
            issued_month=_record_int(record, "issued_month"),
            expires_month=_record_int(record, "expires_month"),
            uses_remaining=_record_int(record, "uses_remaining"),
            cost_multiplier=modifier_value,
            provenance_digest=_record_text(record, "provenance_digest"),
            operation_action_id=action_id,
            operation_amount=_record_int(record, "operation_amount"),
            operation_fingerprint=_record_text(record, "operation_fingerprint"),
            action_id=action_id,
            modifier_channel=modifier_channel,
            modifier_value=modifier_value,
        )
    expected = {
        "cost_multiplier",
        "expires_month",
        "grant_id",
        "holder_id",
        "issued_month",
        "office_id",
        "policy_kind",
        "provenance_digest",
        "record_type",
        "record_version",
        "schema_version",
        "session_id",
        "target_region_core_id",
        "uses_remaining",
    }
    record_version = record.get("record_version")
    if record_version == 2:
        expected |= {
            "operation_action_id",
            "operation_amount",
            "operation_fingerprint",
            "policy_id",
        }
    _exact_keys(record, expected, label="local grant record")
    if (
        record.get("record_type") != "local_cooperation_grant"
        or record_version not in {1, 2}
    ):
        _reject(LocalCooperationErrorCode.INVALID_LEDGER, "invalid local grant record header")
    multiplier = record.get("cost_multiplier")
    if type(multiplier) is not float or not isfinite(multiplier):
        _reject(LocalCooperationErrorCode.INVALID_LEDGER, "invalid local cost multiplier")
    return LocalCooperationGrant(
        schema_version=_record_int(record, "schema_version"),
        grant_id=_record_text(record, "grant_id"),
        session_id=_record_text(record, "session_id"),
        policy_kind=_record_text(record, "policy_kind"),
        target_region_core_id=_record_text(record, "target_region_core_id"),
        office_id=_record_text(record, "office_id"),
        holder_id=_record_text(record, "holder_id"),
        issued_month=_record_int(record, "issued_month"),
        expires_month=_record_int(record, "expires_month"),
        uses_remaining=_record_int(record, "uses_remaining"),
        cost_multiplier=multiplier,
        provenance_digest=_record_text(record, "provenance_digest"),
        policy_id=(
            _record_text(record, "policy_id") if record_version == 2 else None
        ),
        operation_action_id=(
            _record_text(record, "operation_action_id")
            if record_version == 2
            else None
        ),
        operation_amount=(
            _record_int(record, "operation_amount") if record_version == 2 else None
        ),
        operation_fingerprint=(
            _record_text(record, "operation_fingerprint")
            if record_version == 2
            else None
        ),
    )


def local_grant_from_record(record: Mapping[str, object]) -> LocalCooperationGrant:
    """Decode one strict canonical local-grant record."""

    return _grant_from_record(record)


def _event_from_record(record: Mapping[str, object]) -> LocalCooperationEvent:
    base = {
        "command_id",
        "kind",
        "logical_month",
        "record_type",
        "record_version",
        "sequence",
        "session_id",
    }
    record_version = record.get("record_version")
    if (
        record.get("record_type") != "local_cooperation_event"
        or record_version not in {1, 2, LOCAL_ASSISTANCE_SCHEMA_VERSION}
    ):
        _reject(LocalCooperationErrorCode.INVALID_LEDGER, "invalid local event record header")
    kind = record.get("kind")
    common = {
        "sequence": _record_int(record, "sequence"),
        "session_id": _record_text(record, "session_id"),
        "command_id": _record_text(record, "command_id"),
        "logical_month": _record_int(record, "logical_month"),
    }
    if kind == "local_cooperation_started":
        extra = {
            "holder_id",
            "initial_stance",
            "office_id",
            "target_region_core_id",
            "target_region_id",
        }
        if record_version == LOCAL_ASSISTANCE_SCHEMA_VERSION:
            extra |= {
                "action_id",
                "operation_amount",
                "operation_fingerprint",
            }
        else:
            extra.add("policy_kind")
        if record_version == 2:
            extra |= {
                "operation_action_id",
                "operation_amount",
                "operation_fingerprint",
                "policy_id",
            }
        _exact_keys(record, base | extra, label="local start event")
        policy_kind = _record_text(
            record,
            "action_id"
            if record_version == LOCAL_ASSISTANCE_SCHEMA_VERSION
            else "policy_kind",
        )
        if record_version == 2 and _record_text(record, "policy_id") != policy_kind:
            _reject(LocalCooperationErrorCode.INVALID_LEDGER, "local policy aliases differ")
        return LocalCooperationStarted(
            **common,
            policy_kind=policy_kind,
            target_region_id=_record_text(record, "target_region_id"),
            target_region_core_id=_record_text(record, "target_region_core_id"),
            office_id=_record_text(record, "office_id"),
            holder_id=_record_text(record, "holder_id"),
            initial_stance=_record_stance(record, "initial_stance"),
            operation_action_id=(
                policy_kind
                if record_version == LOCAL_ASSISTANCE_SCHEMA_VERSION
                else _record_text(record, "operation_action_id")
                if record_version == 2
                else None
            ),
            operation_amount=(
                _record_int(record, "operation_amount")
                if record_version in {2, LOCAL_ASSISTANCE_SCHEMA_VERSION}
                else None
            ),
            operation_fingerprint=(
                _record_text(record, "operation_fingerprint")
                if record_version in {2, LOCAL_ASSISTANCE_SCHEMA_VERSION}
                else None
            ),
            assistance_schema_version=(
                LOCAL_ASSISTANCE_SCHEMA_VERSION
                if record_version == LOCAL_ASSISTANCE_SCHEMA_VERSION
                else None
            ),
        )
    if kind == "local_argument_applied":
        if record_version != 1:
            _reject(LocalCooperationErrorCode.INVALID_LEDGER, "unsupported local argument record")
        extra = {
            "argument_code",
            "hardened_after",
            "hardened_before",
            "holder_id",
            "office_id",
            "outcome",
            "stance_after",
            "stance_before",
            "talks_used_after",
            "talks_used_before",
        }
        _exact_keys(record, base | extra, label="local argument event")
        outcome_text = _record_text(record, "outcome")
        try:
            outcome = JudgmentOutcome(outcome_text)
        except ValueError:
            _reject(LocalCooperationErrorCode.INVALID_LEDGER, "invalid local judgment outcome")
        hardened_before = record.get("hardened_before")
        hardened_after = record.get("hardened_after")
        if type(hardened_before) is not bool or type(hardened_after) is not bool:
            _reject(LocalCooperationErrorCode.INVALID_LEDGER, "invalid hardened flags")
        return LocalArgumentApplied(
            **common,
            office_id=_record_text(record, "office_id"),
            holder_id=_record_text(record, "holder_id"),
            argument_code=_record_text(record, "argument_code"),
            outcome=outcome,
            stance_before=_record_stance(record, "stance_before"),
            stance_after=_record_stance(record, "stance_after"),
            talks_used_before=_record_int(record, "talks_used_before"),
            talks_used_after=_record_int(record, "talks_used_after"),
            hardened_before=hardened_before,
            hardened_after=hardened_after,
        )
    if kind == "local_cooperation_endorsed":
        extra = {"grant", "holder_id", "office_id"}
        _exact_keys(record, base | extra, label="local endorsement event")
        grant_record = record.get("grant")
        if not isinstance(grant_record, Mapping):
            _reject(LocalCooperationErrorCode.INVALID_LEDGER, "endorsement grant is not a record")
        grant = _grant_from_record(grant_record)
        if record_version != grant.schema_version:
            _reject(LocalCooperationErrorCode.INVALID_LEDGER, "endorsement version differs from grant")
        return LocalCooperationEndorsed(
            **common,
            office_id=_record_text(record, "office_id"),
            holder_id=_record_text(record, "holder_id"),
            grant=grant,
        )
    if kind == "local_cooperation_refused":
        if record_version != 1:
            _reject(LocalCooperationErrorCode.INVALID_LEDGER, "unsupported local refusal record")
        extra = {"holder_id", "office_id", "reason_code"}
        _exact_keys(record, base | extra, label="local refusal event")
        return LocalCooperationRefused(
            **common,
            office_id=_record_text(record, "office_id"),
            holder_id=_record_text(record, "holder_id"),
            reason_code=_record_text(record, "reason_code"),
        )
    _reject(LocalCooperationErrorCode.INVALID_LEDGER, f"unknown local event kind {kind!r}")


def load_local_cooperation(
    world: Mapping[str, object], payload: Mapping[str, object]
) -> LocalCooperationSession:
    """Verify and rebuild a stored local bundle without mutating ``world``."""

    del world  # The argument makes the read-only integration boundary explicit.
    expected = {
        "event_digest",
        "events",
        "record_type",
        "record_version",
        "state",
        "state_digest",
    }
    _exact_keys(payload, expected, label="local cooperation bundle")
    if (
        payload.get("record_type") != "local_cooperation_bundle"
        or payload.get("record_version")
        not in {1, 2, LOCAL_ASSISTANCE_SCHEMA_VERSION}
    ):
        _reject(LocalCooperationErrorCode.INVALID_LEDGER, "invalid local bundle header")
    event_digest = _record_text(payload, "event_digest")
    state_digest = _record_text(payload, "state_digest")
    raw_events = payload.get("events")
    raw_state = payload.get("state")
    if type(raw_events) is not list or not isinstance(raw_state, Mapping):
        _reject(LocalCooperationErrorCode.INVALID_LEDGER, "local bundle records are malformed")
    try:
        event_records: list[JSONValue] = []
        for record in raw_events:
            if not isinstance(record, Mapping):
                _reject(LocalCooperationErrorCode.INVALID_LEDGER, "local event is not a record")
            event_records.append(dict(record))  # detach before canonical verification
        detached_state: dict[str, JSONValue] = dict(raw_state)
        calculated_events = _records_digest(event_records)
        calculated_state = sha256(canonical_local_json_bytes(detached_state)).hexdigest()
    except (TypeError, ValueError) as exc:
        _reject(LocalCooperationErrorCode.INVALID_LEDGER, f"non-canonical local bundle: {exc}")
    if event_digest != calculated_events:
        _reject(LocalCooperationErrorCode.INVALID_LEDGER, "local event digest mismatch")
    if state_digest != calculated_state:
        _reject(LocalCooperationErrorCode.INVALID_LEDGER, "local state digest mismatch")
    events = tuple(_event_from_record(record) for record in raw_events)
    rebuilt = rebuild_local_cooperation(events)
    if payload.get("record_version") != rebuilt.schema_version:
        _reject(LocalCooperationErrorCode.INVALID_LEDGER, "local bundle version differs from replay")
    if local_session_to_record(rebuilt) != detached_state:
        _reject(LocalCooperationErrorCode.INVALID_LEDGER, "stored local state does not match replay")
    return rebuilt


def _grant_shape_is_valid(grant: LocalCooperationGrant) -> bool:
    try:
        ttl_months, max_uses, cost_multiplier, modifier_channel = _grant_terms(
            grant.policy_kind,
            schema_version=grant.schema_version,
        )
    except LocalCooperationRejected:
        return False
    common_valid = (
        grant.schema_version
        in {
            LOCAL_SCHEMA_VERSION,
            LOCAL_OPERATION_SCHEMA_VERSION,
            LOCAL_ASSISTANCE_SCHEMA_VERSION,
        }
        and type(grant.grant_id) is str
        and grant.grant_id.startswith("local-grant:")
        and len(grant.grant_id) == len("local-grant:") + 64
        and type(grant.session_id) is str
        and bool(grant.session_id)
        and type(grant.target_region_core_id) is str
        and type(grant.office_id) is str
        and type(grant.holder_id) is str
        and type(grant.issued_month) is int
        and type(grant.expires_month) is int
        and grant.expires_month == grant.issued_month + ttl_months
        and type(grant.uses_remaining) is int
        and 0 <= grant.uses_remaining <= max_uses
        and type(grant.cost_multiplier) is float
        and grant.cost_multiplier == cost_multiplier
        and type(grant.provenance_digest) is str
        and len(grant.provenance_digest) == 64
    )
    if not common_valid:
        return False
    if grant.schema_version == LOCAL_SCHEMA_VERSION:
        return (
            grant.policy_id is None
            and grant.operation_action_id is None
            and grant.operation_amount is None
            and grant.operation_fingerprint is None
            and grant.action_id is None
            and grant.modifier_channel is None
            and grant.modifier_value is None
        )
    if grant.schema_version == LOCAL_ASSISTANCE_SCHEMA_VERSION:
        if (
            grant.policy_id is not None
            or grant.action_id != grant.policy_kind
            or grant.operation_action_id != grant.action_id
            or grant.modifier_channel != modifier_channel
            or grant.modifier_value != cost_multiplier
        ):
            return False
        try:
            target_region_id = from_core_region_id(grant.target_region_core_id)
            binding = bind_operation(
                action_id=grant.action_id,
                region=target_region_id,
                amount=grant.operation_amount,  # type: ignore[arg-type]
            )
        except (TypeError, ValueError):
            return False
        return grant.operation_fingerprint == binding.fingerprint
    if grant.policy_id != grant.policy_kind:
        return False
    if any(
        value is not None
        for value in (grant.action_id, grant.modifier_channel, grant.modifier_value)
    ):
        return False
    try:
        target_region_id = from_core_region_id(grant.target_region_core_id)
        binding = bind_operation(
            action_id=grant.operation_action_id,  # type: ignore[arg-type]
            region=target_region_id,
            amount=grant.operation_amount,  # type: ignore[arg-type]
        )
    except (TypeError, ValueError):
        return False
    return grant.operation_fingerprint == binding.fingerprint


def is_local_cooperation_grant_valid(
    world: Mapping[str, object],
    grant: LocalCooperationGrant,
    *,
    policy_kind: str,
    target_region_id: str,
    current_month: int,
    operation_fingerprint: str | None = None,
) -> bool:
    """Check the holder-bound, region-bound, one-use local discount grant."""

    if not _grant_shape_is_valid(grant) or type(current_month) is not int:
        return False
    if grant.policy_kind != policy_kind or grant.uses_remaining <= 0:
        return False
    if (
        operation_fingerprint is not None
        and grant.schema_version
        not in {LOCAL_OPERATION_SCHEMA_VERSION, LOCAL_ASSISTANCE_SCHEMA_VERSION}
    ):
        return False
    if (
        grant.schema_version
        in {LOCAL_OPERATION_SCHEMA_VERSION, LOCAL_ASSISTANCE_SCHEMA_VERSION}
        and operation_fingerprint != grant.operation_fingerprint
    ):
        return False
    if not (grant.issued_month <= current_month < grant.expires_month):
        return False
    try:
        resolution = resolve_local_official(world, target_region_id)
    except LocalCooperationRejected:
        return False
    return (
        resolution.target_region_core_id == grant.target_region_core_id
        and resolution.office_id == grant.office_id
        and resolution.holder_id == grant.holder_id
    )


def local_cost_multiplier(
    world: Mapping[str, object],
    grant: LocalCooperationGrant | None,
    *,
    policy_kind: str,
    target_region_id: str,
    current_month: int,
    operation_fingerprint: str | None = None,
) -> float:
    """Return only an implementation-cost modifier; never policy authority."""

    if grant is None:
        return 1.0
    if is_local_cooperation_grant_valid(
        world,
        grant,
        policy_kind=policy_kind,
        target_region_id=target_region_id,
        current_month=current_month,
        operation_fingerprint=operation_fingerprint,
    ):
        return grant.cost_multiplier
    return 1.0


def consume_local_cooperation_grant(
    world: Mapping[str, object],
    grant: LocalCooperationGrant,
    *,
    policy_kind: str,
    target_region_id: str,
    current_month: int,
    operation_fingerprint: str | None = None,
) -> LocalCooperationGrant:
    """Return a consumed copy; callers persist it only with a successful action."""

    if not is_local_cooperation_grant_valid(
        world,
        grant,
        policy_kind=policy_kind,
        target_region_id=target_region_id,
        current_month=current_month,
        operation_fingerprint=operation_fingerprint,
    ):
        _reject(LocalCooperationErrorCode.INVALID_GRANT, "local grant is not valid")
    return replace(grant, uses_remaining=grant.uses_remaining - 1)


@dataclass(frozen=True, slots=True)
class _StoredLocalGrant:
    grant: LocalCooperationGrant
    record: dict[str, JSONValue]
    container_kind: str
    locator: str | int


def _stored_local_grants(world: Mapping[str, object]) -> tuple[_StoredLocalGrant, ...]:
    raw = world.get("local_cooperation_grants")
    entries: list[tuple[str | int, object]] = []
    container_kind = ""
    if isinstance(raw, Mapping):
        container_kind = "mapping"
        entries = [(str(key), raw[key]) for key in sorted(raw, key=str)]
    elif isinstance(raw, (list, tuple)):
        container_kind = "sequence"
        entries = list(enumerate(raw))
    else:
        return ()

    stored: list[_StoredLocalGrant] = []
    for locator, value in entries:
        try:
            if isinstance(value, LocalCooperationGrant):
                grant = value
                record = local_grant_to_record(value)
            elif isinstance(value, Mapping):
                grant = _grant_from_record(value)
                record = local_grant_to_record(grant)
            else:
                continue
        except LocalCooperationRejected:
            continue
        if container_kind == "mapping" and str(locator) != grant.grant_id:
            continue
        stored.append(_StoredLocalGrant(grant, record, container_kind, locator))
    return tuple(stored)


def _history_bundles(world: Mapping[str, object]) -> tuple[Mapping[str, object], ...]:
    raw = world.get("local_cooperation_history")
    values: Sequence[object]
    if isinstance(raw, Mapping):
        values = tuple(raw[key] for key in sorted(raw, key=str))
    elif isinstance(raw, (list, tuple)):
        values = raw
    else:
        return ()
    return tuple(value for value in values if isinstance(value, Mapping))


def _has_grant_provenance(
    world: Mapping[str, object], grant: LocalCooperationGrant
) -> bool:
    for bundle in _history_bundles(world):
        try:
            session = load_local_cooperation(world, bundle)
        except LocalCooperationRejected:
            continue
        if (
            session.phase is LocalCooperationPhase.ENDORSED
            and session.session_id == grant.session_id
            and session.grant == grant
            and grant.provenance_digest == local_ledger_digest(session.events[:-1])
        ):
            return True
    return False


def _grant_already_consumed(world: Mapping[str, object], grant_id: str) -> bool:
    ledger = world.get("grant_consumption_ledger")
    if not isinstance(ledger, (list, tuple)):
        return False
    return any(
        isinstance(entry, Mapping) and entry.get("grant_id") == grant_id
        for entry in ledger
    )


def select_valid_local_grant(
    world: Mapping[str, object],
    *,
    policy_kind: str,
    target_region_core_id: str,
    current_month: int,
    operation_fingerprint: str | None = None,
) -> dict[str, JSONValue] | None:
    """Server-side selection of the oldest valid local discount grant.

    A stored record is selectable only when its signed-by-digest history bundle
    independently rebuilds to the same issued grant, the current seat still has
    the same active Ming holder, and TTL/use constraints remain satisfied.
    """

    try:
        target_region_id = from_core_region_id(target_region_core_id)
    except ValueError:
        return None
    candidates: list[_StoredLocalGrant] = []
    for stored in _stored_local_grants(world):
        grant = stored.grant
        if grant.target_region_core_id != target_region_core_id:
            continue
        if _grant_already_consumed(world, grant.grant_id):
            continue
        if not is_local_cooperation_grant_valid(
            world,
            grant,
            policy_kind=policy_kind,
            target_region_id=target_region_id,
            current_month=current_month,
            operation_fingerprint=operation_fingerprint,
        ):
            continue
        if not _has_grant_provenance(world, grant):
            continue
        candidates.append(stored)
    if not candidates:
        return None
    selected = min(candidates, key=lambda item: (item.grant.issued_month, item.grant.grant_id))
    return dict(selected.record)


def select_valid_local_assistance_grant(
    world: Mapping[str, object],
    *,
    action_id: str,
    target_region_core_id: str,
    current_month: int,
    operation_fingerprint: str,
) -> dict[str, JSONValue] | None:
    """Select formal V3 assistance or normalize one frozen exact V2 grant."""

    selected = select_valid_local_grant(
        world,
        policy_kind=action_id,
        target_region_core_id=target_region_core_id,
        current_month=current_month,
        operation_fingerprint=operation_fingerprint,
    )
    if selected is None:
        return None
    if selected.get("record_version") == LOCAL_ASSISTANCE_SCHEMA_VERSION:
        if selected.get("action_id") != action_id:
            return None
        return selected
    if (
        selected.get("record_version") != LOCAL_OPERATION_SCHEMA_VERSION
        or selected.get("operation_action_id") != action_id
    ):
        return None
    # Narrow read adapter for frozen R2/V2 grants.  The stored record remains
    # byte-for-byte V2; new callers receive action-level modifier spellings.
    normalized = dict(selected)
    normalized.update(
        {
            "action_id": action_id,
            "modifier_channel": "implementation_cost_multiplier",
            "modifier_value": selected["cost_multiplier"],
        }
    )
    return normalized


def _find_stored_local_grant(
    world: Mapping[str, object], grant_id: str
) -> _StoredLocalGrant | None:
    for stored in _stored_local_grants(world):
        if stored.grant.grant_id == grant_id:
            return stored
    return None


def consume_local_grant(
    world: dict[str, object],
    *,
    grant_id: str,
    transaction_id: str,
    current_month: int,
    operation_fingerprint: str | None = None,
) -> dict[str, JSONValue]:
    """Consume a selected local grant exactly once and append the shared ledger.

    Retrying the same ``transaction_id`` for the same grant is idempotent and
    returns the existing consumption record.  A different transaction cannot
    consume an already-used one-use grant.
    """

    code = LocalCooperationErrorCode.INVALID_GRANT
    _require_text(grant_id, label="grant_id", code=code)
    _require_text(transaction_id, label="transaction_id", code=code)
    _require_int(current_month, label="current_month", code=code)

    existing_ledger = world.get("grant_consumption_ledger")
    if existing_ledger is not None and not isinstance(existing_ledger, list):
        _reject(code, "grant_consumption_ledger must be a list")
    ledger: list[object] = existing_ledger if isinstance(existing_ledger, list) else []
    transaction_entries = [
        entry
        for entry in ledger
        if isinstance(entry, Mapping) and entry.get("transaction_id") == transaction_id
    ]
    central_entries = [
        entry
        for entry in transaction_entries
        if entry.get("grant_type") == "central_authorization"
    ]
    local_entries = [
        entry
        for entry in transaction_entries
        if entry.get("grant_type") in {"local_cooperation", "local_assistance"}
    ]
    unknown_entries = [
        entry
        for entry in transaction_entries
        if entry.get("grant_type")
        not in {"central_authorization", "local_cooperation", "local_assistance"}
    ]
    if len(central_entries) > 1 or len(local_entries) > 1 or unknown_entries:
        _reject(code, "transaction consumption ledger is ambiguous")
    if local_entries:
        existing = local_entries[0]
        if existing.get("grant_id") != grant_id:
            _reject(code, "transaction ID is already bound to another local grant")
        if (
            existing.get("record_version")
            in {LOCAL_OPERATION_SCHEMA_VERSION, LOCAL_ASSISTANCE_SCHEMA_VERSION}
            and existing.get("operation_fingerprint") != operation_fingerprint
        ):
            _reject(code, "transaction ID is bound to another operation")
        return dict(existing)  # exact local retry: no second mutation
    if _grant_already_consumed(world, grant_id):
        _reject(code, "local grant was already consumed")

    stored = _find_stored_local_grant(world, grant_id)
    if stored is None:
        _reject(code, "unknown local grant")
    grant = stored.grant
    try:
        target_region_id = from_core_region_id(grant.target_region_core_id)
    except ValueError:
        _reject(code, "local grant has an unknown target region")
    selected = select_valid_local_grant(
        world,
        policy_kind=grant.policy_kind,
        target_region_core_id=grant.target_region_core_id,
        current_month=current_month,
        operation_fingerprint=operation_fingerprint,
    )
    if selected is None or selected.get("grant_id") != grant_id:
        _reject(code, "local grant is not the server-selected valid grant")
    consumed = consume_local_cooperation_grant(
        world,
        grant,
        policy_kind=grant.policy_kind,
        target_region_id=target_region_id,
        current_month=current_month,
        operation_fingerprint=operation_fingerprint,
    )
    consumed_record = local_grant_to_record(consumed)
    if grant.schema_version == LOCAL_ASSISTANCE_SCHEMA_VERSION:
        consumption: dict[str, JSONValue] = {
            "action_id": grant.action_id,
            "grant_id": grant.grant_id,
            "grant_type": "local_assistance",
            "holder_id": grant.holder_id,
            "modifier_channel": grant.modifier_channel,
            "modifier_value": grant.modifier_value,
            "month": current_month,
            "office_id": grant.office_id,
            "operation_fingerprint": grant.operation_fingerprint,
            "record_type": "grant_consumption",
            "record_version": LOCAL_ASSISTANCE_SCHEMA_VERSION,
            "session_id": grant.session_id,
            "target_region_core_id": grant.target_region_core_id,
            "transaction_id": transaction_id,
            "uses_after": consumed.uses_remaining,
            "uses_before": grant.uses_remaining,
        }
    else:
        consumption = {
            "grant_id": grant.grant_id,
            "grant_type": "local_cooperation",
            "holder_id": grant.holder_id,
            "month": current_month,
            "office_id": grant.office_id,
            "policy_kind": grant.policy_kind,
            "record_type": "grant_consumption",
            "record_version": 1,
            "session_id": grant.session_id,
            "target_region_core_id": grant.target_region_core_id,
            "transaction_id": transaction_id,
            "uses_after": consumed.uses_remaining,
            "uses_before": grant.uses_remaining,
        }
    if grant.schema_version == LOCAL_OPERATION_SCHEMA_VERSION:
        consumption.update(
            {
                "operation_fingerprint": grant.operation_fingerprint,
                "policy_id": grant.policy_id,
                "record_version": 2,
            }
        )

    raw_store = world.get("local_cooperation_grants")
    if stored.container_kind == "mapping":
        if not isinstance(raw_store, MutableMapping):
            _reject(code, "local grant mapping is not mutable")
        raw_store[stored.locator] = consumed_record
    else:
        if not isinstance(raw_store, list) or type(stored.locator) is not int:
            _reject(code, "local grant sequence is not mutable")
        raw_store[stored.locator] = consumed_record
    if existing_ledger is None:
        world["grant_consumption_ledger"] = ledger
    ledger.append(consumption)
    return consumption


def consume_local_assistance_grant(
    world: dict[str, object],
    *,
    grant_id: str,
    transaction_id: str,
    current_month: int,
    operation_fingerprint: str,
) -> dict[str, JSONValue]:
    """Consume formal V3 assistance or its narrow frozen V2 compatibility form."""

    stored = _find_stored_local_grant(world, grant_id)
    if stored is None or stored.grant.schema_version not in {
        LOCAL_OPERATION_SCHEMA_VERSION,
        LOCAL_ASSISTANCE_SCHEMA_VERSION,
    }:
        _reject(
            LocalCooperationErrorCode.INVALID_GRANT,
            "grant is not operation-bound local assistance",
        )
    return consume_local_grant(
        world,
        grant_id=grant_id,
        transaction_id=transaction_id,
        current_month=current_month,
        operation_fingerprint=operation_fingerprint,
    )


__all__ = [
    "ARGUMENT_OUTCOMES",
    "AbandonLocalCooperation",
    "ArchiveLocalAssistanceAfterExecution",
    "ApplyLocalJudgment",
    "JSONValue",
    "LAND_SURVEY_LOCAL_COOPERATION",
    "LOCAL_COOPERATION_SPECS",
    "LOCAL_CONCERN_CODES",
    "LOCAL_OPERATION_SCHEMA_VERSION",
    "LOCAL_ASSISTANCE_SCHEMA_VERSION",
    "LOCAL_SCHEMA_VERSION",
    "LocalArgumentApplied",
    "LocalCooperationCommand",
    "LocalCooperationEndorsed",
    "LocalCooperationErrorCode",
    "LocalCooperationEvent",
    "LocalCooperationGrant",
    "LocalCooperationPhase",
    "LocalCooperationRefused",
    "LocalCooperationRejected",
    "LocalCooperationSession",
    "LocalCooperationSpec",
    "LocalCooperationStarted",
    "LocalOfficeResolution",
    "RequestLocalCooperation",
    "StartLocalCooperation",
    "TalkToLocalOfficial",
    "canonical_local_json_bytes",
    "consume_local_cooperation_grant",
    "consume_local_assistance_grant",
    "consume_local_grant",
    "export_local_cooperation",
    "handle_local_cooperation",
    "is_local_cooperation_grant_valid",
    "load_local_cooperation",
    "local_cost_multiplier",
    "local_event_to_record",
    "local_grant_to_record",
    "local_grant_from_record",
    "local_ledger_digest",
    "local_session_digest",
    "local_session_to_record",
    "rebuild_local_cooperation",
    "resolve_local_official",
    "select_valid_local_grant",
    "select_valid_local_assistance_grant",
    "start_local_cooperation",
]
