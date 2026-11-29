"""Deterministic validation for Grand Secretary ticket drafts."""

from __future__ import annotations

from dataclasses import dataclass

from .proposal_validator import ProposalValidation, validate_proposal
from .ticketing import TicketDraft


@dataclass(frozen=True)
class TicketValidation:
    ok: bool
    errors: list[str]
    warnings: list[str]
    recommended_ok: bool
    recommended_errors: list[str]
    recommended_warnings: list[str]
    batch_errors: list[str]
    batch_warnings: list[str]
    proposal_validations: list[ProposalValidation]
    action_strings: list[str]
    recommended_action_strings: list[str]


@dataclass(frozen=True)
class DeliveryCommandConflicts:
    errors: list[str]
    warnings: list[str]


def _unique_messages(messages: list[str]) -> list[str]:
    return list(dict.fromkeys(messages))


def _cost_for_action(action) -> float:
    if action.kind in {"募兵", "练兵", "配械", "补给"}:
        return float(action.amount)
    if action.kind in {"进军", "攻击"}:
        return 0.0
    from ming_sketch import order_cost

    return order_cost(action.kind, action.amount)


def _command_key(command: str) -> tuple[str, str | None, int, str | None, str | None] | tuple[str, str]:
    from ming_sketch import parse_action

    try:
        action = parse_action(command)
    except ValueError:
        return ("raw", command.strip())
    return (
        str(action.kind),
        action.province,
        int(action.amount),
        action.actor,
        action.target,
    )


def _command_family_key(command: str) -> tuple[str, str | None, str | None, str | None] | tuple[str, str]:
    from ming_sketch import parse_action

    try:
        action = parse_action(command)
    except ValueError:
        return ("raw", command.strip())
    return (
        str(action.kind),
        action.province,
        action.actor,
        action.target,
    )


def _edict_command_keys(world: dict, bucket: str) -> set[tuple]:
    keys: set[tuple] = set()
    for raw in world.get(bucket, []):
        if not isinstance(raw, dict):
            continue
        if bucket == "edict_queue" and str(raw.get("status", "pending")) != "pending":
            continue
        command = str(raw.get("command", "")).strip()
        if command:
            keys.add(_command_key(command))
    return keys


def _edict_command_family_keys(world: dict, bucket: str) -> set[tuple]:
    keys: set[tuple] = set()
    for raw in world.get(bucket, []):
        if not isinstance(raw, dict):
            continue
        if bucket == "edict_queue" and str(raw.get("status", "pending")) != "pending":
            continue
        command = str(raw.get("command", "")).strip()
        if command:
            keys.add(_command_family_key(command))
    return keys


def delivery_conflicts_for_commands(
    world: dict,
    commands: list[str],
    *,
    label: str,
) -> DeliveryCommandConflicts:
    """Find duplicate delivery conflicts for command strings.

    Repeated edicts can be intentional in the monthly workflow. Pending or
    previously executed duplicates are therefore warnings, not hard blockers.
    The Grand Secretary context still exposes edict history so the model can
    avoid repeats when they are not desired.
    """

    pending_edict_keys = _edict_command_keys(world, "edict_queue")
    executed_edict_keys = _edict_command_keys(world, "edict_log")
    pending_edict_family_keys = _edict_command_family_keys(world, "edict_queue")
    executed_edict_family_keys = _edict_command_family_keys(world, "edict_log")
    errors: list[str] = []
    warnings: list[str] = []
    for command in commands:
        command_key = _command_key(command)
        family_key = _command_family_key(command)
        if command_key in pending_edict_keys:
            warnings.append(f"{label} already pending delivery: {command}")
        elif family_key in pending_edict_family_keys:
            warnings.append(f"{label} action target already pending delivery: {command}")
        elif command_key in executed_edict_keys:
            warnings.append(f"{label} was already executed before: {command}")
        elif family_key in executed_edict_family_keys:
            warnings.append(f"{label} action target was already executed before: {command}")
    return DeliveryCommandConflicts(errors=errors, warnings=warnings)


def validate_ticket(world: dict, ticket: TicketDraft) -> TicketValidation:
    """Validate a ticket while keeping recommended-approval semantics separate."""

    from ming_sketch import parse_action, plan_orders

    errors: list[str] = []
    warnings: list[str] = []
    recommended_errors: list[str] = []
    recommended_warnings: list[str] = []
    batch_errors: list[str] = []
    batch_warnings: list[str] = []
    validations: list[ProposalValidation] = []
    action_strings: list[str] = []
    recommended_action_strings: list[str] = []

    if ticket.recommended_index < 0 or ticket.recommended_index >= len(ticket.proposals):
        errors.append("recommended_index out of range")
        recommended_errors.append("recommended_index out of range")

    for index, proposal in enumerate(ticket.proposals):
        validation = validate_proposal(world, proposal)
        validations.append(validation)
        warnings.extend(f"proposal {index + 1}: {message}" for message in validation.warnings)
        errors.extend(f"proposal {index + 1}: {message}" for message in validation.errors)
        action_strings.extend(validation.action_strings)
        if index == ticket.recommended_index:
            recommended_action_strings = list(validation.action_strings)
            recommended_errors.extend(validation.errors)
            recommended_warnings.extend(validation.warnings)

    recommended_parsed_actions = []
    recommended_conflicts = delivery_conflicts_for_commands(
        world,
        recommended_action_strings,
        label="recommended command",
    )
    recommended_errors.extend(recommended_conflicts.errors)
    recommended_warnings.extend(recommended_conflicts.warnings)
    for command in recommended_action_strings:
        try:
            recommended_parsed_actions.append(parse_action(command))
        except ValueError as exc:
            recommended_errors.append(f"recommended command not parseable: {exc}")

    if recommended_parsed_actions:
        try:
            plan_orders(recommended_parsed_actions)
        except ValueError as exc:
            recommended_errors.append(f"recommended plan invalid: {exc}")
        # Hard backstop, scoped to the recommended proposal only: suggested_max_amount
        # and safe_total_spend_ceiling are advisory prompt text, and real-tunnel testing
        # showed a small model does not reliably self-police against them. Reject a
        # recommended proposal that would overspend the treasury outright, rather than
        # only warning (batch_warnings) after the fact.
        recommended_cost = sum(_cost_for_action(action) for action in recommended_parsed_actions)
        treasury = float(world.get("treasury", 0.0))
        if recommended_cost > treasury + 1e-9:
            recommended_errors.append(
                f"recommended proposal cost {round(recommended_cost)} exceeds current treasury {round(treasury)}"
            )

    parsed_actions = []
    batch_conflicts = delivery_conflicts_for_commands(
        world,
        action_strings,
        label="ticket command",
    )
    batch_errors.extend(batch_conflicts.errors)
    batch_warnings.extend(batch_conflicts.warnings)
    for command in action_strings:
        try:
            parsed_actions.append(parse_action(command))
        except ValueError as exc:
            batch_errors.append(f"ticket command not parseable: {exc}")

    if parsed_actions:
        try:
            plan_orders(parsed_actions)
        except ValueError as exc:
            batch_errors.append(f"ticket batch plan invalid: {exc}")
        total_cost = sum(_cost_for_action(action) for action in parsed_actions)
        treasury = float(world.get("treasury", 0.0))
        if total_cost > treasury + 1e-9:
            batch_warnings.append(f"ticket cost {round(total_cost)} exceeds current treasury {round(treasury)}")

    errors.extend(batch_errors)
    warnings.extend(batch_warnings)

    errors = _unique_messages(errors)
    warnings = _unique_messages(warnings)
    recommended_errors = _unique_messages(recommended_errors)
    recommended_warnings = _unique_messages(recommended_warnings)
    batch_errors = _unique_messages(batch_errors)
    batch_warnings = _unique_messages(batch_warnings)

    return TicketValidation(
        ok=not errors,
        errors=errors,
        warnings=warnings,
        recommended_ok=not recommended_errors,
        recommended_errors=recommended_errors,
        recommended_warnings=recommended_warnings,
        batch_errors=batch_errors,
        batch_warnings=batch_warnings,
        proposal_validations=validations,
        action_strings=action_strings,
        recommended_action_strings=recommended_action_strings,
    )


__all__ = ["DeliveryCommandConflicts", "TicketValidation", "delivery_conflicts_for_commands", "validate_ticket"]
