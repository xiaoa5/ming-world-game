"""Typed records for the deterministic delegated-command kernel.

The domain records in this module are deliberately presentation-neutral.  They
contain no provider, filesystem, clock, random, or UI dependency.  Mutable JSON
payloads are copied at every public boundary by the reducer/projection layers.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, TypeAlias


JSONScalar: TypeAlias = str | int | float | bool | None
JSONValue: TypeAlias = JSONScalar | list["JSONValue"] | dict[str, "JSONValue"]


class DelegationError(ValueError):
    """Stable deterministic rejection raised inside the pure kernel."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = str(code)


@dataclass(frozen=True, slots=True)
class DelegationEvent:
    """Immutable typed domain event before plain-world JSON persistence.

    ``payload_json`` is canonical JSON text rather than a mutable mapping, so
    the event remains deeply immutable.  The ledger layer materializes a
    detached dict only at the plain-world storage boundary.
    """

    event_type: str
    payload_json: str


@dataclass(frozen=True, slots=True)
class MandateTemplate:
    template_id: str
    title: str
    office_id: str
    delegated_power_id: str
    budget_channel_id: str
    capabilities: tuple[str, ...]
    default_formation_ids: tuple[str, ...]
    jurisdiction_regions: tuple[str, ...]
    monthly_intent_budget: int
    max_operational_intents_per_formation: int
    max_support_intents_per_formation: int


@dataclass(frozen=True, slots=True)
class OperationalOrderTemplate:
    order_id: str
    title: str
    mandate_template_id: str
    objective: str
    assigned_formation_ids: tuple[str, ...]
    allowed_regions: tuple[str, ...]
    cooperating_friendly_formation_ids: tuple[str, ...]
    expires_when: str


@dataclass(frozen=True, slots=True)
class DelegatedMandate:
    mandate_id: str
    template_id: str
    title: str
    office_id: str
    holder_id: str
    delegated_power_id: str
    budget_channel_id: str
    capabilities: tuple[str, ...]
    jurisdiction_regions: tuple[str, ...]
    monthly_intent_budget: int
    max_operational_intents_per_formation: int
    max_support_intents_per_formation: int
    status: str
    issued_month: int
    revision: int = 1
    stale_month: int | None = None
    revoked_month: int | None = None


@dataclass(frozen=True, slots=True)
class CommandAssignment:
    assignment_id: str
    mandate_id: str
    formation_id: str
    status: str
    assigned_month: int
    released_month: int | None = None


@dataclass(frozen=True, slots=True)
class OperationalOrder:
    order_id: str
    title: str
    mandate_id: str
    objective: str
    assigned_formation_ids: tuple[str, ...]
    allowed_regions: tuple[str, ...]
    cooperating_friendly_formation_ids: tuple[str, ...]
    expires_when: str
    status: str
    issued_month: int
    ended_month: int | None = None


@dataclass(frozen=True, slots=True)
class PowerObservation:
    observation_id: str
    mandate_id: str
    category: str
    subject_kind: str
    subject_id: str
    source: str
    observed_month: int
    freshness: str
    confidence: str
    payload: dict[str, JSONValue]
    commandable: bool


@dataclass(frozen=True, slots=True)
class MandateReport:
    schema: dict[str, JSONValue]
    mandate: dict[str, JSONValue]
    mission: dict[str, JSONValue]
    own_formations: tuple[dict[str, JSONValue], ...]
    friendly_support: tuple[dict[str, JSONValue], ...]
    enemy_last_contacts: tuple[dict[str, JSONValue], ...]
    requests: tuple[str, ...]
    risks: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class IssueMandateCommand:
    command_id: str
    month: int
    mandate_id: str
    template_id: str = "liaodong_full_command_v1"


@dataclass(frozen=True, slots=True)
class UpdateMandateCapabilitiesCommand:
    command_id: str
    month: int
    mandate_id: str
    enabled_capabilities: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class AssignFormationCommand:
    command_id: str
    month: int
    mandate_id: str
    formation_id: str


@dataclass(frozen=True, slots=True)
class IssueOperationalOrderCommand:
    command_id: str
    month: int
    mandate_id: str
    order_id: str = "capital_relief_v1"


@dataclass(frozen=True, slots=True)
class RecordObservationCommand:
    command_id: str
    month: int
    mandate_id: str
    category: str
    subject_id: str


@dataclass(frozen=True, slots=True)
class StartOperationalOrderReturnCommand:
    """Begin the deterministic return leg of one temporary operation."""

    command_id: str
    month: int
    mandate_id: str
    cause_id: str
    order_id: str = "capital_relief_v1"
    resolution_code: str = "capital_relief_resolved"


@dataclass(frozen=True, slots=True)
class AdvanceOperationalOrderReturnCommand:
    """Advance one assigned formation along an order-owned return route."""

    command_id: str
    month: int
    mandate_id: str
    formation_id: str
    order_id: str = "capital_relief_v1"


@dataclass(frozen=True, slots=True)
class CloseOperationalOrderCommand:
    """Close a returning operation after every assigned formation is home."""

    command_id: str
    month: int
    mandate_id: str
    cause_id: str
    order_id: str = "capital_relief_v1"


@dataclass(frozen=True, slots=True)
class MarkMandateStaleCommand:
    command_id: str
    month: int
    mandate_id: str


@dataclass(frozen=True, slots=True)
class TransferMandateCommand:
    command_id: str
    month: int
    mandate_id: str


@dataclass(frozen=True, slots=True)
class RevokeMandateCommand:
    command_id: str
    month: int
    mandate_id: str


@dataclass(frozen=True, slots=True)
class CompleteHandoverCommand:
    command_id: str
    month: int
    mandate_id: str


@dataclass(frozen=True, slots=True)
class RecordIntentExecutionCommand:
    """Internal ledger command emitted only after candidate execution succeeds."""

    command_id: str
    month: int
    mandate_id: str
    holder_id: str
    formation_id: str
    intent_kind: str


DelegationCommand: TypeAlias = (
    IssueMandateCommand
    | UpdateMandateCapabilitiesCommand
    | AssignFormationCommand
    | IssueOperationalOrderCommand
    | RecordObservationCommand
    | StartOperationalOrderReturnCommand
    | AdvanceOperationalOrderReturnCommand
    | CloseOperationalOrderCommand
    | MarkMandateStaleCommand
    | TransferMandateCommand
    | RevokeMandateCommand
    | CompleteHandoverCommand
    | RecordIntentExecutionCommand
)

# Formal task terminology; retained as a stable public alias while the shorter
# Python name keeps call sites readable.
RecordObservationContactCommand = RecordObservationCommand


@dataclass(frozen=True, slots=True)
class DelegationCommandResult:
    accepted: bool
    error_code: str | None
    message: str
    event: dict[str, JSONValue] | None = None
    domain_event: DelegationEvent | None = None


def dataclass_record(value: Any) -> dict[str, Any]:
    """Return a detached record for one kernel dataclass."""

    if not hasattr(value, "__dataclass_fields__"):
        raise TypeError("value must be a dataclass instance")
    return asdict(value)


__all__ = [
    "AdvanceOperationalOrderReturnCommand",
    "AssignFormationCommand",
    "CommandAssignment",
    "CloseOperationalOrderCommand",
    "CompleteHandoverCommand",
    "DelegatedMandate",
    "DelegationCommand",
    "DelegationCommandResult",
    "DelegationError",
    "DelegationEvent",
    "IssueMandateCommand",
    "IssueOperationalOrderCommand",
    "JSONScalar",
    "JSONValue",
    "MandateReport",
    "MandateTemplate",
    "MarkMandateStaleCommand",
    "OperationalOrder",
    "OperationalOrderTemplate",
    "PowerObservation",
    "RecordObservationCommand",
    "RecordObservationContactCommand",
    "StartOperationalOrderReturnCommand",
    "RevokeMandateCommand",
    "TransferMandateCommand",
    "UpdateMandateCapabilitiesCommand",
    "dataclass_record",
]
