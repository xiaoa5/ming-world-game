"""Frozen Sprint 08A mandate and operational-order registries."""

from __future__ import annotations

from collections.abc import Iterable

from ming_world_engine.domain.offices import JILIAO_THEATER_SCOPE

from .models import DelegationError, MandateTemplate, OperationalOrderTemplate


DELEGATION_SCHEMA_VERSION = 1
LIAODONG_FULL_COMMAND_TEMPLATE_ID = "liaodong_full_command_v1"
CAPITAL_RELIEF_ORDER_ID = "capital_relief_v1"
CAPITAL_RELIEF_RESOLUTION_CODE = "capital_relief_resolved"
CAPITAL_RELIEF_HOME_REGION_ID = "辽东/关宁"
CAPITAL_RELIEF_RETURN_ROUTE: tuple[str, ...] = (
    "北直隶/京师",
    "蓟镇",
    "山海关",
    CAPITAL_RELIEF_HOME_REGION_ID,
)
CAPITAL_RELIEF_REVERSE_NEXT: dict[str, str] = dict(
    zip(CAPITAL_RELIEF_RETURN_ROUTE[:-1], CAPITAL_RELIEF_RETURN_ROUTE[1:], strict=True)
)

LIAODONG_CAPABILITIES: tuple[str, ...] = (
    "hold_assigned_formations",
    "move_assigned_formations",
    "attack_with_assigned_formations",
    "reinforce_assigned_formations",
    "resupply_assigned_formations",
)

INTENT_CAPABILITY: dict[str, str] = {
    "hold": "hold_assigned_formations",
    "move_army": "move_assigned_formations",
    "attack_army": "attack_with_assigned_formations",
    "recruit_army": "reinforce_assigned_formations",
    "resupply_army": "resupply_assigned_formations",
}

INTENT_CATEGORY: dict[str, str] = {
    "hold": "hold",
    "move_army": "operational",
    "attack_army": "operational",
    "recruit_army": "support",
    "resupply_army": "support",
}

OBSERVATION_SOURCE: dict[str, str] = {
    "own_local": "local_direct",
    "own_formation": "formation_direct",
    "friendly_formation": "operational_dispatch",
    "enemy_contact": "scout_contact",
}

OBSERVATION_CONFIDENCE: dict[str, str] = {
    "own_local": "direct",
    "own_formation": "direct",
    "friendly_formation": "high",
    "enemy_contact": "medium",
}

LIAODONG_FULL_COMMAND_TEMPLATE = MandateTemplate(
    template_id=LIAODONG_FULL_COMMAND_TEMPLATE_ID,
    title="蓟辽督师 · 全权经略",
    office_id="蓟辽督师",
    delegated_power_id="guanning",
    budget_channel_id="dushi_liaodong",
    capabilities=LIAODONG_CAPABILITIES,
    default_formation_ids=("guanning_army",),
    jurisdiction_regions=tuple(JILIAO_THEATER_SCOPE),
    monthly_intent_budget=2,
    max_operational_intents_per_formation=1,
    max_support_intents_per_formation=1,
)

CAPITAL_RELIEF_ORDER = OperationalOrderTemplate(
    order_id=CAPITAL_RELIEF_ORDER_ID,
    title="己巳勤王",
    mandate_template_id=LIAODONG_FULL_COMMAND_TEMPLATE_ID,
    objective="relieve_capital",
    assigned_formation_ids=("guanning_army",),
    allowed_regions=("辽东/关宁", "山海关", "蓟镇", "北直隶/京师"),
    cooperating_friendly_formation_ids=("jingying",),
    expires_when="capital_relief_resolved",
)


def get_mandate_template(template_id: str) -> MandateTemplate:
    if template_id != LIAODONG_FULL_COMMAND_TEMPLATE_ID:
        raise DelegationError("unknown_mandate_template", f"unknown mandate template: {template_id}")
    return LIAODONG_FULL_COMMAND_TEMPLATE


def get_operational_order_template(order_id: str) -> OperationalOrderTemplate:
    if order_id != CAPITAL_RELIEF_ORDER_ID:
        raise DelegationError("unknown_operational_order", f"unknown operational order: {order_id}")
    return CAPITAL_RELIEF_ORDER


def normalize_capabilities(values: Iterable[str]) -> tuple[str, ...]:
    """Validate, deduplicate, and return capabilities in template order."""

    if isinstance(values, (str, bytes)):
        raise DelegationError("invalid_capability_set", "capabilities must be a sequence")
    requested: set[str] = set()
    for value in values:
        if not isinstance(value, str) or not value.strip():
            raise DelegationError("invalid_capability_set", "capability ids must be non-empty strings")
        requested.add(value.strip())
    unknown = sorted(requested.difference(LIAODONG_CAPABILITIES))
    if unknown:
        raise DelegationError("unknown_capability", f"unknown delegated capability: {', '.join(unknown)}")
    return tuple(capability for capability in LIAODONG_CAPABILITIES if capability in requested)


def capital_relief_return_target(location: str) -> str | None:
    """Return the one legal reverse-route destination, if any."""

    return CAPITAL_RELIEF_REVERSE_NEXT.get(str(location))


__all__ = [
    "CAPITAL_RELIEF_ORDER",
    "CAPITAL_RELIEF_ORDER_ID",
    "CAPITAL_RELIEF_HOME_REGION_ID",
    "CAPITAL_RELIEF_RESOLUTION_CODE",
    "CAPITAL_RELIEF_RETURN_ROUTE",
    "CAPITAL_RELIEF_REVERSE_NEXT",
    "DELEGATION_SCHEMA_VERSION",
    "INTENT_CAPABILITY",
    "INTENT_CATEGORY",
    "LIAODONG_CAPABILITIES",
    "LIAODONG_FULL_COMMAND_TEMPLATE",
    "LIAODONG_FULL_COMMAND_TEMPLATE_ID",
    "OBSERVATION_CONFIDENCE",
    "OBSERVATION_SOURCE",
    "get_mandate_template",
    "get_operational_order_template",
    "capital_relief_return_target",
    "normalize_capabilities",
]
