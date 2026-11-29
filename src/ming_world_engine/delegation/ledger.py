"""Canonical event ledger for delegated-command state.

Every accepted command produces exactly one event.  Events form a SHA-256
chain over canonical UTF-8 JSON.  Callers that need truncation detection pass
the previously anchored final digest and event count to :func:`validate_ledger`
or to the replay entrypoint.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from hashlib import sha256
import json
from typing import Any

from .models import DelegationError, DelegationEvent, JSONValue


ZERO_DIGEST = "0" * 64
EVENT_SCHEMA_VERSION = 1
EVENT_TYPES: frozenset[str] = frozenset(
    {
        "MandateIssued",
        "MandateCapabilitiesUpdated",
        "FormationAssigned",
        "OperationalOrderIssued",
        "OperationalOrderReturnStarted",
        "OperationalOrderReturnAdvanced",
        "OperationalOrderClosed",
        "ObservationRecorded",
        "DelegatedIntentExecuted",
        "MandateTransferred",
        "MandateStaled",
        "MandateRevoked",
        "HandoverCompleted",
    }
)
_EVENT_FIELDS = frozenset(
    {
        "schema_version",
        "sequence",
        "command_id",
        "event_type",
        "month",
        "payload",
        "previous_digest",
        "digest",
    }
)


def canonical_json_bytes(value: Any) -> bytes:
    """Encode a finite JSON value using the kernel's canonical form."""

    try:
        encoded = json.dumps(
            value,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        )
    except (TypeError, ValueError) as exc:
        raise DelegationError("invalid_json_value", "delegation record is not finite JSON") from exc
    return encoded.encode("utf-8")


def detached_json(value: Any) -> JSONValue:
    """Return a canonical JSON round-trip with no shared mutable references."""

    return json.loads(canonical_json_bytes(value).decode("utf-8"))


def canonical_digest(value: Any) -> str:
    return sha256(canonical_json_bytes(value)).hexdigest()


def _event_core(event: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "schema_version": event["schema_version"],
        "sequence": event["sequence"],
        "command_id": event["command_id"],
        "event_type": event["event_type"],
        "month": event["month"],
        "payload": event["payload"],
        "previous_digest": event["previous_digest"],
    }


def event_digest(event: Mapping[str, Any]) -> str:
    return canonical_digest(_event_core(event))


def ledger_digest(events: Sequence[Mapping[str, Any]]) -> str:
    return canonical_digest(list(events))


def make_delegation_event(
    event_type: str,
    payload: Mapping[str, Any],
) -> DelegationEvent:
    """Freeze one domain event as typed canonical JSON before persistence."""

    if event_type not in EVENT_TYPES:
        raise DelegationError("invalid_ledger_event", f"unknown delegation event type: {event_type}")
    clean_payload = detached_json(dict(payload))
    if not isinstance(clean_payload, dict):
        raise DelegationError("invalid_ledger_event", "delegation event payload must be an object")
    return DelegationEvent(
        event_type=event_type,
        payload_json=canonical_json_bytes(clean_payload).decode("utf-8"),
    )


def delegation_event_payload(event: DelegationEvent) -> dict[str, JSONValue]:
    """Materialize a detached plain-world payload from an immutable event."""

    try:
        value = json.loads(event.payload_json)
    except (TypeError, json.JSONDecodeError) as exc:
        raise DelegationError("invalid_ledger_event", "typed event payload is not canonical JSON") from exc
    if not isinstance(value, dict) or canonical_json_bytes(value).decode("utf-8") != event.payload_json:
        raise DelegationError("invalid_ledger_event", "typed event payload is not canonical JSON")
    return value


def validate_ledger(
    events: Sequence[Mapping[str, Any]],
    *,
    expected_digest: str | None = None,
    expected_event_count: int | None = None,
) -> tuple[dict[str, JSONValue], ...]:
    """Validate event shape, order, uniqueness, hash chain, and optional anchor."""

    if isinstance(events, (str, bytes)) or not isinstance(events, Sequence):
        raise DelegationError("invalid_ledger", "delegation ledger must be a sequence")
    if expected_event_count is not None and len(events) != expected_event_count:
        raise DelegationError("ledger_truncated", "delegation ledger event count differs from anchor")

    previous = ZERO_DIGEST
    previous_month = -1
    command_ids: set[str] = set()
    validated: list[dict[str, JSONValue]] = []
    for index, raw in enumerate(events, start=1):
        if not isinstance(raw, Mapping):
            raise DelegationError("invalid_ledger_event", "delegation ledger event must be an object")
        if set(raw) != _EVENT_FIELDS:
            raise DelegationError("invalid_ledger_event", "delegation ledger event fields are invalid")
        event = detached_json(dict(raw))
        if not isinstance(event, dict):
            raise DelegationError("invalid_ledger_event", "delegation ledger event must be an object")
        if event["schema_version"] != EVENT_SCHEMA_VERSION:
            raise DelegationError("invalid_ledger_event", "delegation event schema version is invalid")
        if isinstance(event["sequence"], bool) or event["sequence"] != index:
            raise DelegationError("ledger_reordered", "delegation event sequence is not contiguous")
        command_id = event["command_id"]
        if not isinstance(command_id, str) or not command_id.strip():
            raise DelegationError("invalid_command_id", "delegation command id must be non-empty")
        if command_id in command_ids:
            raise DelegationError("duplicate_command_id", "delegation command id was already accepted")
        command_ids.add(command_id)
        if event["event_type"] not in EVENT_TYPES:
            raise DelegationError("invalid_ledger_event", "delegation event type is unknown")
        month = event["month"]
        if isinstance(month, bool) or not isinstance(month, int) or month < 0:
            raise DelegationError("invalid_event_month", "delegation event month must be non-negative")
        if month < previous_month:
            raise DelegationError("ledger_reordered", "delegation event month moved backwards")
        if not isinstance(event["payload"], dict):
            raise DelegationError("invalid_ledger_event", "delegation event payload must be an object")
        if event["previous_digest"] != previous:
            raise DelegationError("ledger_reordered", "delegation event hash chain is broken")
        digest = event["digest"]
        if not isinstance(digest, str) or digest != event_digest(event):
            raise DelegationError("ledger_tampered", "delegation event digest is invalid")
        previous = digest
        previous_month = month
        validated.append(event)

    actual_digest = ledger_digest(validated)
    if expected_digest is not None and actual_digest != expected_digest:
        code = "ledger_truncated" if len(validated) < (expected_event_count or len(validated) + 1) else "ledger_tampered"
        raise DelegationError(code, "delegation ledger digest differs from anchor")
    return tuple(validated)


def build_event(
    events: Sequence[Mapping[str, Any]],
    *,
    command_id: str,
    event_type: str,
    month: int,
    payload: Mapping[str, Any],
) -> dict[str, JSONValue]:
    """Build one detached event after validating the existing chain."""

    validated = validate_ledger(events)
    clean_command_id = str(command_id).strip()
    if not clean_command_id:
        raise DelegationError("invalid_command_id", "delegation command id must be non-empty")
    if len(clean_command_id) > 128:
        raise DelegationError("invalid_command_id", "delegation command id exceeds 128 characters")
    if any(event["command_id"] == clean_command_id for event in validated):
        raise DelegationError("duplicate_command_id", "delegation command id was already accepted")
    if event_type not in EVENT_TYPES:
        raise DelegationError("invalid_ledger_event", f"unknown delegation event type: {event_type}")
    if isinstance(month, bool) or not isinstance(month, int) or month < 0:
        raise DelegationError("invalid_event_month", "delegation event month must be non-negative")
    clean_payload = detached_json(dict(payload))
    if not isinstance(clean_payload, dict):
        raise DelegationError("invalid_ledger_event", "delegation event payload must be an object")
    event: dict[str, JSONValue] = {
        "schema_version": EVENT_SCHEMA_VERSION,
        "sequence": len(validated) + 1,
        "command_id": clean_command_id,
        "event_type": event_type,
        "month": month,
        "payload": clean_payload,
        "previous_digest": validated[-1]["digest"] if validated else ZERO_DIGEST,
        "digest": "",
    }
    event["digest"] = event_digest(event)
    return detached_json(event)  # type: ignore[return-value]


def build_typed_event_record(
    events: Sequence[Mapping[str, Any]],
    *,
    command_id: str,
    month: int,
    event: DelegationEvent,
) -> dict[str, JSONValue]:
    """Persist an immutable typed event as one detached canonical record."""

    return build_event(
        events,
        command_id=command_id,
        event_type=event.event_type,
        month=month,
        payload=delegation_event_payload(event),
    )


__all__ = [
    "EVENT_SCHEMA_VERSION",
    "EVENT_TYPES",
    "ZERO_DIGEST",
    "build_event",
    "build_typed_event_record",
    "canonical_digest",
    "canonical_json_bytes",
    "detached_json",
    "event_digest",
    "delegation_event_payload",
    "ledger_digest",
    "make_delegation_event",
    "validate_ledger",
]
