"""Transactional monthly runtime for bounded delegated-command planning.

The object mirrors the existing ``PlayerLLMMonthExecutor`` discipline: it is
created for one outer ``execute_month`` event, borrows (but never creates,
closes, or copies) ``PlayerLLMRuntimeSession.client``, mutates only the world
passed to its power-phase hook, and publishes session-only summaries only when
the outer Player event calls ``commit()``.

Provider calls cannot be rolled back.  A bounded session-only memo therefore
stores only the normalized safe plan/error, keyed by the month, mandate,
delegation-state digest, affordance digest, and bounded planning-input digest.
If a later engine phase rolls the world back, a retry with either the same or a
fresh outer nonce reuses the plan without a second provider call and reapplies
it to the fresh candidate transaction.
"""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Callable, Mapping, MutableMapping, Sequence
from copy import deepcopy
from dataclasses import dataclass, field
from hashlib import sha256
import json
import random
import re
from typing import Any

from ming_world_engine.agents.dushi_decision import (
    BackendDushiAffordance,
    DushiAffordanceCatalog,
    DushiApplicationResult,
    DushiIntentSelection,
    DushiPlan,
    DushiPlanningResult,
    MAX_DUSHI_CONTEXT_CHARS,
    apply_dushi_plan,
    fallback_dushi_plan,
    build_dushi_affordance_catalog,
    run_dushi_planning_with_runtime,
)
from ming_world_engine.agents.dialogue_memory import own_memory_briefing
from ming_world_engine.agents.power_agent_intents import PowerIntent
from ming_world_engine.agents.power_observation import build_power_observation
from ming_world_engine.delegation.reducer import (
    DELEGATION_STATE_KEY,
    delegation_state_digest,
    effective_mandate_status,
    validate_delegation_state,
)
from ming_world_engine.delegation.registry import LIAODONG_FULL_COMMAND_TEMPLATE_ID
from ming_world_engine.player.llm_runtime import PlayerLLMRuntimeSession
from ming_world_engine.rules.delegated_command import (
    advance_institutional_return_lifecycle,
    institutional_return_lifecycle_pending,
)


DEFAULT_DELEGATION_MONTH_MEMO_LIMIT = 32
DEFAULT_DELEGATION_MONTH_SUMMARY_LIMIT = 24
DELEGATION_MONTH_SUMMARY_SCHEMA = {"name": "mwe.dushi_month_summary", "version": 1}
DELEGATION_MONTH_MEMO_SCHEMA = {"name": "mwe.dushi_plan_memo", "version": 1}
_HEX_DIGEST = re.compile(r"^[0-9a-f]{64}$")
_SUPPORT_AMOUNTS = (5, 10, 20)
_PUBLIC_OBSERVATION_FIELDS = (
    "status",
    "strength_band",
    "supply_band",
    "morale_band",
    "fatigue_band",
    "control",
    "unrest_band",
    "misery_band",
)
_PREPARE_FALLBACK_REPORT = (
    "本月委任决策资料未能安全形成，所属军队维持现有部署、保存实力，并等待下一轮可靠军报。"
)
_PROVIDER_FREE_RETURN_REASON = (
    "勤王任务已经解消，依后端验证的唯一回防通路继续返回原驻地。"
)
_PROVIDER_FREE_RETURN_REPORT = (
    "勤王任务已进入回防阶段，本月依照后端权限校验所确定的唯一回防通路调整部署，继续返回原驻防区域。"
)


def _active_liaodong_mandate(
    world: Mapping[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]] | None:
    raw_state = world.get(DELEGATION_STATE_KEY)
    if not isinstance(raw_state, Mapping):
        return None
    try:
        state = validate_delegation_state(raw_state)
    except (TypeError, ValueError):
        return None
    for mandate_id in sorted(str(value) for value in state["mandates"]):
        mandate = state["mandates"].get(mandate_id)
        if not isinstance(mandate, dict):
            continue
        if mandate.get("template_id") != LIAODONG_FULL_COMMAND_TEMPLATE_ID:
            continue
        try:
            status = effective_mandate_status(world, mandate_id)
        except (TypeError, ValueError):
            continue
        if status == "active":
            return state, mandate
    return None


def _alias_map(values: Sequence[str], prefix: str) -> dict[str, str]:
    return {
        value: f"{prefix}_{index:02d}"
        for index, value in enumerate(
            sorted({value for value in values if value}),
            start=1,
        )
    }


def _presentation_thread_id(
    world: Mapping[str, Any],
    mandate: Mapping[str, Any],
    presentation_runtime: Any,
) -> str | None:
    conversation_id = getattr(presentation_runtime, "conversation_id", None)
    if not callable(conversation_id):
        return None
    holder_id = mandate.get("holder_id")
    characters = world.get("characters")
    holder = characters.get(holder_id) if isinstance(characters, Mapping) else None
    holder_name = holder.get("name") if isinstance(holder, Mapping) else None
    office_id = mandate.get("office_id")
    if not isinstance(holder_name, str) or not holder_name.strip():
        return None
    if not isinstance(office_id, str) or not office_id.strip():
        return None
    try:
        thread_id = conversation_id(office_id, holder_name)
    except (TypeError, ValueError):
        return None
    return thread_id if isinstance(thread_id, str) and thread_id else None


def _bounded_directive_memory(
    world: Mapping[str, Any],
    mandate: Mapping[str, Any],
    presentation_runtime: Any,
) -> dict[str, Any]:
    thread_id = _presentation_thread_id(world, mandate, presentation_runtime)
    if thread_id is None:
        return {
            "doctrine_code": None,
            "latest_outcome": None,
            "latest_was_fallback": False,
        }
    doctrine_by_thread = getattr(presentation_runtime, "doctrine_by_thread", {})
    doctrine = (
        doctrine_by_thread.get(thread_id)
        if isinstance(doctrine_by_thread, Mapping)
        else None
    )
    conversations = getattr(presentation_runtime, "conversations", {})
    turns = conversations.get(thread_id, ()) if isinstance(conversations, Mapping) else ()
    latest: Mapping[str, Any] | None = None
    if isinstance(turns, Sequence) and not isinstance(turns, (str, bytes)):
        latest = next(
            (
                row
                for row in reversed(turns[-8:])
                if isinstance(row, Mapping) and row.get("speaker") == "holder"
            ),
            None,
        )
    return {
        "doctrine_code": str(doctrine)[:80] if isinstance(doctrine, str) else None,
        "latest_outcome": (
            str(latest.get("outcome"))[:40]
            if isinstance(latest, Mapping) and isinstance(latest.get("outcome"), str)
            else None
        ),
        "latest_was_fallback": bool(latest.get("fallback", False)) if latest else False,
    }


def _candidate_specs(
    world: Mapping[str, Any],
    *,
    state: Mapping[str, Any],
    mandate: Mapping[str, Any],
    observations: Sequence[Mapping[str, Any]],
) -> tuple[list[BackendDushiAffordance], dict[str, str], dict[str, str]]:
    mandate_id = str(mandate["mandate_id"])
    power_id = str(mandate["delegated_power_id"])
    assignments = [
        row
        for row in state["command_assignments"].values()
        if isinstance(row, Mapping)
        and row.get("mandate_id") == mandate_id
        and row.get("status") == "active"
    ]
    formation_ids = sorted(
        {
            str(row.get("formation_id", ""))
            for row in assignments
            if isinstance(row.get("formation_id"), str) and row.get("formation_id")
        }
    )
    contact_ids = sorted(
        {
            str(row.get("subject_id", ""))
            for row in observations
            if row.get("category") == "enemy_contact"
            and isinstance(row.get("subject_id"), str)
            and row.get("subject_id")
        }
    )
    region_ids: set[str] = set()
    armies = world.get("armies")
    regions = world.get("regions")
    if isinstance(regions, Mapping):
        for formation_id in formation_ids:
            army = armies.get(formation_id) if isinstance(armies, Mapping) else None
            location = army.get("location") if isinstance(army, Mapping) else None
            if isinstance(location, str) and location:
                region_ids.add(location)
                region = regions.get(location)
                if isinstance(region, Mapping):
                    region_ids.update(
                        str(value)
                        for value in region.get("neighbors", ())
                        if isinstance(value, str) and value in regions
                    )
    for row in observations:
        payload = row.get("payload")
        if not isinstance(payload, Mapping):
            continue
        for key in ("location", "region"):
            value = payload.get(key)
            if isinstance(value, str) and value:
                region_ids.add(value)
    active_orders = [
        row
        for row in state["operational_orders"].values()
        if isinstance(row, Mapping)
        and row.get("mandate_id") == mandate_id
        and row.get("status") in {"active", "returning"}
    ]
    for order in active_orders:
        region_ids.update(
            str(value)
            for value in order.get("allowed_regions", ())
            if isinstance(value, str) and value
        )
    region_alias = _alias_map(tuple(region_ids), "REGION")
    contact_alias = _alias_map(tuple(contact_ids), "CONTACT")

    candidates: list[BackendDushiAffordance] = []
    for formation_id in formation_ids:
        candidates.append(
            BackendDushiAffordance(
                PowerIntent(power_id=power_id, kind="hold", army_id=formation_id),
                public_label="Maintain the assigned formation",
                public_summary="Keep this assigned formation in its current operational posture.",
            )
        )
        army = armies.get(formation_id) if isinstance(armies, Mapping) else None
        location = army.get("location") if isinstance(army, Mapping) else None
        region = regions.get(location) if isinstance(regions, Mapping) and isinstance(location, str) else None
        neighbors = region.get("neighbors", ()) if isinstance(region, Mapping) else ()
        for target_region_id in sorted(
            str(value)
            for value in neighbors
            if isinstance(value, str) and value in region_alias
        ):
            alias = region_alias[target_region_id]
            candidates.append(
                BackendDushiAffordance(
                    PowerIntent(
                        power_id=power_id,
                        kind="move_army",
                        army_id=formation_id,
                        target_region_id=target_region_id,
                    ),
                    public_label=f"Move toward {alias}",
                    public_summary=(
                        f"Move this assigned formation to adjacent {alias}; the backend "
                        "has already checked authority and route legality."
                    ),
                )
            )
        for target_army_id in contact_ids:
            alias = contact_alias[target_army_id]
            candidates.append(
                BackendDushiAffordance(
                    PowerIntent(
                        power_id=power_id,
                        kind="attack_army",
                        army_id=formation_id,
                        target_army_id=target_army_id,
                    ),
                    public_label=f"Engage {alias}",
                    public_summary=(
                        f"Engage observed {alias}; the backend will retain only contact-grounded "
                        "targets that remain legal."
                    ),
                )
            )
        for amount in _SUPPORT_AMOUNTS:
            candidates.extend(
                (
                    BackendDushiAffordance(
                        PowerIntent(
                            power_id=power_id,
                            kind="recruit_army",
                            army_id=formation_id,
                            amount=amount,
                        ),
                        public_label=f"Reinforce by {amount} resource units",
                        public_summary=(
                            f"Spend the exact backend-approved amount of {amount} on reinforcing "
                            "this assigned formation."
                        ),
                    ),
                    BackendDushiAffordance(
                        PowerIntent(
                            power_id=power_id,
                            kind="resupply_army",
                            army_id=formation_id,
                            amount=amount,
                        ),
                        public_label=f"Resupply by {amount} resource units",
                        public_summary=(
                            f"Spend the exact backend-approved amount of {amount} on supplies for "
                            "this assigned formation."
                        ),
                    ),
                )
            )
    return candidates, region_alias, contact_alias


def _blind_observations(
    observations: Sequence[Mapping[str, Any]],
    *,
    assigned_ids: Sequence[str],
    friendly_ids: Sequence[str],
    region_alias: Mapping[str, str],
    contact_alias: Mapping[str, str],
) -> list[dict[str, Any]]:
    assigned_alias = _alias_map(tuple(assigned_ids), "FORMATION")
    friendly_alias = _alias_map(tuple(friendly_ids), "FRIENDLY")
    public: list[dict[str, Any]] = []
    for row in observations[:64]:
        category = str(row.get("category", "unknown"))[:40]
        subject_id = str(row.get("subject_id", ""))
        if category == "own_formation":
            subject_alias = assigned_alias.get(subject_id, "FORMATION_UNKNOWN")
        elif category == "friendly_formation":
            subject_alias = friendly_alias.get(subject_id, "FRIENDLY_UNKNOWN")
        elif category == "enemy_contact":
            subject_alias = contact_alias.get(subject_id, "CONTACT_UNKNOWN")
        else:
            subject_alias = "LOCAL_AREA"
        payload = row.get("payload")
        safe_payload: dict[str, Any] = {}
        if isinstance(payload, Mapping):
            for key in _PUBLIC_OBSERVATION_FIELDS:
                value = payload.get(key)
                if isinstance(value, str):
                    safe_payload[key] = value[:40]
            raw_region = payload.get("location", payload.get("region"))
            if isinstance(raw_region, str):
                safe_payload["region_alias"] = region_alias.get(raw_region, "REGION_UNKNOWN")
        public.append(
            {
                "category": category,
                "subject_alias": subject_alias,
                "source": str(row.get("source", "unknown"))[:40],
                "observed_month": int(row.get("observed_month", 0) or 0),
                "freshness": str(row.get("freshness", "unknown"))[:20],
                "confidence": str(row.get("confidence", "unknown"))[:20],
                "commandable": bool(row.get("commandable", False)),
                "summary": safe_payload,
            }
        )
    return public


@dataclass(frozen=True, slots=True)
class DelegationMonthMemoKey:
    month: int
    mandate_id: str
    state_digest: str
    affordance_digest: str
    input_digest: str

    def __post_init__(self) -> None:
        if type(self.month) is not int or self.month < 0:
            raise ValueError("month must be a non-negative int")
        if not isinstance(self.mandate_id, str) or not self.mandate_id.strip() or len(self.mandate_id) > 160:
            raise ValueError("mandate_id is invalid")
        if not _HEX_DIGEST.fullmatch(self.state_digest):
            raise ValueError("state_digest must be a lowercase SHA-256 digest")
        if not _HEX_DIGEST.fullmatch(self.affordance_digest):
            raise ValueError("affordance_digest must be a lowercase SHA-256 digest")
        if not _HEX_DIGEST.fullmatch(self.input_digest):
            raise ValueError("input_digest must be a lowercase SHA-256 digest")

    def record(self) -> dict[str, Any]:
        return {
            "month": self.month,
            "mandate_id": self.mandate_id,
            "state_digest": self.state_digest,
            "affordance_digest": self.affordance_digest,
            "input_digest": self.input_digest,
        }

    def scope_record(self) -> dict[str, Any]:
        return {
            "month": self.month,
            "mandate_id": self.mandate_id,
        }

    @property
    def token(self) -> str:
        encoded = json.dumps(
            self.record(),
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        return sha256(encoded).hexdigest()

    @property
    def scope_token(self) -> str:
        encoded = json.dumps(
            self.scope_record(),
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        return sha256(encoded).hexdigest()


def _bounded_planning_input_digest(context: Mapping[str, Any]) -> str:
    """Hash the exact bounded public context that influences one plan."""

    if not isinstance(context, Mapping) or any(type(key) is not str for key in context):
        raise ValueError("delegation month planning context must be an object")
    try:
        encoded = json.dumps(
            dict(context),
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        )
    except (TypeError, ValueError) as exc:
        raise ValueError("delegation month planning context is not canonical JSON") from exc
    if len(encoded) > MAX_DUSHI_CONTEXT_CHARS:
        raise ValueError("delegation month planning context exceeds the bound")
    return sha256(encoded.encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class DelegationMonthPreparation:
    """Detached input built at the exact in-step power-phase seam."""

    holder_id: str
    state_digest: str
    context: Mapping[str, Any]
    catalog: DushiAffordanceCatalog

    def __post_init__(self) -> None:
        if not isinstance(self.holder_id, str) or not self.holder_id.strip():
            raise ValueError("holder_id is required")
        if not _HEX_DIGEST.fullmatch(self.state_digest):
            raise ValueError("state_digest must be a lowercase SHA-256 digest")
        if not isinstance(self.context, Mapping):
            raise TypeError("context must be a mapping")
        if type(self.catalog) is not DushiAffordanceCatalog:
            raise TypeError("catalog must be a DushiAffordanceCatalog")


def build_liaodong_month_preparation(
    world: Mapping[str, Any],
    *,
    delegation_presentation_runtime: Any = None,
) -> DelegationMonthPreparation | None:
    """Build one blind, bounded, validator-filtered monthly Dushi input.

    Friendly formations are visible in the observation context with
    ``commandable=false`` but never become candidates.  The returned opaque
    catalog contains only candidates accepted by the Sprint 08A authority and
    gameplay validator.
    """

    active = _active_liaodong_mandate(world)
    if active is None:
        return None
    state, mandate = active
    mandate_id = str(mandate["mandate_id"])
    holder_id = str(mandate["holder_id"])
    observations = build_power_observation(
        world,
        mandate_id=mandate_id,
        holder_id=holder_id,
    )
    candidates, region_alias, contact_alias = _candidate_specs(
        world,
        state=state,
        mandate=mandate,
        observations=observations,
    )
    catalog = build_dushi_affordance_catalog(
        world,
        mandate_id=mandate_id,
        holder_id=holder_id,
        candidates=candidates,
    )
    assigned_ids = sorted(
        str(row.get("formation_id", ""))
        for row in state["command_assignments"].values()
        if isinstance(row, Mapping)
        and row.get("mandate_id") == mandate_id
        and row.get("status") == "active"
    )
    friendly_ids = sorted(
        {
            str(value)
            for row in state["operational_orders"].values()
            if isinstance(row, Mapping)
            and row.get("mandate_id") == mandate_id
            and row.get("status") == "active"
            for value in row.get("cooperating_friendly_formation_ids", ())
            if isinstance(value, str) and value
        }
    )
    active_orders = sorted(
        (
            row
            for row in state["operational_orders"].values()
            if isinstance(row, Mapping)
            and row.get("mandate_id") == mandate_id
            and row.get("status") in {"active", "returning"}
        ),
        key=lambda row: str(row.get("order_id", "")),
    )
    order = active_orders[0] if active_orders else None
    raw_memory = world.get("npc_memory")
    structured_memory = own_memory_briefing(
        raw_memory if isinstance(raw_memory, dict) else {},
        character_id=holder_id,
        office_id=str(mandate.get("office_id", "")),
        include_text=False,
    )
    context = {
        "schema": {"name": "mwe.dushi_planning_context", "version": 1},
        "month": int(world.get("month", 0) or 0),
        "office": {"office_alias": "OFFICE_01", "holder_alias": "PERSON_01"},
        "mandate": {
            "status": "active",
            "enabled_capabilities": list(mandate.get("capabilities", ())),
            "monthly_intent_budget": int(mandate.get("monthly_intent_budget", 0) or 0),
            "operational_limit_per_formation": int(
                mandate.get("max_operational_intents_per_formation", 0) or 0
            ),
            "support_limit_per_formation": int(
                mandate.get("max_support_intents_per_formation", 0) or 0
            ),
        },
        "mission": (
            {
                "status": str(order.get("status", "active")),
                "objective": str(order.get("objective", ""))[:80],
                "allowed_region_aliases": [
                    region_alias[value]
                    for value in order.get("allowed_regions", ())
                    if isinstance(value, str) and value in region_alias
                ],
                "friendly_support_visible": bool(friendly_ids),
            }
            if order is not None
            else {
                "status": "none",
                "objective": None,
                "allowed_region_aliases": [],
                "friendly_support_visible": False,
            }
        ),
        "observations": _blind_observations(
            observations,
            assigned_ids=assigned_ids,
            friendly_ids=friendly_ids,
            region_alias=region_alias,
            contact_alias=contact_alias,
        ),
        "directive_memory": _bounded_directive_memory(
            world,
            mandate,
            delegation_presentation_runtime,
        ),
        "structured_memory": structured_memory,
    }
    return DelegationMonthPreparation(
        holder_id=holder_id,
        state_digest=delegation_state_digest(world),
        context=context,
        catalog=catalog,
    )


@dataclass(frozen=True, slots=True)
class DelegationMonthPublicSummary:
    month: int
    memo_hit: bool
    logical_call_made: bool
    fallback: bool
    fallback_reason: str | None
    error_code: str | None
    report_focus: str
    public_report: str
    selected_intent_ids: tuple[str, ...]
    receipts: tuple[dict[str, Any], ...]

    def public_record(self) -> dict[str, Any]:
        # Domain receipts may contain canonical army/region/power identifiers.
        # They remain internal to the one-shot executor and must never enter a
        # presentation runtime merely because this summary is session-only.
        return {
            "schema": dict(DELEGATION_MONTH_SUMMARY_SCHEMA),
            "month": self.month,
            "memo_hit": self.memo_hit,
            "logical_call_made": self.logical_call_made,
            "fallback": self.fallback,
            "fallback_reason": self.fallback_reason,
            "error_code": self.error_code,
            "report_focus": self.report_focus,
            "public_report": self.public_report,
            "selected_intent_ids": list(self.selected_intent_ids),
        }


def _safe_plan_record(result: DushiPlanningResult) -> dict[str, Any]:
    """Serialize only normalized fields; provider/raw/client data are excluded."""

    return {
        "schema": dict(DELEGATION_MONTH_MEMO_SCHEMA),
        "accepted": result.accepted,
        "fallback": result.fallback,
        "fallback_reason": result.fallback_reason,
        "error_code": result.error_code,
        "plan": {
            "intents": [
                {
                    "intent_id": item.intent_id,
                    "public_reason": item.public_reason,
                }
                for item in result.plan.intents
            ],
            "report_focus": result.plan.report_focus,
            "public_report": result.plan.public_report,
        },
    }


def _planning_from_safe_record(record: Mapping[str, Any]) -> DushiPlanningResult:
    if set(record) != {
        "schema",
        "accepted",
        "fallback",
        "fallback_reason",
        "error_code",
        "plan",
    } or record.get("schema") != DELEGATION_MONTH_MEMO_SCHEMA:
        raise ValueError("delegation month memo record is malformed")
    plan = record.get("plan")
    if not isinstance(plan, Mapping) or set(plan) != {"intents", "report_focus", "public_report"}:
        raise ValueError("delegation month memo plan is malformed")
    raw_intents = plan.get("intents")
    if not isinstance(raw_intents, list) or len(raw_intents) > 2:
        raise ValueError("delegation month memo intents are malformed")
    selections: list[DushiIntentSelection] = []
    for row in raw_intents:
        if not isinstance(row, Mapping) or set(row) != {"intent_id", "public_reason"}:
            raise ValueError("delegation month memo selection is malformed")
        intent_id = row.get("intent_id")
        public_reason = row.get("public_reason")
        if not isinstance(intent_id, str) or not isinstance(public_reason, str):
            raise ValueError("delegation month memo selection is malformed")
        selections.append(DushiIntentSelection(intent_id=intent_id, public_reason=public_reason))
    focus = plan.get("report_focus")
    report = plan.get("public_report")
    if not isinstance(focus, str) or not isinstance(report, str):
        raise ValueError("delegation month memo report is malformed")
    return DushiPlanningResult(
        accepted=bool(record.get("accepted")),
        plan=DushiPlan(
            intents=tuple(selections),
            report_focus=focus,
            public_report=report,
        ),
        fallback=bool(record.get("fallback")),
        fallback_reason=(
            str(record["fallback_reason"])
            if isinstance(record.get("fallback_reason"), str)
            else None
        ),
        error_code=(str(record["error_code"]) if isinstance(record.get("error_code"), str) else None),
        provider="memo",
        model="",
        logical_call_made=False,
    )


def _stale_month_planning_input() -> DushiPlanningResult:
    """Hold when a spent mandate/month call slot is revisited with new input."""

    return DushiPlanningResult(
        accepted=False,
        plan=fallback_dushi_plan(technical=False),
        fallback=True,
        fallback_reason="stale_month_planning_input",
        error_code="stale_month_planning_input",
        provider="memo",
        model="",
        logical_call_made=False,
    )


def _provider_free_return_plan(
    preparation: DelegationMonthPreparation,
    planning: DushiPlanningResult,
    *,
    provider_unavailable_before_call: bool,
) -> DushiPlanningResult:
    """Choose the sole validated reverse move only before any provider call."""

    unavailable_before_call = (
        provider_unavailable_before_call
        and not planning.accepted
        and planning.fallback
        and planning.fallback_reason == "client_unavailable"
        and planning.error_code == "delegation_llm_unavailable"
        and not planning.logical_call_made
    )
    mission = preparation.context.get("mission")
    if (
        not unavailable_before_call
        or not isinstance(mission, Mapping)
        or mission.get("status") != "returning"
    ):
        return planning
    reverse_moves = tuple(
        affordance
        for affordance in preparation.catalog.affordances
        if affordance.action_kind == "move_army"
    )
    if len(reverse_moves) != 1:
        return planning
    return DushiPlanningResult(
        accepted=True,
        plan=DushiPlan(
            intents=(
                DushiIntentSelection(
                    intent_id=reverse_moves[0].intent_id,
                    public_reason=_PROVIDER_FREE_RETURN_REASON,
                ),
            ),
            report_focus="force_preservation",
            public_report=_PROVIDER_FREE_RETURN_REPORT,
        ),
        fallback=False,
        fallback_reason=None,
        error_code=None,
        provider=planning.provider,
        model=planning.model,
        logical_call_made=False,
    )


@dataclass(slots=True)
class DelegationMonthRuntimeSession:
    """Bounded, client-free, session-only replay and public-summary runtime."""

    memo_limit: int = DEFAULT_DELEGATION_MONTH_MEMO_LIMIT
    summary_limit: int = DEFAULT_DELEGATION_MONTH_SUMMARY_LIMIT
    _plan_memos: OrderedDict[str, dict[str, Any]] = field(
        default_factory=OrderedDict,
        repr=False,
    )
    _public_summaries: list[dict[str, Any]] = field(default_factory=list, repr=False)

    def __post_init__(self) -> None:
        if type(self.memo_limit) is not int or self.memo_limit < 1:
            raise ValueError("memo_limit must be >= 1")
        if type(self.summary_limit) is not int or self.summary_limit < 1:
            raise ValueError("summary_limit must be >= 1")

    @property
    def memo_count(self) -> int:
        return len(self._plan_memos)

    def recalled_plan(self, key: DelegationMonthMemoKey) -> DushiPlanningResult | None:
        token = key.scope_token
        stored = self._plan_memos.get(token)
        if stored is None:
            return None
        if stored.get("scope") != key.scope_record():
            raise ValueError("delegation month memo token collision")
        self._plan_memos.move_to_end(token)
        if stored.get("key") != key.record():
            return _stale_month_planning_input()
        return _planning_from_safe_record(deepcopy(stored["result"]))

    def remember_plan(self, key: DelegationMonthMemoKey, result: DushiPlanningResult) -> None:
        if type(result) is not DushiPlanningResult:
            raise TypeError("result must be a DushiPlanningResult")
        token = key.scope_token
        existing = self._plan_memos.get(token)
        record = {
            "scope": key.scope_record(),
            "key": key.record(),
            "result": _safe_plan_record(result),
        }
        if existing is not None and existing != record:
            if existing.get("scope") != key.scope_record():
                raise ValueError("delegation month memo token collision")
            raise ValueError("delegation month memo scope conflict")
        self._plan_memos[token] = deepcopy(record)
        self._plan_memos.move_to_end(token)
        while len(self._plan_memos) > self.memo_limit:
            self._plan_memos.popitem(last=False)

    def publish_summary(self, summary: DelegationMonthPublicSummary) -> None:
        if type(summary) is not DelegationMonthPublicSummary:
            raise TypeError("summary must be a DelegationMonthPublicSummary")
        self._public_summaries.append(summary.public_record())
        if len(self._public_summaries) > self.summary_limit:
            del self._public_summaries[: len(self._public_summaries) - self.summary_limit]

    @property
    def public_summaries(self) -> tuple[dict[str, Any], ...]:
        return tuple(deepcopy(self._public_summaries))

    @property
    def last_public_summary(self) -> dict[str, Any] | None:
        return deepcopy(self._public_summaries[-1]) if self._public_summaries else None


PreparationFactory = Callable[[Mapping[str, Any]], DelegationMonthPreparation]
PlanningRunner = Callable[..., DushiPlanningResult]
PlanApplier = Callable[..., DushiApplicationResult]


class DelegationMonthExecutor:
    """One-shot power-phase hook with deferred public-summary commit."""

    def __init__(
        self,
        *,
        llm_runtime: PlayerLLMRuntimeSession,
        delegation_runtime: DelegationMonthRuntimeSession,
        outer_event_fingerprint: str,
        month: int,
        mandate_id: str,
        preparation_factory: PreparationFactory,
        planner: PlanningRunner = run_dushi_planning_with_runtime,
        applier: PlanApplier = apply_dushi_plan,
    ) -> None:
        if type(llm_runtime) is not PlayerLLMRuntimeSession:
            raise TypeError("llm_runtime must be a PlayerLLMRuntimeSession")
        if type(delegation_runtime) is not DelegationMonthRuntimeSession:
            raise TypeError("delegation_runtime must be a DelegationMonthRuntimeSession")
        if not callable(preparation_factory):
            raise TypeError("preparation_factory must be callable")
        if not callable(planner) or not callable(applier):
            raise TypeError("planner and applier must be callable")
        if type(month) is not int or month < 0:
            raise ValueError("month must be a non-negative int")
        if not isinstance(mandate_id, str) or not mandate_id.strip():
            raise ValueError("mandate_id is required")
        if not isinstance(outer_event_fingerprint, str) or not outer_event_fingerprint.strip():
            raise ValueError("outer_event_fingerprint is required")

        self._llm_runtime = llm_runtime
        # Borrow exactly this object.  It is deliberately neither copied nor
        # closed, and remains owned by PlayerLLMRuntimeSession.
        self._borrowed_client = llm_runtime.client
        self._delegation_runtime = delegation_runtime
        self._outer_event_fingerprint = outer_event_fingerprint
        self._month = month
        self._mandate_id = mandate_id
        self._preparation_factory = preparation_factory
        self._planner = planner
        self._applier = applier
        self._hook_calls = 0
        self.logical_call_count = 0
        self.memo_hit = False
        self.pending_summary: DelegationMonthPublicSummary | None = None
        self._pending_staging: tuple[dict[str, Any], ...] = ()

    @property
    def borrowed_client(self) -> Any:
        """Identity-only integration probe; ownership remains with the runtime."""

        return self._borrowed_client

    @property
    def staging_events(self) -> tuple[dict[str, Any], ...]:
        return tuple(deepcopy(self._pending_staging))

    def _memo_key(self, preparation: DelegationMonthPreparation) -> DelegationMonthMemoKey:
        if preparation.catalog.mandate_id != self._mandate_id:
            raise ValueError("preparation mandate differs from executor mandate")
        if preparation.catalog.month != self._month:
            raise ValueError("preparation month differs from executor month")
        return DelegationMonthMemoKey(
            month=self._month,
            mandate_id=self._mandate_id,
            state_digest=preparation.state_digest,
            affordance_digest=preparation.catalog.digest,
            input_digest=_bounded_planning_input_digest(preparation.context),
        )

    def prepare(self, preparation: DelegationMonthPreparation) -> DushiPlanningResult:
        """Recall or make the sole logical provider call for this exact input."""

        if type(preparation) is not DelegationMonthPreparation:
            raise TypeError("preparation must be a DelegationMonthPreparation")
        key = self._memo_key(preparation)
        recalled = self._delegation_runtime.recalled_plan(key)
        if recalled is not None:
            self.memo_hit = True
            return recalled
        provider_unavailable_before_call = (
            self._llm_runtime.provider != "openai_compatible"
            or not self._llm_runtime.connected
            or self._llm_runtime.client is None
        )
        result = self._planner(
            self._llm_runtime,
            context=preparation.context,
            catalog=preparation.catalog,
        )
        if type(result) is not DushiPlanningResult:
            raise TypeError("planner must return DushiPlanningResult")
        self.logical_call_count += int(result.logical_call_made)
        if self.logical_call_count > 1:
            raise RuntimeError("Dushi planner exceeded one logical call for this month")
        result = _provider_free_return_plan(
            preparation,
            result,
            provider_unavailable_before_call=provider_unavailable_before_call,
        )
        # Provider calls cannot be rolled back.  Store only the safe normalized
        # plan/error immediately, before later deterministic engine phases.
        self._delegation_runtime.remember_plan(key, result)
        return result

    def _set_pending(
        self,
        planning: DushiPlanningResult,
        application: DushiApplicationResult,
    ) -> None:
        summary = DelegationMonthPublicSummary(
            month=self._month,
            memo_hit=self.memo_hit,
            logical_call_made=bool(planning.logical_call_made and not self.memo_hit),
            fallback=application.fallback,
            fallback_reason=application.fallback_reason,
            error_code=application.error_code,
            report_focus=application.report_focus,
            public_report=application.public_report,
            selected_intent_ids=application.selected_intent_ids,
            receipts=application.receipts,
        )
        staging: list[dict[str, Any]] = [
            {
                "kind": "dushi_intents_selected",
                "month": self._month,
                "intent_ids": list(application.selected_intent_ids),
                "fallback": application.fallback,
            }
        ]
        staging.extend(
            {
                "kind": "dushi_intent_applied",
                "month": self._month,
                "intent_id": intent_id,
            }
            for intent_id in application.selected_intent_ids
        )
        staging.append(
            {
                "kind": "dushi_report_ready",
                "month": self._month,
                "report_focus": application.report_focus,
                "public_report": application.public_report,
                "fallback": application.fallback,
            }
        )
        self.pending_summary = summary
        self._pending_staging = tuple(staging)

    def _safe_prepare_failure(self, *, code: str) -> None:
        planning = DushiPlanningResult(
            accepted=False,
            plan=fallback_dushi_plan(technical=True),
            fallback=True,
            fallback_reason=code,
            error_code=code,
            provider="unknown",
            model="",
            logical_call_made=False,
        )
        application = DushiApplicationResult(
            applied=True,
            world_changed=False,
            fallback=True,
            fallback_reason=code,
            error_code=code,
            selected_intent_ids=(),
            receipts=(),
            report_focus="force_preservation",
            public_report=_PREPARE_FALLBACK_REPORT,
        )
        self._set_pending(planning, application)

    def power_phase_hook(self, world: MutableMapping[str, Any]) -> frozenset[str]:
        """Plan/apply once inside ``ming_sketch.step`` and suppress no power."""

        if self._hook_calls:
            raise RuntimeError("Delegation month power phase may run only once")
        self._hook_calls += 1
        before = deepcopy(dict(world))
        try:
            preparation = self._preparation_factory(world)
            if dict(world) != before:
                raise RuntimeError("preparation_factory mutated world")
            planning = self.prepare(preparation)
            application = self._applier(
                world,
                mandate_id=self._mandate_id,
                holder_id=preparation.holder_id,
                catalog=preparation.catalog,
                planning=planning,
                command_prefix=(
                    "dushi-month-"
                    + sha256(self._outer_event_fingerprint.encode("utf-8")).hexdigest()[:20]
                ),
            )
            if type(application) is not DushiApplicationResult:
                raise TypeError("applier must return DushiApplicationResult")
            if not application.world_changed and dict(world) != before:
                raise RuntimeError("hold application mutated world")
            self._set_pending(planning, application)
        except Exception:
            world.clear()
            world.update(before)
            self._safe_prepare_failure(code="delegation_month_prepare_error")
        return frozenset()

    def __call__(self, world: MutableMapping[str, Any]) -> frozenset[str]:
        return self.power_phase_hook(world)

    def commit(self) -> None:
        """Publish pending summary only after the outer Player event succeeds."""

        summary = self.pending_summary
        self.pending_summary = None
        self._pending_staging = ()
        if summary is not None:
            self._delegation_runtime.publish_summary(summary)

    def discard(self) -> None:
        """Drop uncommitted presentation state; the safe provider memo remains."""

        self.pending_summary = None
        self._pending_staging = ()


PreparationBuilder = Callable[..., DelegationMonthPreparation | None]


class PlayerDelegationMonthExecutor:
    """Compose Dushi, optional Houjin, and the sole Player month transaction.

    One instance belongs to one outer Player ``execute_month`` event.  Provider
    clients remain owned by ``PlayerLLMRuntimeSession``; this object keeps only
    identity references and deferred, bounded summaries.
    """

    def __init__(
        self,
        llm_runtime: PlayerLLMRuntimeSession,
        *,
        delegation_month_runtime: DelegationMonthRuntimeSession,
        delegation_presentation_runtime: Any,
        outer_event_fingerprint: str,
        preparation_builder: PreparationBuilder = build_liaodong_month_preparation,
    ) -> None:
        if type(llm_runtime) is not PlayerLLMRuntimeSession:
            raise TypeError("llm_runtime must be a PlayerLLMRuntimeSession")
        if type(delegation_month_runtime) is not DelegationMonthRuntimeSession:
            raise TypeError("delegation_month_runtime must be a DelegationMonthRuntimeSession")
        if not isinstance(outer_event_fingerprint, str) or not outer_event_fingerprint.strip():
            raise ValueError("outer_event_fingerprint is required")
        if not callable(preparation_builder):
            raise TypeError("preparation_builder must be callable")
        self._llm_runtime = llm_runtime
        self._borrowed_client = llm_runtime.client
        self._delegation_month_runtime = delegation_month_runtime
        self._delegation_presentation_runtime = delegation_presentation_runtime
        self._outer_event_fingerprint = outer_event_fingerprint
        self._preparation_builder = preparation_builder
        self._delegation_executor: DelegationMonthExecutor | None = None
        self._pending_thread_id: str | None = None
        self._pending_opponent_summary: Any = None
        self._executed = False

    @property
    def borrowed_client(self) -> Any:
        return self._borrowed_client

    @property
    def pending_summary(self) -> DelegationMonthPublicSummary | None:
        executor = self._delegation_executor
        return executor.pending_summary if executor is not None else None

    @property
    def staging_events(self) -> tuple[dict[str, Any], ...]:
        executor = self._delegation_executor
        return executor.staging_events if executor is not None else ()

    @property
    def logical_call_count(self) -> int:
        executor = self._delegation_executor
        return executor.logical_call_count if executor is not None else 0

    def _houjin_enabled(self) -> bool:
        runtime = self._llm_runtime
        return bool(
            runtime.provider == "openai_compatible"
            and runtime.connected
            and runtime.opponent_mode == "llm"
            and runtime.client is not None
        )

    def __call__(
        self,
        world: dict[str, Any],
        rng: random.Random,
        commands: str | Sequence[str],
    ) -> Any:
        if self._executed:
            raise RuntimeError("Player delegation month executor may run only once")
        self._executed = True

        from ming_world_engine.player.application import execute_player_month
        from ming_world_engine.player.houjin_runtime import HoujinLLMPowerPhase

        active = _active_liaodong_mandate(world)
        institutional_return = active is None and institutional_return_lifecycle_pending(
            world
        )
        dushi: DelegationMonthExecutor | None = None
        if active is not None:
            _, mandate = active
            mandate_id = str(mandate["mandate_id"])

            def factory(current: Mapping[str, Any]) -> DelegationMonthPreparation:
                preparation = self._preparation_builder(
                    current,
                    delegation_presentation_runtime=self._delegation_presentation_runtime,
                )
                if preparation is None:
                    raise ValueError("active Liaodong mandate disappeared before power phase")
                return preparation

            dushi = DelegationMonthExecutor(
                llm_runtime=self._llm_runtime,
                delegation_runtime=self._delegation_month_runtime,
                outer_event_fingerprint=self._outer_event_fingerprint,
                month=int(world.get("month", 0) or 0),
                mandate_id=mandate_id,
                preparation_factory=factory,
            )
            self._delegation_executor = dushi
            self._pending_thread_id = _presentation_thread_id(
                world,
                mandate,
                self._delegation_presentation_runtime,
            )

        houjin = (
            HoujinLLMPowerPhase(self._borrowed_client)
            if self._houjin_enabled() and self._borrowed_client is not None
            else None
        )

        def composite_power_phase(candidate: dict[str, Any]) -> frozenset[str]:
            suppressed: set[str] = set()
            # Deliberately stable ordering: institution-owned return lifecycle,
            # active-holder delegated command, optional external Houjin
            # commander, then the engine's existing powers.
            if institutional_return:
                advance_institutional_return_lifecycle(candidate)
            if dushi is not None:
                suppressed.update(dushi.power_phase_hook(candidate))
            if houjin is not None:
                suppressed.update(houjin(candidate))
            return frozenset(suppressed)

        hook = (
            composite_power_phase
            if institutional_return or dushi is not None or houjin is not None
            else None
        )
        try:
            result = execute_player_month(
                world,
                rng,
                commands,
                power_phase_hook=hook,
            )
        except Exception:
            if dushi is not None:
                dushi.discard()
            self._pending_thread_id = None
            self._pending_opponent_summary = None
            raise
        if result.succeeded:
            self._pending_opponent_summary = houjin.last_summary if houjin is not None else None
        else:
            if dushi is not None:
                dushi.discard()
            self._pending_thread_id = None
            self._pending_opponent_summary = None
        return result

    def commit(self) -> None:
        """Publish only after the complete outer Player event is accepted."""

        executor = self._delegation_executor
        summary = executor.pending_summary if executor is not None else None
        thread_id = self._pending_thread_id
        if executor is not None:
            executor.commit()
        self._pending_thread_id = None
        if summary is not None and thread_id is not None:
            record_report = getattr(
                self._delegation_presentation_runtime,
                "record_month_report",
                None,
            )
            if callable(record_report):
                record_report(
                    thread_id,
                    {
                        "schema": dict(DELEGATION_MONTH_SUMMARY_SCHEMA),
                        "month": summary.month,
                        "fallback": summary.fallback,
                        "fallback_reason": summary.fallback_reason,
                        "error_code": summary.error_code,
                        "report_focus": summary.report_focus,
                        "public_report": summary.public_report,
                    },
                )
        opponent = self._pending_opponent_summary
        self._pending_opponent_summary = None
        if opponent is not None:
            self._llm_runtime.publish_opponent_summary(
                action=opponent.action,
                fallback=opponent.fallback,
                message=opponent.message,
            )

    def discard(self) -> None:
        """Discard presentation staging while retaining normalized plan memo."""

        if self._delegation_executor is not None:
            self._delegation_executor.discard()
        self._pending_thread_id = None
        self._pending_opponent_summary = None


def create_delegation_month_runtime_session(
    *,
    memo_limit: int = DEFAULT_DELEGATION_MONTH_MEMO_LIMIT,
    summary_limit: int = DEFAULT_DELEGATION_MONTH_SUMMARY_LIMIT,
) -> DelegationMonthRuntimeSession:
    return DelegationMonthRuntimeSession(
        memo_limit=memo_limit,
        summary_limit=summary_limit,
    )


__all__ = [
    "DEFAULT_DELEGATION_MONTH_MEMO_LIMIT",
    "DEFAULT_DELEGATION_MONTH_SUMMARY_LIMIT",
    "DELEGATION_MONTH_MEMO_SCHEMA",
    "DELEGATION_MONTH_SUMMARY_SCHEMA",
    "DelegationMonthExecutor",
    "DelegationMonthMemoKey",
    "DelegationMonthPreparation",
    "DelegationMonthPublicSummary",
    "DelegationMonthRuntimeSession",
    "PlayerDelegationMonthExecutor",
    "build_liaodong_month_preparation",
    "create_delegation_month_runtime_session",
]
