"""Deterministic authority adapter around the existing ``PowerIntent`` seam."""

from __future__ import annotations

from collections.abc import Mapping, MutableMapping
from copy import deepcopy
from dataclasses import dataclass
from hashlib import sha256
from typing import Any

from ming_world_engine.agents.power_agent_intents import PowerIntent, power_intent_to_dict
from ming_world_engine.agents.power_agent_runtime import (
    execute_power_intent,
    power_agent_result_to_dict,
    validate_power_intent,
)
from ming_world_engine.delegation.ledger import detached_json
from ming_world_engine.delegation.models import (
    AdvanceOperationalOrderReturnCommand,
    DelegationCommandResult,
    DelegationError,
    RecordIntentExecutionCommand,
)
from ming_world_engine.delegation.projection import freshness_for
from ming_world_engine.delegation.reducer import (
    DELEGATION_STATE_KEY,
    active_assignment_for_formation,
    close_returned_operational_orders,
    effective_mandate_status,
    handle_delegation_command,
    validate_delegation_state,
)
from ming_world_engine.delegation.registry import (
    CAPITAL_RELIEF_HOME_REGION_ID,
    CAPITAL_RELIEF_ORDER_ID,
    INTENT_CAPABILITY,
    INTENT_CATEGORY,
    capital_relief_return_target,
)
from ming_world_engine.domain.actions import PlayerAction
from ming_world_engine.rules.army_actions import find_army_id, move_army


DELEGATED_COMMAND_ACTIVE = "delegated_command_active"

# Existing Player V1 regional recruitment resolves these two provinces to an
# already-existing formation instead of creating an independent levy.  Keep
# the authority guard aligned with that deterministic resolution so a player
# cannot reinforce an assigned formation through the province-shaped command.
_REGIONAL_RECRUIT_FORMATION: dict[str, str] = {
    "辽东/关宁": "guanning_army",
    "北直隶/京师": "jingying",
}


class DelegatedCommandActiveError(ValueError):
    """Stable Player rejection while a formation remains assigned."""

    code = DELEGATED_COMMAND_ACTIVE

    def __init__(self, formation_id: str) -> None:
        self.formation_id = formation_id
        super().__init__("该军仍在有效委任编制中；请通过督师授权链下令，或先完成撤销交接。")


@dataclass(frozen=True, slots=True)
class DelegatedIntentValidation:
    ok: bool
    error_code: str | None
    message: str


@dataclass(frozen=True, slots=True)
class DelegatedIntentResult:
    accepted: bool
    executed: bool
    error_code: str | None
    message: str
    receipt: dict[str, Any] | None = None


def _reject(code: str, message: str) -> DelegatedIntentValidation:
    return DelegatedIntentValidation(ok=False, error_code=code, message=message)


def _institutional_return_scope(
    world: Mapping[str, Any],
) -> tuple[str, str, str] | None:
    """Return the sole stale-holder capital-relief scope, if one is pending."""

    raw_state = world.get(DELEGATION_STATE_KEY)
    if raw_state is None:
        return None
    state = validate_delegation_state(raw_state)
    order = state["operational_orders"].get(CAPITAL_RELIEF_ORDER_ID)
    if not isinstance(order, Mapping) or order.get("status") != "returning":
        return None
    mandate_id = str(order.get("mandate_id", ""))
    if not mandate_id:
        return None
    status = effective_mandate_status(world, mandate_id)
    if status not in {"stale_holder", "revoked"}:
        return None
    assigned = tuple(
        str(value)
        for value in order.get("assigned_formation_ids", ())
        if isinstance(value, str) and value
    )
    if len(assigned) != 1:
        return None
    formation_id = assigned[0]
    assignment = _active_assignment(
        state,
        mandate_id=mandate_id,
        formation_id=formation_id,
    )
    if assignment is None:
        return None
    return mandate_id, CAPITAL_RELIEF_ORDER_ID, formation_id


def institutional_return_lifecycle_pending(world: Mapping[str, Any]) -> bool:
    """Whether the Player month needs the holder-independent return hook."""

    return _institutional_return_scope(world) is not None


def _institutional_return_token(
    *,
    month: int,
    mandate_id: str,
    order_id: str,
    formation_id: str,
) -> str:
    raw = "|".join((str(month), mandate_id, order_id, formation_id))
    return sha256(raw.encode("utf-8")).hexdigest()


def advance_institutional_return_lifecycle(
    world: MutableMapping[str, Any],
) -> tuple[DelegationCommandResult, ...]:
    """Atomically move one stale-holder return step and close it when home.

    The fixed order has exactly one assigned formation.  At most one movement
    event and one close event can therefore be produced by one monthly call.
    No holder, provider, model, planner, or intent participates in this path.
    """

    scope = _institutional_return_scope(world)
    if scope is None:
        return ()
    mandate_id, order_id, formation_id = scope
    source_armies = world.get("armies")
    source_army = (
        source_armies.get(formation_id)
        if isinstance(source_armies, MutableMapping)
        else None
    )
    if not isinstance(source_army, Mapping):
        raise DelegationError(
            "delegated_formation_missing",
            "institutional return formation does not exist in world",
        )
    # Copy on write keeps the monthly path bounded: the lifecycle reducer
    # replaces its state atomically, while movement can touch only this one
    # formation record.  Regions and unit tiers are read-only movement inputs.
    candidate: dict[str, Any] = {
        DELEGATION_STATE_KEY: world[DELEGATION_STATE_KEY],
        "month": world.get("month", 0),
        "seats": world.get("seats"),
        "characters": world.get("characters"),
        "armies": {formation_id: deepcopy(dict(source_army))},
        "regions": world.get("regions", {}),
        "unit_tier": world.get("unit_tier", {}),
    }
    month = int(candidate.get("month", 0) or 0)
    token = _institutional_return_token(
        month=month,
        mandate_id=mandate_id,
        order_id=order_id,
        formation_id=formation_id,
    )
    armies = candidate["armies"]
    army = armies[formation_id]
    origin_region_id = str(army.get("location", ""))
    target_region_id = capital_relief_return_target(origin_region_id)
    results: list[DelegationCommandResult] = []
    if target_region_id is None and origin_region_id != CAPITAL_RELIEF_HOME_REGION_ID:
        raise DelegationError(
            "operational_order_return_route_invalid",
            "institutional return formation is outside the fixed reverse route",
        )
    if target_region_id is not None:
        advance = handle_delegation_command(
            candidate,
            AdvanceOperationalOrderReturnCommand(
                command_id=f"order:institutional-return:{token}",
                month=month,
                mandate_id=mandate_id,
                formation_id=formation_id,
                order_id=order_id,
            ),
        )
        if not advance.accepted:
            raise DelegationError(
                advance.error_code or "operational_order_return_advance_failed",
                advance.message,
            )
        event_payload = advance.event.get("payload") if advance.event is not None else None
        if (
            not isinstance(event_payload, Mapping)
            or event_payload.get("origin_region_id") != origin_region_id
            or event_payload.get("target_region_id") != target_region_id
        ):
            raise DelegationError(
                "invalid_lifecycle_provenance",
                "institutional return event differs from its derived movement",
            )
        move_army(candidate, formation_id, target_region_id)
        moved_armies = candidate.get("armies")
        moved = (
            moved_armies.get(formation_id)
            if isinstance(moved_armies, Mapping)
            else None
        )
        if not isinstance(moved, Mapping) or moved.get("location") != target_region_id:
            raise DelegationError(
                "institutional_return_move_failed",
                "institutional return movement did not reach its derived target",
            )
        results.append(advance)

    if (
        target_region_id == CAPITAL_RELIEF_HOME_REGION_ID
        or origin_region_id == CAPITAL_RELIEF_HOME_REGION_ID
    ):
        results.extend(
            close_returned_operational_orders(
                candidate,
                cause_id=f"institutional-return:{token}",
                mandate_id=mandate_id,
            )
        )
        closed_state = validate_delegation_state(candidate[DELEGATION_STATE_KEY])
        closed_order = closed_state["operational_orders"].get(order_id)
        if not isinstance(closed_order, Mapping) or closed_order.get("status") != "closed":
            raise DelegationError(
                "operational_order_close_failed",
                "institutional return reached home without closing its order",
            )
    final_state = candidate[DELEGATION_STATE_KEY]
    final_army = candidate["armies"][formation_id]
    source_armies[formation_id] = final_army
    world[DELEGATION_STATE_KEY] = final_state
    return tuple(results)


def _current_holder(world: Mapping[str, Any], office_id: str) -> str | None:
    seats = world.get("seats")
    seat = seats.get(office_id) if isinstance(seats, Mapping) else None
    holder = seat.get("person_id") if isinstance(seat, Mapping) else None
    return str(holder) if isinstance(holder, str) and holder else None


def _holder_active(world: Mapping[str, Any], holder_id: str) -> bool:
    characters = world.get("characters")
    holder = characters.get(holder_id) if isinstance(characters, Mapping) else None
    return bool(
        isinstance(holder, Mapping)
        and holder.get("status") == "active"
        and holder.get("faction") == "ming"
    )


def _active_assignment(
    state: Mapping[str, Any],
    *,
    mandate_id: str,
    formation_id: str,
) -> Mapping[str, Any] | None:
    for assignment in state["command_assignments"].values():
        if not isinstance(assignment, Mapping):
            continue
        if (
            assignment.get("mandate_id") == mandate_id
            and assignment.get("formation_id") == formation_id
            and assignment.get("status") == "active"
        ):
            return assignment
    return None


def _active_orders(
    state: Mapping[str, Any],
    *,
    mandate_id: str,
    formation_id: str,
) -> list[Mapping[str, Any]]:
    return [
        order
        for order in state["operational_orders"].values()
        if isinstance(order, Mapping)
        and order.get("mandate_id") == mandate_id
        and order.get("status") == "active"
        and formation_id in order.get("assigned_formation_ids", ())
    ]


def _returning_orders(
    state: Mapping[str, Any],
    *,
    mandate_id: str,
    formation_id: str,
) -> list[Mapping[str, Any]]:
    return [
        order
        for order in state["operational_orders"].values()
        if isinstance(order, Mapping)
        and order.get("mandate_id") == mandate_id
        and order.get("status") == "returning"
        and formation_id in order.get("assigned_formation_ids", ())
    ]


def _returning_lifecycle_validation(
    world: Mapping[str, Any],
    state: Mapping[str, Any],
    mandate: Mapping[str, Any],
    intent: PowerIntent,
) -> DelegatedIntentValidation | None:
    orders = _returning_orders(
        state,
        mandate_id=str(mandate["mandate_id"]),
        formation_id=intent.army_id,
    )
    if not orders:
        return None
    if intent.kind in {"hold", "recruit_army", "resupply_army"}:
        return None
    if intent.kind != "move_army":
        return _reject(
            "operational_order_returning_restriction",
            "The returning operation permits only hold, support, or its exact reverse route.",
        )
    armies = world.get("armies")
    army = armies.get(intent.army_id) if isinstance(armies, Mapping) else None
    current = str(army.get("location", "")) if isinstance(army, Mapping) else ""
    if str(intent.target_region_id or "") != str(capital_relief_return_target(current) or ""):
        return _reject(
            "operational_order_return_route_required",
            "The returning operation requires the exact next reverse-route region.",
        )
    return None


def _budget_validation(
    state: Mapping[str, Any],
    mandate: Mapping[str, Any],
    intent: PowerIntent,
    *,
    month: int,
) -> DelegatedIntentValidation | None:
    key = f"{month}:{mandate['mandate_id']}"
    usage = state["action_usage"].get(key, {})
    if not isinstance(usage, Mapping):
        return _reject("invalid_delegation_state", "delegated action usage is malformed")
    if int(usage.get("total", 0)) >= int(mandate.get("monthly_intent_budget", 0)):
        return _reject("monthly_intent_budget_exhausted", "本月督师意图额度已用尽。")
    category = INTENT_CATEGORY[intent.kind]
    formation_usage = usage.get("formations", {}).get(intent.army_id, {})
    if not isinstance(formation_usage, Mapping):
        return _reject("invalid_delegation_state", "delegated formation usage is malformed")
    if category == "operational" and int(formation_usage.get("operational", 0)) >= int(
        mandate.get("max_operational_intents_per_formation", 0)
    ):
        return _reject("operational_intent_budget_exhausted", "该军本月作战意图额度已用尽。")
    if category == "support" and int(formation_usage.get("support", 0)) >= int(
        mandate.get("max_support_intents_per_formation", 0)
    ):
        return _reject("support_intent_budget_exhausted", "该军本月支援意图额度已用尽。")
    return None


def _jurisdiction_validation(
    world: Mapping[str, Any],
    state: Mapping[str, Any],
    mandate: Mapping[str, Any],
    intent: PowerIntent,
) -> DelegatedIntentValidation | None:
    if intent.kind == "move_army":
        target_region = str(intent.target_region_id or "")
    elif intent.kind == "attack_army":
        armies = world.get("armies")
        actor = armies.get(intent.army_id) if isinstance(armies, Mapping) else None
        target_region = str(actor.get("location", "")) if isinstance(actor, Mapping) else ""
    else:
        return None

    intrinsic = set(str(value) for value in mandate.get("jurisdiction_regions", ()))
    if target_region in intrinsic:
        return None
    for order in _active_orders(state, mandate_id=str(mandate["mandate_id"]), formation_id=intent.army_id):
        if target_region in order.get("allowed_regions", ()):
            return None
    return _reject("outside_delegated_jurisdiction", "目标不在固有辖区或有效任务范围内。")


def _observation_validation(
    world: Mapping[str, Any],
    state: Mapping[str, Any],
    mandate: Mapping[str, Any],
    intent: PowerIntent,
) -> DelegatedIntentValidation | None:
    if intent.kind != "attack_army":
        return None
    contact = next(
        (
            row
            for row in state["observation_contacts"].values()
            if isinstance(row, Mapping)
            and row.get("mandate_id") == mandate["mandate_id"]
            and row.get("category") == "enemy_contact"
            and row.get("subject_id") == intent.target_army_id
            and row.get("source") == "scout_contact"
        ),
        None,
    )
    if contact is None:
        return _reject("target_not_observed", "攻击目标不在督师的敌情接触记录中。")
    if bool(contact.get("commandable")):
        return _reject("invalid_observation", "敌情接触记录不能标记为可指挥。")
    observed_month = contact.get("observed_month")
    if (
        isinstance(observed_month, bool)
        or not isinstance(observed_month, int)
        or freshness_for(
            current_month=int(world.get("month", 0)),
            observed_month=observed_month,
        )
        == "stale"
    ):
        return _reject(
            "target_observation_stale",
            "敌情接触记录已经过期，不能据此发起攻击。",
        )
    payload = contact.get("payload")
    observed_location = payload.get("location") if isinstance(payload, Mapping) else None
    armies = world.get("armies")
    actor = armies.get(intent.army_id) if isinstance(armies, Mapping) else None
    actor_location = actor.get("location") if isinstance(actor, Mapping) else None
    if not isinstance(observed_location, str) or observed_location != actor_location:
        return _reject(
            "target_not_at_observed_location",
            "敌情最后接触位置与所属军队当前战场不一致。",
        )
    # The contact was hostility-checked when recorded.  Only the assigned
    # formation's own current location is read here; target position remains
    # grounded in the stored contact.  Existing rules may still reject the
    # candidate generically if hidden truth has since changed.
    return None


def validate_delegated_power_intent(
    world: Mapping[str, Any],
    *,
    mandate_id: str,
    holder_id: str,
    intent: PowerIntent,
) -> DelegatedIntentValidation:
    """Validate in the exact authority → rules order without mutation."""

    raw_state = world.get(DELEGATION_STATE_KEY)
    if raw_state is None:
        return _reject("delegation_not_initialized", "委任指挥状态尚未初始化。")
    try:
        state = validate_delegation_state(raw_state)
    except ValueError:
        return _reject("invalid_delegation_state", "委任指挥状态无法通过账本验证。")

    # 1. mandate / holder
    mandate = state["mandates"].get(mandate_id)
    if not isinstance(mandate, Mapping):
        return _reject("mandate_not_found", "未找到指定委任。")
    if mandate.get("status") != "active":
        return _reject("mandate_inactive", "指定委任当前无效。")
    bound_holder = str(mandate.get("holder_id", ""))
    if _current_holder(world, str(mandate.get("office_id", ""))) != bound_holder or not _holder_active(
        world, bound_holder
    ):
        return _reject("stale_holder", "委任绑定者已不再是在任督师。")
    if holder_id != bound_holder:
        return _reject("holder_not_authorized", "当前人物不是该委任绑定者。")
    if intent.power_id != mandate.get("delegated_power_id"):
        return _reject("delegated_power_mismatch", "意图势力与委任势力不一致。")

    # 2. explicit formation assignment
    if _active_assignment(state, mandate_id=mandate_id, formation_id=intent.army_id) is None:
        return _reject("formation_not_assigned", "该军不在当前委任编制中。")

    # 3. capability checklist
    capability = INTENT_CAPABILITY.get(intent.kind)
    if capability is None:
        return _reject("unsupported_intent_kind", "该军事意图不属于委任模板。")
    if capability not in mandate.get("capabilities", ()):
        return _reject("capability_not_enabled", "该项委任能力未启用。")

    lifecycle_error = _returning_lifecycle_validation(world, state, mandate, intent)
    if lifecycle_error is not None:
        return lifecycle_error

    # 4. monthly total/category budget
    budget_error = _budget_validation(state, mandate, intent, month=int(world.get("month", 0)))
    if budget_error is not None:
        return budget_error

    # 5. administrative jurisdiction / operational order
    jurisdiction_error = _jurisdiction_validation(world, state, mandate, intent)
    if jurisdiction_error is not None:
        return jurisdiction_error

    # 6. observation / target authority
    observation_error = _observation_validation(world, state, mandate, intent)
    if observation_error is not None:
        return observation_error

    # 7. existing PowerIntent rules.  Its detailed errors are deliberately not
    # surfaced because stale contacts must not reveal current hidden truth.
    existing = validate_power_intent(dict(world), intent)
    if not existing.ok:
        return _reject("power_intent_invalid", "既有军事规则拒绝了该委任意图。")
    return DelegatedIntentValidation(ok=True, error_code=None, message="delegated intent is valid")


def execute_delegated_power_intent(
    world: MutableMapping[str, Any],
    *,
    command_id: str,
    mandate_id: str,
    holder_id: str,
    intent: PowerIntent,
) -> DelegatedIntentResult:
    """Execute on a candidate world, then atomically commit its ledger event."""

    validation = validate_delegated_power_intent(
        world,
        mandate_id=mandate_id,
        holder_id=holder_id,
        intent=intent,
    )
    if not validation.ok:
        return DelegatedIntentResult(
            accepted=False,
            executed=False,
            error_code=validation.error_code,
            message=validation.message,
        )

    candidate = deepcopy(dict(world))
    existing = validate_power_intent(candidate, intent)
    if not existing.ok:
        return DelegatedIntentResult(
            accepted=False,
            executed=False,
            error_code="power_intent_invalid",
            message="既有军事规则拒绝了该委任意图。",
        )
    power_result = execute_power_intent(candidate, intent, validation=existing)
    if not power_result.ok or power_result.fallback or (intent.kind != "hold" and not power_result.executed):
        return DelegatedIntentResult(
            accepted=False,
            executed=False,
            error_code="candidate_execution_failed",
            message="委任意图未能在候选世界完成，原世界未改变。",
        )

    ledger_result = handle_delegation_command(
        candidate,
        RecordIntentExecutionCommand(
            command_id=command_id,
            month=int(candidate.get("month", 0)),
            mandate_id=mandate_id,
            holder_id=holder_id,
            formation_id=intent.army_id,
            intent_kind=intent.kind,
        ),
    )
    if not ledger_result.accepted:
        return DelegatedIntentResult(
            accepted=False,
            executed=False,
            error_code=ledger_result.error_code,
            message=ledger_result.message,
        )

    try:
        close_returned_operational_orders(
            candidate,
            cause_id=f"intent:{command_id}",
            mandate_id=mandate_id,
        )
    except ValueError as exc:
        return DelegatedIntentResult(
            accepted=False,
            executed=False,
            error_code=getattr(exc, "code", "order_close_failed"),
            message=str(exc),
        )

    receipt = {
        "intent": power_intent_to_dict(intent),
        "result": {
            key: value
            for key, value in power_agent_result_to_dict(power_result).items()
            if key not in {"provider", "model", "raw_text"}
        },
        "delegation_event_digest": ledger_result.event["digest"] if ledger_result.event else "",
    }
    clean_receipt = detached_json(receipt)
    if not isinstance(clean_receipt, dict):
        raise AssertionError("delegated intent receipt must be an object")
    world.clear()
    world.update(candidate)
    return DelegatedIntentResult(
        accepted=True,
        executed=bool(power_result.executed),
        error_code=None,
        message=power_result.message,
        receipt=clean_receipt,
    )


def _formation_ids_for_player_action(world: Mapping[str, Any], action: PlayerAction) -> tuple[str, ...]:
    candidates: list[str] = []
    actor_kinds = {"进军", "攻击", "练兵", "配械", "补给", "分兵"}
    if action.kind in actor_kinds and action.actor:
        candidates.append(str(action.actor))
    # Actor-only recruit is the existing PowerIntent reinforcement shape.
    if action.kind == "募兵" and action.actor and not action.province:
        candidates.append(str(action.actor))
    # Two Player V1 regional recruitment routes reinforce an existing named
    # formation.  Other provinces create/update independent Ming levies and
    # therefore remain outside this formation-bound guard.
    if action.kind == "募兵" and action.province:
        formation_id = _REGIONAL_RECRUIT_FORMATION.get(str(action.province))
        if formation_id is not None:
            candidates.append(formation_id)
    if action.kind == "合兵":
        if action.actor:
            candidates.append(str(action.actor))
        if action.target:
            candidates.append(str(action.target))
    if action.kind in {"派将", "卸将"} and action.target:
        candidates.append(str(action.target))
    resolved: list[str] = []
    for value in candidates:
        try:
            formation_id = find_army_id(dict(world), value)
        except ValueError:
            continue
        if formation_id not in resolved:
            resolved.append(formation_id)
    return tuple(resolved)


def require_direct_imperial_control_available(
    world: Mapping[str, Any],
    action: PlayerAction,
) -> None:
    """Fail closed while an assignment remains active, even after revocation."""

    for formation_id in _formation_ids_for_player_action(world, action):
        if active_assignment_for_formation(world, formation_id) is not None:
            raise DelegatedCommandActiveError(formation_id)


# Exact formal-task seam names.  The longer variants make their reuse of the
# existing PowerIntent contract explicit; both pairs are the same functions.
validate_delegated_intent = validate_delegated_power_intent
execute_delegated_intent = execute_delegated_power_intent


__all__ = [
    "DELEGATED_COMMAND_ACTIVE",
    "DelegatedCommandActiveError",
    "DelegatedIntentResult",
    "DelegatedIntentValidation",
    "advance_institutional_return_lifecycle",
    "execute_delegated_power_intent",
    "execute_delegated_intent",
    "institutional_return_lifecycle_pending",
    "require_direct_imperial_control_available",
    "validate_delegated_power_intent",
    "validate_delegated_intent",
]
