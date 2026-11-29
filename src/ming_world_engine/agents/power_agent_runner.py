"""LLM runner for blind external power-agent intents."""

from __future__ import annotations

from dataclasses import dataclass
import json
from typing import Any

from ming_world_engine.agents.power_agent_intents import (
    PowerIntentDraftBundle,
    parse_power_intent_response,
    power_intent_bundle_to_dict,
)
from ming_world_engine.agents.power_agent_prompts import (
    POWER_INTENT_JSON_SCHEMA,
    build_power_agent_system_prompt,
    build_power_agent_user_prompt,
)
from ming_world_engine.llm.provider import LLMClient, LLMMessage


@dataclass(frozen=True)
class PowerIntentResponse:
    intent_bundle: PowerIntentDraftBundle | None
    raw_text: str
    provider: str
    model: str
    error: str | None = None


def _response_error(
    *,
    provider: str,
    model: str,
    error: str,
    raw_text: str = "",
) -> PowerIntentResponse:
    return PowerIntentResponse(
        intent_bundle=None,
        raw_text=raw_text,
        provider=provider,
        model=model,
        error=error,
    )


def _mock_power_intent(context_packet: dict[str, Any]) -> PowerIntentDraftBundle:
    agent = context_packet.get("agent", {}) if isinstance(context_packet, dict) else {}
    permissions = context_packet.get("command_permissions", {}) if isinstance(context_packet, dict) else {}
    agent_alias = str(agent.get("power_alias", "P00")) if isinstance(agent, dict) else "P00"
    army_aliases = permissions.get("army_aliases", []) if isinstance(permissions, dict) else []
    if not army_aliases:
        hold_aliases = permissions.get("hold_army_aliases", []) if isinstance(permissions, dict) else []
        hold_alias = str(hold_aliases[0]) if hold_aliases else ""
        if not hold_alias:
            own_armies = context_packet.get("own_armies", []) if isinstance(context_packet, dict) else []
            if isinstance(own_armies, list):
                for item in own_armies:
                    if isinstance(item, dict) and str(item.get("status", "")) not in {"destroyed", "offstage"}:
                        hold_alias = str(item.get("army_alias", ""))
                        break
                if not hold_alias:
                    for item in own_armies:
                        if isinstance(item, dict) and str(item.get("army_alias", "")):
                            hold_alias = str(item.get("army_alias", ""))
                            break
        if not hold_alias:
            raise ValueError("no holdable army alias available")
        data = {
            "agent_alias": agent_alias,
            "policy": "external_commander_v0",
            "intents": [
                {
                    "kind": "hold",
                    "army_alias": hold_alias,
                    "rationale_tags": ["no_active_army"],
                    "risk": "low",
                }
            ],
        }
        return parse_power_intent_response(data)

    army_alias = str(army_aliases[0])
    attack_targets = permissions.get("attack_targets_by_army", {}) if isinstance(permissions, dict) else {}
    move_targets = permissions.get("move_targets_by_army", {}) if isinstance(permissions, dict) else {}
    attack_options = attack_targets.get(army_alias, []) if isinstance(attack_targets, dict) else []
    move_options = move_targets.get(army_alias, []) if isinstance(move_targets, dict) else []
    memory = context_packet.get("recent_power_memory", []) if isinstance(context_packet, dict) else []
    avoid_repeat = any(
        isinstance(item, dict) and "avoid_repeat_attack" in set(item.get("lesson_tags", []))
        for item in memory
    )

    if attack_options and not avoid_repeat:
        intent = {
            "kind": "attack_army",
            "army_alias": army_alias,
            "target_army_alias": str(attack_options[0]),
            "rationale_tags": ["local_enemy_visible", "local_advantage"],
            "risk": "medium",
        }
    elif move_options:
        intent = {
            "kind": "move_army",
            "army_alias": army_alias,
            "target_region_alias": str(move_options[0]),
            "rationale_tags": ["seek_reachable_region", "avoid_static_pressure"],
            "risk": "medium",
        }
    else:
        intent = {
            "kind": "hold",
            "army_alias": army_alias,
            "rationale_tags": ["recover_supply", "avoid_unfavorable_attack"],
            "risk": "low",
        }
    return parse_power_intent_response(
        {
            "agent_alias": agent_alias,
            "policy": "external_commander_v0",
            "intents": [intent],
        }
    )


def ask_houjin_power_agent_for_intents(
    client: LLMClient,
    *,
    context_packet: dict[str, Any],
    temperature: float = 0.2,
    max_tokens: int = 512,
) -> PowerIntentResponse:
    """Ask the external power commander for one blind intent; never mutates world."""

    provider_name = getattr(client, "provider_name", "unknown")
    model = getattr(client, "model", "")

    if provider_name == "mock" and getattr(client, "canned_json", None) is None:
        try:
            bundle = _mock_power_intent(context_packet)
        except ValueError as exc:
            return _response_error(provider="mock", model=model, error=f"invalid mock intent: {exc}")
        return PowerIntentResponse(
            intent_bundle=bundle,
            raw_text=json.dumps(power_intent_bundle_to_dict(bundle), ensure_ascii=False),
            provider="mock",
            model=model,
        )

    try:
        messages = [
            LLMMessage(role="system", content=build_power_agent_system_prompt()),
            LLMMessage(role="user", content=build_power_agent_user_prompt(context_packet)),
        ]
    except AssertionError as exc:
        return _response_error(
            provider=provider_name,
            model=model,
            error=f"blind prompt/context failed forbidden-token check: {exc}",
        )

    data, response = client.generate_json(
        messages,
        schema=POWER_INTENT_JSON_SCHEMA,
        temperature=temperature,
        max_tokens=max_tokens,
    )
    if response.error:
        return _response_error(
            provider=response.provider,
            model=response.model,
            raw_text=response.text,
            error=response.error,
        )
    if data is None:
        return _response_error(
            provider=response.provider,
            model=response.model,
            raw_text=response.text,
            error="LLM returned invalid power intent JSON",
        )
    try:
        bundle = parse_power_intent_response(data)
    except ValueError as exc:
        return _response_error(
            provider=response.provider,
            model=response.model,
            raw_text=response.text or json.dumps(data, ensure_ascii=False),
            error=f"invalid power intent JSON: {exc}",
        )
    return PowerIntentResponse(
        intent_bundle=bundle,
        raw_text=response.text or json.dumps(data, ensure_ascii=False),
        provider=response.provider,
        model=response.model,
    )


__all__ = ["PowerIntentResponse", "ask_houjin_power_agent_for_intents"]
