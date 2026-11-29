"""Canonical server-side bindings for concrete governed operations.

The historical region-and-amount payload remains byte-for-byte stable.  The
amount-only payload is a separate explicit shape, so adding national actions
cannot silently broaden or reinterpret the older contract.  Fingerprints are
derived from exact canonical payloads; callers cannot supply a digest as
authority.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from hashlib import sha256
from types import MappingProxyType
from typing import Literal, TypeAlias

from ming_world_engine.bureau.ledger import canonical_json_bytes
from ming_world_engine.domain.action_parser import parse_action
from ming_world_engine.domain.actions import PlayerAction
from ming_world_engine.domain.regions import canonical_region_id


LAND_SURVEY_ACTION_ID = "land_survey"
FISCAL_REFORM_ACTION_ID = "fiscal_reform"
AUDIT_EXEMPTION_ACTION_ID = "audit_exemption"
CUT_STIPENDS_ACTION_ID = "cut_stipends"

REGION_AMOUNT_ACTION_KINDS: Mapping[str, str] = MappingProxyType(
    {
        LAND_SURVEY_ACTION_ID: "清丈",
        FISCAL_REFORM_ACTION_ID: "整顿财税",
        AUDIT_EXEMPTION_ACTION_ID: "核优免",
    }
)
_REGION_AMOUNT_KIND_TO_ACTION_ID = MappingProxyType(
    {kind: action_id for action_id, kind in REGION_AMOUNT_ACTION_KINDS.items()}
)

OperationScalar: TypeAlias = str | int
OperationPayload: TypeAlias = dict[str, OperationScalar]
OperationShape: TypeAlias = Literal["region_amount", "amount_only"]


@dataclass(frozen=True, slots=True)
class OperationBinding:
    """Detached canonical payload plus its server-derived SHA-256 identity."""

    action_id: str
    region: str
    amount: int
    fingerprint: str

    @property
    def operation_shape(self) -> Literal["region_amount"]:
        return "region_amount"

    def payload(self) -> OperationPayload:
        return {
            "action_id": self.action_id,
            "region": self.region,
            "amount": self.amount,
        }


@dataclass(frozen=True, slots=True)
class AmountOnlyOperationBinding:
    """Detached canonical amount-only payload and server-derived identity."""

    action_id: str
    amount: int
    fingerprint: str

    @property
    def operation_shape(self) -> Literal["amount_only"]:
        return "amount_only"

    def payload(self) -> OperationPayload:
        return {
            "action_id": self.action_id,
            "operation_shape": self.operation_shape,
            "amount": self.amount,
        }


GovernedOperationBinding: TypeAlias = OperationBinding | AmountOnlyOperationBinding


def canonicalize_operation_payload(
    *,
    action_id: str,
    region: str,
    amount: int,
) -> OperationPayload:
    """Validate and canonicalize one declared region-and-amount operation."""

    if type(action_id) is not str or not action_id or action_id.strip() != action_id:
        raise ValueError("operation action_id must be a non-empty trimmed string")
    try:
        expected_kind = REGION_AMOUNT_ACTION_KINDS[action_id]
    except KeyError as exc:
        raise ValueError(
            f"unsupported region-and-amount operation action_id: {action_id!r}"
        ) from exc
    if type(region) is not str or not region or region.strip() != region:
        raise ValueError("operation region must be a non-empty trimmed string")
    if type(amount) is not int or amount <= 0:
        raise ValueError("operation amount must be a positive integer")

    canonical_region = canonical_region_id(region)
    action = parse_action(f"{expected_kind} {canonical_region} {amount}")
    if (
        action.kind != expected_kind
        or action.province is None
        or action.amount != amount
    ):
        raise ValueError(
            f"canonical operation kind differs from action_id: {action_id!r}"
        )
    return {
        "action_id": action_id,
        "region": action.province,
        "amount": action.amount,
    }


def canonical_operation_bytes(payload: Mapping[str, object]) -> bytes:
    """Validate the exact operation object and return canonical JSON bytes."""

    if set(payload) != {"action_id", "region", "amount"}:
        raise ValueError("operation payload fields must be exactly action_id/region/amount")
    canonical = canonicalize_operation_payload(
        action_id=payload["action_id"],  # type: ignore[arg-type]
        region=payload["region"],  # type: ignore[arg-type]
        amount=payload["amount"],  # type: ignore[arg-type]
    )
    if dict(payload) != canonical:
        raise ValueError("operation payload is not canonical")
    return canonical_json_bytes(canonical)


def operation_fingerprint(payload: Mapping[str, object]) -> str:
    """Return SHA-256 over exact canonical JSON for one operation payload."""

    return sha256(canonical_operation_bytes(payload)).hexdigest()


def bind_operation(*, action_id: str, region: str, amount: int) -> OperationBinding:
    """Canonicalize raw server inputs and derive their immutable binding."""

    payload = canonicalize_operation_payload(
        action_id=action_id,
        region=region,
        amount=amount,
    )
    return OperationBinding(
        action_id=str(payload["action_id"]),
        region=str(payload["region"]),
        amount=int(payload["amount"]),
        fingerprint=operation_fingerprint(payload),
    )


def canonicalize_amount_only_operation_payload(
    *,
    action_id: str,
    amount: int,
) -> OperationPayload:
    """Validate and canonicalize the declared national amount-only operation."""

    if type(action_id) is not str or action_id != CUT_STIPENDS_ACTION_ID:
        raise ValueError(
            f"unsupported amount-only operation action_id: {action_id!r}"
        )
    if type(amount) is not int or not 1 <= amount <= 200:
        raise ValueError("amount-only operation amount must be an integer in [1, 200]")
    action = parse_action(f"裁宗禄 {amount}")
    if (
        action.kind != "裁宗禄"
        or action.province is not None
        or action.amount != amount
    ):
        raise ValueError(
            f"canonical operation kind differs from action_id: {action_id!r}"
        )
    return {
        "action_id": action_id,
        "operation_shape": "amount_only",
        "amount": action.amount,
    }


def canonical_amount_only_operation_bytes(payload: Mapping[str, object]) -> bytes:
    """Validate the exact amount-only object and return canonical JSON bytes."""

    if set(payload) != {"action_id", "operation_shape", "amount"}:
        raise ValueError(
            "amount-only operation payload fields must be exactly "
            "action_id/operation_shape/amount"
        )
    if (
        type(payload["operation_shape"]) is not str
        or payload["operation_shape"] != "amount_only"
    ):
        raise ValueError("amount-only operation_shape must be 'amount_only'")
    canonical = canonicalize_amount_only_operation_payload(
        action_id=payload["action_id"],  # type: ignore[arg-type]
        amount=payload["amount"],  # type: ignore[arg-type]
    )
    if dict(payload) != canonical:
        raise ValueError("amount-only operation payload is not canonical")
    return canonical_json_bytes(canonical)


def amount_only_operation_fingerprint(payload: Mapping[str, object]) -> str:
    """Return SHA-256 over one exact canonical amount-only payload."""

    return sha256(canonical_amount_only_operation_bytes(payload)).hexdigest()


def bind_amount_only_operation(
    *, action_id: str, amount: int
) -> AmountOnlyOperationBinding:
    """Canonicalize raw amount-only inputs and derive their immutable binding."""

    payload = canonicalize_amount_only_operation_payload(
        action_id=action_id,
        amount=amount,
    )
    return AmountOnlyOperationBinding(
        action_id=str(payload["action_id"]),
        amount=int(payload["amount"]),
        fingerprint=amount_only_operation_fingerprint(payload),
    )


def bind_player_action(action: PlayerAction) -> GovernedOperationBinding:
    """Bind an already-parsed declared action through the canonical path."""

    if action.province is None:
        if action.kind == "裁宗禄":
            return bind_amount_only_operation(
                action_id=CUT_STIPENDS_ACTION_ID,
                amount=action.amount,
            )
        raise ValueError("operation binding requires a declared operation shape")
    try:
        action_id = _REGION_AMOUNT_KIND_TO_ACTION_ID[action.kind]
    except KeyError as exc:
        raise ValueError(
            f"operation binding does not support action kind: {action.kind!r}"
        ) from exc
    return bind_operation(
        action_id=action_id,
        region=action.province,
        amount=action.amount,
    )


__all__ = [
    "AmountOnlyOperationBinding",
    "AUDIT_EXEMPTION_ACTION_ID",
    "CUT_STIPENDS_ACTION_ID",
    "FISCAL_REFORM_ACTION_ID",
    "GovernedOperationBinding",
    "LAND_SURVEY_ACTION_ID",
    "OperationBinding",
    "OperationPayload",
    "OperationShape",
    "REGION_AMOUNT_ACTION_KINDS",
    "amount_only_operation_fingerprint",
    "bind_amount_only_operation",
    "bind_operation",
    "bind_player_action",
    "canonical_amount_only_operation_bytes",
    "canonical_operation_bytes",
    "canonicalize_amount_only_operation_payload",
    "canonicalize_operation_payload",
    "operation_fingerprint",
]
