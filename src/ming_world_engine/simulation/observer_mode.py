"""Finite Auto Observer Mode orchestration.

Observer Mode coordinates existing trusted subsystems. It does not introduce
new gameplay formulas and does not let LLM output mutate world state directly.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
import random
from typing import Any

from ming_sketch import (
    debug_snapshot,
    observed_snapshot,
    parse_action,
    plan_orders,
    reset_observer,
    split_orders,
    step,
)
from ming_world_engine.agents.blind_alias import build_blind_alias_map
from ming_world_engine.agents.blind_projection import build_blind_decision_context
from ming_world_engine.agents.blind_ticketing import ALLOWED_BLIND_ACTION_KINDS
from ming_world_engine.agents.campaign_dushi_runner import drive_campaign_with_llm
from ming_world_engine.agents.context_packets import build_context_packet
from ming_world_engine.agents.edict_delivery import consume_due_edicts, due_edicts, issue_edict_commands
from ming_world_engine.agents.grand_secretary_blind_runner import ask_grand_secretary_for_blind_ticket
from ming_world_engine.agents.instructions import get_instruction_profile
from ming_world_engine.agents.messages import deliver_due_messages
from ming_world_engine.agents.power_agent_runtime import run_houjin_power_agent_turn
from ming_world_engine.agents.retrieval import build_retrieval_bundle, default_blind_queries_for_profile
from ming_world_engine.agents.ticket_validator import TicketValidation, validate_ticket
from ming_world_engine.llm.mock_client import MockLLMClient
from ming_world_engine.llm.provider import LLMClient
from ming_world_engine.ui.rows import build_month_execution_raw

from .experiment_packs import EXPERIMENT_PACKS
from .month_summary import ObserverMonthSummary, observer_month_summary_to_dict, summarize_world_metrics
from .world_factory import create_world

MING_POLICIES = {"mock", "llm_grand_secretary"}
EMPEROR_POLICIES = {"auto_approve_validator_ok"}
HOUJIN_POLICIES = {"mock", "llm_commander"}
DUSHI_POLICIES = {"mock", "llm_dushi"}
DEFAULT_MING_OBSERVER_QUESTION = "Draft an abstract monthly decision package from the current blind context."


@dataclass(frozen=True)
class ObserverModeConfig:
    months: int = 1
    experiment_pack_id: str = "balanced_base"
    ming_policy: str = "mock"
    emperor_policy: str = "auto_approve_validator_ok"
    houjin_policy: str = "mock"
    dushi_policy: str = "mock"
    max_tokens_ming: int = 1000
    max_tokens_houjin: int = 800
    max_tokens_dushi: int = 300
    temperature_ming: float = 0.2
    temperature_houjin: float = 0.2
    temperature_dushi: float = 0.3

    def __post_init__(self) -> None:
        if not 1 <= int(self.months) <= 36:
            raise ValueError("observer mode months must be 1..36")
        if self.experiment_pack_id not in EXPERIMENT_PACKS:
            raise ValueError(f"unknown experiment pack: {self.experiment_pack_id}")
        if self.ming_policy not in MING_POLICIES:
            raise ValueError(f"unknown Ming observer policy: {self.ming_policy}")
        if self.emperor_policy not in EMPEROR_POLICIES:
            raise ValueError(f"unknown emperor observer policy: {self.emperor_policy}")
        if self.houjin_policy not in HOUJIN_POLICIES:
            raise ValueError(f"unknown Houjin observer policy: {self.houjin_policy}")
        if self.dushi_policy not in DUSHI_POLICIES:
            raise ValueError(f"unknown dushi observer policy: {self.dushi_policy}")


def ensure_observer_mode_state(world: dict[str, Any]) -> None:
    if not isinstance(world.get("observer_log"), list):
        world["observer_log"] = []


def prepare_observer_world(
    pack_id: str = "balanced_base",
    *,
    seed: int = 0,
    profile_id: str = "legacy_compat_v0",
    feature_overrides: Mapping[str, Any] | None = None,
    runtime_overrides: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Compatibility wrapper around :func:`create_world` for observers."""

    return create_world(
        profile_id=profile_id,
        scenario_pack_id=pack_id,
        seed=seed,
        feature_overrides=feature_overrides,
        runtime_overrides=runtime_overrides,
    )


def _strings(values: list[str] | tuple[str, ...]) -> tuple[str, ...]:
    return tuple(str(value) for value in values if str(value))


def _unique(values: list[str]) -> tuple[str, ...]:
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        text = str(value)
        if text and text not in seen:
            seen.add(text)
            result.append(text)
    return tuple(result)


def _snapshots(world: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    last_seen = world.get("last_seen")
    provinces = world.get("provinces", {})
    if not isinstance(last_seen, dict) or any(name not in last_seen for name in provinces):
        reset_observer(world)
    return debug_snapshot(world, [], []), observed_snapshot(world)


def build_grand_secretary_observer_inputs(
    world: dict[str, Any],
    *,
    question: str = DEFAULT_MING_OBSERVER_QUESTION,
) -> dict[str, Any]:
    """Build blind Grand Secretary inputs without calling a provider."""

    debug, observed = _snapshots(world)
    seed = int(world.get("seed", 0) or 0) + int(world.get("month", 0) or 0)
    alias_map = build_blind_alias_map(world, seed=seed, run_id="observer_grand_secretary")
    profile = get_instruction_profile("grand_secretary_blind_ticketing")
    retrieval_bundle = build_retrieval_bundle(
        world,
        debug,
        observed,
        queries=default_blind_queries_for_profile(profile),
        visible_to="advisor:neige",
        limit_per_query=5,
        mode="decision_blind",
        alias_map=alias_map,
    )
    blind_snapshot = build_blind_decision_context(
        world,
        debug,
        observed,
        alias_map=alias_map,
        speaker_id="advisor:neige",
        scene_kind="grand_secretary_blind_ticketing",
        allowed_actions=list(ALLOWED_BLIND_ACTION_KINDS),
    )
    context_packet = build_context_packet(
        world,
        debug,
        observed,
        speaker_id="advisor:neige",
        scene_kind="grand_secretary_blind_ticketing",
        question=question,
        current_snapshot=blind_snapshot,
        retrieval_bundle=retrieval_bundle,
        instruction_profile=profile,
        allowed_outputs={
            "text": False,
            "blind_ticket_json": True,
            "direct_player_action": False,
            "world_mutation": False,
        },
    )
    return {
        "alias_map": alias_map,
        "context_packet": context_packet,
        "question": question,
    }


def _validation_errors(validation: TicketValidation | None) -> tuple[str, ...]:
    if validation is None:
        return ()
    return _unique([*validation.recommended_errors, *validation.batch_errors])


def _validation_warnings(validation: TicketValidation | None) -> tuple[str, ...]:
    if validation is None:
        return ()
    return _unique([*validation.recommended_warnings, *validation.batch_warnings])


def _run_ming_cabinet(
    world: dict[str, Any],
    *,
    client: LLMClient | None,
    config: ObserverModeConfig,
) -> dict[str, Any]:
    attempted = False
    validation: TicketValidation | None = None
    issued: list[dict[str, Any]] = []
    errors: list[str] = []
    warnings: list[str] = []
    notes: list[str] = []

    if config.ming_policy == "llm_grand_secretary" and client is None:
        notes.append("missing ming client")
        return {
            "attempted": False,
            "ok": False,
            "approved_count": 0,
            "issued_count": 0,
            "errors": tuple(errors),
            "warnings": tuple(warnings),
            "notes": tuple(notes),
        }

    attempted = True
    active_client = client if config.ming_policy == "llm_grand_secretary" else MockLLMClient()
    inputs = build_grand_secretary_observer_inputs(world)
    response = ask_grand_secretary_for_blind_ticket(
        active_client,
        world=world,
        alias_map=inputs["alias_map"],
        blind_context_packet=inputs["context_packet"],
        question=inputs["question"],
        temperature=config.temperature_ming,
        max_tokens=config.max_tokens_ming,
    )
    if response.error or response.ticket is None:
        errors.append(response.error or "missing Grand Secretary ticket")
    else:
        validation = validate_ticket(world, response.ticket)
        errors.extend(_validation_errors(validation))
        warnings.extend(_validation_warnings(validation))
        if validation.recommended_ok and validation.recommended_action_strings:
            issued = issue_edict_commands(
                world,
                validation.recommended_action_strings,
                source="observer_grand_secretary_ticket",
                approval_path="auto_approve_validator_ok",
                title=response.ticket.title,
                payload={
                    "observer_policy": config.ming_policy,
                    "provider": response.provider,
                    "model": response.model,
                    "recommended_index": response.ticket.recommended_index,
                },
            )

    approved_count = len(validation.recommended_action_strings) if validation and issued else 0
    return {
        "attempted": attempted,
        "ok": bool(validation and validation.recommended_ok),
        "approved_count": approved_count,
        "issued_count": len(issued),
        "errors": _strings(errors),
        "warnings": _strings(warnings),
        "notes": tuple(notes),
    }


def _run_houjin_policy(
    world: dict[str, Any],
    *,
    client: LLMClient | None,
    config: ObserverModeConfig,
) -> dict[str, Any]:
    if config.houjin_policy == "llm_commander" and client is None:
        return {
            "attempted": False,
            "result": None,
            "ok": False,
            "executed": False,
            "intent_kind": None,
            "errors": (),
            "warnings": (),
            "notes": ("missing houjin client",),
        }

    active_client = client if config.houjin_policy == "llm_commander" else MockLLMClient()
    results = run_houjin_power_agent_turn(world, active_client)
    result = results[-1] if results else None
    return {
        "attempted": True,
        "result": result,
        "ok": bool(result and result.ok),
        "executed": bool(result and result.executed),
        "intent_kind": result.intent_kind if result else None,
        "errors": tuple(result.errors) if result else ("missing Houjin result",),
        "warnings": tuple(result.warnings) if result else (),
        "notes": (),
    }


def _observer_rng(world: dict[str, Any], rng: random.Random | None = None) -> random.Random:
    if rng is not None:
        return rng
    seed = int(world.get("seed", 0) or 0) + int(world.get("month", 0) or 0)
    return random.Random(seed)


def _campaign_history_length(world: dict[str, Any]) -> int:
    history = world.get("campaign_log")
    return len(history) if isinstance(history, list) else 0


def _observer_decisions_from_campaign_history(
    world: dict[str, Any],
    start_index: int,
) -> list[dict[str, Any]]:
    """Flatten only newly completed durable campaigns for the month summary."""

    history = world.get("campaign_log")
    if not isinstance(history, list):
        return []
    rows: list[dict[str, Any]] = []
    for record in history[max(0, start_index) :]:
        if not isinstance(record, dict):
            continue
        campaign_id = str(record.get("campaign_id", ""))
        title = str(record.get("title", ""))
        status = str(record.get("result_status", record.get("terminal_status", "resolved")))
        for decision in record.get("decisions") or ():
            if not isinstance(decision, dict):
                continue
            fallback = bool(
                decision.get("fallback_to_default_history", decision.get("fallback", False))
            )
            fallback_reason = decision.get("fallback_reason")
            row: dict[str, Any] = {
                "campaign_id": campaign_id,
                "title": title,
                "day": int(decision.get("day", 0) or 0),
                "choice": str(decision.get("choice", "")),
                "requested_provider": str(decision.get("requested_provider", "")),
                "provider": str(decision.get("provider", "")),
                "fallback_to_default_history": fallback,
                "fallback_reason": str(fallback_reason) if fallback_reason else None,
                # Compatibility keys: durable history keeps only canonical,
                # bounded reasons and intentionally omits model prose/raw text.
                "reasoning": "",
                "llm_error": str(fallback_reason) if fallback_reason else None,
                "status": status,
            }
            battle = decision.get("battle")
            if isinstance(battle, dict):
                row["battle"] = dict(battle)
            rows.append(row)
    return rows


def advance_world_one_month_for_observer(
    world: dict[str, Any],
    *,
    due_records: list[dict[str, Any]] | None = None,
    rng: random.Random | None = None,
    suppress_legacy_ai_powers: bool = True,
    dushi_policy: str = "mock",
    dushi_client: LLMClient | None = None,
    dushi_temperature: float = 0.3,
    dushi_max_tokens: int = 300,
) -> tuple[list[dict[str, Any]], tuple[str, ...], list[dict[str, Any]]]:
    """Advance one observer month through the normal step path.

    Observer Mode runs its selected Houjin policy before month advancement.
    Suppress the legacy greedy AI power phase during ``step`` so Houjin does
    not receive a second, contradictory order in the same month.

    ``dushi_policy="llm_dushi"`` makes any campaign triggered this month (己巳
    之变/斩毛文龙/袁下狱…) freeze and await an LLM-督师 decision instead of
    auto-resolving to 默认历史: this temporarily forces
    ``world["interactive_campaign"]=True`` around the ``step`` call (restored
    after), then drives the pending campaign to completion via
    ``drive_campaign_with_llm``. The post-step "campaign still pending? drive
    it" check runs regardless of policy, with ``client=None`` (deterministic
    默认历史 fallback, never a network call) when not using the LLM — this
    also self-heals the case where ``interactive_campaign`` was already True
    coming in (e.g. left on from a prior manual session) so Observer Mode
    never silently stalls at a frozen month. With the default policy and
    ``interactive_campaign`` unset, behavior is byte-identical to before this
    parameter existed: the headless auto-resolve inside ``step`` already
    clears ``active_campaign`` before this function ever checks for one. Both
    paths report decisions by slicing newly appended ``world["campaign_log"]``
    records, so resolved state never depends on the deleted active object.
    """

    execution_month = int(world.get("month", 0) or 0)
    records = list(due_records if due_records is not None else due_edicts(world, execution_month))
    raw = build_month_execution_raw([edict["command"] for edict in records], [], "")
    try:
        segments = split_orders(raw)
        actions = [parse_action(segment) for segment in segments]
        planned = plan_orders(actions)
    except ValueError as exc:
        return [], (f"month advancement command error: {exc}",), []

    previous_ai_powers_enabled = world.get("ai_powers_enabled", True)
    previous_interactive_campaign = world.get("interactive_campaign", False)
    campaign_history_start = _campaign_history_length(world)
    use_llm_dushi = dushi_policy == "llm_dushi"
    if suppress_legacy_ai_powers:
        world["ai_powers_enabled"] = False
    if use_llm_dushi:
        world["interactive_campaign"] = True
    try:
        step(world, execution_month, planned, _observer_rng(world, rng))
        if isinstance(world.get("active_campaign"), dict):
            drive_campaign_with_llm(
                world,
                dushi_client if use_llm_dushi else None,
                requested_provider="llm_dushi" if use_llm_dushi else "default_history",
                temperature=dushi_temperature,
                max_tokens=dushi_max_tokens,
            )
    finally:
        if suppress_legacy_ai_powers:
            world["ai_powers_enabled"] = previous_ai_powers_enabled
        if use_llm_dushi:
            world["interactive_campaign"] = previous_interactive_campaign
    executed = consume_due_edicts(world, [edict["id"] for edict in records], month=execution_month)
    deliver_due_messages(world)
    campaign_decisions = _observer_decisions_from_campaign_history(world, campaign_history_start)
    return executed, (), campaign_decisions


def run_observer_month(
    world: dict[str, Any],
    *,
    ming_client: LLMClient | None = None,
    houjin_client: LLMClient | None = None,
    dushi_client: LLMClient | None = None,
    config: ObserverModeConfig | None = None,
    rng: random.Random | None = None,
) -> ObserverMonthSummary:
    """Run one finite observer month and append a summary to ``observer_log``."""

    ensure_observer_mode_state(world)
    active_config = config or ObserverModeConfig()
    month_start = int(world.get("month", 0) or 0)
    due_records = due_edicts(world, month_start)

    ming = _run_ming_cabinet(world, client=ming_client, config=active_config)
    houjin = _run_houjin_policy(world, client=houjin_client, config=active_config)
    executed_edicts, advance_errors, campaign_log = advance_world_one_month_for_observer(
        world,
        due_records=due_records,
        rng=rng,
        dushi_policy=active_config.dushi_policy,
        dushi_client=dushi_client,
        dushi_temperature=active_config.temperature_dushi,
        dushi_max_tokens=active_config.max_tokens_dushi,
    )

    dushi_notes: list[str] = []
    if campaign_log and active_config.dushi_policy == "llm_dushi" and dushi_client is None:
        dushi_notes.append("missing dushi client (campaign resolved via default history fallback)")

    metrics = summarize_world_metrics(world)
    notes = [*ming["notes"], *houjin["notes"], *advance_errors, *dushi_notes]
    summary = ObserverMonthSummary(
        month_start=month_start,
        month_end=int(world.get("month", month_start) or month_start),
        ming_ticket_attempted=bool(ming["attempted"]),
        ming_ticket_ok=bool(ming["ok"]),
        ming_approved_count=int(ming["approved_count"]),
        ming_issued_edict_count=int(ming["issued_count"]),
        ming_executed_edict_count=len(executed_edicts),
        ming_validator_errors=tuple([*ming["errors"], *advance_errors]),
        ming_validator_warnings=tuple(ming["warnings"]),
        houjin_attempted=bool(houjin["attempted"]),
        houjin_ok=bool(houjin["ok"]),
        houjin_executed=bool(houjin["executed"]),
        houjin_intent_kind=houjin["intent_kind"],
        houjin_errors=tuple(houjin["errors"]),
        houjin_warnings=tuple(houjin["warnings"]),
        treasury=float(metrics["treasury"]),
        houjin_main_manpower=metrics["houjin_main_manpower"],
        houjin_main_location=metrics["houjin_main_location"],
        frontier_pressure=metrics["frontier_pressure"],
        rebel_peak=float(metrics["rebel_peak"]),
        capital_controller=metrics["capital_controller"],
        notes=tuple(notes),
        experiment_pack_id=metrics.get("experiment_pack_id"),
        experiment_pack_label=metrics.get("experiment_pack_label"),
        outcome=(world.get("game_over") or {}).get("outcome"),
        campaign_decisions=tuple(campaign_log),
    )
    world["observer_log"].append(observer_month_summary_to_dict(summary))
    return summary


def run_observer_simulation(
    world: dict[str, Any],
    *,
    months: int,
    ming_client: LLMClient | None = None,
    houjin_client: LLMClient | None = None,
    dushi_client: LLMClient | None = None,
    config: ObserverModeConfig | None = None,
    rng: random.Random | None = None,
) -> list[ObserverMonthSummary]:
    """Run a finite observer simulation, capped at 36 months for PR-043."""

    active_config = replace(config, months=months) if config else ObserverModeConfig(months=months)
    active_rng = _observer_rng(world, rng)
    summaries: list[ObserverMonthSummary] = []
    for _ in range(active_config.months):
        summaries.append(
            run_observer_month(
                world,
                ming_client=ming_client,
                houjin_client=houjin_client,
                dushi_client=dushi_client,
                config=active_config,
                rng=active_rng,
            )
        )
        if world.get("game_over"):
            # 刀11 terminal reached (survived / southern_ming / fallen); the run is
            # decided and scorable, so stop instead of simulating past the end.
            break
    return summaries


__all__ = [
    "DEFAULT_MING_OBSERVER_QUESTION",
    "ObserverModeConfig",
    "advance_world_one_month_for_observer",
    "build_grand_secretary_observer_inputs",
    "ensure_observer_mode_state",
    "prepare_observer_world",
    "run_observer_month",
    "run_observer_simulation",
]
