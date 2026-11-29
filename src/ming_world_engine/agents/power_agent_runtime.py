"""Deterministic runtime for blind external power-agent intents."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

from ming_world_engine.agents.blind_alias import build_blind_alias_map
from ming_world_engine.agents.power_agent_context import build_houjin_power_context, viable_power_armies
from ming_world_engine.agents.power_agent_intents import (
    AMOUNT_INTENT_KINDS,
    PowerIntent,
    deanonymize_power_intent,
    power_intent_to_dict,
)
from ming_world_engine.agents.power_agent_runner import PowerIntentResponse, ask_houjin_power_agent_for_intents
from ming_world_engine.domain import are_hostile_camps
from ming_world_engine.domain.actions import PlayerAction
from ming_world_engine.llm.provider import LLMClient
from ming_world_engine.rules.action_execution import apply_military_action
from ming_world_engine.rules.army_actions import attack_army, is_sea_edge, move_army
from ming_world_engine.rules.presence import camp_id_for_power


# Real command kinds for the amount-only power levers (mirrors the greedy policy's
# 续力/补给, see rules/power_ai.py _houjin_greedy_policy). recruit_army routes through
# apply_military_action's actor-only 募兵 branch (reinforce, not province recruit) so
# cost is deducted from the acting power's own treasury, not Ming's.
_AMOUNT_INTENT_REAL_KIND = {"recruit_army": "募兵", "resupply_army": "补给"}


WARN_RECENT_COSTLY_REPEAT = "recent heavy loss against fortified target; repeated costly attack"
WARN_NO_VIABLE_ARMY_FALLBACK = "no_viable_army_fallback"


@dataclass(frozen=True)
class PowerIntentValidation:
    ok: bool
    errors: list[str]
    warnings: list[str]


@dataclass(frozen=True)
class PowerAgentResult:
    month: int
    agent_id: str
    policy: str
    intent_kind: str
    army_id: str | None
    target_region_id: str | None
    target_army_id: str | None
    ok: bool
    executed: bool
    message: str
    errors: list[str]
    warnings: list[str]
    rationale_tags: list[str]
    risk: str
    provider: str = ""
    model: str = ""
    raw_text: str = ""
    fallback: bool = False
    fallback_reason: str = ""
    original_intent_kind: str = ""
    executed_intent_kind: str = ""


def ensure_power_agent_state(world: dict) -> None:
    if not isinstance(world.get("power_agent_log"), list):
        world["power_agent_log"] = []


def power_agent_result_to_dict(result: PowerAgentResult | dict[str, Any]) -> dict[str, Any]:
    return asdict(result) if isinstance(result, PowerAgentResult) else dict(result)


def _army(world: dict, army_id: str | None) -> dict | None:
    if not army_id:
        return None
    army = world.get("armies", {}).get(army_id)
    return army if isinstance(army, dict) else None


def _same_power(world: dict, army: dict, power_id: str) -> bool:
    return str(army.get("power_id", "")) == power_id


def _is_navy_capable(army: dict) -> bool:
    return float((army.get("unit_mix") or {}).get("水师", 0.0)) > 0.0


def _recent_costly_repeat(world: dict, intent: PowerIntent) -> bool:
    if intent.kind != "attack_army" or not intent.target_army_id:
        return False
    target = _army(world, intent.target_army_id)
    if not target:
        return False
    region_id = str(target.get("location", ""))
    region = world.get("regions", {}).get(region_id, {})
    fortified = float(region.get("fortification", 0.0) or 0.0) >= 35.0
    for battle in reversed(list(world.get("battle_log", []))[-8:]):
        if not isinstance(battle, dict):
            continue
        if battle.get("region_id") != region_id:
            continue
        attacker = _army(world, str(battle.get("attacker_id", "")))
        if not attacker or attacker.get("power_id") != intent.power_id:
            continue
        costly = battle.get("outcome") == "defender_hold" or float(battle.get("attacker_losses", 0.0) or 0.0) >= 4.0
        if costly and fortified:
            return True
    return False


def validate_power_intent(world: dict, intent: PowerIntent) -> PowerIntentValidation:
    """Validate one de-anonymized power intent without mutating world."""

    errors: list[str] = []
    warnings: list[str] = []
    if intent.power_id not in world.get("powers", {}):
        errors.append(f"unknown power: {intent.power_id}")
    if intent.kind not in {"hold", "move_army", "attack_army"} | AMOUNT_INTENT_KINDS:
        errors.append(f"unsupported intent kind: {intent.kind}")

    army = _army(world, intent.army_id)
    if army is None:
        errors.append(f"unknown army: {intent.army_id}")
        return PowerIntentValidation(ok=False, errors=errors, warnings=warnings)
    if not _same_power(world, army, intent.power_id):
        errors.append(f"army does not belong to power {intent.power_id}")
    status = str(army.get("status", "unknown"))
    if intent.kind in {"move_army", "attack_army"} | AMOUNT_INTENT_KINDS and status != "active":
        errors.append(f"army must be active for {intent.kind}; current status is {status}")
    if intent.kind == "hold" and status in {"destroyed", "offstage"}:
        errors.append(f"army cannot hold while status is {status}")

    if intent.kind in AMOUNT_INTENT_KINDS:
        if intent.amount <= 0:
            errors.append(f"{intent.kind} requires a positive amount")
        else:
            treasury = float(world.get("powers", {}).get(intent.power_id, {}).get("treasury", 0.0) or 0.0)
            if intent.amount > treasury + 1e-9:
                errors.append(
                    f"{intent.kind} cost {intent.amount} exceeds {intent.power_id} treasury {round(treasury)}"
                )

    if intent.kind == "move_army":
        target_region = intent.target_region_id
        if not target_region or target_region not in world.get("regions", {}):
            errors.append(f"unknown target region: {target_region}")
        else:
            current = str(army.get("location", ""))
            if target_region == current:
                errors.append("move target is current region")
            neighbors = set(world.get("regions", {}).get(current, {}).get("neighbors", ()))
            if target_region not in neighbors:
                errors.append("target region is not adjacent")
            if is_sea_edge(current, target_region) and not _is_navy_capable(army):
                errors.append("target region requires sea movement but army has no naval capability")

    if intent.kind == "attack_army":
        target_army = _army(world, intent.target_army_id)
        if target_army is None:
            errors.append(f"unknown target army: {intent.target_army_id}")
        else:
            target_status = str(target_army.get("status", "unknown"))
            if target_status not in {"active", "routed"}:
                errors.append(f"target army cannot be attacked while status is {target_status}")
            if target_army.get("location") != army.get("location"):
                errors.append("target army is not in the same region")
            camp_a = camp_id_for_power(world, army.get("power_id"))
            camp_t = camp_id_for_power(world, target_army.get("power_id"))
            if not are_hostile_camps(camp_a, camp_t):
                errors.append("target army is not hostile")
            if _recent_costly_repeat(world, intent):
                warnings.append(WARN_RECENT_COSTLY_REPEAT)

    return PowerIntentValidation(ok=not errors, errors=errors, warnings=warnings)


def _append_result(world: dict, result: PowerAgentResult) -> PowerAgentResult:
    ensure_power_agent_state(world)
    durable_record = power_agent_result_to_dict(result)
    # Provider transcripts are transient diagnostics. Keep them on the return
    # object for the caller/evidence boundary, never inside canonical world.
    durable_record.pop("raw_text", None)
    world["power_agent_log"].append(durable_record)
    return result


def _result(
    world: dict,
    intent: PowerIntent,
    *,
    ok: bool,
    executed: bool,
    message: str,
    errors: list[str] | None = None,
    warnings: list[str] | None = None,
    provider: str = "",
    model: str = "",
    raw_text: str = "",
    fallback: bool = False,
    fallback_reason: str = "",
    original_intent_kind: str = "",
    executed_intent_kind: str = "",
) -> PowerAgentResult:
    return PowerAgentResult(
        month=int(world.get("month", 0)),
        agent_id=f"power:{intent.power_id}",
        policy=intent.policy,
        intent_kind=intent.kind,
        army_id=intent.army_id,
        target_region_id=intent.target_region_id,
        target_army_id=intent.target_army_id,
        ok=ok,
        executed=executed,
        message=message,
        errors=list(errors or []),
        warnings=list(warnings or []),
        rationale_tags=list(intent.rationale_tags or []),
        risk=intent.risk,
        provider=provider,
        model=model,
        raw_text=raw_text,
        fallback=fallback,
        fallback_reason=fallback_reason,
        original_intent_kind=original_intent_kind,
        executed_intent_kind=executed_intent_kind,
    )


def _has_no_viable_power_army(world: dict, power_id: str) -> bool:
    return not viable_power_armies(world, power_id)


def _should_no_viable_army_fallback(world: dict, intent: PowerIntent) -> bool:
    return intent.kind in {"hold", "move_army", "attack_army", "error"} | AMOUNT_INTENT_KINDS and _has_no_viable_power_army(
        world, intent.power_id
    )


def _no_viable_army_fallback_result(
    world: dict,
    intent: PowerIntent,
    *,
    provider: str = "",
    model: str = "",
    raw_text: str = "",
    original_error: str | None = None,
) -> PowerAgentResult:
    warnings = [WARN_NO_VIABLE_ARMY_FALLBACK]
    if original_error:
        warnings.append(f"original_error_suppressed: {original_error}")
    return _append_result(
        world,
        PowerAgentResult(
            month=int(world.get("month", 0)),
            agent_id=f"power:{intent.power_id}",
            policy=intent.policy,
            intent_kind="hold",
            army_id=intent.army_id or None,
            target_region_id=None,
            target_army_id=None,
            ok=True,
            executed=False,
            message="no viable active army; power agent held/nooped",
            errors=[],
            warnings=warnings,
            rationale_tags=["no_viable_active_army"],
            risk="low",
            provider=provider,
            model=model,
            raw_text=raw_text,
            fallback=True,
            fallback_reason="no_viable_army",
            original_intent_kind=intent.kind,
            executed_intent_kind="hold",
        ),
    )


def execute_power_intent(
    world: dict,
    intent: PowerIntent,
    *,
    validation: PowerIntentValidation | None = None,
    provider: str = "",
    model: str = "",
    raw_text: str = "",
) -> PowerAgentResult:
    """Validate and execute one intent, logging accepted and rejected results."""

    validation = validation or validate_power_intent(world, intent)
    if not validation.ok:
        if _should_no_viable_army_fallback(world, intent):
            return _no_viable_army_fallback_result(
                world,
                intent,
                provider=provider,
                model=model,
                raw_text=raw_text,
                original_error="; ".join(validation.errors),
            )
        return _append_result(
            world,
            _result(
                world,
                intent,
                ok=False,
                executed=False,
                message="intent rejected",
                errors=validation.errors,
                warnings=validation.warnings,
                provider=provider,
                model=model,
                raw_text=raw_text,
            ),
        )

    try:
        if intent.kind == "hold":
            message = "power agent held position"
        elif intent.kind == "move_army":
            message = move_army(world, intent.army_id, str(intent.target_region_id))
        elif intent.kind == "attack_army":
            message = attack_army(world, intent.army_id, str(intent.target_army_id))
        elif intent.kind in AMOUNT_INTENT_KINDS:
            # Validated legality + affordability above; route through apply_military_action
            # so cost is deducted from the acting power's own treasury (PR-026 payer routing),
            # not raised as an exception on failure -- hence the pre-validation.
            action = PlayerAction(
                kind=_AMOUNT_INTENT_REAL_KIND[intent.kind],
                actor=intent.army_id,
                amount=intent.amount,
            )
            message = apply_military_action(world, action)
        else:
            raise ValueError(f"unsupported intent kind: {intent.kind}")
    except ValueError as exc:
        return _append_result(
            world,
            _result(
                world,
                intent,
                ok=False,
                executed=False,
                message="execution failed",
                errors=[str(exc)],
                warnings=validation.warnings,
                provider=provider,
                model=model,
                raw_text=raw_text,
            ),
        )

    return _append_result(
        world,
        _result(
            world,
            intent,
            ok=True,
            executed=intent.kind != "hold",
            message=message,
            warnings=validation.warnings,
            provider=provider,
            model=model,
            raw_text=raw_text,
        ),
    )


def _error_result(world: dict, response: PowerIntentResponse, error: str) -> PowerAgentResult:
    intent = PowerIntent(
        power_id="houjin",
        kind="error",
        army_id="",
        rationale_tags=["provider_or_parser_error"],
        risk="low",
        policy="external_commander_v0",
    )
    return _append_result(
        world,
        _result(
            world,
            intent,
            ok=False,
            executed=False,
            message="power agent turn failed",
            errors=[error],
            provider=response.provider,
            model=response.model,
            raw_text=response.raw_text,
        ),
    )


def _no_viable_error_fallback_result(world: dict, response: PowerIntentResponse, error: str) -> PowerAgentResult:
    intent = PowerIntent(
        power_id="houjin",
        kind="error",
        army_id="",
        rationale_tags=["no_viable_active_army"],
        risk="low",
        policy="external_commander_v0",
    )
    return _no_viable_army_fallback_result(
        world,
        intent,
        provider=response.provider,
        model=response.model,
        raw_text=response.raw_text,
        original_error=error,
    )


def run_houjin_power_agent_turn(
    world: dict,
    client: LLMClient,
    *,
    seed: int | None = None,
) -> list[PowerAgentResult]:
    """Run one manual external power-agent turn. This is not called by step()."""

    ensure_power_agent_state(world)
    alias_map = build_blind_alias_map(
        world,
        seed=int(world.get("month", 0) if seed is None else seed),
        run_id="power_agent",
    )
    context = build_houjin_power_context(world, alias_map)
    response = ask_houjin_power_agent_for_intents(client, context_packet=context)
    if response.error or response.intent_bundle is None:
        if _has_no_viable_power_army(world, "houjin"):
            return [_no_viable_error_fallback_result(world, response, response.error or "missing intent bundle")]
        return [_error_result(world, response, response.error or "missing intent bundle")]

    results: list[PowerAgentResult] = []
    for draft in response.intent_bundle.intents:
        try:
            intent = deanonymize_power_intent(
                alias_map,
                draft,
                power_id="houjin",
                policy=response.intent_bundle.policy,
            )
        except ValueError as exc:
            failed = PowerIntent(
                power_id="houjin",
                kind=draft.kind,
                army_id="",
                rationale_tags=list(draft.rationale_tags or []),
                risk=draft.risk,
                policy=response.intent_bundle.policy,
            )
            if _should_no_viable_army_fallback(world, failed):
                results.append(
                    _no_viable_army_fallback_result(
                        world,
                        failed,
                        provider=response.provider,
                        model=response.model,
                        raw_text=response.raw_text,
                        original_error=str(exc),
                    )
                )
                continue
            results.append(
                _append_result(
                    world,
                    _result(
                        world,
                        failed,
                        ok=False,
                        executed=False,
                        message="intent de-anonymization failed",
                        errors=[str(exc)],
                        provider=response.provider,
                        model=response.model,
                        raw_text=response.raw_text,
                    ),
                )
            )
            continue
        validation = validate_power_intent(world, intent)
        results.append(
            execute_power_intent(
                world,
                intent,
                validation=validation,
                provider=response.provider,
                model=response.model,
                raw_text=response.raw_text,
            )
        )
    return results


__all__ = [
    "PowerAgentResult",
    "PowerIntentValidation",
    "WARN_NO_VIABLE_ARMY_FALLBACK",
    "ensure_power_agent_state",
    "execute_power_intent",
    "power_agent_result_to_dict",
    "run_houjin_power_agent_turn",
    "validate_power_intent",
]
