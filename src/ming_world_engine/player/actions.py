"""Structured player actions over the existing deterministic click surface.

The public player contract uses stable symbolic action IDs and canonical entity
IDs.  This adapter translates those values into the existing
``ProposalAction``/validator/parser path.  It never trusts a client-supplied
cost or legality flag and never exposes the click layer's private alias map.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import math
from typing import Any

from ming_sketch import parse_action
from ming_world_engine.agents.blind_actions import BLIND_TO_REAL_ACTION
from ming_world_engine.agents.proposal_validator import (
    ARMY_AMOUNT_KINDS,
    ATTACK_KINDS,
    MOVE_KINDS,
    NATIONAL_AMOUNT_KINDS,
    NATIONAL_NO_TARGET_AMOUNT_KINDS,
    PROVINCE_AMOUNT_KINDS,
    PROVINCE_NO_AMOUNT_KINDS,
    RECRUIT_KINDS,
)
from ming_world_engine.agents.proposals import ProposalAction
from ming_world_engine.config import feature_enabled
from ming_world_engine.deliberation.action_governance import (
    get_action_governance_spec,
)
from ming_world_engine.deliberation.governed_action_execution import (
    preview_governed_action_execution,
    require_action_policy_authorization,
)
from ming_world_engine.domain.actions import PlayerAction
from ming_world_engine.domain.order_planning import plan_orders
from ming_world_engine.domain.symbols import ACTION_CORE_IDS, CORE_ACTION_IDS
from ming_world_engine.rules.action_execution import order_cost
from ming_world_engine.rules.delegated_command import (
    require_direct_imperial_control_available,
)
from ming_world_engine.rules.dushi import preview_dushi_extra, preview_frontier_pay
from ming_world_engine.rules.transport import (
    TRANSPORT_SOURCE_EXHAUSTED_STATUS,
    TransportSourceExhaustedError,
    transport_cut_source_view,
)
from ming_world_engine.ui.click_edicts import (
    ADMIN_ACTION_ORDER,
    ALLOWED_CLICK_KINDS,
    MILITARY_ACTION_ORDER,
    build_click_affordances,
    click_action_to_proposal_action,
    validate_click_action,
)


_ACTION_ID_ORDER: tuple[str, ...] = tuple(
    dict.fromkeys(
        ACTION_CORE_IDS[BLIND_TO_REAL_ACTION.get(kind, kind)]
        for kind in (*ADMIN_ACTION_ORDER, *MILITARY_ACTION_ORDER)
    )
)

_LIAODONG_REGION = "辽东/关宁"
_LIAODONG_EFFECT_HINTS = {
    "frontier_budget_extra": (
        "经督师预算拨付：先核销中央督师预算欠项；与边军实际积欠重叠的部分同步核销，"
        "余款再转为边军积欠与补给。"
    ),
    "frontier_pay": (
        "选择辽东/关宁时可缓解边防压力、安定军心。有实际欠饷时可偿还边军积欠，"
        "并同步核销与之重叠的中央督师预算欠项。"
    ),
}
_TRANSPORT_EFFECT_HINT = (
    "一次性裁撤该地区驿传：固定入库 30；民困增加 20×本月效力、"
    "骚动增加 6×本月效力；本局不可恢复、不可重复。"
)


@dataclass(frozen=True, slots=True)
class StructuredPlayerAction:
    """One validated structured action ready for the monthly queue."""

    action_id: str
    label: str
    category: str
    canonical_command: str
    structured_payload: dict[str, Any]
    estimated_cost: float


def _real_kind(value: str) -> str:
    clean = str(value).strip()
    return BLIND_TO_REAL_ACTION.get(clean, clean)


def _category(kind: str) -> str:
    return "military" if kind in {
        *RECRUIT_KINDS,
        *ARMY_AMOUNT_KINDS,
        *MOVE_KINDS,
        *ATTACK_KINDS,
    } else "administrative"


def _effect_hint(action_id: str) -> str | None:
    if action_id == "cut_transport":
        return _TRANSPORT_EFFECT_HINT
    return _LIAODONG_EFFECT_HINTS.get(action_id)


def _forecast_amount(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    amount = float(value)
    if not math.isfinite(amount) or amount < 0.0:
        return None
    # Preserve the settlement plan's receipt precision so an unchanged snapshot
    # forecasts the same cash partition that execution later confirms.
    return round(amount, 6)


def build_liaodong_effect_forecast(
    world: dict[str, Any],
    action_id: str,
    action: PlayerAction,
    *,
    factor: float = 1.0,
) -> dict[str, Any] | None:
    """Build one backend-owned, explicitly estimated Liaodong queue preview."""

    if action_id == "frontier_budget_extra":
        route = "dushi_budget"
        preview = preview_dushi_extra(world, float(action.amount or 0.0))
    elif action_id == "frontier_pay" and action.province == _LIAODONG_REGION:
        route = "direct_frontier"
        preview = preview_frontier_pay(
            world,
            str(action.province),
            float(action.amount or 0.0),
            float(factor),
        )
    else:
        return None
    return {
        # Every row is projected from the same authoritative pre-execution
        # snapshot. It is deliberately not presented as a simulated receipt
        # for earlier queue items.
        "status": "snapshot_estimated",
        "route": route,
        "applicable": bool(preview.get("applicable", False)),
        "reason": str(preview.get("reason", "")),
        "requested": _forecast_amount(preview.get("requested")),
        "treasury_spend": _forecast_amount(preview.get("actual_debit")),
        "refund": _forecast_amount(preview.get("refund")),
        "efficiency": _forecast_amount(preview.get("efficiency")),
        "central_claim_reduction": _forecast_amount(preview.get("claim_repaid")),
        "frontier_arrears_reduction": _forecast_amount(
            preview.get("army_arrears_relieved")
        ),
        "non_claim_spend": _forecast_amount(preview.get("non_claim_spend")),
        "efficiency_loss": _forecast_amount(preview.get("efficiency_loss")),
        "supply_added": _forecast_amount(preview.get("supply_added")),
        "explanation": _LIAODONG_EFFECT_HINTS[action_id],
    }


def build_liaodong_queue_effect_forecasts(
    world: dict[str, Any],
    canonical_commands: list[str],
) -> list[dict[str, Any] | None]:
    """Preview canonical queue factors against the current world snapshot."""

    planned = plan_orders([parse_action(command) for command in canonical_commands])
    return [
        build_liaodong_effect_forecast(
            world,
            str(ACTION_CORE_IDS.get(action.kind, "")),
            action,
            factor=factor,
        )
        for action, factor in planned
    ]


def required_action_fields(kind: str) -> tuple[str, ...]:
    """Return the exact structured fields required by one V1 action kind."""

    fields: list[str] = []
    if kind in PROVINCE_AMOUNT_KINDS | PROVINCE_NO_AMOUNT_KINDS | RECRUIT_KINDS | MOVE_KINDS:
        fields.append("region")
    if kind in ARMY_AMOUNT_KINDS | MOVE_KINDS | ATTACK_KINDS:
        fields.append("army")
    if kind in ATTACK_KINDS:
        fields.append("target")
    if kind in (
        PROVINCE_AMOUNT_KINDS
        | RECRUIT_KINDS
        | ARMY_AMOUNT_KINDS
        | NATIONAL_AMOUNT_KINDS
        | NATIONAL_NO_TARGET_AMOUNT_KINDS
    ):
        fields.append("amount")
    return tuple(fields)


def build_action_registry_v1() -> list[dict[str, Any]]:
    """Return the stable V1 registry; availability remains state-dependent."""

    rows: list[dict[str, Any]] = []
    for action_id in _ACTION_ID_ORDER:
        kind = CORE_ACTION_IDS[action_id]
        if kind not in ALLOWED_CLICK_KINDS:
            continue
        rows.append(
            {
                "action_id": action_id,
                "label": kind,
                "category": _category(kind),
                "field_requirements": list(required_action_fields(kind)),
            }
        )
    return rows


def _admin_dynamic_option(option: Mapping[str, Any]) -> dict[str, Any]:
    kind = _real_kind(str(option.get("kind", "")))
    action_id = ACTION_CORE_IDS[kind]
    regions = []
    for row in option.get("regions", ()):
        if not isinstance(row, Mapping):
            continue
        region_id = str(row.get("region_alias", "")).strip()
        if not region_id:
            continue
        projected_region: dict[str, Any] = {
            "region_id": region_id,
            "label": region_id,
            "control_status": str(row.get("control_status", "")),
            "unrest_band": str(row.get("unrest_band", "")),
            "misery_band": str(row.get("misery_band", "")),
            "suggested_max_amount": int(row.get("suggested_max_amount", 0) or 0),
        }
        source = row.get("transport_source")
        if action_id == "cut_transport" and isinstance(source, Mapping):
            projected_source = {
                "status": str(source.get("status", "")),
                "remaining_uses": int(source.get("remaining_uses", 0)),
                "remaining_savings": float(source.get("remaining_savings", 0.0)),
                "irreversible": bool(source.get("irreversible", False)),
                "message": str(source.get("message", "")),
            }
            projected_region["transport_source"] = projected_source
            if projected_source["status"] == TRANSPORT_SOURCE_EXHAUSTED_STATUS:
                projected_region.update(
                    {
                        "enabled": False,
                        "blocked_code": "transport_source_exhausted",
                        "blocked_message": projected_source["message"],
                        "governance_surface": "transport_source",
                    }
                )
        regions.append(projected_region)
    regions.sort(key=lambda row: row["region_id"])
    projected: dict[str, Any] = {
        "action_id": action_id,
        "label": kind,
        "category": _category(kind),
        "field_requirements": list(required_action_fields(kind)),
        "regions": regions,
        "armies": [],
        "suggested_max_amount": int(option.get("suggested_max_amount", 0) or 0),
        "amount_options": sorted(
            {int(value) for value in option.get("amount_options", ()) if int(value) >= 0}
        ),
    }
    effect_hint = _effect_hint(action_id)
    if effect_hint is not None:
        projected["effect_hint"] = effect_hint
    return projected


def _military_dynamic_option(
    option: Mapping[str, Any],
    alias_to_army: Mapping[str, Any],
) -> dict[str, Any]:
    kind = _real_kind(str(option.get("kind", "")))
    armies = []
    for row in option.get("armies", ()):
        if not isinstance(row, Mapping):
            continue
        label = str(row.get("army_alias", "")).strip()
        army_id = str(alias_to_army.get(label, "")).strip()
        if not army_id:
            continue
        attack_targets = [
            {
                "army_id": str(alias_to_army.get(str(target), str(target))),
                "label": str(target),
            }
            for target in row.get("attack_targets", ())
            if str(target).strip()
        ]
        attack_targets.sort(key=lambda target: target["army_id"])
        armies.append(
            {
                "army_id": army_id,
                "label": label,
                "location": str(row.get("location_alias", "")),
                "status": str(row.get("status", "")),
                "reachable_regions": sorted(
                    str(target)
                    for target in row.get("reachable_march_targets", ())
                    if str(target).strip()
                ),
                "attack_targets": attack_targets,
                "suggested_max_amount": int(row.get("suggested_max_amount", 0) or 0),
            }
        )
    armies.sort(key=lambda row: row["army_id"])
    projected: dict[str, Any] = {
        "action_id": ACTION_CORE_IDS[kind],
        "label": kind,
        "category": _category(kind),
        "field_requirements": list(required_action_fields(kind)),
        "regions": [],
        "armies": armies,
        "suggested_max_amount": int(option.get("suggested_max_amount", 0) or 0),
        "amount_options": [],
    }
    effect_hint = _effect_hint(ACTION_CORE_IDS[kind])
    if effect_hint is not None:
        projected["effect_hint"] = effect_hint
    return projected


def build_dynamic_actions_v1(
    world: Mapping[str, Any],
    debug: Mapping[str, Any],
    observed: Mapping[str, Any],
) -> list[dict[str, Any]]:
    """Project current backend affordances without leaking identity aliases."""

    raw = build_click_affordances(world, debug, observed)
    alias_map = raw.get("alias_map", {})
    alias_to_army = (
        alias_map.get("alias_to_army", {}) if isinstance(alias_map, Mapping) else {}
    )
    by_id: dict[str, dict[str, Any]] = {}
    for option in raw.get("admin_action_options", ()):
        if isinstance(option, Mapping):
            projected = _admin_dynamic_option(option)
            by_id[projected["action_id"]] = projected
    for option in raw.get("military_action_options", ()):
        if isinstance(option, Mapping):
            projected = _military_dynamic_option(option, alias_to_army)
            by_id[projected["action_id"]] = projected
    return [by_id[action_id] for action_id in _ACTION_ID_ORDER if action_id in by_id]


def _dynamic_action_by_id(
    world: Mapping[str, Any],
    debug: Mapping[str, Any],
    observed: Mapping[str, Any],
    action_id: str,
) -> dict[str, Any]:
    for action in build_dynamic_actions_v1(world, debug, observed):
        if action["action_id"] == action_id:
            return action
    raise ValueError(f"action is not currently available: {action_id}")


def _assert_dynamic_target(action: Mapping[str, Any], payload: Mapping[str, Any]) -> None:
    region = payload.get("region")
    if region is not None:
        allowed = {row["region_id"] for row in action.get("regions", ())}
        if allowed and region not in allowed:
            raise ValueError(f"region is not currently available: {region}")
        selected_region = next(
            (row for row in action.get("regions", ()) if row.get("region_id") == region),
            None,
        )
        if selected_region is not None and selected_region.get("enabled") is False:
            if selected_region.get("blocked_code") == "transport_source_exhausted":
                raise TransportSourceExhaustedError(
                    str(selected_region.get("blocked_message", "transport source exhausted"))
                )
            raise ValueError(
                str(selected_region.get("blocked_message", "region is not currently available"))
            )

    army = payload.get("army")
    if army is None:
        return
    row = next(
        (item for item in action.get("armies", ()) if item.get("army_id") == army),
        None,
    )
    if row is None:
        raise ValueError(f"army is not currently commandable: {army}")
    if payload.get("region") is not None and payload["region"] not in row.get("reachable_regions", ()):
        raise ValueError(f"region is not reachable by {army}: {payload['region']}")
    if payload.get("target") is not None:
        targets = {item["army_id"] for item in row.get("attack_targets", ())}
        if payload["target"] not in targets:
            raise ValueError(f"target is not currently attackable: {payload['target']}")


def _estimated_cost(world: Mapping[str, Any], command: str) -> float:
    action = parse_action(command)
    if feature_enabled(world, "deliberation"):
        action_id = ACTION_CORE_IDS.get(action.kind)
        if action_id is not None:
            try:
                get_action_governance_spec(action_id)
            except ValueError:
                pass
            else:
                return float(
                    preview_governed_action_execution(world, action)[
                        "implementation_cost"
                    ]
                )
    if action.kind in {"募兵", "练兵", "配械", "补给", "拨饷"}:
        return float(action.amount)
    return float(order_cost(action.kind, action.amount))


def validate_structured_player_action(
    world: Mapping[str, Any],
    debug: Mapping[str, Any],
    observed: Mapping[str, Any],
    payload: Mapping[str, Any],
) -> StructuredPlayerAction:
    """Validate a strict V1 payload and return its canonical queue form."""

    if not isinstance(payload, Mapping):
        raise ValueError("queue action payload must be an object")
    action_id = str(payload.get("action_id", "")).strip()
    if not action_id or action_id not in CORE_ACTION_IDS:
        raise ValueError(f"unknown action_id: {action_id or '<empty>'}")
    kind = CORE_ACTION_IDS[action_id]
    if kind not in ALLOWED_CLICK_KINDS:
        raise ValueError(f"action_id is not a V1 structured action: {action_id}")

    required_fields = required_action_fields(kind)
    required_field_set = set(required_fields)
    allowed = {"action_id", *required_field_set}
    unknown = set(payload).difference(allowed)
    missing = required_field_set.difference(payload)
    if unknown:
        raise ValueError(f"unexpected action fields: {', '.join(sorted(unknown))}")
    if missing:
        raise ValueError(f"missing action fields: {', '.join(sorted(missing))}")

    normalized: dict[str, Any] = {"action_id": action_id}
    for name in required_fields:
        value = payload[name]
        if name == "amount":
            if isinstance(value, bool) or not isinstance(value, int):
                raise ValueError("amount must be an integer")
            normalized[name] = value
        else:
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{name} must be a non-empty string")
            normalized[name] = value.strip()

    if action_id == "cut_transport":
        source = transport_cut_source_view(world, str(normalized["region"]))
        if source["status"] == TRANSPORT_SOURCE_EXHAUSTED_STATUS:
            raise TransportSourceExhaustedError(str(source["message"]))

    require_direct_imperial_control_available(
        world,
        PlayerAction(
            kind=kind,
            province=normalized.get("region"),
            amount=int(normalized.get("amount", 0) or 0),
            actor=normalized.get("army"),
            target=normalized.get("target"),
        ),
    )

    dynamic = _dynamic_action_by_id(world, debug, observed, action_id)
    _assert_dynamic_target(dynamic, normalized)
    proposal_action: ProposalAction = click_action_to_proposal_action(
        kind,
        province=normalized.get("region"),
        amount=normalized.get("amount"),
        actor=normalized.get("army"),
        target=normalized.get("target"),
    )
    validation = validate_click_action(world, proposal_action)
    if not validation.ok or not validation.action_strings:
        message = "; ".join(validation.errors) or "action validation failed"
        raise ValueError(message)
    command = str(validation.action_strings[0])
    canonical_action = parse_action(command)
    canonical_action_id = ACTION_CORE_IDS.get(canonical_action.kind)
    if canonical_action_id != action_id:
        raise ValueError("validated action differs from its canonical action ID")
    try:
        get_action_governance_spec(canonical_action_id)
    except ValueError:
        pass
    else:
        require_action_policy_authorization(world, canonical_action_id)
    return StructuredPlayerAction(
        action_id=action_id,
        label=kind,
        category=_category(kind),
        canonical_command=command,
        structured_payload=normalized,
        estimated_cost=_estimated_cost(world, command),
    )


__all__ = [
    "StructuredPlayerAction",
    "build_action_registry_v1",
    "build_dynamic_actions_v1",
    "build_liaodong_effect_forecast",
    "build_liaodong_queue_effect_forecasts",
    "required_action_fields",
    "validate_structured_player_action",
]
