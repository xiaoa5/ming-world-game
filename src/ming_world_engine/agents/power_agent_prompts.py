"""Prompt builders for blind external power-agent intents."""

from __future__ import annotations

import json
from typing import Any

from ming_world_engine.agents.blind_tokens import assert_no_forbidden_decision_tokens
from ming_world_engine.agents.power_agent_intents import ALLOWED_POWER_INTENT_KINDS


MAX_POWER_AGENT_CONTEXT_CHARS = 5000
MAX_POWER_AGENT_PROMPT_CHARS = 7000

POWER_INTENT_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["agent_alias", "policy", "intents"],
    "properties": {
        "agent_alias": {"type": "string"},
        "policy": {"type": "string"},
        "intents": {
            "type": "array",
            "minItems": 1,
            "maxItems": 1,
            "items": {
                "type": "object",
                "required": ["kind", "army_alias", "rationale_tags", "risk"],
                "properties": {
                    "kind": {"type": "string", "enum": list(ALLOWED_POWER_INTENT_KINDS)},
                    "army_alias": {"type": "string"},
                    "target_region_alias": {"type": ["string", "null"]},
                    "target_army_alias": {"type": ["string", "null"]},
                    "amount": {"type": "integer"},
                    "rationale_tags": {
                        "type": "array",
                        "maxItems": 5,
                        "items": {"type": "string"},
                    },
                    "risk": {"type": "string", "enum": ["low", "medium", "high"]},
                },
            },
        },
    },
}


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def build_power_agent_system_prompt() -> str:
    allowed = ", ".join(ALLOWED_POWER_INTENT_KINDS)
    prompt = f"""You are an external-power field commander in an abstract strategy simulation.

Hard boundaries:
- You are not the world judge.
- You must not mutate state or claim an order has executed.
- You only see blind aliases and banded battlefield facts.
- Use only aliases present in command_permissions.
- Return exactly one JSON object.
- Do not use real-world country names, dynasty names, historical names, real place names, real person names, or real weapon names.
- Do not output canonical fields: power_id, army_id, region_id, target_region, target_region_id, target_army, target_army_id, actor, target, real_name, canonical_name.
- Output at most one intent.
- If army_status.viable_army_count is 0, choose hold/noop and do not propose attack_army or move_army.
- Do not propose attack_army or move_army when army_status.can_attack or army_status.can_move is false.
- Destroyed, absent, zero-strength, or non-active armies cannot attack or move.
- If a same-region legal attack target is available and no strong recent heavy-loss warning applies, prefer attack_army over hold.
- If no same-region attack target exists, consider move_army toward a neighboring target with enemy presence, enemy controller, or contested status.
- Choose hold using command_permissions.hold_army_aliases only for recovery, high risk, no useful legal move, or no active army.
- Repeated costly attacks are allowed but strategically risky. If you repeat one, explain via rationale_tags.

Allowed intent kinds:
{allowed}

Intent rules:
- hold requires an army_alias from command_permissions.hold_army_aliases.
- move_army requires army_alias and target_region_alias.
- attack_army requires army_alias and target_army_alias.
- recruit_army and resupply_army require army_alias and a positive integer amount; they must not include target_region_alias or target_army_alias.
- move_army and attack_army require army_alias from command_permissions.army_aliases.
- recruit_army and resupply_army also require army_alias from command_permissions.army_aliases (destroyed, absent, or non-active armies cannot recruit or resupply).
- Use target_region_alias only from command_permissions.move_targets_by_army[army_alias].
- Use target_army_alias only from command_permissions.attack_targets_by_army[army_alias].
- Use command_permissions.move_target_cards_by_army and attack_target_cards_by_army to compare legal options.
- recruit_army rebuilds lost manpower; use it when an own_armies row has a low manpower_band and own_power_status.recruit_amount_options is non-empty, choosing amount from that list.
- resupply_army restores supply; use it when an own_armies row has a low supply_band and own_power_status.resupply_amount_options is non-empty, choosing amount from that list, especially before a costly march or attack.
- If own_power_status.recruit_amount_options or resupply_amount_options is empty, that lever cannot help this turn; do not propose it.
- recruit_army has a homeland population ceiling: if own_power_status.mobilization_cap_reached is true, manpower cannot be raised further no matter the amount, so do not propose recruit_army.
- If command_permissions.army_aliases is empty, do not invent an army alias for move_army, attack_army, recruit_army, or resupply_army.
- If recent_power_memory says avoid_repeat_attack, prefer hold or a different reachable region unless you have a clear rationale_tags reason."""
    assert_no_forbidden_decision_tokens(prompt)
    return prompt


def build_power_agent_user_prompt(context_packet: dict[str, Any]) -> str:
    context_text = _json(context_packet)
    if len(context_text) > MAX_POWER_AGENT_CONTEXT_CHARS:
        context_text = context_text[: MAX_POWER_AGENT_CONTEXT_CHARS - 1] + "..."
    agent_alias = ""
    agent = context_packet.get("agent", {}) if isinstance(context_packet, dict) else {}
    if isinstance(agent, dict):
        agent_alias = str(agent.get("power_alias", "")).strip()
    permissions = context_packet.get("command_permissions", {}) if isinstance(context_packet, dict) else {}
    army_alias = "A00"
    target_region_alias = ""
    target_army_alias = ""
    if isinstance(permissions, dict):
        army_aliases = permissions.get("army_aliases", [])
        if isinstance(army_aliases, list) and army_aliases:
            army_alias = str(army_aliases[0])
        attack_targets = permissions.get("attack_targets_by_army", {})
        if isinstance(attack_targets, dict):
            for candidate_army, targets in attack_targets.items():
                if isinstance(targets, list) and targets:
                    army_alias = str(candidate_army)
                    target_army_alias = str(targets[0])
                    break
        move_targets = permissions.get("move_targets_by_army", {})
        if not target_army_alias and isinstance(move_targets, dict):
            for candidate_army, targets in move_targets.items():
                if isinstance(targets, list) and targets:
                    army_alias = str(candidate_army)
                    target_region_alias = str(targets[0])
                    break
    own_power_status = (
        context_packet.get("own_power_status", {}) if isinstance(context_packet, dict) else {}
    )
    resupply_options = (
        own_power_status.get("resupply_amount_options", []) if isinstance(own_power_status, dict) else []
    )
    example_intent: dict[str, Any]
    if target_army_alias:
        example_intent = {
            "kind": "attack_army",
            "army_alias": army_alias,
            "target_army_alias": target_army_alias,
            "rationale_tags": ["local_enemy_visible", "exploit_opening"],
            "risk": "medium",
        }
    elif target_region_alias:
        example_intent = {
            "kind": "move_army",
            "army_alias": army_alias,
            "target_region_alias": target_region_alias,
            "rationale_tags": ["advance_to_contact", "seek_better_position"],
            "risk": "medium",
        }
    elif isinstance(resupply_options, list) and resupply_options:
        example_intent = {
            "kind": "resupply_army",
            "army_alias": army_alias,
            "amount": int(resupply_options[0]),
            "rationale_tags": ["low_supply", "prepare_before_next_move"],
            "risk": "low",
        }
    else:
        example_intent = {
            "kind": "hold",
            "army_alias": army_alias,
            "rationale_tags": ["recover_supply", "avoid_repeat_attack"],
            "risk": "low",
        }
    example = {
        "agent_alias": agent_alias or "P00",
        "policy": "external_commander_v0",
        "intents": [example_intent],
    }
    prompt = f"""Blind battlefield context:
{context_text}

JSON schema:
{_json(POWER_INTENT_JSON_SCHEMA)}

Example shape:
{_json(example)}

Return one JSON object with one intent. Use only aliases from command_permissions."""
    if len(prompt) > MAX_POWER_AGENT_PROMPT_CHARS:
        prompt = prompt[: MAX_POWER_AGENT_PROMPT_CHARS - 1] + "..."
    assert_no_forbidden_decision_tokens(prompt)
    return prompt


__all__ = [
    "MAX_POWER_AGENT_CONTEXT_CHARS",
    "MAX_POWER_AGENT_PROMPT_CHARS",
    "POWER_INTENT_JSON_SCHEMA",
    "build_power_agent_system_prompt",
    "build_power_agent_user_prompt",
]
