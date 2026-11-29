"""Atomic execution for policy-governed, optionally assisted actions.

Policy authorization and local assistance are deliberately resolved on two
independent axes.  A persistent policy authorization can unlock an action but
never discounts it; an exact local grant can discount one operation but never
unlocks the action.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from copy import deepcopy
from typing import Any

from ming_world_engine.config import feature_enabled
from ming_world_engine.domain.actions import PlayerAction
from ming_world_engine.domain.symbols import ACTION_CORE_IDS, to_core_region_id

from .action_governance import (
    ActionGovernanceSpec,
    get_action_governance_spec,
)
from .central_authorization import (
    GRANT_CONSUMPTION_LEDGER_KEY,
    validate_central_world_state,
)
from .operation_binding import (
    GovernedOperationBinding,
    OperationBinding,
    bind_player_action,
)
from .policy_authorization import (
    get_policy_authorization,
    policy_is_authorized,
    validate_policy_authorization_world,
)


class PolicyLockedError(ValueError):
    """Stable refusal used by queue and world execution boundaries."""

    code = "policy_locked"

    def __init__(self, action_id: str, message: str) -> None:
        self.action_id = action_id
        super().__init__(message)


CoreApply = Callable[..., str]
FiscalSnapshot = Callable[[dict[str, Any], str | None], dict[str, Any]]
RecordFiscalEffect = Callable[
    [dict[str, Any], str, str | None, dict[str, Any], dict[str, Any]], None
]


def _month(world: Mapping[str, Any]) -> int:
    value = world.get("month", 0)
    if type(value) is not int or value < 0:
        raise ValueError("world month must be a non-negative integer")
    return value


def _policy_locked_message(spec: ActionGovernanceSpec) -> str:
    return f"{spec.action_kind}尚未议行，须先经中央廷议通过，或显式中旨开行。"


def require_action_policy_authorization(
    world: Mapping[str, Any], action_id: str
) -> ActionGovernanceSpec:
    """Enforce the feature-on policy lock without consulting local state."""

    spec = get_action_governance_spec(action_id)
    if not feature_enabled(world, "deliberation"):
        return spec
    required = spec.required_policy_id
    if required is not None and not policy_is_authorized(world, required):
        raise PolicyLockedError(action_id, _policy_locked_message(spec))
    return spec


def _base_implementation_cost(binding: GovernedOperationBinding) -> float:
    if binding.action_id == "land_survey":
        return float(binding.amount) * 0.3
    if binding.action_id == "audit_exemption":
        return float(binding.amount) * 0.3
    if binding.action_id == "fiscal_reform":
        return float(binding.amount)
    if binding.action_id == "cut_stipends":
        return 0.0
    raise ValueError(
        f"unsupported governed operation action_id: {binding.action_id!r}"
    )


def _next_transaction_id(
    world: Mapping[str, Any], *, action_id: str, month: int
) -> str:
    rows = world.get(GRANT_CONSUMPTION_LEDGER_KEY, [])
    if rows is None:
        rows = []
    if type(rows) is not list:
        raise ValueError("grant_consumption_ledger must be a list")
    used = {
        row.get("transaction_id")
        for row in rows
        if isinstance(row, Mapping) and type(row.get("transaction_id")) is str
    }
    ordinal = 1
    while True:
        transaction_id = f"tx:{action_id.replace('_', '-')}:{month:04d}:{ordinal:04d}"
        if transaction_id not in used:
            return transaction_id
        ordinal += 1


def _validate_governed_action_world(world: Mapping[str, Any]) -> None:
    from .runtime import validate_local_world_state, validate_shared_grant_consumption_ledger

    validate_central_world_state(world)
    validate_policy_authorization_world(world)
    validate_local_world_state(world)
    validate_shared_grant_consumption_ledger(world)


def _preview_governed_action_execution(
    world: Mapping[str, Any], action: PlayerAction, *, validate_world: bool
) -> dict[str, Any]:
    from .local_cooperation import select_valid_local_assistance_grant
    from .runtime import active_local_assistance_matches

    try:
        action_id = ACTION_CORE_IDS[action.kind]
    except KeyError as exc:
        raise ValueError(f"action kind has no canonical ID: {action.kind!r}") from exc
    governance = get_action_governance_spec(action_id)
    binding = bind_player_action(action)
    if governance.action_kind != action.kind:
        raise ValueError("governance action kind differs from canonical operation")
    target_region_id = (
        binding.region if isinstance(binding, OperationBinding) else None
    )
    if governance.local_assistance is not None and target_region_id is None:
        raise ValueError("local assistance requires a region-and-amount operation")
    month = _month(world)
    if validate_world:
        _validate_governed_action_world(world)

    feature_on = feature_enabled(world, "deliberation")
    required_policy_id = governance.required_policy_id if feature_on else None
    authorization = (
        get_policy_authorization(world, required_policy_id)
        if required_policy_id is not None
        else None
    )
    authorized = required_policy_id is None or authorization is not None
    active_exact = active_local_assistance_matches(
        world, operation_fingerprint=binding.fingerprint
    )
    local = None
    if feature_on and governance.local_assistance is not None and not active_exact:
        assert target_region_id is not None
        local = select_valid_local_assistance_grant(
            world,
            action_id=binding.action_id,
            target_region_core_id=to_core_region_id(target_region_id),
            current_month=month,
            operation_fingerprint=binding.fingerprint,
        )
    multiplier = (
        float(local["modifier_value"])
        if local is not None
        else 1.0
    )
    base_cost = _base_implementation_cost(binding)
    plan = {
        "action_id": binding.action_id,
        "authorized": authorized,
        "base_implementation_cost": base_cost,
        "blocked_message": None if authorized else _policy_locked_message(governance),
        "implementation_cost": base_cost * multiplier,
        "implementation_cost_multiplier": multiplier,
        "local_grant_id": local.get("grant_id") if local is not None else None,
        "month": month,
        "operation_fingerprint": binding.fingerprint,
        "pending_local_assistance": active_exact,
        "policy_authorization_mode": (
            authorization.get("mode") if authorization is not None else None
        ),
        "policy_id": required_policy_id,
        "policy_kind": binding.action_id,
    }
    if target_region_id is not None:
        plan.update(
            {
                "target_region_core_id": to_core_region_id(target_region_id),
                "target_region_id": target_region_id,
            }
        )
    return plan


def preview_governed_action_execution(
    world: Mapping[str, Any], action: PlayerAction
) -> dict[str, Any]:
    """Resolve independent policy and local-assistance axes without mutation."""
    return _preview_governed_action_execution(world, action, validate_world=True)


def preview_governed_action_executions(
    world: Mapping[str, Any], actions: Iterable[PlayerAction]
) -> list[dict[str, Any] | None]:
    """Validate one world for the catalog and price each bound operation."""
    operations = tuple(actions)
    _validate_governed_action_world(world)
    plans = []
    for action in operations:
        try:
            plan = _preview_governed_action_execution(world, action, validate_world=False)
        except (TypeError, ValueError):
            plan = None
        plans.append(plan)
    return plans


def execute_governed_action_transaction(
    world: dict[str, Any],
    action: PlayerAction,
    factor: float,
    blockaded: frozenset[str],
    *,
    core_apply: CoreApply,
    fiscal_snapshot: FiscalSnapshot,
    record_fiscal_effect: RecordFiscalEffect,
) -> str:
    """Apply effects, assistance consumption, telemetry and commit atomically."""

    try:
        action_id = ACTION_CORE_IDS[action.kind]
    except KeyError as exc:
        raise ValueError(f"action kind has no canonical ID: {action.kind!r}") from exc
    require_action_policy_authorization(world, action_id)
    binding = bind_player_action(action)
    plan = preview_governed_action_execution(world, action)

    from .local_cooperation import consume_local_assistance_grant
    from .runtime import (
        archive_matching_local_assistance_after_execution,
        validate_local_world_state,
        validate_shared_grant_consumption_ledger,
    )

    candidate = deepcopy(world)
    before = fiscal_snapshot(candidate, action.province)
    execution_status: dict[str, object] = {}
    result = core_apply(
        candidate,
        action,
        factor,
        blockaded,
        implementation_cost_multiplier=plan["implementation_cost_multiplier"],
        execution_status=execution_status,
    )
    if execution_status != {
        "action_kind": binding.action_id,
        "succeeded": True,
    }:
        return result

    transaction_id = _next_transaction_id(
        candidate, action_id=binding.action_id, month=plan["month"]
    )
    if plan["pending_local_assistance"]:
        archive_matching_local_assistance_after_execution(
            candidate,
            operation_fingerprint=binding.fingerprint,
            logical_month=plan["month"],
        )
    elif plan["local_grant_id"] is not None:
        consume_local_assistance_grant(
            candidate,
            grant_id=plan["local_grant_id"],
            transaction_id=transaction_id,
            current_month=plan["month"],
            operation_fingerprint=binding.fingerprint,
        )

    validate_central_world_state(candidate)
    validate_policy_authorization_world(candidate)
    validate_local_world_state(candidate)
    validate_shared_grant_consumption_ledger(candidate)
    after = fiscal_snapshot(candidate, action.province)
    record_fiscal_effect(
        candidate,
        binding.action_id,
        action.province,
        before,
        after,
    )

    original = deepcopy(world)
    try:
        world.clear()
        world.update(candidate)
    except Exception:
        world.clear()
        world.update(original)
        raise
    return result


__all__ = [
    "PolicyLockedError",
    "execute_governed_action_transaction",
    "preview_governed_action_execution",
    "preview_governed_action_executions",
    "require_action_policy_authorization",
]
