"""Abstract action vocabulary for blind decision agents."""

from __future__ import annotations

from typing import Any

from ming_world_engine.agents.blind_alias import (
    alias_army,
    alias_region,
    unalias_army,
    unalias_region,
)
from ming_world_engine.domain.armies import canonical_army_reference
from ming_world_engine.domain.regions import canonical_region_id


REAL_TO_BLIND_ACTION: dict[str, str] = {
    "赈济": "relief",
    "剿匪": "suppress_rebels",
    "招抚": "pacify",
    "招安": "pacify",
    "加税": "raise_tax",
    "增饷": "frontier_pay",
    "核账": "audit",
    "整顿财税": "fiscal_reform",
    "财税": "fiscal_reform",
    "封锁": "blockade",
    "军事封锁": "blockade",
    "裁驿": "cut_transport",
    "募兵": "recruit",
    "练兵": "train",
    "配械": "equip",
    "补给": "resupply",
    "进军": "march",
    "攻击": "attack",
    "拨饷": "frontier_budget_extra",
    "清丈": "land_survey",
    "核优免": "audit_exemption",
    "裁宗禄": "cut_stipends",
}

BLIND_TO_REAL_ACTION: dict[str, str] = {
    "relief": "赈济",
    "suppress_rebels": "剿匪",
    "pacify": "招抚",
    "raise_tax": "加税",
    "frontier_pay": "增饷",
    "audit": "核账",
    "fiscal_reform": "整顿财税",
    "blockade": "封锁",
    "cut_transport": "裁驿",
    "recruit": "募兵",
    "train": "练兵",
    "equip": "配械",
    "resupply": "补给",
    "march": "进军",
    "attack": "攻击",
    "frontier_budget_extra": "拨饷",
    "land_survey": "清丈",
    "audit_exemption": "核优免",
    "cut_stipends": "裁宗禄",
}

# Fixed, internal-only target for the dushi (frontier budget) lever. It is never
# exposed to the provider: the blind action carries only kind + amount, and the
# de-anonymizer re-attaches this canonical target when building the command.
_DUSHI_TARGET = "督师"

# National, no-region/no-army amount actions (frontier budget extra = 拨饷 督师;
# cut_stipends = 裁宗禄 <额>, no fixed target word — see deanonymize_action below).
NO_TARGET_AMOUNT_KINDS = frozenset({"frontier_budget_extra", "cut_stipends"})

REGION_AMOUNT_KINDS = frozenset(
    {
        "relief",
        "suppress_rebels",
        "pacify",
        "raise_tax",
        "frontier_pay",
        "fiscal_reform",
        "blockade",
        "recruit",
        "land_survey",
        "audit_exemption",
    }
)
REGION_NO_AMOUNT_KINDS = frozenset({"audit", "cut_transport"})
ARMY_AMOUNT_KINDS = frozenset({"train", "equip", "resupply"})


def _parse_action(command: str):
    from ming_sketch import parse_action

    return parse_action(command)


def _army_id_for(world: dict, army_id_or_name: str) -> str:
    clean = canonical_army_reference(str(army_id_or_name).strip())
    armies = world.get("armies", {})
    if clean in armies:
        return clean
    for army_id, army in armies.items():
        if isinstance(army, dict) and army.get("name") == clean:
            return str(army_id)
    raise ValueError(f"unknown army: {army_id_or_name}")


def _army_name_for(world: dict, army_id: str) -> str:
    army = world.get("armies", {}).get(army_id)
    if not isinstance(army, dict):
        raise ValueError(f"unknown army id: {army_id}")
    return str(army.get("name") or army_id)


def anonymize_command(alias_map: dict, command: str, world: dict) -> dict[str, Any]:
    """Translate an existing command string into a blind abstract action dict."""

    action = _parse_action(command)
    blind_kind = REAL_TO_BLIND_ACTION.get(action.kind)
    if not blind_kind:
        raise ValueError(f"unsupported action kind for blind projection: {action.kind}")

    result: dict[str, Any] = {"kind": blind_kind}
    if blind_kind in REGION_AMOUNT_KINDS:
        if action.province is None:
            raise ValueError(f"{action.kind} requires a region")
        result["region"] = alias_region(alias_map, canonical_region_id(action.province))
        result["amount"] = int(action.amount)
    elif blind_kind in REGION_NO_AMOUNT_KINDS:
        if action.province is None:
            raise ValueError(f"{action.kind} requires a region")
        result["region"] = alias_region(alias_map, canonical_region_id(action.province))
    elif blind_kind in ARMY_AMOUNT_KINDS:
        if action.actor is None:
            raise ValueError(f"{action.kind} requires an army")
        result["army"] = alias_army(alias_map, _army_id_for(world, action.actor))
        result["amount"] = int(action.amount)
    elif blind_kind == "march":
        if action.actor is None or action.province is None:
            raise ValueError("march requires an army and a region")
        result["army"] = alias_army(alias_map, _army_id_for(world, action.actor))
        result["region"] = alias_region(alias_map, canonical_region_id(action.province))
    elif blind_kind == "attack":
        if action.actor is None or action.target is None:
            raise ValueError("attack requires actor_army and target_army")
        result["actor_army"] = alias_army(alias_map, _army_id_for(world, action.actor))
        result["target_army"] = alias_army(alias_map, _army_id_for(world, action.target))
    elif blind_kind in NO_TARGET_AMOUNT_KINDS:
        # National lever: only the amount is provider-facing; the canonical
        # target (督师) is fixed and re-attached on de-anonymization.
        result["amount"] = int(action.amount)
    else:
        raise ValueError(f"unsupported blind action kind: {blind_kind}")
    return result


def deanonymize_action(alias_map: dict, action: dict, world: dict) -> str:
    """Translate a blind abstract action into an existing game command string."""

    blind_kind = str(action.get("kind", "")).strip()
    real_kind = BLIND_TO_REAL_ACTION.get(blind_kind)
    if not real_kind:
        raise ValueError(f"unknown blind action kind: {blind_kind}")

    if blind_kind in REGION_AMOUNT_KINDS:
        region = unalias_region(alias_map, str(action.get("region", "")))
        amount = int(action.get("amount", 0))
        return f"{real_kind} {region} {amount}"
    if blind_kind in REGION_NO_AMOUNT_KINDS:
        region = unalias_region(alias_map, str(action.get("region", "")))
        return f"{real_kind} {region}"
    if blind_kind in ARMY_AMOUNT_KINDS:
        army_id = unalias_army(alias_map, str(action.get("army", "")))
        army_name = _army_name_for(world, army_id)
        amount = int(action.get("amount", 0))
        return f"{real_kind} {army_name} {amount}"
    if blind_kind == "march":
        army_id = unalias_army(alias_map, str(action.get("army", "")))
        army_name = _army_name_for(world, army_id)
        region = unalias_region(alias_map, str(action.get("region", "")))
        return f"{real_kind} {army_name} {region}"
    if blind_kind == "attack":
        actor_id = unalias_army(alias_map, str(action.get("actor_army", "")))
        target_id = unalias_army(alias_map, str(action.get("target_army", "")))
        return f"{real_kind} {_army_name_for(world, actor_id)} {_army_name_for(world, target_id)}"
    if blind_kind in NO_TARGET_AMOUNT_KINDS:
        amount = int(action.get("amount", 0))
        if blind_kind == "frontier_budget_extra":
            return f"{real_kind} {_DUSHI_TARGET} {amount}"
        return f"{real_kind} {amount}"
    raise ValueError(f"unsupported blind action kind: {blind_kind}")


__all__ = [
    "BLIND_TO_REAL_ACTION",
    "NO_TARGET_AMOUNT_KINDS",
    "REAL_TO_BLIND_ACTION",
    "anonymize_command",
    "deanonymize_action",
]
