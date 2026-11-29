"""Committed campaign/battle producers for bounded delegation contacts.

This backend-only seam reads a candidate world after a campaign setup or battle
fact has committed to that candidate.  It never exposes the candidate to a
model and never writes ``observation_contacts`` directly: every snapshot goes
through :class:`RecordObservationCommand` and the canonical delegation ledger.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping, MutableMapping, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

from ming_world_engine.domain.powers import are_hostile_camps

from .models import DelegationCommandResult, DelegationError, RecordObservationCommand
from .reducer import (
    DELEGATION_STATE_KEY,
    effective_mandate_status,
    handle_delegation_command,
    validate_delegation_state,
)


MVP_COMMITTED_CONTACT_SUBJECTS = frozenset({"houjin_main", "jisi_raiders"})
COMMITTED_CONTACT_CAUSE_KINDS = frozenset({"battle", "campaign"})
_CONTACT_CANDIDATE_ID: ContextVar[int | None] = ContextVar(
    "mwe_committed_contact_candidate_id",
    default=None,
)


@contextmanager
def committed_contact_candidate(world: Mapping[str, Any]) -> Iterator[None]:
    """Mark one already-detached outer candidate for nested fact producers."""

    token = _CONTACT_CANDIDATE_ID.set(id(world))
    try:
        yield
    finally:
        _CONTACT_CANDIDATE_ID.reset(token)


def is_committed_contact_candidate(world: Mapping[str, Any]) -> bool:
    return _CONTACT_CANDIDATE_ID.get() == id(world)


def committed_contact_command_id(
    *,
    cause_kind: str,
    cause_id: str,
    mandate_id: str,
    subject_id: str,
) -> str:
    """Build the frozen cause-derived command identity, failing if unbounded."""

    values = tuple(str(value).strip() for value in (cause_kind, cause_id, mandate_id, subject_id))
    if any(not value for value in values):
        raise DelegationError("invalid_contact_cause", "committed contact identity is incomplete")
    command_id = f"contact:{values[0]}:{values[1]}:{values[2]}:{values[3]}"
    if len(command_id) > 128:
        raise DelegationError("invalid_command_id", "committed contact command id exceeds 128 characters")
    return command_id


def _power_camp(world: Mapping[str, Any], power_id: str) -> str:
    powers = world.get("powers")
    power = powers.get(power_id) if isinstance(powers, Mapping) else None
    return str(power.get("camp_id", "")) if isinstance(power, Mapping) else ""


def _cause_is_committed(
    world: Mapping[str, Any],
    *,
    cause_kind: str,
    cause_id: str,
    subject_id: str,
) -> bool:
    if cause_kind == "battle":
        rows = world.get("battle_log")
        if not isinstance(rows, Sequence) or isinstance(rows, (str, bytes)):
            return False
        return any(
            isinstance(row, Mapping)
            and row.get("battle_id") == cause_id
            and subject_id
            in {
                str(row.get("attacker_id", "")),
                str(row.get("defender_id", "")),
                *(str(value) for value in row.get("attacker_support_ids", ()) if isinstance(value, str)),
            }
            for row in rows
        )
    if cause_kind == "campaign":
        active = world.get("active_campaign")
        if isinstance(active, Mapping) and active.get("campaign_id") == "jisi_lubian":
            expected = f"jisi_lubian:{int(active.get('started_month', 0) or 0)}:{int(active.get('day', 0) or 0)}"
            if cause_id == expected and subject_id == "jisi_raiders":
                return True
        history = world.get("campaign_log")
        if not isinstance(history, Sequence) or isinstance(history, (str, bytes)):
            return False
        return subject_id == "jisi_raiders" and any(
            isinstance(row, Mapping)
            and row.get("campaign_id") == "jisi_lubian"
            and row.get("terminal_status") == "resolved"
            and cause_id
            == f"jisi_lubian:{int(row.get('started_month', 0) or 0)}:0"
            for row in history
        )
    return False


def _contact_scope(mandate: Mapping[str, Any], state: Mapping[str, Any]) -> set[str]:
    regions = {str(value) for value in mandate.get("jurisdiction_regions", ())}
    mandate_id = str(mandate.get("mandate_id", ""))
    for order in state["operational_orders"].values():
        if (
            isinstance(order, Mapping)
            and order.get("mandate_id") == mandate_id
            and order.get("status") in {"active", "returning"}
        ):
            regions.update(str(value) for value in order.get("allowed_regions", ()))
    return regions


def committed_contact_production_enabled(world: Mapping[str, Any]) -> bool:
    """Whether this world has at least one effective producer consumer."""

    raw_state = world.get(DELEGATION_STATE_KEY)
    if raw_state is None:
        return False
    state = validate_delegation_state(raw_state)
    return any(
        isinstance(row, Mapping)
        and effective_mandate_status(world, str(mandate_id)) == "active"
        for mandate_id, row in state["mandates"].items()
    )


def committed_contact_transaction_required(
    world: Mapping[str, Any],
    subject_ids: Sequence[str],
) -> bool:
    """Whether the prospective fact can produce an MVP contact.

    Battle resolution is a hot path.  Reject irrelevant subjects before
    validating the delegation ledger or copying the world, then reproduce the
    producer's active-mandate, scope, and hostility gates for the remaining
    bounded set.  The committed fact itself is checked only after resolution.
    """

    candidates = tuple(
        dict.fromkeys(
            subject_id
            for raw_subject_id in subject_ids
            if (subject_id := str(raw_subject_id).strip()) in MVP_COMMITTED_CONTACT_SUBJECTS
        )
    )
    if not candidates:
        return False
    raw_state = world.get(DELEGATION_STATE_KEY)
    armies = world.get("armies")
    if raw_state is None or not isinstance(armies, Mapping):
        return False
    state = validate_delegation_state(raw_state)
    for mandate_id in sorted(str(value) for value in state["mandates"]):
        mandate = state["mandates"].get(mandate_id)
        if not isinstance(mandate, Mapping) or effective_mandate_status(world, mandate_id) != "active":
            continue
        observer_camp = _power_camp(world, str(mandate.get("delegated_power_id", "")))
        scope = _contact_scope(mandate, state)
        for subject_id in candidates:
            army = armies.get(subject_id)
            if (
                isinstance(army, Mapping)
                and str(army.get("location", "")) in scope
                and are_hostile_camps(
                    observer_camp,
                    _power_camp(world, str(army.get("power_id", ""))),
                )
            ):
                return True
    return False


def record_committed_enemy_contacts(
    world: MutableMapping[str, Any],
    *,
    cause_kind: str,
    cause_id: str,
    subject_ids: Sequence[str],
) -> tuple[DelegationCommandResult, ...]:
    """Record eligible contacts from one fact already present in a candidate.

    An absent delegation kernel or a fact with no eligible active mandate is a
    no-op.  Once a subject is eligible, any ledger rejection is raised so the
    surrounding campaign/battle candidate transaction can roll back atomically.
    """

    clean_kind = str(cause_kind).strip()
    clean_cause = str(cause_id).strip()
    if clean_kind not in COMMITTED_CONTACT_CAUSE_KINDS or not clean_cause:
        raise DelegationError("invalid_contact_cause", "committed contact cause is invalid")
    candidates = tuple(
        dict.fromkeys(
            subject_id
            for raw_subject_id in subject_ids
            if (subject_id := str(raw_subject_id).strip()) in MVP_COMMITTED_CONTACT_SUBJECTS
        )
    )
    if not candidates:
        return ()
    raw_state = world.get(DELEGATION_STATE_KEY)
    if raw_state is None:
        return ()
    state = validate_delegation_state(raw_state)
    armies = world.get("armies")
    if not isinstance(armies, Mapping):
        return ()
    results: list[DelegationCommandResult] = []
    for mandate_id in sorted(str(value) for value in state["mandates"]):
        mandate = state["mandates"].get(mandate_id)
        if not isinstance(mandate, Mapping) or effective_mandate_status(world, mandate_id) != "active":
            continue
        observer_camp = _power_camp(world, str(mandate.get("delegated_power_id", "")))
        scope = _contact_scope(mandate, state)
        for subject_id in candidates:
            army = armies.get(subject_id)
            if not isinstance(army, Mapping):
                continue
            if str(army.get("location", "")) not in scope:
                continue
            if not are_hostile_camps(observer_camp, _power_camp(world, str(army.get("power_id", "")))):
                continue
            if not _cause_is_committed(
                world,
                cause_kind=clean_kind,
                cause_id=clean_cause,
                subject_id=subject_id,
            ):
                raise DelegationError(
                    "contact_cause_not_committed",
                    "contact cause is not present in the candidate world",
                )
            result = handle_delegation_command(
                world,
                RecordObservationCommand(
                    command_id=committed_contact_command_id(
                        cause_kind=clean_kind,
                        cause_id=clean_cause,
                        mandate_id=mandate_id,
                        subject_id=subject_id,
                    ),
                    month=int(world.get("month", 0) or 0),
                    mandate_id=mandate_id,
                    category="enemy_contact",
                    subject_id=subject_id,
                ),
            )
            if not result.accepted:
                raise DelegationError(
                    result.error_code or "contact_record_failed",
                    result.message,
                )
            results.append(result)
            state = validate_delegation_state(world[DELEGATION_STATE_KEY])
    return tuple(results)


__all__ = [
    "COMMITTED_CONTACT_CAUSE_KINDS",
    "MVP_COMMITTED_CONTACT_SUBJECTS",
    "committed_contact_command_id",
    "committed_contact_candidate",
    "committed_contact_production_enabled",
    "committed_contact_transaction_required",
    "is_committed_contact_candidate",
    "record_committed_enemy_contacts",
]
