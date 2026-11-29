"""Pure decisions, event evolution, and replay for delegated command."""

from __future__ import annotations

from collections.abc import Mapping, MutableMapping, Sequence
from hashlib import sha256
import re
from typing import Any

from ming_world_engine.domain.powers import are_hostile_camps
from ming_world_engine.domain.symbols import REGION_CORE_IDS

from .ledger import (
    build_typed_event_record,
    canonical_digest,
    detached_json,
    ledger_digest,
    make_delegation_event,
    validate_ledger,
)
from .models import (
    AdvanceOperationalOrderReturnCommand,
    AssignFormationCommand,
    CloseOperationalOrderCommand,
    CommandAssignment,
    CompleteHandoverCommand,
    DelegatedMandate,
    DelegationCommand,
    DelegationCommandResult,
    DelegationError,
    IssueMandateCommand,
    IssueOperationalOrderCommand,
    MarkMandateStaleCommand,
    OperationalOrder,
    PowerObservation,
    RecordIntentExecutionCommand,
    RecordObservationCommand,
    RevokeMandateCommand,
    StartOperationalOrderReturnCommand,
    TransferMandateCommand,
    UpdateMandateCapabilitiesCommand,
    dataclass_record,
)
from .projection import army_observation_payload, local_observation_payload
from .registry import (
    CAPITAL_RELIEF_HOME_REGION_ID,
    CAPITAL_RELIEF_ORDER_ID,
    CAPITAL_RELIEF_RESOLUTION_CODE,
    DELEGATION_SCHEMA_VERSION,
    INTENT_CAPABILITY,
    INTENT_CATEGORY,
    OBSERVATION_CONFIDENCE,
    OBSERVATION_SOURCE,
    capital_relief_return_target,
    get_mandate_template,
    get_operational_order_template,
    normalize_capabilities,
)


DELEGATION_STATE_KEY = "delegated_command"
INSTITUTIONAL_RETURN_PROVENANCE = "institutional_order_lifecycle"
_ARMY_STATUS_VALUES = frozenset({"active", "offstage", "routed", "destroyed", "mutiny"})
_MVP_ENEMY_CONTACT_SUBJECTS = frozenset({"houjin_main", "jisi_raiders"})
_JISI_CAMPAIGN_ID = "jisi_lubian"
_JISI_RAIDERS_ID = "jisi_raiders"
_CAPITAL_REGION_ID = "北直隶/京师"
_COMMITTED_CAMPAIGN_CAUSE_RE = re.compile(r"^jisi_lubian:(0|[1-9][0-9]*):(0|[1-9][0-9]*)$")
_OBSERVABLE_REGION_IDS = frozenset(REGION_CORE_IDS) | {"台湾/大员"}
_STATE_FIELDS = frozenset(
    {
        "schema_version",
        "mandates",
        "command_assignments",
        "operational_orders",
        "observation_contacts",
        "action_usage",
        "ledger",
    }
)


def empty_delegation_state() -> dict[str, Any]:
    return {
        "schema_version": DELEGATION_SCHEMA_VERSION,
        "mandates": {},
        "command_assignments": {},
        "operational_orders": {},
        "observation_contacts": {},
        "action_usage": {},
        "ledger": [],
    }


def _object(value: Any, *, code: str, message: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise DelegationError(code, message)
    return value


def _world_month(world: Mapping[str, Any]) -> int:
    value = world.get("month", 0)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise DelegationError("invalid_world_month", "world month must be numeric")
    month = int(value)
    if month < 0 or month != value:
        raise DelegationError("invalid_world_month", "world month must be a non-negative integer")
    return month


def _command_metadata(world: Mapping[str, Any], command: DelegationCommand) -> None:
    if not isinstance(command.command_id, str) or not command.command_id.strip():
        raise DelegationError("invalid_command_id", "delegation command id must be non-empty")
    if len(command.command_id.strip()) > 128:
        raise DelegationError("invalid_command_id", "delegation command id exceeds 128 characters")
    if isinstance(command.month, bool) or not isinstance(command.month, int) or command.month < 0:
        raise DelegationError("invalid_command_month", "delegation command month must be non-negative")
    if command.month != _world_month(world):
        raise DelegationError("command_month_mismatch", "delegation command month differs from world")


def _current_holder(world: Mapping[str, Any], office_id: str) -> str | None:
    seats = world.get("seats")
    if not isinstance(seats, Mapping) or office_id not in seats:
        return None
    seat = seats.get(office_id)
    if not isinstance(seat, Mapping):
        return None
    holder = seat.get("person_id")
    return str(holder) if isinstance(holder, str) and holder else None


def _active_holder(world: Mapping[str, Any], holder_id: str) -> bool:
    characters = world.get("characters")
    if not isinstance(characters, Mapping):
        return False
    holder = characters.get(holder_id)
    return bool(
        isinstance(holder, Mapping)
        and holder.get("status") == "active"
        and holder.get("faction") == "ming"
    )


def _mandate(state: Mapping[str, Any], mandate_id: str) -> dict[str, Any]:
    mandates = state.get("mandates")
    row = mandates.get(mandate_id) if isinstance(mandates, Mapping) else None
    if not isinstance(row, dict):
        raise DelegationError("mandate_not_found", f"unknown delegated mandate: {mandate_id}")
    return row


def _require_bound_active_mandate(
    world: Mapping[str, Any],
    state: Mapping[str, Any],
    mandate_id: str,
    *,
    holder_id: str | None = None,
) -> dict[str, Any]:
    mandate = _mandate(state, mandate_id)
    if mandate.get("status") != "active":
        raise DelegationError("mandate_inactive", "delegated mandate is not active")
    bound_holder = str(mandate.get("holder_id", ""))
    current_holder = _current_holder(world, str(mandate.get("office_id", "")))
    if current_holder != bound_holder or not _active_holder(world, bound_holder):
        raise DelegationError("stale_holder", "delegated mandate holder no longer matches the active seat")
    if holder_id is not None and holder_id != bound_holder:
        raise DelegationError("holder_not_authorized", "caller is not the holder bound to this mandate")
    return mandate


def _active_assignment(
    state: Mapping[str, Any],
    formation_id: str,
    *,
    mandate_id: str | None = None,
) -> dict[str, Any] | None:
    assignments = state.get("command_assignments")
    if not isinstance(assignments, Mapping):
        return None
    for row in assignments.values():
        if not isinstance(row, dict) or row.get("status") != "active":
            continue
        if row.get("formation_id") != formation_id:
            continue
        if mandate_id is not None and row.get("mandate_id") != mandate_id:
            continue
        return row
    return None


def _active_orders(state: Mapping[str, Any], mandate_id: str) -> list[dict[str, Any]]:
    orders = state.get("operational_orders")
    if not isinstance(orders, Mapping):
        return []
    return [
        row
        for row in orders.values()
        if isinstance(row, dict)
        and row.get("mandate_id") == mandate_id
        and row.get("status") == "active"
    ]


def _operational_order(
    state: Mapping[str, Any],
    order_id: str,
    *,
    mandate_id: str | None = None,
) -> dict[str, Any]:
    orders = state.get("operational_orders")
    row = orders.get(order_id) if isinstance(orders, Mapping) else None
    if not isinstance(row, dict):
        raise DelegationError("operational_order_not_found", f"unknown operational order: {order_id}")
    if mandate_id is not None and row.get("mandate_id") != mandate_id:
        raise DelegationError("operational_order_mismatch", "operational order does not belong to mandate")
    return row


def _campaign_record_cause_id(record: Mapping[str, Any]) -> str:
    started_raw = record.get("started_month", 0)
    resolved_raw = record.get("resolved_month", 0)
    if (
        isinstance(started_raw, bool)
        or not isinstance(started_raw, int)
        or isinstance(resolved_raw, bool)
        or not isinstance(resolved_raw, int)
    ):
        return ""
    started = started_raw
    resolved = resolved_raw
    if started < 0 or resolved < started:
        return ""
    return ":".join(
        (
            str(record.get("campaign_id", "")),
            str(started),
            str(resolved),
        )
    )


def _matching_committed_jisi_record(world: Mapping[str, Any], cause_id: str) -> bool:
    history = world.get("campaign_log")
    if not isinstance(history, Sequence) or isinstance(history, (str, bytes)):
        return False
    return any(
        isinstance(row, Mapping)
        and row.get("campaign_id") == _JISI_CAMPAIGN_ID
        and row.get("terminal_status") == "resolved"
        and _campaign_record_cause_id(row) == cause_id
        for row in history
    )


def _valid_jisi_resolution_cause(cause_id: str, *, resolved_month: int | None = None) -> bool:
    match = _COMMITTED_CAMPAIGN_CAUSE_RE.fullmatch(cause_id)
    if match is None:
        return False
    started = int(match.group(1))
    resolved = int(match.group(2))
    return started <= resolved and (resolved_month is None or resolved == resolved_month)


def _lifecycle_command_id(
    action: str,
    *,
    order_id: str,
    mandate_id: str,
    cause_id: str,
) -> str:
    raw = f"order:{action}:{order_id}:{mandate_id}:{cause_id}"
    if len(raw) <= 128:
        return raw
    digest = sha256(raw.encode("utf-8")).hexdigest()
    return f"order:{action}:{order_id}:{digest}"


def _power_camp(world: Mapping[str, Any], power_id: str) -> str:
    powers = world.get("powers")
    power = powers.get(power_id) if isinstance(powers, Mapping) else None
    return str(power.get("camp_id", "")) if isinstance(power, Mapping) else ""


def _usage_key(mandate_id: str, month: int) -> str:
    return f"{month}:{mandate_id}"


def _usage_row(state: Mapping[str, Any], mandate_id: str, month: int) -> dict[str, Any]:
    usage = state.get("action_usage")
    row = usage.get(_usage_key(mandate_id, month)) if isinstance(usage, Mapping) else None
    if not isinstance(row, dict):
        return {
            "month": month,
            "mandate_id": mandate_id,
            "total": 0,
            "formations": {},
        }
    return row


def _validate_usage_budget(
    state: Mapping[str, Any],
    mandate: Mapping[str, Any],
    *,
    month: int,
    formation_id: str,
    intent_kind: str,
) -> str:
    category = INTENT_CATEGORY.get(intent_kind)
    if category is None:
        raise DelegationError("unsupported_intent_kind", f"unsupported delegated intent: {intent_kind}")
    usage = _usage_row(state, str(mandate["mandate_id"]), month)
    if int(usage.get("total", 0)) >= int(mandate.get("monthly_intent_budget", 0)):
        raise DelegationError("monthly_intent_budget_exhausted", "delegated monthly intent budget is exhausted")
    formation_usage = usage.get("formations", {}).get(formation_id, {})
    if not isinstance(formation_usage, Mapping):
        raise DelegationError("invalid_delegation_state", "delegated action usage is malformed")
    if category == "operational" and int(formation_usage.get("operational", 0)) >= int(
        mandate.get("max_operational_intents_per_formation", 0)
    ):
        raise DelegationError(
            "operational_intent_budget_exhausted",
            "delegated operational intent budget is exhausted for this formation",
        )
    if category == "support" and int(formation_usage.get("support", 0)) >= int(
        mandate.get("max_support_intents_per_formation", 0)
    ):
        raise DelegationError(
            "support_intent_budget_exhausted",
            "delegated support intent budget is exhausted for this formation",
        )
    return category


def _issue_mandate(
    world: Mapping[str, Any],
    state: Mapping[str, Any],
    command: IssueMandateCommand,
) -> tuple[str, dict[str, Any], str]:
    template = get_mandate_template(command.template_id)
    mandate_id = str(command.mandate_id).strip()
    if not mandate_id:
        raise DelegationError("invalid_mandate_id", "mandate id must be non-empty")
    if mandate_id in state["mandates"]:
        raise DelegationError("mandate_already_exists", "delegated mandate id already exists")

    seats = world.get("seats")
    if not isinstance(seats, Mapping) or template.office_id not in seats:
        raise DelegationError("office_seat_missing", "delegated office seat does not exist in world")
    holder_id = _current_holder(world, template.office_id)
    if holder_id is None:
        raise DelegationError("mandate_holder_missing", "delegated office currently has no holder")
    if not _active_holder(world, holder_id):
        raise DelegationError("mandate_holder_inactive", "delegated office holder is not active")
    powers = world.get("powers")
    if not isinstance(powers, Mapping) or template.delegated_power_id not in powers:
        raise DelegationError("delegated_power_missing", "delegated power does not exist in world")
    armies = world.get("armies")
    if not isinstance(armies, Mapping) or any(
        formation_id not in armies for formation_id in template.default_formation_ids
    ):
        raise DelegationError("delegated_formation_missing", "default delegated formation does not exist in world")
    for row in state["mandates"].values():
        if not isinstance(row, Mapping) or row.get("status") != "active":
            continue
        if row.get("office_id") == template.office_id or row.get("delegated_power_id") == template.delegated_power_id:
            raise DelegationError("active_mandate_conflict", "an active mandate already occupies this authority")
    for formation_id in template.default_formation_ids:
        if _active_assignment(state, formation_id) is not None:
            raise DelegationError("active_assignment_conflict", "default formation already has an active assignment")

    record = DelegatedMandate(
        mandate_id=mandate_id,
        template_id=template.template_id,
        title=template.title,
        office_id=template.office_id,
        holder_id=holder_id,
        delegated_power_id=template.delegated_power_id,
        budget_channel_id=template.budget_channel_id,
        capabilities=template.capabilities,
        jurisdiction_regions=template.jurisdiction_regions,
        monthly_intent_budget=template.monthly_intent_budget,
        max_operational_intents_per_formation=template.max_operational_intents_per_formation,
        max_support_intents_per_formation=template.max_support_intents_per_formation,
        status="active",
        issued_month=command.month,
    )
    return "MandateIssued", {"mandate": dataclass_record(record)}, "delegated mandate issued"


def _update_capabilities(
    world: Mapping[str, Any],
    state: Mapping[str, Any],
    command: UpdateMandateCapabilitiesCommand,
) -> tuple[str, dict[str, Any], str]:
    mandate = _require_bound_active_mandate(world, state, command.mandate_id)
    enabled = normalize_capabilities(command.enabled_capabilities)
    if tuple(mandate.get("capabilities", ())) == enabled:
        raise DelegationError("no_capability_change", "delegated capability checklist is unchanged")
    return (
        "MandateCapabilitiesUpdated",
        {"mandate_id": command.mandate_id, "capabilities": list(enabled)},
        "delegated capability checklist updated",
    )


def _assign_formation(
    world: Mapping[str, Any],
    state: Mapping[str, Any],
    command: AssignFormationCommand,
) -> tuple[str, dict[str, Any], str]:
    mandate = _require_bound_active_mandate(world, state, command.mandate_id)
    formation_id = str(command.formation_id).strip()
    armies = world.get("armies")
    army = armies.get(formation_id) if isinstance(armies, Mapping) else None
    if not isinstance(army, Mapping):
        raise DelegationError("formation_not_found", f"unknown formation: {formation_id}")
    if army.get("power_id") != mandate.get("delegated_power_id"):
        raise DelegationError("formation_power_mismatch", "formation does not belong to delegated power")
    if _active_assignment(state, formation_id) is not None:
        raise DelegationError("active_assignment_conflict", "formation already has an active assignment")
    assignment_id = f"assignment:{command.mandate_id}:{formation_id}"
    if assignment_id in state["command_assignments"]:
        raise DelegationError("assignment_already_exists", "this formation assignment already exists")
    record = CommandAssignment(
        assignment_id=assignment_id,
        mandate_id=command.mandate_id,
        formation_id=formation_id,
        status="active",
        assigned_month=command.month,
    )
    return "FormationAssigned", {"assignment": dataclass_record(record)}, "formation assigned to mandate"


def _issue_operational_order(
    world: Mapping[str, Any],
    state: Mapping[str, Any],
    command: IssueOperationalOrderCommand,
) -> tuple[str, dict[str, Any], str]:
    mandate = _require_bound_active_mandate(world, state, command.mandate_id)
    template = get_operational_order_template(command.order_id)
    if mandate.get("template_id") != template.mandate_template_id:
        raise DelegationError("operational_order_mismatch", "operational order does not match mandate template")
    if template.order_id in state["operational_orders"]:
        raise DelegationError("operational_order_already_exists", "operational order id already exists")
    for formation_id in template.assigned_formation_ids:
        if _active_assignment(state, formation_id, mandate_id=command.mandate_id) is None:
            raise DelegationError("formation_not_assigned", "operational order formation is not assigned")
    record = OperationalOrder(
        order_id=template.order_id,
        title=template.title,
        mandate_id=command.mandate_id,
        objective=template.objective,
        assigned_formation_ids=template.assigned_formation_ids,
        allowed_regions=template.allowed_regions,
        cooperating_friendly_formation_ids=template.cooperating_friendly_formation_ids,
        expires_when=template.expires_when,
        status="active",
        issued_month=command.month,
    )
    return "OperationalOrderIssued", {"order": dataclass_record(record)}, "operational order issued"


def _record_observation(
    world: Mapping[str, Any],
    state: Mapping[str, Any],
    command: RecordObservationCommand,
) -> tuple[str, dict[str, Any], str]:
    mandate = _require_bound_active_mandate(world, state, command.mandate_id)
    category = str(command.category).strip()
    subject_id = str(command.subject_id).strip()
    if category not in OBSERVATION_SOURCE or not subject_id:
        raise DelegationError("invalid_observation", "observation category or subject is invalid")
    armies = world.get("armies")
    powers = world.get("powers")
    regions = world.get("regions")
    delegated_power = powers.get(mandate["delegated_power_id"]) if isinstance(powers, Mapping) else None
    if not isinstance(delegated_power, Mapping):
        raise DelegationError("delegated_power_missing", "delegated power does not exist in world")

    if category == "own_local":
        controlled = tuple(delegated_power.get("controlled_regions", ()))
        region = regions.get(subject_id) if isinstance(regions, Mapping) else None
        if subject_id not in controlled or not isinstance(region, Mapping):
            raise DelegationError("observation_subject_unavailable", "region is not controlled by delegated power")
        subject_kind = "region"
        payload = local_observation_payload(subject_id, region)
        commandable = False
    else:
        army = armies.get(subject_id) if isinstance(armies, Mapping) else None
        if not isinstance(army, Mapping):
            raise DelegationError("observation_subject_unavailable", "observed formation does not exist")
        subject_kind = "formation"
        payload = army_observation_payload(army)
        commandable = category == "own_formation"
        if category == "own_formation":
            if _active_assignment(state, subject_id, mandate_id=command.mandate_id) is None:
                raise DelegationError("formation_not_assigned", "formation is not assigned to mandate")
        elif category == "friendly_formation":
            visible = any(
                subject_id in order.get("cooperating_friendly_formation_ids", ())
                for order in _active_orders(state, command.mandate_id)
            )
            same_camp = _power_camp(world, str(army.get("power_id", ""))) == _power_camp(
                world, str(mandate["delegated_power_id"])
            )
            if not visible or not same_camp:
                raise DelegationError("observation_subject_unavailable", "friendly formation has no shared order")
        elif category == "enemy_contact":
            observer_camp = _power_camp(world, str(mandate["delegated_power_id"]))
            subject_camp = _power_camp(world, str(army.get("power_id", "")))
            if not are_hostile_camps(observer_camp, subject_camp):
                raise DelegationError("observation_subject_unavailable", "observed formation is not hostile")

    observation = {
        "observation_id": f"observation-{len(state['ledger']) + 1:06d}",
        "mandate_id": command.mandate_id,
        "category": category,
        "subject_kind": subject_kind,
        "subject_id": subject_id,
        "source": OBSERVATION_SOURCE[category],
        "observed_month": command.month,
        "freshness": "current",
        "confidence": OBSERVATION_CONFIDENCE[category],
        "payload": payload,
        "commandable": commandable,
    }
    return "ObservationRecorded", {"observation": observation}, "power observation recorded"


def _start_operational_order_return(
    world: Mapping[str, Any],
    state: Mapping[str, Any],
    command: StartOperationalOrderReturnCommand,
) -> tuple[str, dict[str, Any], str]:
    # Resolution belongs to the already-issued operational order, not to the
    # current office holder.  A stale/revoked mandate still retains its active
    # assignments until handover, so its temporary order must be able to enter
    # the deterministic return leg as well.
    _mandate(state, command.mandate_id)
    order = _operational_order(state, command.order_id, mandate_id=command.mandate_id)
    if order.get("status") != "active":
        raise DelegationError(
            "operational_order_not_active",
            "only an active operational order can begin returning",
        )
    if order.get("expires_when") != CAPITAL_RELIEF_RESOLUTION_CODE:
        raise DelegationError(
            "operational_order_resolution_mismatch",
            "operational order does not use the capital-relief resolution",
        )
    if command.resolution_code != CAPITAL_RELIEF_RESOLUTION_CODE:
        raise DelegationError(
            "invalid_operational_order_resolution",
            "operational order resolution code is invalid",
        )
    cause_id = str(command.cause_id).strip()
    if not _valid_jisi_resolution_cause(cause_id, resolved_month=command.month) or not _matching_committed_jisi_record(
        world, cause_id
    ):
        raise DelegationError(
            "capital_relief_not_committed",
            "capital relief requires the matching committed Jisi campaign completion",
        )
    regions = world.get("regions")
    capital = regions.get(_CAPITAL_REGION_ID) if isinstance(regions, Mapping) else None
    if not isinstance(capital, Mapping) or capital.get("controller_id") != "ming":
        raise DelegationError(
            "capital_not_ming_controlled",
            "capital relief cannot resolve while the capital is not Ming-controlled",
        )
    active_campaign = world.get("active_campaign")
    if isinstance(active_campaign, Mapping) and active_campaign.get("campaign_id") == _JISI_CAMPAIGN_ID:
        raise DelegationError(
            "jisi_campaign_still_active",
            "capital relief cannot resolve while the Jisi campaign remains active",
        )
    armies = world.get("armies")
    raiders = armies.get(_JISI_RAIDERS_ID) if isinstance(armies, Mapping) else None
    if isinstance(raiders, Mapping) and raiders.get("status") != "offstage":
        raise DelegationError(
            "jisi_raiders_still_present",
            "capital relief cannot resolve while the scoped Jisi raiders remain present",
        )
    return (
        "OperationalOrderReturnStarted",
        {
            "mandate_id": command.mandate_id,
            "order_id": command.order_id,
            "resolution_code": command.resolution_code,
            "cause_id": cause_id,
        },
        "operational order return started",
    )


def _advance_operational_order_return(
    world: Mapping[str, Any],
    state: Mapping[str, Any],
    command: AdvanceOperationalOrderReturnCommand,
) -> tuple[str, dict[str, Any], str]:
    """Record one institution-owned reverse-route movement.

    This command is intentionally unavailable while the mandate has an
    effective active holder.  It carries no holder or delegated-intent input:
    the current formation location and its sole reverse target are derived from
    authoritative backend state.
    """

    mandate = _mandate(state, command.mandate_id)
    stored_status = str(mandate.get("status", ""))
    if stored_status == "active":
        bound_holder = str(mandate.get("holder_id", ""))
        current_holder = _current_holder(world, str(mandate.get("office_id", "")))
        if current_holder == bound_holder and _active_holder(world, bound_holder):
            raise DelegationError(
                "institutional_return_requires_inactive_holder",
                "institutional return movement requires a stale or inactive office holder",
            )
    elif stored_status not in {"stale_holder", "revoked"}:
        raise DelegationError(
            "mandate_lifecycle_inactive",
            "mandate lifecycle does not retain institutional return authority",
        )

    if command.order_id != CAPITAL_RELIEF_ORDER_ID:
        raise DelegationError(
            "operational_order_mismatch",
            "institutional return movement is limited to the capital-relief order",
        )
    order = _operational_order(
        state,
        command.order_id,
        mandate_id=command.mandate_id,
    )
    if order.get("status") != "returning":
        raise DelegationError(
            "operational_order_not_returning",
            "only a returning operational order can advance institutionally",
        )

    formation_id = str(command.formation_id).strip()
    if (
        not formation_id
        or formation_id not in order.get("assigned_formation_ids", ())
        or _active_assignment(
            state,
            formation_id,
            mandate_id=command.mandate_id,
        )
        is None
    ):
        raise DelegationError(
            "operational_order_assignment_missing",
            "institutional return formation is not retained by the operational order",
        )
    already_advanced = any(
        isinstance(event, Mapping)
        and event.get("event_type") == "OperationalOrderReturnAdvanced"
        and event.get("month") == command.month
        and isinstance(event.get("payload"), Mapping)
        and event["payload"].get("mandate_id") == command.mandate_id
        and event["payload"].get("order_id") == command.order_id
        and event["payload"].get("formation_id") == formation_id
        for event in state.get("ledger", ())
    )
    if already_advanced:
        raise DelegationError(
            "operational_order_already_advanced",
            "institutional return formation already advanced this month",
        )

    armies = world.get("armies")
    army = armies.get(formation_id) if isinstance(armies, Mapping) else None
    if not isinstance(army, Mapping):
        raise DelegationError(
            "delegated_formation_missing",
            "institutional return formation does not exist in world",
        )
    origin_region_id = str(army.get("location", ""))
    target_region_id = capital_relief_return_target(origin_region_id)
    if target_region_id is None:
        raise DelegationError(
            "operational_order_return_route_complete",
            "institutional return formation has no remaining reverse-route movement",
        )
    return (
        "OperationalOrderReturnAdvanced",
        {
            "mandate_id": command.mandate_id,
            "order_id": command.order_id,
            "formation_id": formation_id,
            "origin_region_id": origin_region_id,
            "target_region_id": target_region_id,
            "provenance": INSTITUTIONAL_RETURN_PROVENANCE,
        },
        "operational order return advanced institutionally",
    )


def _close_operational_order(
    world: Mapping[str, Any],
    state: Mapping[str, Any],
    command: CloseOperationalOrderCommand,
) -> tuple[str, dict[str, Any], str]:
    # Closing the temporary order likewise does not release or reactivate its
    # mandate.  Authority remains assignment-bound until revoke + handover.
    _mandate(state, command.mandate_id)
    order = _operational_order(state, command.order_id, mandate_id=command.mandate_id)
    if order.get("status") != "returning":
        raise DelegationError(
            "operational_order_not_returning",
            "only a returning operational order can close",
        )
    cause_id = str(command.cause_id).strip()
    if not cause_id or len(cause_id) > 160:
        raise DelegationError("invalid_lifecycle_cause", "operational order close cause is invalid")
    assignments = [
        row
        for row in state["command_assignments"].values()
        if isinstance(row, Mapping)
        and row.get("mandate_id") == command.mandate_id
        and row.get("status") == "active"
        and row.get("formation_id") in order.get("assigned_formation_ids", ())
    ]
    if len(assignments) != len(tuple(order.get("assigned_formation_ids", ()))):
        raise DelegationError(
            "operational_order_assignment_missing",
            "returning operational order no longer has every active assignment",
        )
    armies = world.get("armies")
    if any(
        not isinstance(armies, Mapping)
        or not isinstance(armies.get(str(row.get("formation_id", ""))), Mapping)
        or armies[str(row["formation_id"])].get("location") != CAPITAL_RELIEF_HOME_REGION_ID
        for row in assignments
    ):
        raise DelegationError(
            "assigned_formations_not_returned",
            "assigned formations have not all returned to Liaodong",
        )
    return (
        "OperationalOrderClosed",
        {
            "mandate_id": command.mandate_id,
            "order_id": command.order_id,
            "cause_id": cause_id,
        },
        "operational order closed",
    )


def _mark_stale(
    world: Mapping[str, Any],
    state: Mapping[str, Any],
    command: MarkMandateStaleCommand,
) -> tuple[str, dict[str, Any], str]:
    mandate = _mandate(state, command.mandate_id)
    if mandate.get("status") != "active":
        raise DelegationError("mandate_inactive", "only an active mandate can become stale")
    holder_id = str(mandate.get("holder_id", ""))
    current_holder = _current_holder(world, str(mandate.get("office_id", "")))
    if current_holder == holder_id and _active_holder(world, holder_id):
        raise DelegationError("holder_not_stale", "mandate holder still matches the active seat")
    return (
        "MandateStaled",
        {"mandate_id": command.mandate_id, "reason": "holder_replaced"},
        "delegated mandate marked stale",
    )


def _revoke_mandate(
    state: Mapping[str, Any],
    command: RevokeMandateCommand,
) -> tuple[str, dict[str, Any], str]:
    mandate = _mandate(state, command.mandate_id)
    if mandate.get("status") not in {"active", "stale_holder"}:
        raise DelegationError("mandate_inactive", "delegated mandate cannot be revoked from its current state")
    return "MandateRevoked", {"mandate_id": command.mandate_id}, "delegated mandate revoked"


def _transfer_mandate(
    world: Mapping[str, Any],
    state: Mapping[str, Any],
    command: TransferMandateCommand,
) -> tuple[str, dict[str, Any], str]:
    mandate = _mandate(state, command.mandate_id)
    if mandate.get("status") != "stale_holder":
        raise DelegationError("transfer_requires_stale_holder", "mandate must be stale before transfer")
    office_id = str(mandate.get("office_id", ""))
    current_holder = _current_holder(world, office_id)
    if current_holder is None:
        raise DelegationError("mandate_holder_missing", "delegated office currently has no holder")
    if not _active_holder(world, current_holder):
        raise DelegationError("mandate_holder_inactive", "delegated office holder is not active")
    previous_holder = str(mandate.get("holder_id", ""))
    if current_holder == previous_holder:
        raise DelegationError("transfer_holder_unchanged", "mandate is already bound to the current holder")
    return (
        "MandateTransferred",
        {
            "mandate_id": command.mandate_id,
            "previous_holder_id": previous_holder,
            "holder_id": current_holder,
        },
        "delegated mandate transferred to current holder",
    )


def _complete_handover(
    state: Mapping[str, Any],
    command: CompleteHandoverCommand,
) -> tuple[str, dict[str, Any], str]:
    mandate = _mandate(state, command.mandate_id)
    if mandate.get("status") != "revoked":
        raise DelegationError("handover_requires_revocation", "mandate must be revoked before handover")
    assignments = sorted(
        str(row["assignment_id"])
        for row in state["command_assignments"].values()
        if isinstance(row, Mapping)
        and row.get("mandate_id") == command.mandate_id
        and row.get("status") == "active"
    )
    if not assignments:
        raise DelegationError("handover_already_complete", "mandate has no active assignments to hand over")
    orders = sorted(
        str(row["order_id"])
        for row in state["operational_orders"].values()
        if isinstance(row, Mapping)
        and row.get("mandate_id") == command.mandate_id
        and row.get("status") in {"active", "returning"}
    )
    return (
        "HandoverCompleted",
        {"mandate_id": command.mandate_id, "assignment_ids": assignments, "order_ids": orders},
        "delegated command handover completed",
    )


def _record_intent_execution(
    world: Mapping[str, Any],
    state: Mapping[str, Any],
    command: RecordIntentExecutionCommand,
) -> tuple[str, dict[str, Any], str]:
    mandate = _require_bound_active_mandate(
        world,
        state,
        command.mandate_id,
        holder_id=command.holder_id,
    )
    if _active_assignment(state, command.formation_id, mandate_id=command.mandate_id) is None:
        raise DelegationError("formation_not_assigned", "formation is not assigned to mandate")
    capability = INTENT_CAPABILITY.get(command.intent_kind)
    if capability is None:
        raise DelegationError("unsupported_intent_kind", "delegated intent kind is unsupported")
    if capability not in mandate.get("capabilities", ()):
        raise DelegationError("capability_not_enabled", "delegated capability is not enabled")
    category = _validate_usage_budget(
        state,
        mandate,
        month=command.month,
        formation_id=command.formation_id,
        intent_kind=command.intent_kind,
    )
    return (
        "DelegatedIntentExecuted",
        {
            "mandate_id": command.mandate_id,
            "holder_id": command.holder_id,
            "formation_id": command.formation_id,
            "intent_kind": command.intent_kind,
            "usage_category": category,
        },
        "delegated intent executed and recorded",
    )


def _decide(
    world: Mapping[str, Any],
    state: Mapping[str, Any],
    command: DelegationCommand,
) -> tuple[str, dict[str, Any], str]:
    if isinstance(command, IssueMandateCommand):
        return _issue_mandate(world, state, command)
    if isinstance(command, UpdateMandateCapabilitiesCommand):
        return _update_capabilities(world, state, command)
    if isinstance(command, AssignFormationCommand):
        return _assign_formation(world, state, command)
    if isinstance(command, IssueOperationalOrderCommand):
        return _issue_operational_order(world, state, command)
    if isinstance(command, RecordObservationCommand):
        return _record_observation(world, state, command)
    if isinstance(command, StartOperationalOrderReturnCommand):
        return _start_operational_order_return(world, state, command)
    if isinstance(command, AdvanceOperationalOrderReturnCommand):
        return _advance_operational_order_return(world, state, command)
    if isinstance(command, CloseOperationalOrderCommand):
        return _close_operational_order(world, state, command)
    if isinstance(command, MarkMandateStaleCommand):
        return _mark_stale(world, state, command)
    if isinstance(command, TransferMandateCommand):
        return _transfer_mandate(world, state, command)
    if isinstance(command, RevokeMandateCommand):
        return _revoke_mandate(state, command)
    if isinstance(command, CompleteHandoverCommand):
        return _complete_handover(state, command)
    if isinstance(command, RecordIntentExecutionCommand):
        return _record_intent_execution(world, state, command)
    raise DelegationError("unknown_delegation_command", "unknown delegation command type")


def _required_payload(event_type: str, payload: Mapping[str, Any], fields: set[str]) -> None:
    if set(payload) != fields:
        raise DelegationError("invalid_ledger_event", f"{event_type} payload fields are invalid")


def _required_record(event_type: str, record: Mapping[str, Any], record_type: type[Any]) -> None:
    fields = set(getattr(record_type, "__dataclass_fields__", ()))
    if not fields or set(record) != fields:
        raise DelegationError("invalid_ledger_event", f"{event_type} record fields are invalid")


def _require_replay_mandate_status(
    state: Mapping[str, Any],
    mandate_id: str,
    allowed: set[str],
    *,
    event_type: str,
) -> dict[str, Any]:
    mandate = _mandate(state, mandate_id)
    if mandate.get("status") not in allowed:
        raise DelegationError(
            "invalid_ledger_event",
            f"{event_type} is impossible from the replay mandate status",
        )
    return mandate


def _validate_replay_observation_payload(
    *,
    category: str,
    subject_id: str,
    payload: Any,
) -> None:
    if (
        not subject_id
        or len(subject_id) > 128
        or any(not (character.isalnum() or character in "_-.:/") for character in subject_id)
    ):
        raise DelegationError("invalid_ledger_event", "observation subject id is not a stable domain id")
    if category == "enemy_contact" and subject_id not in _MVP_ENEMY_CONTACT_SUBJECTS:
        raise DelegationError("invalid_ledger_event", "enemy contact is outside the fixed MVP subjects")
    if not isinstance(payload, Mapping):
        raise DelegationError("invalid_ledger_event", "observation payload must be an object")
    band_values = {"low", "medium", "high"}
    if category == "own_local":
        if set(payload) != {"region", "control", "unrest_band", "misery_band"}:
            raise DelegationError("invalid_ledger_event", "local observation payload fields are invalid")
        if (
            payload.get("region") != subject_id
            or payload.get("control") != "controlled"
            or payload.get("unrest_band") not in band_values
            or payload.get("misery_band") not in band_values
        ):
            raise DelegationError("invalid_ledger_event", "local observation payload values are invalid")
        return

    if set(payload) != {
        "location",
        "status",
        "strength_band",
        "supply_band",
        "morale_band",
        "fatigue_band",
    }:
        raise DelegationError("invalid_ledger_event", "formation observation payload fields are invalid")
    if (
        payload.get("location") not in _OBSERVABLE_REGION_IDS
        or payload.get("status") not in _ARMY_STATUS_VALUES
        or any(
            payload.get(key) not in band_values
            for key in ("strength_band", "supply_band", "morale_band", "fatigue_band")
        )
    ):
        raise DelegationError("invalid_ledger_event", "formation observation payload values are invalid")


def _evolve_without_ledger(state: MutableMapping[str, Any], event: Mapping[str, Any]) -> None:
    event_type = str(event["event_type"])
    month = int(event["month"])
    payload = _object(event["payload"], code="invalid_ledger_event", message="event payload must be an object")

    if event_type == "MandateIssued":
        _required_payload(event_type, payload, {"mandate"})
        mandate = _object(payload["mandate"], code="invalid_ledger_event", message="mandate record is invalid")
        _required_record(event_type, mandate, DelegatedMandate)
        mandate_id = str(mandate.get("mandate_id", ""))
        if not mandate_id or mandate_id in state["mandates"]:
            raise DelegationError("invalid_ledger_event", "mandate event conflicts with replay state")
        template = get_mandate_template(str(mandate.get("template_id", "")))
        exact_template_fields = {
            "title": template.title,
            "office_id": template.office_id,
            "delegated_power_id": template.delegated_power_id,
            "budget_channel_id": template.budget_channel_id,
            "capabilities": list(template.capabilities),
            "jurisdiction_regions": list(template.jurisdiction_regions),
            "monthly_intent_budget": template.monthly_intent_budget,
            "max_operational_intents_per_formation": template.max_operational_intents_per_formation,
            "max_support_intents_per_formation": template.max_support_intents_per_formation,
            "status": "active",
            "issued_month": month,
            "revision": 1,
            "stale_month": None,
            "revoked_month": None,
        }
        if any(mandate.get(key) != value for key, value in exact_template_fields.items()):
            raise DelegationError("invalid_ledger_event", "mandate issue record violates its template")
        if not isinstance(mandate.get("holder_id"), str) or not str(mandate["holder_id"]).strip():
            raise DelegationError("invalid_ledger_event", "mandate issue record has no holder")
        for existing in state["mandates"].values():
            if not isinstance(existing, Mapping) or existing.get("status") != "active":
                continue
            if (
                existing.get("office_id") == template.office_id
                or existing.get("delegated_power_id") == template.delegated_power_id
            ):
                raise DelegationError("invalid_ledger_event", "mandate issue conflicts with active authority")
        if any(
            _active_assignment(state, formation_id) is not None
            for formation_id in template.default_formation_ids
        ):
            raise DelegationError("invalid_ledger_event", "mandate issue conflicts with active assignment")
        state["mandates"][mandate_id] = detached_json(mandate)
    elif event_type == "MandateCapabilitiesUpdated":
        _required_payload(event_type, payload, {"mandate_id", "capabilities"})
        mandate = _require_replay_mandate_status(
            state,
            str(payload["mandate_id"]),
            {"active"},
            event_type=event_type,
        )
        capabilities = payload["capabilities"]
        if not isinstance(capabilities, list):
            raise DelegationError("invalid_ledger_event", "capability event must contain a list")
        normalized = normalize_capabilities(capabilities)
        if capabilities != list(normalized) or capabilities == mandate.get("capabilities"):
            raise DelegationError("invalid_ledger_event", "capability event is not a canonical change")
        mandate["capabilities"] = list(normalized)
        mandate["revision"] = int(mandate.get("revision", 0)) + 1
    elif event_type == "FormationAssigned":
        _required_payload(event_type, payload, {"assignment"})
        assignment = _object(payload["assignment"], code="invalid_ledger_event", message="assignment record is invalid")
        _required_record(event_type, assignment, CommandAssignment)
        assignment_id = str(assignment.get("assignment_id", ""))
        if not assignment_id or assignment_id in state["command_assignments"]:
            raise DelegationError("invalid_ledger_event", "assignment event conflicts with replay state")
        mandate_id = str(assignment.get("mandate_id", ""))
        _require_replay_mandate_status(state, mandate_id, {"active"}, event_type=event_type)
        formation_id = str(assignment.get("formation_id", ""))
        if (
            not formation_id
            or assignment_id != f"assignment:{mandate_id}:{formation_id}"
            or assignment.get("status") != "active"
            or assignment.get("assigned_month") != month
            or assignment.get("released_month") is not None
            or _active_assignment(state, formation_id) is not None
        ):
            raise DelegationError("invalid_ledger_event", "assignment record violates command invariants")
        state["command_assignments"][assignment_id] = detached_json(assignment)
    elif event_type == "OperationalOrderIssued":
        _required_payload(event_type, payload, {"order"})
        order = _object(payload["order"], code="invalid_ledger_event", message="order record is invalid")
        _required_record(event_type, order, OperationalOrder)
        order_id = str(order.get("order_id", ""))
        if not order_id or order_id in state["operational_orders"]:
            raise DelegationError("invalid_ledger_event", "order event conflicts with replay state")
        mandate_id = str(order.get("mandate_id", ""))
        mandate = _require_replay_mandate_status(
            state,
            mandate_id,
            {"active"},
            event_type=event_type,
        )
        template = get_operational_order_template(order_id)
        exact_order_fields = {
            "title": template.title,
            "objective": template.objective,
            "assigned_formation_ids": list(template.assigned_formation_ids),
            "allowed_regions": list(template.allowed_regions),
            "cooperating_friendly_formation_ids": list(
                template.cooperating_friendly_formation_ids
            ),
            "expires_when": template.expires_when,
            "status": "active",
            "issued_month": month,
            "ended_month": None,
        }
        if (
            mandate.get("template_id") != template.mandate_template_id
            or any(order.get(key) != value for key, value in exact_order_fields.items())
            or any(
                _active_assignment(state, formation_id, mandate_id=mandate_id) is None
                for formation_id in template.assigned_formation_ids
            )
        ):
            raise DelegationError("invalid_ledger_event", "operational order violates command invariants")
        state["operational_orders"][order_id] = detached_json(order)
    elif event_type == "OperationalOrderReturnStarted":
        _required_payload(
            event_type,
            payload,
            {"mandate_id", "order_id", "resolution_code", "cause_id"},
        )
        mandate_id = str(payload.get("mandate_id", ""))
        _require_replay_mandate_status(
            state,
            mandate_id,
            {"active", "stale_holder", "revoked"},
            event_type=event_type,
        )
        order_id = str(payload.get("order_id", ""))
        order = _operational_order(state, order_id, mandate_id=mandate_id)
        cause_id = str(payload.get("cause_id", ""))
        if (
            order.get("status") != "active"
            or order.get("expires_when") != CAPITAL_RELIEF_RESOLUTION_CODE
            or payload.get("resolution_code") != CAPITAL_RELIEF_RESOLUTION_CODE
            or not _valid_jisi_resolution_cause(cause_id, resolved_month=month)
        ):
            raise DelegationError("invalid_ledger_event", "operational order return event is impossible")
        order["status"] = "returning"
        order["return_started_month"] = month
        order["resolution_code"] = CAPITAL_RELIEF_RESOLUTION_CODE
    elif event_type == "OperationalOrderReturnAdvanced":
        _required_payload(
            event_type,
            payload,
            {
                "mandate_id",
                "order_id",
                "formation_id",
                "origin_region_id",
                "target_region_id",
                "provenance",
            },
        )
        mandate_id = str(payload.get("mandate_id", ""))
        _require_replay_mandate_status(
            state,
            mandate_id,
            {"active", "stale_holder", "revoked"},
            event_type=event_type,
        )
        order_id = str(payload.get("order_id", ""))
        order = _operational_order(state, order_id, mandate_id=mandate_id)
        formation_id = str(payload.get("formation_id", ""))
        origin_region_id = str(payload.get("origin_region_id", ""))
        target_region_id = str(payload.get("target_region_id", ""))
        return_started_month = order.get("return_started_month")
        if (
            order_id != CAPITAL_RELIEF_ORDER_ID
            or order.get("status") != "returning"
            or isinstance(return_started_month, bool)
            or not isinstance(return_started_month, int)
            or month < return_started_month
            or not formation_id
            or formation_id not in order.get("assigned_formation_ids", ())
            or _active_assignment(state, formation_id, mandate_id=mandate_id) is None
            or payload.get("provenance") != INSTITUTIONAL_RETURN_PROVENANCE
            or capital_relief_return_target(origin_region_id) != target_region_id
        ):
            raise DelegationError(
                "invalid_ledger_event",
                "institutional return advance event violates lifecycle invariants",
            )
        previous_advances = [
            previous
            for previous in state["ledger"]
            if isinstance(previous, Mapping)
            and previous.get("event_type") == "OperationalOrderReturnAdvanced"
            and isinstance(previous.get("payload"), Mapping)
            and previous["payload"].get("mandate_id") == mandate_id
            and previous["payload"].get("order_id") == order_id
            and previous["payload"].get("formation_id") == formation_id
        ]
        if any(previous.get("month") == month for previous in previous_advances):
            raise DelegationError(
                "invalid_ledger_event",
                "institutional return advance repeats within one month",
            )
        if previous_advances:
            previous_payload = previous_advances[-1]["payload"]
            if previous_payload.get("target_region_id") != origin_region_id:
                raise DelegationError(
                    "invalid_ledger_event",
                    "institutional return advance route is discontinuous",
                )
    elif event_type == "OperationalOrderClosed":
        _required_payload(event_type, payload, {"mandate_id", "order_id", "cause_id"})
        mandate_id = str(payload.get("mandate_id", ""))
        _require_replay_mandate_status(
            state,
            mandate_id,
            {"active", "stale_holder", "revoked"},
            event_type=event_type,
        )
        order_id = str(payload.get("order_id", ""))
        order = _operational_order(state, order_id, mandate_id=mandate_id)
        cause_id = str(payload.get("cause_id", "")).strip()
        if order.get("status") != "returning" or not cause_id or len(cause_id) > 160:
            raise DelegationError("invalid_ledger_event", "operational order close event is impossible")
        order["status"] = "closed"
        order["ended_month"] = month
        order["closed_month"] = month
    elif event_type == "ObservationRecorded":
        _required_payload(event_type, payload, {"observation"})
        observation = _object(
            payload["observation"],
            code="invalid_ledger_event",
            message="observation record is invalid",
        )
        _required_record(event_type, observation, PowerObservation)
        mandate_id = str(observation.get("mandate_id", ""))
        _require_replay_mandate_status(state, mandate_id, {"active"}, event_type=event_type)
        category = str(observation.get("category", ""))
        subject_id = str(observation.get("subject_id", ""))
        expected_subject_kind = "region" if category == "own_local" else "formation"
        if (
            category not in OBSERVATION_SOURCE
            or not subject_id
            or observation.get("observation_id") != f"observation-{event['sequence']:06d}"
            or observation.get("subject_kind") != expected_subject_kind
            or observation.get("source") != OBSERVATION_SOURCE[category]
            or observation.get("observed_month") != month
            or observation.get("freshness") != "current"
            or observation.get("confidence") != OBSERVATION_CONFIDENCE[category]
            or observation.get("commandable") is not (category == "own_formation")
        ):
            raise DelegationError("invalid_ledger_event", "observation record violates source invariants")
        _validate_replay_observation_payload(
            category=category,
            subject_id=subject_id,
            payload=observation.get("payload"),
        )
        if category == "own_formation" and _active_assignment(
            state,
            subject_id,
            mandate_id=mandate_id,
        ) is None:
            raise DelegationError("invalid_ledger_event", "own formation observation has no assignment")
        if category == "friendly_formation" and not any(
            subject_id in order.get("cooperating_friendly_formation_ids", ())
            for order in _active_orders(state, mandate_id)
        ):
            raise DelegationError("invalid_ledger_event", "friendly observation has no shared order")
        key = "|".join(
            (
                str(observation.get("mandate_id", "")),
                str(observation.get("category", "")),
                str(observation.get("subject_id", "")),
            )
        )
        if key == "||":
            raise DelegationError("invalid_ledger_event", "observation event has no identity")
        state["observation_contacts"][key] = detached_json(observation)
    elif event_type == "DelegatedIntentExecuted":
        _required_payload(
            event_type,
            payload,
            {"mandate_id", "holder_id", "formation_id", "intent_kind", "usage_category"},
        )
        mandate_id = str(payload["mandate_id"])
        formation_id = str(payload["formation_id"])
        category = str(payload["usage_category"])
        mandate = _require_replay_mandate_status(
            state,
            mandate_id,
            {"active"},
            event_type=event_type,
        )
        intent_kind = str(payload["intent_kind"])
        expected_category = INTENT_CATEGORY.get(intent_kind)
        capability = INTENT_CAPABILITY.get(intent_kind)
        if (
            payload.get("holder_id") != mandate.get("holder_id")
            or _active_assignment(state, formation_id, mandate_id=mandate_id) is None
            or capability is None
            or capability not in mandate.get("capabilities", ())
            or category != expected_category
        ):
            raise DelegationError("invalid_ledger_event", "intent event violates delegated authority")
        try:
            _validate_usage_budget(
                state,
                mandate,
                month=month,
                formation_id=formation_id,
                intent_kind=intent_kind,
            )
        except DelegationError as exc:
            raise DelegationError("invalid_ledger_event", "intent event exceeds its replay budget") from exc
        key = _usage_key(mandate_id, month)
        row = state["action_usage"].setdefault(
            key,
            {"month": month, "mandate_id": mandate_id, "total": 0, "formations": {}},
        )
        row["total"] = int(row.get("total", 0)) + 1
        formation = row["formations"].setdefault(
            formation_id,
            {"operational": 0, "support": 0},
        )
        if category in {"operational", "support"}:
            formation[category] = int(formation.get(category, 0)) + 1
    elif event_type == "MandateStaled":
        _required_payload(event_type, payload, {"mandate_id", "reason"})
        mandate = _require_replay_mandate_status(
            state,
            str(payload["mandate_id"]),
            {"active"},
            event_type=event_type,
        )
        if payload.get("reason") != "holder_replaced":
            raise DelegationError("invalid_ledger_event", "mandate stale reason is invalid")
        mandate["status"] = "stale_holder"
        mandate["stale_month"] = month
    elif event_type == "MandateTransferred":
        _required_payload(
            event_type,
            payload,
            {"mandate_id", "previous_holder_id", "holder_id"},
        )
        mandate = _require_replay_mandate_status(
            state,
            str(payload["mandate_id"]),
            {"stale_holder"},
            event_type=event_type,
        )
        holder_id = payload.get("holder_id")
        if (
            mandate.get("holder_id") != payload["previous_holder_id"]
            or not isinstance(holder_id, str)
            or not holder_id.strip()
            or holder_id == payload["previous_holder_id"]
        ):
            raise DelegationError("invalid_ledger_event", "transfer previous holder does not match replay state")
        mandate["holder_id"] = holder_id
        mandate["status"] = "active"
        mandate["revision"] = int(mandate.get("revision", 0)) + 1
    elif event_type == "MandateRevoked":
        _required_payload(event_type, payload, {"mandate_id"})
        mandate = _require_replay_mandate_status(
            state,
            str(payload["mandate_id"]),
            {"active", "stale_holder"},
            event_type=event_type,
        )
        mandate["status"] = "revoked"
        mandate["revoked_month"] = month
    elif event_type == "HandoverCompleted":
        _required_payload(event_type, payload, {"mandate_id", "assignment_ids", "order_ids"})
        mandate_id = str(payload["mandate_id"])
        _require_replay_mandate_status(
            state,
            mandate_id,
            {"revoked"},
            event_type=event_type,
        )
        expected_assignment_ids = sorted(
            str(row["assignment_id"])
            for row in state["command_assignments"].values()
            if isinstance(row, Mapping)
            and row.get("mandate_id") == mandate_id
            and row.get("status") == "active"
        )
        expected_order_ids = sorted(
            str(row["order_id"])
            for row in state["operational_orders"].values()
            if isinstance(row, Mapping)
            and row.get("mandate_id") == mandate_id
            and row.get("status") in {"active", "returning"}
        )
        if (
            not expected_assignment_ids
            or payload.get("assignment_ids") != expected_assignment_ids
            or payload.get("order_ids") != expected_order_ids
        ):
            raise DelegationError("invalid_ledger_event", "handover payload is not the active replay closure")
        for assignment_id in payload["assignment_ids"]:
            assignment = state["command_assignments"].get(str(assignment_id))
            if not isinstance(assignment, dict) or assignment.get("mandate_id") != mandate_id:
                raise DelegationError("invalid_ledger_event", "handover assignment is invalid")
            assignment["status"] = "released"
            assignment["released_month"] = month
        for order_id in payload["order_ids"]:
            order = state["operational_orders"].get(str(order_id))
            if not isinstance(order, dict) or order.get("mandate_id") != mandate_id:
                raise DelegationError("invalid_ledger_event", "handover order is invalid")
            order["status"] = "ended"
            order["ended_month"] = month
    else:
        raise DelegationError("invalid_ledger_event", f"unsupported delegation event: {event_type}")


def _replay_validated(events: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    state = empty_delegation_state()
    for event in events:
        _evolve_without_ledger(state, event)
        state["ledger"].append(detached_json(event))
    return state


def replay_delegation_ledger(
    events: Sequence[Mapping[str, Any]],
    *,
    expected_digest: str | None = None,
    expected_event_count: int | None = None,
) -> dict[str, Any]:
    validated = validate_ledger(
        events,
        expected_digest=expected_digest,
        expected_event_count=expected_event_count,
    )
    return _replay_validated(validated)


def validate_delegation_state(state: Mapping[str, Any]) -> dict[str, Any]:
    if not isinstance(state, Mapping) or set(state) != _STATE_FIELDS:
        raise DelegationError("invalid_delegation_state", "delegated command state fields are invalid")
    if state.get("schema_version") != DELEGATION_SCHEMA_VERSION:
        raise DelegationError("invalid_delegation_state", "delegated command state schema is invalid")
    for key in (
        "mandates",
        "command_assignments",
        "operational_orders",
        "observation_contacts",
        "action_usage",
    ):
        if not isinstance(state.get(key), Mapping):
            raise DelegationError("invalid_delegation_state", f"delegated command {key} is invalid")
    if not isinstance(state.get("ledger"), list):
        raise DelegationError("invalid_delegation_state", "delegated command ledger is invalid")
    clean = detached_json(dict(state))
    if not isinstance(clean, dict):
        raise DelegationError("invalid_delegation_state", "delegated command state is not an object")
    validated_events = validate_ledger(clean["ledger"])
    replayed = _replay_validated(validated_events)
    if detached_json(clean) != detached_json(replayed):
        raise DelegationError("invalid_delegation_state", "delegated command state differs from ledger replay")
    return clean


def initialize_delegated_command(world: MutableMapping[str, Any]) -> dict[str, Any]:
    """Explicitly install the absent-by-default delegation state."""

    if not isinstance(world, MutableMapping):
        raise TypeError("world must be mutable")
    if DELEGATION_STATE_KEY not in world:
        state = empty_delegation_state()
        world[DELEGATION_STATE_KEY] = state
        return detached_json(state)  # type: ignore[return-value]
    existing = world[DELEGATION_STATE_KEY]
    return validate_delegation_state(existing)


def handle_delegation_command(
    world: MutableMapping[str, Any],
    command: DelegationCommand,
) -> DelegationCommandResult:
    """Atomically decide, evolve, and append one accepted command event."""

    try:
        if DELEGATION_STATE_KEY not in world:
            raise DelegationError("delegation_not_initialized", "delegated command state is not initialized")
        state = validate_delegation_state(world[DELEGATION_STATE_KEY])
        if not isinstance(command.command_id, str) or not command.command_id.strip():
            raise DelegationError("invalid_command_id", "delegation command id must be non-empty")
        if len(command.command_id.strip()) > 128:
            raise DelegationError("invalid_command_id", "delegation command id exceeds 128 characters")
        existing_event = next(
            (
                event
                for event in state["ledger"]
                if event["command_id"] == command.command_id.strip()
            ),
            None,
        )
        if existing_event is not None:
            payload = existing_event.get("payload")
            observation = payload.get("observation") if isinstance(payload, Mapping) else None
            exact_observation_replay = bool(
                isinstance(command, RecordObservationCommand)
                and not isinstance(command.month, bool)
                and isinstance(command.month, int)
                and command.month >= 0
                and existing_event.get("event_type") == "ObservationRecorded"
                and existing_event.get("month") == command.month
                and isinstance(observation, Mapping)
                and observation.get("mandate_id") == command.mandate_id
                and observation.get("category") == str(command.category).strip()
                and observation.get("subject_id") == str(command.subject_id).strip()
            )
            if exact_observation_replay:
                domain_event = make_delegation_event("ObservationRecorded", payload)
                return DelegationCommandResult(
                    accepted=True,
                    error_code=None,
                    message="power observation already recorded",
                    event=detached_json(existing_event),  # type: ignore[arg-type]
                    domain_event=domain_event,
                )
            raise DelegationError("duplicate_command_id", "delegation command id was already accepted")
        _command_metadata(world, command)
        event_type, payload, message = _decide(world, state, command)
        domain_event = make_delegation_event(event_type, payload)
        event = build_typed_event_record(
            state["ledger"],
            command_id=command.command_id,
            month=command.month,
            event=domain_event,
        )
        next_state = detached_json(state)
        if not isinstance(next_state, dict):
            raise AssertionError("delegation state must remain an object")
        _evolve_without_ledger(next_state, event)
        next_state["ledger"].append(detached_json(event))
        validated = validate_delegation_state(next_state)
    except DelegationError as exc:
        return DelegationCommandResult(
            accepted=False,
            error_code=exc.code,
            message=str(exc),
            event=None,
            domain_event=None,
        )
    world[DELEGATION_STATE_KEY] = validated
    return DelegationCommandResult(
        accepted=True,
        error_code=None,
        message=message,
        event=detached_json(event),  # type: ignore[arg-type]
        domain_event=domain_event,
    )


def active_assignment_for_formation(
    world: Mapping[str, Any],
    formation_id: str,
) -> dict[str, Any] | None:
    state = world.get(DELEGATION_STATE_KEY)
    if state is None:
        return None
    validated = validate_delegation_state(state)
    row = _active_assignment(validated, formation_id)
    result = detached_json(row) if row is not None else None
    return result if isinstance(result, dict) else None


def effective_mandate_status(world: Mapping[str, Any], mandate_id: str) -> str:
    """Project holder mismatch as stale before its explicit ledger reconcile."""

    state = world.get(DELEGATION_STATE_KEY)
    if state is None:
        raise DelegationError("delegation_not_initialized", "delegated command state is not initialized")
    validated = validate_delegation_state(state)
    mandate = _mandate(validated, mandate_id)
    status = str(mandate.get("status", "unknown"))
    if status != "active":
        return status
    holder_id = str(mandate.get("holder_id", ""))
    current_holder = _current_holder(world, str(mandate.get("office_id", "")))
    if current_holder != holder_id or not _active_holder(world, holder_id):
        return "stale_holder"
    return "active"


def start_capital_relief_return_if_resolved(
    world: MutableMapping[str, Any],
    *,
    cause_id: str,
) -> tuple[DelegationCommandResult, ...]:
    """Start every matching active order whose committed Jisi fact is eligible."""

    raw_state = world.get(DELEGATION_STATE_KEY)
    if raw_state is None:
        return ()
    state = validate_delegation_state(raw_state)
    if not _matching_committed_jisi_record(world, str(cause_id).strip()):
        return ()
    active_campaign = world.get("active_campaign")
    if isinstance(active_campaign, Mapping) and active_campaign.get("campaign_id") == _JISI_CAMPAIGN_ID:
        return ()
    regions = world.get("regions")
    capital = regions.get(_CAPITAL_REGION_ID) if isinstance(regions, Mapping) else None
    if not isinstance(capital, Mapping) or capital.get("controller_id") != "ming":
        return ()
    armies = world.get("armies")
    raiders = armies.get(_JISI_RAIDERS_ID) if isinstance(armies, Mapping) else None
    if isinstance(raiders, Mapping) and raiders.get("status") != "offstage":
        return ()
    results: list[DelegationCommandResult] = []
    orders = sorted(
        (
            row
            for row in state["operational_orders"].values()
            if isinstance(row, Mapping)
            and row.get("order_id") == CAPITAL_RELIEF_ORDER_ID
            and row.get("status") == "active"
        ),
        key=lambda row: str(row.get("mandate_id", "")),
    )
    for order in orders:
        mandate_id = str(order.get("mandate_id", ""))
        result = handle_delegation_command(
            world,
            StartOperationalOrderReturnCommand(
                command_id=_lifecycle_command_id(
                    "return",
                    order_id=CAPITAL_RELIEF_ORDER_ID,
                    mandate_id=mandate_id,
                    cause_id=str(cause_id),
                ),
                month=int(world.get("month", 0) or 0),
                mandate_id=mandate_id,
                cause_id=str(cause_id),
            ),
        )
        if not result.accepted:
            raise DelegationError(result.error_code or "order_return_failed", result.message)
        results.append(result)
    return tuple(results)


def capital_relief_lifecycle_pending(world: Mapping[str, Any]) -> bool:
    """Whether a Jisi completion can still advance a temporary relief order.

    This is a cheap transaction-boundary predicate for the campaign driver.
    It deliberately ignores holder effectiveness: an issued active/returning
    order remains lifecycle-owned until its explicit handover or closure.
    """

    raw_state = world.get(DELEGATION_STATE_KEY)
    if raw_state is None:
        return False
    state = validate_delegation_state(raw_state)
    return any(
        isinstance(row, Mapping)
        and row.get("order_id") == CAPITAL_RELIEF_ORDER_ID
        and row.get("status") in {"active", "returning"}
        for row in state["operational_orders"].values()
    )


def close_returned_operational_orders(
    world: MutableMapping[str, Any],
    *,
    cause_id: str,
    mandate_id: str | None = None,
) -> tuple[DelegationCommandResult, ...]:
    """Close eligible returning orders without releasing their assignments."""

    raw_state = world.get(DELEGATION_STATE_KEY)
    if raw_state is None:
        return ()
    state = validate_delegation_state(raw_state)
    armies = world.get("armies")
    if not isinstance(armies, Mapping):
        return ()
    results: list[DelegationCommandResult] = []
    orders = sorted(
        (
            row
            for row in state["operational_orders"].values()
            if isinstance(row, Mapping)
            and row.get("status") == "returning"
            and (mandate_id is None or row.get("mandate_id") == mandate_id)
        ),
        key=lambda row: (str(row.get("mandate_id", "")), str(row.get("order_id", ""))),
    )
    for order in orders:
        assigned = tuple(str(value) for value in order.get("assigned_formation_ids", ()))
        if not assigned or any(
            not isinstance(armies.get(formation_id), Mapping)
            or armies[formation_id].get("location") != CAPITAL_RELIEF_HOME_REGION_ID
            for formation_id in assigned
        ):
            continue
        clean_mandate_id = str(order.get("mandate_id", ""))
        order_id = str(order.get("order_id", ""))
        result = handle_delegation_command(
            world,
            CloseOperationalOrderCommand(
                command_id=_lifecycle_command_id(
                    "close",
                    order_id=order_id,
                    mandate_id=clean_mandate_id,
                    cause_id=str(cause_id),
                ),
                month=int(world.get("month", 0) or 0),
                mandate_id=clean_mandate_id,
                cause_id=str(cause_id),
                order_id=order_id,
            ),
        )
        if not result.accepted:
            raise DelegationError(result.error_code or "order_close_failed", result.message)
        results.append(result)
    return tuple(results)


def delegation_ledger_digest(world: Mapping[str, Any]) -> str:
    state = world.get(DELEGATION_STATE_KEY)
    if state is None:
        raise DelegationError("delegation_not_initialized", "delegated command state is not initialized")
    validated = validate_delegation_state(state)
    return ledger_digest(validated["ledger"])


def delegation_state_digest(world: Mapping[str, Any]) -> str:
    state = world.get(DELEGATION_STATE_KEY)
    if state is None:
        raise DelegationError("delegation_not_initialized", "delegated command state is not initialized")
    return canonical_digest(validate_delegation_state(state))


__all__ = [
    "DELEGATION_STATE_KEY",
    "INSTITUTIONAL_RETURN_PROVENANCE",
    "active_assignment_for_formation",
    "capital_relief_lifecycle_pending",
    "close_returned_operational_orders",
    "delegation_ledger_digest",
    "delegation_state_digest",
    "effective_mandate_status",
    "empty_delegation_state",
    "handle_delegation_command",
    "initialize_delegated_command",
    "replay_delegation_ledger",
    "start_capital_relief_return_if_resolved",
    "validate_delegation_state",
]
