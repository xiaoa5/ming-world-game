"""Durable, one-shot regional source accounting for ``cut_transport``.

The source is intentionally virtual until it is consumed.  An absent
``world["transport_reform"]`` (or an absent regional row) therefore preserves
legacy worlds byte-for-byte while meaning that every Ming administrative
region still owns one 30-tael transport-cut tranche.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from copy import deepcopy
from dataclasses import asdict, dataclass
import math
from typing import Any

from ming_world_engine.rules._shared import clamp


TRANSPORT_REFORM_KEY = "transport_reform"
TRANSPORT_RECEIPT_LOG_KEY = "transport_cut_receipts"
TRANSPORT_RECORD_VERSION = 1
TRANSPORT_INITIAL_USES = 1
TRANSPORT_INITIAL_SAVINGS = 30.0
TRANSPORT_MISERY_COST = 20.0
TRANSPORT_UNREST_COST = 6.0
TRANSPORT_SOURCE_EXHAUSTED = "transport_source_exhausted"
TRANSPORT_SOURCE_AVAILABLE = "available"
TRANSPORT_SOURCE_EXHAUSTED_STATUS = "exhausted"

_ROOT_KEYS = frozenset({"record_version", "regions"})
_REGION_RECORD_KEYS = frozenset(
    {
        "status",
        "remaining_uses",
        "remaining_savings",
        "realized_savings",
        "first_cut_month",
        "last_cut_month",
        "execution_count",
    }
)
_RECEIPT_KEYS = frozenset(
    {
        "record_version",
        "sequence",
        "transaction_id",
        "action_id",
        "region",
        "month",
        "status",
        "reason_code",
        "source_before",
        "source_consumed",
        "source_after",
        "treasury_before",
        "treasury_gain",
        "treasury_after",
        "misery_before",
        "misery_delta",
        "misery_after",
        "unrest_before",
        "unrest_delta",
        "unrest_after",
        "factor",
        "provenance",
    }
)
_SOURCE_VIEW_KEYS = frozenset({"status", "remaining_uses", "remaining_savings"})
_PROVENANCE = {
    "kind": "canonical_transport_source_consumption",
    "source_owner": "world.transport_reform.regions",
    "record_version": TRANSPORT_RECORD_VERSION,
}
_EPSILON = 1e-9


class TransportSourceError(ValueError):
    """Stable transport-source rejection with a machine-readable code."""

    code = "transport_source_invalid"


class TransportSourceExhaustedError(TransportSourceError):
    code = TRANSPORT_SOURCE_EXHAUSTED


@dataclass(frozen=True, slots=True)
class TransportCutOutcome:
    applicable: bool
    reason_code: str
    region_id: str
    month: int
    factor: float
    source_status_before: str
    remaining_uses_before: int
    remaining_savings_before: float
    source_consumed: bool
    treasury_before: float
    treasury_gain: float
    treasury_after: float
    misery_before: float
    misery_delta_planned: float
    misery_after: float
    unrest_before: float
    unrest_delta_planned: float
    unrest_after: float
    source_status_after: str
    remaining_uses_after: int
    remaining_savings_after: float

    def public(self) -> dict[str, Any]:
        return asdict(self)


def _finite_number(value: Any, *, label: str, minimum: float | None = None) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TransportSourceError(f"{label} must be a finite number")
    number = float(value)
    if not math.isfinite(number) or (minimum is not None and number < minimum):
        raise TransportSourceError(f"{label} must be a finite number >= {minimum}")
    return number


def _nonnegative_int(value: Any, *, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise TransportSourceError(f"{label} must be a non-negative integer")
    return value


def _ming_administrative_region(world: Mapping[str, Any], region_id: str) -> Mapping[str, Any]:
    provinces = world.get("provinces")
    regions = world.get("regions")
    if not isinstance(provinces, Mapping) or region_id not in provinces:
        raise TransportSourceError(f"unknown Ming administrative region: {region_id}")
    if not isinstance(regions, Mapping) or not isinstance(regions.get(region_id), Mapping):
        raise TransportSourceError(f"missing canonical region: {region_id}")
    region = regions[region_id]
    if region.get("owner_id") != "ming":
        raise TransportSourceError(f"region is not a Ming administrative region: {region_id}")
    province = provinces[region_id]
    if not isinstance(province, Mapping):
        raise TransportSourceError(f"invalid province state: {region_id}")
    return province


def _root_and_rows(world: Mapping[str, Any]) -> tuple[Mapping[str, Any] | None, Mapping[str, Any]]:
    root = world.get(TRANSPORT_REFORM_KEY)
    if root is None:
        return None, {}
    if not isinstance(root, Mapping) or frozenset(root) != _ROOT_KEYS:
        raise TransportSourceError("transport_reform has an invalid shape")
    if root.get("record_version") != TRANSPORT_RECORD_VERSION:
        raise TransportSourceError("unsupported transport_reform record_version")
    rows = root.get("regions")
    if not isinstance(rows, Mapping):
        raise TransportSourceError("transport_reform.regions must be an object")
    return root, rows


def _validate_region_record(region_id: str, row: Any) -> dict[str, Any]:
    if not isinstance(row, Mapping) or frozenset(row) != _REGION_RECORD_KEYS:
        raise TransportSourceError(f"invalid transport source row: {region_id}")
    if row.get("status") != TRANSPORT_SOURCE_EXHAUSTED_STATUS:
        raise TransportSourceError(f"transport source row is not exhausted: {region_id}")
    if _nonnegative_int(row.get("remaining_uses"), label="remaining_uses") != 0:
        raise TransportSourceError(f"exhausted source retained uses: {region_id}")
    if abs(_finite_number(row.get("remaining_savings"), label="remaining_savings", minimum=0.0)) > _EPSILON:
        raise TransportSourceError(f"exhausted source retained savings: {region_id}")
    if abs(
        _finite_number(row.get("realized_savings"), label="realized_savings", minimum=0.0)
        - TRANSPORT_INITIAL_SAVINGS
    ) > _EPSILON:
        raise TransportSourceError(f"transport source realized savings drift: {region_id}")
    first = _nonnegative_int(row.get("first_cut_month"), label="first_cut_month")
    last = _nonnegative_int(row.get("last_cut_month"), label="last_cut_month")
    count = _nonnegative_int(row.get("execution_count"), label="execution_count")
    if first != last or count != 1:
        raise TransportSourceError(f"transport source execution history drift: {region_id}")
    return dict(row)


def _source_view_from_rows(rows: Mapping[str, Any], region_id: str) -> dict[str, Any]:
    row = rows.get(region_id)
    if row is None:
        return {
            "status": TRANSPORT_SOURCE_AVAILABLE,
            "remaining_uses": TRANSPORT_INITIAL_USES,
            "remaining_savings": TRANSPORT_INITIAL_SAVINGS,
        }
    _validate_region_record(region_id, row)
    return {
        "status": TRANSPORT_SOURCE_EXHAUSTED_STATUS,
        "remaining_uses": 0,
        "remaining_savings": 0.0,
    }


def _validate_source_view(value: Any, *, label: str) -> dict[str, Any]:
    if not isinstance(value, Mapping) or frozenset(value) != _SOURCE_VIEW_KEYS:
        raise TransportSourceError(f"{label} has an invalid shape")
    status = value.get("status")
    uses = _nonnegative_int(value.get("remaining_uses"), label=f"{label}.remaining_uses")
    savings = _finite_number(
        value.get("remaining_savings"), label=f"{label}.remaining_savings", minimum=0.0
    )
    expected = (
        (TRANSPORT_INITIAL_USES, TRANSPORT_INITIAL_SAVINGS)
        if status == TRANSPORT_SOURCE_AVAILABLE
        else (0, 0.0)
        if status == TRANSPORT_SOURCE_EXHAUSTED_STATUS
        else None
    )
    if expected is None or uses != expected[0] or abs(savings - expected[1]) > _EPSILON:
        raise TransportSourceError(f"{label} values are inconsistent")
    return {"status": status, "remaining_uses": uses, "remaining_savings": savings}


def _validate_receipt(receipt: Any, *, expected_sequence: int) -> dict[str, Any]:
    if not isinstance(receipt, Mapping) or frozenset(receipt) != _RECEIPT_KEYS:
        raise TransportSourceError("transport receipt has an invalid shape")
    if receipt.get("record_version") != TRANSPORT_RECORD_VERSION:
        raise TransportSourceError("unsupported transport receipt record_version")
    sequence = _nonnegative_int(receipt.get("sequence"), label="receipt.sequence")
    if sequence != expected_sequence:
        raise TransportSourceError("transport receipt sequence is not contiguous")
    month = _nonnegative_int(receipt.get("month"), label="receipt.month")
    expected_transaction = f"transport-cut:{month:04d}:{sequence:04d}"
    if receipt.get("transaction_id") != expected_transaction:
        raise TransportSourceError("transport receipt transaction_id drift")
    if receipt.get("action_id") != "cut_transport":
        raise TransportSourceError("transport receipt action_id drift")
    region_id = receipt.get("region")
    if not isinstance(region_id, str) or not region_id:
        raise TransportSourceError("transport receipt region is invalid")
    if receipt.get("status") != "succeeded" or receipt.get("reason_code") != "ok":
        raise TransportSourceError("transport receipt does not describe a success")
    before = _validate_source_view(receipt.get("source_before"), label="receipt.source_before")
    after = _validate_source_view(receipt.get("source_after"), label="receipt.source_after")
    if before["status"] != TRANSPORT_SOURCE_AVAILABLE or after["status"] != TRANSPORT_SOURCE_EXHAUSTED_STATUS:
        raise TransportSourceError("transport receipt source transition drift")
    if receipt.get("source_consumed") is not True:
        raise TransportSourceError("transport receipt did not consume its source")
    factor = _finite_number(receipt.get("factor"), label="receipt.factor", minimum=0.0)
    if factor <= 0.0 or factor > 1.0 + _EPSILON:
        raise TransportSourceError("transport receipt factor is outside (0, 1]")
    treasury_before = _finite_number(receipt.get("treasury_before"), label="treasury_before")
    treasury_gain = _finite_number(receipt.get("treasury_gain"), label="treasury_gain")
    treasury_after = _finite_number(receipt.get("treasury_after"), label="treasury_after")
    if abs(treasury_gain - TRANSPORT_INITIAL_SAVINGS) > _EPSILON or abs(
        treasury_after - treasury_before - treasury_gain
    ) > _EPSILON:
        raise TransportSourceError("transport receipt treasury conservation failed")
    misery_before = _finite_number(receipt.get("misery_before"), label="misery_before")
    misery_delta = _finite_number(receipt.get("misery_delta"), label="misery_delta", minimum=0.0)
    misery_after = _finite_number(receipt.get("misery_after"), label="misery_after")
    expected_misery = clamp(misery_before + TRANSPORT_MISERY_COST * factor, high=160.0)
    if abs(misery_after - expected_misery) > _EPSILON or abs(
        misery_delta - (misery_after - misery_before)
    ) > _EPSILON:
        raise TransportSourceError("transport receipt misery accounting failed")
    unrest_before = _finite_number(receipt.get("unrest_before"), label="unrest_before")
    unrest_delta = _finite_number(receipt.get("unrest_delta"), label="unrest_delta", minimum=0.0)
    unrest_after = _finite_number(receipt.get("unrest_after"), label="unrest_after")
    expected_unrest = clamp(unrest_before + TRANSPORT_UNREST_COST * factor)
    if abs(unrest_after - expected_unrest) > _EPSILON or abs(
        unrest_delta - (unrest_after - unrest_before)
    ) > _EPSILON:
        raise TransportSourceError("transport receipt unrest accounting failed")
    if receipt.get("provenance") != _PROVENANCE:
        raise TransportSourceError("transport receipt provenance drift")
    return dict(receipt)


def replay_transport_cut_receipts(receipts: Sequence[Any]) -> dict[str, dict[str, Any]]:
    """Rebuild source rows; reject malformed records, drift, and duplicate use."""

    if isinstance(receipts, (str, bytes)) or not isinstance(receipts, Sequence):
        raise TransportSourceError("transport_cut_receipts must be an array")
    rebuilt: dict[str, dict[str, Any]] = {}
    for sequence, raw in enumerate(receipts, start=1):
        receipt = _validate_receipt(raw, expected_sequence=sequence)
        region_id = str(receipt["region"])
        if region_id in rebuilt:
            raise TransportSourceError(f"transport source consumed more than once: {region_id}")
        month = int(receipt["month"])
        rebuilt[region_id] = {
            "status": TRANSPORT_SOURCE_EXHAUSTED_STATUS,
            "remaining_uses": 0,
            "remaining_savings": 0.0,
            "realized_savings": TRANSPORT_INITIAL_SAVINGS,
            "first_cut_month": month,
            "last_cut_month": month,
            "execution_count": 1,
        }
    return rebuilt


def validate_transport_reform_state(world: Mapping[str, Any]) -> None:
    """Fail closed if source rows and their canonical receipt ledger diverge."""

    root, rows = _root_and_rows(world)
    raw_receipts = world.get(TRANSPORT_RECEIPT_LOG_KEY)
    if root is None:
        if raw_receipts is not None:
            if not isinstance(raw_receipts, list) or raw_receipts:
                raise TransportSourceError("transport receipts exist without source state")
        return
    for region_id, row in rows.items():
        if not isinstance(region_id, str) or not region_id:
            raise TransportSourceError("transport source region key is invalid")
        _ming_administrative_region(world, region_id)
        _validate_region_record(region_id, row)
    if not isinstance(raw_receipts, list):
        raise TransportSourceError("transport source state lacks its receipt ledger")
    rebuilt = replay_transport_cut_receipts(raw_receipts)
    if rebuilt != dict(rows):
        raise TransportSourceError("transport source state differs from receipt replay")


def transport_cut_source_view(world: Mapping[str, Any], region_id: str) -> dict[str, Any]:
    """Return the sanctioned virtual-or-exhausted view without mutation."""

    clean_region = str(region_id).strip()
    _ming_administrative_region(world, clean_region)
    validate_transport_reform_state(world)
    _root, rows = _root_and_rows(world)
    source = _source_view_from_rows(rows, clean_region)
    available = source["status"] == TRANSPORT_SOURCE_AVAILABLE
    return {
        **source,
        "irreversible": True,
        "message": (
            "驿传尚可裁：剩余 1 次，固定入库 30；将增加民困与骚动，本局不可恢复。"
            if available
            else "驿传已裁尽：剩余 0 次、节余 0；本局不可再次裁撤。"
        ),
    }


def plan_transport_cut(
    world: Mapping[str, Any],
    region_id: str,
    *,
    factor: float,
) -> TransportCutOutcome:
    """Pure projection of one regional transport-source attempt."""

    clean_region = str(region_id).strip()
    province = _ming_administrative_region(world, clean_region)
    source = transport_cut_source_view(world, clean_region)
    month = _nonnegative_int(world.get("month", 0), label="month")
    factor_value = _finite_number(factor, label="factor", minimum=0.0)
    if factor_value <= 0.0 or factor_value > 1.0 + _EPSILON:
        raise TransportSourceError("factor must be in (0, 1]")
    treasury_before = _finite_number(world.get("treasury"), label="treasury")
    misery_before = _finite_number(province.get("misery"), label="misery", minimum=0.0)
    unrest_before = _finite_number(province.get("unrest"), label="unrest", minimum=0.0)
    applicable = source["status"] == TRANSPORT_SOURCE_AVAILABLE
    misery_after = (
        clamp(misery_before + TRANSPORT_MISERY_COST * factor_value, high=160.0)
        if applicable
        else misery_before
    )
    unrest_after = (
        clamp(unrest_before + TRANSPORT_UNREST_COST * factor_value)
        if applicable
        else unrest_before
    )
    gain = TRANSPORT_INITIAL_SAVINGS if applicable else 0.0
    return TransportCutOutcome(
        applicable=applicable,
        reason_code="ok" if applicable else TRANSPORT_SOURCE_EXHAUSTED,
        region_id=clean_region,
        month=month,
        factor=factor_value,
        source_status_before=str(source["status"]),
        remaining_uses_before=int(source["remaining_uses"]),
        remaining_savings_before=float(source["remaining_savings"]),
        source_consumed=applicable,
        treasury_before=treasury_before,
        treasury_gain=gain,
        treasury_after=treasury_before + gain,
        misery_before=misery_before,
        misery_delta_planned=misery_after - misery_before,
        misery_after=misery_after,
        unrest_before=unrest_before,
        unrest_delta_planned=unrest_after - unrest_before,
        unrest_after=unrest_after,
        source_status_after=(
            TRANSPORT_SOURCE_EXHAUSTED_STATUS if applicable else str(source["status"])
        ),
        remaining_uses_after=0 if applicable else int(source["remaining_uses"]),
        remaining_savings_after=0.0 if applicable else float(source["remaining_savings"]),
    )


def _receipt(outcome: TransportCutOutcome, *, sequence: int) -> dict[str, Any]:
    return {
        "record_version": TRANSPORT_RECORD_VERSION,
        "sequence": sequence,
        "transaction_id": f"transport-cut:{outcome.month:04d}:{sequence:04d}",
        "action_id": "cut_transport",
        "region": outcome.region_id,
        "month": outcome.month,
        "status": "succeeded",
        "reason_code": "ok",
        "source_before": {
            "status": outcome.source_status_before,
            "remaining_uses": outcome.remaining_uses_before,
            "remaining_savings": outcome.remaining_savings_before,
        },
        "source_consumed": outcome.source_consumed,
        "source_after": {
            "status": outcome.source_status_after,
            "remaining_uses": outcome.remaining_uses_after,
            "remaining_savings": outcome.remaining_savings_after,
        },
        "treasury_before": outcome.treasury_before,
        "treasury_gain": outcome.treasury_gain,
        "treasury_after": outcome.treasury_after,
        "misery_before": outcome.misery_before,
        "misery_delta": outcome.misery_delta_planned,
        "misery_after": outcome.misery_after,
        "unrest_before": outcome.unrest_before,
        "unrest_delta": outcome.unrest_delta_planned,
        "unrest_after": outcome.unrest_after,
        "factor": outcome.factor,
        "provenance": dict(_PROVENANCE),
    }


TreasuryFlowRecorder = Callable[..., dict[str, Any] | None]


def apply_transport_cut(
    world: dict[str, Any],
    outcome: TransportCutOutcome,
    *,
    record_treasury_flow: TreasuryFlowRecorder,
) -> dict[str, Any] | None:
    """Atomically consume a source and commit all canonical effects."""

    if not isinstance(outcome, TransportCutOutcome):
        raise TypeError("outcome must be a TransportCutOutcome")
    current = plan_transport_cut(world, outcome.region_id, factor=outcome.factor)
    if current != outcome:
        raise TransportSourceError("stale transport cut outcome")
    if not outcome.applicable:
        return None

    candidate = deepcopy(world)
    root = candidate.setdefault(
        TRANSPORT_REFORM_KEY,
        {"record_version": TRANSPORT_RECORD_VERSION, "regions": {}},
    )
    if not isinstance(root, dict):
        raise TransportSourceError("transport_reform must be mutable")
    rows = root.get("regions")
    if not isinstance(rows, dict):
        raise TransportSourceError("transport_reform.regions must be mutable")
    province = candidate["provinces"][outcome.region_id]
    candidate["treasury"] = outcome.treasury_after
    province["misery"] = outcome.misery_after
    province["unrest"] = outcome.unrest_after
    rows[outcome.region_id] = {
        "status": TRANSPORT_SOURCE_EXHAUSTED_STATUS,
        "remaining_uses": 0,
        "remaining_savings": 0.0,
        "realized_savings": TRANSPORT_INITIAL_SAVINGS,
        "first_cut_month": outcome.month,
        "last_cut_month": outcome.month,
        "execution_count": 1,
    }
    receipts = candidate.setdefault(TRANSPORT_RECEIPT_LOG_KEY, [])
    if not isinstance(receipts, list):
        raise TransportSourceError("transport_cut_receipts must be mutable")
    receipt = _receipt(outcome, sequence=len(receipts) + 1)
    receipts.append(receipt)
    record_treasury_flow(
        candidate,
        account="ming",
        channel="cut_transport",
        delta=outcome.treasury_gain,
        source_kind="transport_source",
        source_id=outcome.region_id,
        transfer_id=receipt["transaction_id"],
        region_id=outcome.region_id,
        ledger_key="spending_cuts",
    )
    validate_transport_reform_state(candidate)

    original = deepcopy(world)
    try:
        world.clear()
        world.update(candidate)
    except Exception:
        world.clear()
        world.update(original)
        raise
    return deepcopy(receipt)


def transport_cut_receipts(world: Mapping[str, Any]) -> tuple[dict[str, Any], ...]:
    """Return validated detached receipts without normalizing absent state."""

    validate_transport_reform_state(world)
    rows = world.get(TRANSPORT_RECEIPT_LOG_KEY)
    if rows is None:
        return ()
    assert isinstance(rows, list)
    return tuple(deepcopy(row) for row in rows)


__all__ = [
    "TRANSPORT_INITIAL_SAVINGS",
    "TRANSPORT_INITIAL_USES",
    "TRANSPORT_MISERY_COST",
    "TRANSPORT_RECEIPT_LOG_KEY",
    "TRANSPORT_RECORD_VERSION",
    "TRANSPORT_REFORM_KEY",
    "TRANSPORT_SOURCE_EXHAUSTED",
    "TRANSPORT_UNREST_COST",
    "TransportCutOutcome",
    "TransportSourceError",
    "TransportSourceExhaustedError",
    "apply_transport_cut",
    "plan_transport_cut",
    "replay_transport_cut_receipts",
    "transport_cut_receipts",
    "transport_cut_source_view",
    "validate_transport_reform_state",
]
