"""Versioned prompts for the bounded deliberation judgment contract."""

from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
import json
from typing import Any

from ming_world_engine.agents.blind_tokens import assert_no_forbidden_decision_tokens
from ming_world_engine.deliberation.local_cooperation import (
    LOCAL_CONCERN_CODES as LOCAL_CONCERN_CODES,
)
from ming_world_engine.llm.provider import LLMMessage


DELIBERATION_JUDGE_PROMPT_VERSION = "wp07c-v1"

_CENTRAL_CONCERN_ORDER: tuple[str, ...] = (
    "fiscal_capacity",
    "administrative_feasibility",
    "procedural_legitimacy",
    "anti_corruption",
    "orthodoxy",
    "local_stability",
    "insufficient_evidence",
    "personal_offense",
)
CENTRAL_CONCERN_CODES = frozenset(_CENTRAL_CONCERN_ORDER)

_LOCAL_CONCERN_ORDER: tuple[str, ...] = tuple(
    code
    for code in (
        "staffing_capacity",
        "local_unrest",
        "elite_backlash",
        "local_credit",
        "implementation_cost",
        "insufficient_evidence",
        "personal_offense",
    )
    if code in LOCAL_CONCERN_CODES
)
if frozenset(_LOCAL_CONCERN_ORDER) != LOCAL_CONCERN_CODES:
    raise RuntimeError("local deliberation concern registry is not represented in prompt order")

_ALL_CONCERN_CODES: tuple[str, ...] = tuple(
    dict.fromkeys((*_CENTRAL_CONCERN_ORDER, *_LOCAL_CONCERN_ORDER))
)

DELIBERATION_JUDGMENT_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "outcome": {
            "type": "string",
            "enum": ["swayed", "unmoved", "offended"],
        },
        "concern_code": {
            "type": "string",
            "enum": list(_ALL_CONCERN_CODES),
        },
        "public_reason": {
            "type": "string",
            "minLength": 12,
            "maxLength": 180,
        },
    },
    "required": ["outcome", "concern_code", "public_reason"],
    "additionalProperties": False,
}

# Compatibility spelling for adapters that name the actor rather than the
# returned object.
DELIBERATION_JUDGE_JSON_SCHEMA = DELIBERATION_JUDGMENT_JSON_SCHEMA


def concern_codes_for_scope(scope: str) -> tuple[str, ...]:
    """Return the explicitly registered concern codes in stable prompt order."""

    if scope == "central":
        return _CENTRAL_CONCERN_ORDER
    if scope == "local":
        return _LOCAL_CONCERN_ORDER
    raise ValueError(f"unsupported deliberation scope: {scope!r}")


def deliberation_judgment_json_schema(scope: str) -> dict[str, Any]:
    """Return a detached exact-object schema narrowed to one scope."""

    schema = deepcopy(DELIBERATION_JUDGMENT_JSON_SCHEMA)
    schema["properties"]["concern_code"]["enum"] = list(
        concern_codes_for_scope(scope)
    )
    return schema


def build_deliberation_judge_system_prompt(scope: str) -> str:
    """Build the system instruction for exactly one institutional scope."""

    concern_codes = ", ".join(concern_codes_for_scope(scope))
    scope_note = (
        "若 interests 出现 implementation_cost，只能把相关中央关切归入 "
        "fiscal_capacity，不得把 implementation_cost 作为中央 concern_code。"
        if scope == "central"
        else "concern_code 只能来自地方关切注册表。"
    )
    prompt = (
        "你只判断这段说法是否改变当前官员立场。\n"
        "你不是政策执行者、会议主持者、投票器或授权者。\n"
        "只能返回一个 exact JSON object，不得使用 markdown。\n"
        "object 只能有 outcome、concern_code、public_reason 三个字段。\n"
        "outcome 只能是 swayed、unmoved、offended。\n"
        f"当前 scope 是 {scope}；concern_code 只能是：{concern_codes}。\n"
        f"{scope_note}\n"
        "不得输出行动、批准、表决、授权、数值变化或推理过程。\n"
        "public_reason 只能用一句简短公开表述解释官员关切，不得提及代号、专名、"
        "endpoint、key、provider、model 或自身身份。"
    )
    assert_no_forbidden_decision_tokens(prompt)
    return prompt


def _scope_from_context(context: Mapping[str, Any]) -> str:
    official = context.get("official")
    scope = official.get("scope") if isinstance(official, Mapping) else None
    if scope not in {"central", "local"}:
        raise ValueError("deliberation context has no supported official scope")
    return str(scope)


def build_deliberation_judge_user_prompt(context: Mapping[str, Any]) -> str:
    """Serialize the blind context and scope-specific response schema."""

    scope = _scope_from_context(context)
    payload = {
        "prompt_version": DELIBERATION_JUDGE_PROMPT_VERSION,
        "response_schema": deliberation_judgment_json_schema(scope),
        "context": dict(context),
    }
    prompt = (
        "按 response_schema 判断 context.player_argument 对当前立场的影响。"
        "只返回一个 JSON object。\n"
        + json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    )
    assert_no_forbidden_decision_tokens(prompt)
    return prompt


def build_deliberation_judge_messages(
    context: Mapping[str, Any],
) -> list[dict[str, str]]:
    """Return a deterministic plain-data message representation."""

    scope = _scope_from_context(context)
    messages = [
        {"role": "system", "content": build_deliberation_judge_system_prompt(scope)},
        {"role": "user", "content": build_deliberation_judge_user_prompt(context)},
    ]
    assert_no_forbidden_decision_tokens(
        json.dumps(messages, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    )
    return messages


def build_deliberation_llm_messages(
    context: Mapping[str, Any],
) -> list[LLMMessage]:
    """Return provider-neutral ``LLMMessage`` values for the judge adapter."""

    return [LLMMessage(**message) for message in build_deliberation_judge_messages(context)]


build_deliberation_messages = build_deliberation_llm_messages


__all__ = [
    "CENTRAL_CONCERN_CODES",
    "DELIBERATION_JUDGE_JSON_SCHEMA",
    "DELIBERATION_JUDGE_PROMPT_VERSION",
    "DELIBERATION_JUDGMENT_JSON_SCHEMA",
    "LOCAL_CONCERN_CODES",
    "build_deliberation_judge_messages",
    "build_deliberation_judge_system_prompt",
    "build_deliberation_judge_user_prompt",
    "build_deliberation_llm_messages",
    "build_deliberation_messages",
    "concern_codes_for_scope",
    "deliberation_judgment_json_schema",
]
