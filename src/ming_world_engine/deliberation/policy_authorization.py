"""Persistent Ming policy capabilities converted from one Bureau grant.

The Bureau authorization remains immutable evidence of a valid council or
bypass.  This adapter consumes that short-lived source token and persists the
institution-bound capability as JSON-shaped world state.  Concrete operations
never consume these records.
"""

from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass
from enum import StrEnum
from hashlib import sha256
from math import isfinite
from typing import Any

from ming_world_engine.bureau import canonical_json_bytes

from .policy_registry import get_active_policy_authorization_spec


POLICY_AUTHORIZATIONS_KEY = "policy_authorizations"
POLICY_AUTHORIZATION_LEDGER_KEY = "policy_authorization_ledger"


class PolicyAuthorizationErrorCode(StrEnum):
    INVALID_WORLD = "invalid_policy_authorization_world"
    INVALID_RECORD = "invalid_policy_authorization_record"
    ALREADY_ACTIVE = "policy_authorization_already_active"
    NOT_AUTHORIZED = "policy_not_authorized"
    UNSUPPORTED_POLICY = "unsupported_policy_authorization"


class PolicyAuthorizationError(ValueError):
    """Stable policy-capability failure with a machine-readable code."""

    def __init__(self, code: PolicyAuthorizationErrorCode | str, message: str) -> None:
        self.code = (
            code.value if isinstance(code, PolicyAuthorizationErrorCode) else str(code)
        )
        super().__init__(message)


@dataclass(frozen=True, slots=True)
class PolicyAuthorization:
    schema_version: int
    policy_id: str
    status: str
    mode: str
    activated_month: int
    procedure_id: str
    procedure_version: int
    spec_digest: str
    capability: str
    session_id: str
    history_digest: str
    source_grant_id: str


_AUTHORIZATION_KEYS = {
    "record_type",
    "record_version",
    "schema_version",
    "policy_id",
    "status",
    "mode",
    "activated_month",
    "procedure_id",
    "procedure_version",
    "spec_digest",
    "capability",
    "session_id",
    "history_digest",
    "source_grant_id",
}

_LEDGER_KEYS = {
    "record_type",
    "record_version",
    "authorization",
    "authorization_digest",
}


def _fail(code: PolicyAuthorizationErrorCode | str, message: str) -> None:
    raise PolicyAuthorizationError(code, message)


def _require_dict(value: object, label: str) -> dict[str, Any]:
    if type(value) is not dict:
        _fail(PolicyAuthorizationErrorCode.INVALID_RECORD, f"{label} must be a dict")
    return value  # type: ignore[return-value]


def _require_list(value: object, label: str) -> list[Any]:
    if type(value) is not list:
        _fail(PolicyAuthorizationErrorCode.INVALID_RECORD, f"{label} must be a list")
    return value  # type: ignore[return-value]


def _require_exact_keys(
    value: Mapping[str, object], expected: set[str], label: str
) -> None:
    actual = set(value)
    if actual != expected:
        _fail(
            PolicyAuthorizationErrorCode.INVALID_RECORD,
            f"{label} keys differ: missing={sorted(expected - actual)!r}, "
            f"extra={sorted(actual - expected)!r}",
        )


def _require_string(value: object, label: str) -> str:
    if type(value) is not str or not value:
        _fail(PolicyAuthorizationErrorCode.INVALID_RECORD, f"{label} must be non-empty")
    return value


def _require_int(value: object, label: str, *, minimum: int = 0) -> int:
    if type(value) is not int or value < minimum:
        _fail(
            PolicyAuthorizationErrorCode.INVALID_RECORD,
            f"{label} must be an int >= {minimum}",
        )
    return value


def _digest(value: object) -> str:
    return sha256(canonical_json_bytes(value)).hexdigest()


def _assert_json_shaped(value: object, path: str) -> None:
    if value is None or type(value) in (str, bool, int):
        return
    if type(value) is float:
        if not isfinite(value):
            _fail(
                PolicyAuthorizationErrorCode.INVALID_WORLD,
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
                    PolicyAuthorizationErrorCode.INVALID_WORLD,
                    f"non-string key at {path}",
                )
            _assert_json_shaped(item, f"{path}.{key}")
        return
    _fail(
        PolicyAuthorizationErrorCode.INVALID_WORLD,
        f"non-plain persisted value at {path}: {type(value).__name__}",
    )


def policy_authorization_to_record(
    authorization: PolicyAuthorization,
) -> dict[str, Any]:
    return {
        "record_type": "policy_authorization",
        "record_version": 1,
        "schema_version": authorization.schema_version,
        "policy_id": authorization.policy_id,
        "status": authorization.status,
        "mode": authorization.mode,
        "activated_month": authorization.activated_month,
        "procedure_id": authorization.procedure_id,
        "procedure_version": authorization.procedure_version,
        "spec_digest": authorization.spec_digest,
        "capability": authorization.capability,
        "session_id": authorization.session_id,
        "history_digest": authorization.history_digest,
        "source_grant_id": authorization.source_grant_id,
    }


def policy_authorization_from_record(value: object) -> PolicyAuthorization:
    record = _require_dict(value, "policy authorization")
    _require_exact_keys(record, _AUTHORIZATION_KEYS, "policy authorization")
    if (
        record["record_type"] != "policy_authorization"
        or record["record_version"] != 1
        or record["schema_version"] != 1
        or record["status"] != "active"
        or record["mode"] not in {"council", "bypass"}
    ):
        _fail(
            PolicyAuthorizationErrorCode.INVALID_RECORD,
            "unsupported policy authorization",
        )
    authorization = PolicyAuthorization(
        schema_version=1,
        policy_id=_require_string(record["policy_id"], "authorization.policy_id"),
        status="active",
        mode=str(record["mode"]),
        activated_month=_require_int(
            record["activated_month"], "authorization.activated_month"
        ),
        procedure_id=_require_string(
            record["procedure_id"], "authorization.procedure_id"
        ),
        procedure_version=_require_int(
            record["procedure_version"],
            "authorization.procedure_version",
            minimum=1,
        ),
        spec_digest=_require_string(record["spec_digest"], "authorization.spec_digest"),
        capability=_require_string(record["capability"], "authorization.capability"),
        session_id=_require_string(record["session_id"], "authorization.session_id"),
        history_digest=_require_string(
            record["history_digest"], "authorization.history_digest"
        ),
        source_grant_id=_require_string(
            record["source_grant_id"], "authorization.source_grant_id"
        ),
    )
    try:
        spec = get_active_policy_authorization_spec(authorization.policy_id)
    except ValueError as exc:
        raise PolicyAuthorizationError(
            PolicyAuthorizationErrorCode.UNSUPPORTED_POLICY, str(exc)
        ) from exc
    if (
        authorization.capability != spec.central_capability
        or authorization.procedure_id != spec.procedure_id
        or authorization.procedure_version != spec.procedure_version
    ):
        _fail(
            PolicyAuthorizationErrorCode.INVALID_RECORD,
            "policy authorization differs from the registry",
        )
    return authorization


def ensure_policy_authorization_surfaces(world: dict[str, Any]) -> None:
    """Lazily install the two feature-on surfaces without touching defaults."""

    world.setdefault(POLICY_AUTHORIZATIONS_KEY, {})
    world.setdefault(POLICY_AUTHORIZATION_LEDGER_KEY, [])
    if type(world[POLICY_AUTHORIZATIONS_KEY]) is not dict:
        _fail(
            PolicyAuthorizationErrorCode.INVALID_WORLD,
            f"world.{POLICY_AUTHORIZATIONS_KEY} must be a dict",
        )
    if type(world[POLICY_AUTHORIZATION_LEDGER_KEY]) is not list:
        _fail(
            PolicyAuthorizationErrorCode.INVALID_WORLD,
            f"world.{POLICY_AUTHORIZATION_LEDGER_KEY} must be a list",
        )


def validate_policy_authorization_world(world: Mapping[str, Any]) -> None:
    """Validate exact records and the append-only activation ledger."""

    keys = {POLICY_AUTHORIZATIONS_KEY, POLICY_AUTHORIZATION_LEDGER_KEY}
    if not keys.intersection(world):
        return
    missing = keys.difference(world)
    if missing:
        _fail(
            PolicyAuthorizationErrorCode.INVALID_WORLD,
            f"partial policy authorization surfaces: missing={sorted(missing)!r}",
        )
    active = _require_dict(world[POLICY_AUTHORIZATIONS_KEY], POLICY_AUTHORIZATIONS_KEY)
    current_month = world.get("month", 0)
    if type(current_month) is not int or current_month < 0:
        _fail(
            PolicyAuthorizationErrorCode.INVALID_WORLD,
            "world month must be a non-negative integer",
        )
    active_records: dict[str, dict[str, Any]] = {}
    for policy_id, value in active.items():
        _require_string(policy_id, "policy authorization key")
        record = _require_dict(value, f"policy authorization {policy_id!r}")
        decoded = policy_authorization_from_record(record)
        if decoded.policy_id != policy_id:
            _fail(
                PolicyAuthorizationErrorCode.INVALID_WORLD,
                "policy authorization map key differs from its record",
            )
        if decoded.activated_month > current_month:
            _fail(
                PolicyAuthorizationErrorCode.INVALID_WORLD,
                "policy authorization cannot activate in a future month",
            )
        active_records[policy_id] = record

    ledger = _require_list(
        world[POLICY_AUTHORIZATION_LEDGER_KEY], POLICY_AUTHORIZATION_LEDGER_KEY
    )
    ledger_records: dict[str, dict[str, Any]] = {}
    for index, value in enumerate(ledger):
        row = _require_dict(value, f"policy authorization ledger[{index}]")
        _require_exact_keys(row, _LEDGER_KEYS, f"policy authorization ledger[{index}]")
        if (
            row["record_type"] != "policy_authorization_activation"
            or row["record_version"] != 1
        ):
            _fail(
                PolicyAuthorizationErrorCode.INVALID_WORLD,
                "unsupported policy authorization ledger row",
            )
        record = _require_dict(
            row["authorization"], f"policy authorization ledger[{index}].authorization"
        )
        decoded = policy_authorization_from_record(record)
        if row["authorization_digest"] != _digest(record):
            _fail(
                PolicyAuthorizationErrorCode.INVALID_WORLD,
                "policy authorization ledger digest mismatch",
            )
        if decoded.policy_id in ledger_records:
            _fail(
                PolicyAuthorizationErrorCode.INVALID_WORLD,
                "policy authorization was activated more than once",
            )
        ledger_records[decoded.policy_id] = record

    if set(active_records) != set(ledger_records):
        _fail(
            PolicyAuthorizationErrorCode.INVALID_WORLD,
            "active policy authorizations differ from the activation ledger",
        )
    for policy_id, record in active_records.items():
        if record != ledger_records[policy_id]:
            _fail(
                PolicyAuthorizationErrorCode.INVALID_WORLD,
                "active policy authorization differs from its ledger fact",
            )
    _assert_json_shaped(active, f"world.{POLICY_AUTHORIZATIONS_KEY}")
    _assert_json_shaped(ledger, f"world.{POLICY_AUTHORIZATION_LEDGER_KEY}")


def activate_policy_authorization(
    world: dict[str, Any],
    *,
    policy_id: str,
    source_grant: Mapping[str, Any],
    history: Mapping[str, Any],
) -> dict[str, Any]:
    """Install one permanent capability from an already-consumed source grant."""

    ensure_policy_authorization_surfaces(world)
    validate_policy_authorization_world(world)
    try:
        spec = get_active_policy_authorization_spec(policy_id)
    except ValueError as exc:
        raise PolicyAuthorizationError(
            PolicyAuthorizationErrorCode.UNSUPPORTED_POLICY, str(exc)
        ) from exc
    active = _require_dict(world[POLICY_AUTHORIZATIONS_KEY], POLICY_AUTHORIZATIONS_KEY)
    if policy_id in active:
        _fail(
            PolicyAuthorizationErrorCode.ALREADY_ACTIVE,
            f"policy authorization is already active: {policy_id!r}",
        )
    expected_scope = {"kind": "policy", "target_ids": [policy_id]}
    expected_mode = "council" if history.get("outcome") == "passed" else "bypass"
    if (
        source_grant.get("scope") != expected_scope
        or source_grant.get("capability") != spec.central_capability
        or source_grant.get("procedure_id") != spec.procedure_id
        or source_grant.get("procedure_version") != spec.procedure_version
        or source_grant.get("uses_remaining") != 0
        or source_grant.get("max_uses") != 1
        or source_grant.get("mode") != expected_mode
        or source_grant.get("session_id") != history.get("session_id")
        or source_grant.get("history_digest") != history.get("history_digest")
        or source_grant.get("issued_month") != history.get("finalized_month")
    ):
        _fail(
            PolicyAuthorizationErrorCode.INVALID_RECORD,
            "source grant cannot install this policy authorization",
        )
    authorization = PolicyAuthorization(
        schema_version=1,
        policy_id=policy_id,
        status="active",
        mode=expected_mode,
        activated_month=_require_int(
            history.get("finalized_month"), "history.finalized_month"
        ),
        procedure_id=_require_string(
            source_grant.get("procedure_id"), "source grant.procedure_id"
        ),
        procedure_version=_require_int(
            source_grant.get("procedure_version"),
            "source grant.procedure_version",
            minimum=1,
        ),
        spec_digest=_require_string(
            source_grant.get("spec_digest"), "source grant.spec_digest"
        ),
        capability=_require_string(
            source_grant.get("capability"), "source grant.capability"
        ),
        session_id=_require_string(
            source_grant.get("session_id"), "source grant.session_id"
        ),
        history_digest=_require_string(
            source_grant.get("history_digest"), "source grant.history_digest"
        ),
        source_grant_id=_require_string(
            source_grant.get("grant_id"), "source grant.grant_id"
        ),
    )
    record = policy_authorization_to_record(authorization)
    active[policy_id] = record
    _require_list(
        world[POLICY_AUTHORIZATION_LEDGER_KEY], POLICY_AUTHORIZATION_LEDGER_KEY
    ).append(
        {
            "record_type": "policy_authorization_activation",
            "record_version": 1,
            "authorization": deepcopy(record),
            "authorization_digest": _digest(record),
        }
    )
    validate_policy_authorization_world(world)
    return deepcopy(record)


def get_policy_authorization(
    world: Mapping[str, Any], policy_id: str
) -> dict[str, Any] | None:
    """Return a detached active authorization, or ``None`` when still locked."""

    validate_policy_authorization_world(world)
    active = world.get(POLICY_AUTHORIZATIONS_KEY, {})
    if not isinstance(active, Mapping):  # validator already rejects this
        return None  # pragma: no cover
    record = active.get(policy_id)
    if record is None:
        return None
    policy_authorization_from_record(record)
    return deepcopy(dict(record))


def policy_is_authorized(world: Mapping[str, Any], policy_id: str) -> bool:
    """Return whether the institution has permanently activated ``policy_id``."""

    return get_policy_authorization(world, policy_id) is not None


__all__ = [
    "POLICY_AUTHORIZATIONS_KEY",
    "POLICY_AUTHORIZATION_LEDGER_KEY",
    "PolicyAuthorization",
    "PolicyAuthorizationError",
    "PolicyAuthorizationErrorCode",
    "activate_policy_authorization",
    "ensure_policy_authorization_surfaces",
    "get_policy_authorization",
    "policy_authorization_from_record",
    "policy_authorization_to_record",
    "policy_is_authorized",
    "validate_policy_authorization_world",
]
