"""Point-and-click edict helpers for the debug UI."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from ming_world_engine.agents.action_affordances import build_decision_affordances
from ming_world_engine.agents.blind_actions import BLIND_TO_REAL_ACTION
from ming_world_engine.agents.proposal_prompts import ALLOWED_PROPOSAL_KINDS
from ming_world_engine.agents.proposal_validator import (
    ARMY_AMOUNT_KINDS,
    ATTACK_KINDS,
    MAX_PROPOSAL_AMOUNT,
    MOVE_KINDS,
    NATIONAL_AMOUNT_KINDS,
    NATIONAL_NO_TARGET_AMOUNT_KINDS,
    PROVINCE_AMOUNT_KINDS,
    PROVINCE_NO_AMOUNT_KINDS,
    RECRUIT_KINDS,
    ProposalValidation,
    validate_proposal,
)
from ming_world_engine.agents.proposals import EdictProposal, ProposalAction


ADMIN_ACTION_ORDER: tuple[str, ...] = (
    "audit",
    "relief",
    "raise_tax",
    "frontier_pay",
    "suppress_rebels",
    "blockade",
    "pacify",
    "cut_transport",
    "fiscal_reform",
    "recruit",
    "land_survey",
    "audit_exemption",
    "frontier_budget_extra",
    "cut_stipends",
)
MILITARY_ACTION_ORDER: tuple[str, ...] = ("resupply", "train", "equip", "march", "attack")
DISABLED_CLICK_KINDS = frozenset(
    {
        "派官",
        "调任",
        "督师",
        "派太监",
        "任命",
        "罢免",
        "召回",
        "派将",
        "卸将",
    }
)
ALLOWED_CLICK_KINDS = frozenset(ALLOWED_PROPOSAL_KINDS) - DISABLED_CLICK_KINDS


def _army_display_name(army_id: str, army: Mapping[str, Any]) -> str:
    return str(army.get("name") or army_id).strip() or army_id


def build_identity_alias_map(world: Mapping[str, Any]) -> dict[str, Any]:
    """Build human-readable identity aliases for debug point-and-click UI."""

    regions = {
        str(region_id): str(region_id)
        for region_id in world.get("regions", {})
        if str(region_id)
    }
    army_to_alias: dict[str, str] = {}
    alias_to_army: dict[str, str] = {}
    for army_id, army in world.get("armies", {}).items():
        if not isinstance(army, Mapping):
            continue
        clean_id = str(army_id).strip()
        if not clean_id:
            continue
        display = _army_display_name(clean_id, army)
        army_to_alias[clean_id] = display
        army_to_alias[display] = display
        alias_to_army[display] = clean_id

    character_to_alias: dict[str, str] = {}
    alias_to_character: dict[str, str] = {}
    for character_id, character in world.get("characters", {}).items():
        if not isinstance(character, Mapping):
            continue
        clean_id = str(character_id).strip()
        if not clean_id:
            continue
        display = str(character.get("name") or clean_id).strip() or clean_id
        character_to_alias[clean_id] = display
        character_to_alias[display] = display
        alias_to_character[display] = clean_id

    return {
        "run_id": str(world.get("run_id", "debug_identity")),
        "seed": int(world.get("seed", 0) or 0),
        "region_to_alias": dict(regions),
        "alias_to_region": dict(regions),
        "army_to_alias": army_to_alias,
        "alias_to_army": alias_to_army,
        "character_to_alias": character_to_alias,
        "alias_to_character": alias_to_character,
        "power_to_alias": {},
        "alias_to_power": {},
        "weapon_to_alias": {},
        "alias_to_weapon": {},
        "office_to_alias": {},
        "alias_to_office": {},
    }


def _real_kind(kind: str) -> str:
    clean = str(kind).strip()
    return BLIND_TO_REAL_ACTION.get(clean, clean)


def _is_click_allowed(kind: str) -> bool:
    return _real_kind(kind) in ALLOWED_CLICK_KINDS


_NATIONAL_LEVER_KINDS = frozenset({"frontier_budget_extra", "cut_stipends"})


def _admin_action_option(blind_kind: str, rows: list[dict[str, Any]]) -> dict[str, Any]:
    real_kind = _real_kind(blind_kind)
    amount_required = (
        real_kind in PROVINCE_AMOUNT_KINDS | RECRUIT_KINDS | NATIONAL_AMOUNT_KINDS | NATIONAL_NO_TARGET_AMOUNT_KINDS
    )
    cap = max((int(row.get("suggested_max_amount", 0) or 0) for row in rows), default=0)
    # Tax levies raise revenue and remain available when the treasury is empty.
    raises_revenue = real_kind == "加税"
    return {
        "blind_kind": blind_kind,
        "kind": real_kind,
        "requires_region": real_kind not in NATIONAL_AMOUNT_KINDS | NATIONAL_NO_TARGET_AMOUNT_KINDS,
        "requires_amount": amount_required,
        "regions": rows,
        "suggested_max_amount": MAX_PROPOSAL_AMOUNT if raises_revenue else cap,
        "amount_options": [10, 20, 30] if raises_revenue else [],
    }


def _national_lever_options(rows: Any) -> list[dict[str, Any]]:
    """Build click options for national levers (no region/army target)."""

    options: list[dict[str, Any]] = []
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, Mapping):
            continue
        blind_kind = str(row.get("kind", "")).strip()
        if blind_kind not in _NATIONAL_LEVER_KINDS or not _is_click_allowed(blind_kind):
            continue
        options.append(
            {
                "blind_kind": blind_kind,
                "kind": _real_kind(blind_kind),
                "requires_region": False,
                "requires_amount": True,
                "regions": [],
                "suggested_max_amount": max(
                    [int(amount) for amount in row.get("amount_options", [])] or [0]
                ),
                "amount_options": list(row.get("amount_options", [])),
            }
        )
    return options


def _build_admin_action_options(admin: Mapping[str, Any]) -> list[dict[str, Any]]:
    by_kind: dict[str, list[dict[str, Any]]] = {}
    for row in admin.get("allowed_regions", []):
        if not isinstance(row, Mapping):
            continue
        region_alias = str(row.get("region_alias", "")).strip()
        if not region_alias or region_alias == "unknown":
            continue
        for blind_kind in row.get("allowed_actions", []):
            if not _is_click_allowed(str(blind_kind)):
                continue
            by_kind.setdefault(str(blind_kind), []).append(dict(row))

    # Exhausted sources remain read-only explanatory targets even if a region
    # is temporarily outside administrative control.  Available sources never
    # bypass normal control legality and therefore come only from
    # ``allowed_actions`` above.
    for row in admin.get("transport_source_regions", []):
        if not isinstance(row, Mapping):
            continue
        source = row.get("transport_source")
        if not isinstance(source, Mapping) or source.get("status") != "exhausted":
            continue
        region_alias = str(row.get("region_alias", "")).strip()
        if not region_alias or region_alias == "unknown":
            continue
        transport_rows = by_kind.setdefault("cut_transport", [])
        if not any(
            str(candidate.get("region_alias", "")) == region_alias
            for candidate in transport_rows
        ):
            transport_rows.append(dict(row))

    options = [
        _admin_action_option(blind_kind, by_kind[blind_kind])
        for blind_kind in ADMIN_ACTION_ORDER
        if blind_kind in by_kind
    ]
    options.extend(_national_lever_options(admin.get("frontier_budget_actions", [])))
    options.extend(_national_lever_options(admin.get("national_administrative_actions", [])))
    return options


def _military_action_option(blind_kind: str, rows: list[dict[str, Any]]) -> dict[str, Any]:
    real_kind = _real_kind(blind_kind)
    amount_required = real_kind in ARMY_AMOUNT_KINDS
    return {
        "blind_kind": blind_kind,
        "kind": real_kind,
        "requires_amount": amount_required,
        "armies": rows,
        "suggested_max_amount": max(
            [int(row.get("suggested_max_amount", 0) or 0) for row in rows] or [0]
        ),
    }


def _build_military_action_options(military: Mapping[str, Any]) -> list[dict[str, Any]]:
    by_kind: dict[str, list[dict[str, Any]]] = {}
    for row in military.get("commandable_armies", []):
        if not isinstance(row, Mapping):
            continue
        army_alias = str(row.get("army_alias", "")).strip()
        if not army_alias or army_alias == "unknown":
            continue
        for blind_kind in row.get("allowed_actions", []):
            if not _is_click_allowed(str(blind_kind)):
                continue
            by_kind.setdefault(str(blind_kind), []).append(dict(row))
    return [
        _military_action_option(blind_kind, by_kind[blind_kind])
        for blind_kind in MILITARY_ACTION_ORDER
        if blind_kind in by_kind
    ]


def build_click_affordances(
    world: Mapping[str, Any],
    debug: Mapping[str, Any],
    observed: Mapping[str, Any],
) -> dict[str, Any]:
    """Build UI-ready click affordances from existing decision affordances."""

    alias_map = build_identity_alias_map(world)
    affordances = build_decision_affordances(dict(world), dict(debug), dict(observed), alias_map)
    admin = affordances["administrative_affordances"]
    military = affordances["military_affordances"]
    return {
        **affordances,
        "alias_map": alias_map,
        "admin_action_options": _build_admin_action_options(admin),
        "military_action_options": _build_military_action_options(military),
    }


def _require_text(value: str | None, field: str) -> str:
    clean = str(value or "").strip()
    if not clean:
        raise ValueError(f"{field} is required")
    return clean


def _clean_amount(amount: int | str | None) -> int:
    if amount is None:
        return 0
    if isinstance(amount, bool):
        raise ValueError("amount must be an integer")
    try:
        return int(amount)
    except (TypeError, ValueError) as exc:
        raise ValueError("amount must be an integer") from exc


def click_action_to_proposal_action(
    kind: str,
    *,
    province: str | None = None,
    amount: int | str | None = None,
    actor: str | None = None,
    target: str | None = None,
) -> ProposalAction:
    """Convert a selected click action into a canonical proposal action."""

    real_kind = _real_kind(kind)
    if real_kind not in ALLOWED_CLICK_KINDS:
        raise ValueError(f"unsupported click action kind: {real_kind}")

    clean_amount = _clean_amount(amount)
    if real_kind in PROVINCE_AMOUNT_KINDS | RECRUIT_KINDS:
        return ProposalAction(
            kind=real_kind,
            province=_require_text(province, "province"),
            amount=clean_amount,
        )
    if real_kind in PROVINCE_NO_AMOUNT_KINDS:
        return ProposalAction(kind=real_kind, province=_require_text(province, "province"))
    if real_kind in NATIONAL_AMOUNT_KINDS | NATIONAL_NO_TARGET_AMOUNT_KINDS:
        return ProposalAction(kind=real_kind, amount=clean_amount)
    if real_kind in ARMY_AMOUNT_KINDS:
        return ProposalAction(
            kind=real_kind,
            actor=_require_text(actor, "actor"),
            amount=clean_amount,
        )
    if real_kind in MOVE_KINDS:
        return ProposalAction(
            kind=real_kind,
            actor=_require_text(actor, "actor"),
            province=_require_text(province, "province"),
        )
    if real_kind in ATTACK_KINDS:
        return ProposalAction(
            kind=real_kind,
            actor=_require_text(actor, "actor"),
            target=_require_text(target, "target"),
        )
    raise ValueError(f"unsupported click action kind: {real_kind}")


def validate_click_action(world: Mapping[str, Any], action: ProposalAction) -> ProposalValidation:
    """Validate one click action through the existing proposal validator."""

    proposal = EdictProposal(
        title="点选旨意",
        rationale="debug ui point-and-click selection",
        actions=[action],
        expected_benefit="由现有 validator 判定",
        known_risk="由现有 validator 判定",
        confidence="medium",
    )
    return validate_proposal(dict(world), proposal)


__all__ = [
    "ALLOWED_CLICK_KINDS",
    "ADMIN_ACTION_ORDER",
    "MILITARY_ACTION_ORDER",
    "build_click_affordances",
    "build_identity_alias_map",
    "click_action_to_proposal_action",
    "validate_click_action",
]
