"""Versioned prompts for bounded official historical-source research."""

from __future__ import annotations

from copy import deepcopy
from hashlib import sha256
import json
from typing import Any, Mapping, Sequence

from ming_world_engine.llm.provider import LLMMessage


HISTORICAL_SEARCH_PLAN_PROMPT_VERSION = "historical-source-search-plan-v1"
HISTORICAL_ARGUMENT_PROMPT_VERSION = "historical-source-argument-v1"

_QUERY_PROPERTIES: dict[str, Any] = {
    "purpose": {
        "type": "string",
        "enum": ["primary_basis", "counter_basis"],
    },
    "terms_any": {
        "type": "array",
        "minItems": 1,
        "maxItems": 8,
        "items": {"type": "string", "minLength": 1, "maxLength": 32},
    },
    "terms_all": {
        "type": "array",
        "maxItems": 4,
        "items": {"type": "string", "minLength": 1, "maxLength": 32},
    },
    "exclude_terms": {
        "type": "array",
        "maxItems": 4,
        "items": {"type": "string", "minLength": 1, "maxLength": 32},
    },
    "work_ids": {
        "type": "array",
        "maxItems": 6,
        "items": {"type": "string"},
    },
    "topic_ids": {
        "type": "array",
        "maxItems": 6,
        "items": {"type": "string"},
    },
    "policy_ids": {
        "type": "array",
        "maxItems": 4,
        "items": {"type": "string"},
    },
    "expand_aliases": {"type": "boolean"},
    "max_results": {"type": "integer", "minimum": 1, "maximum": 8},
}

HISTORICAL_SEARCH_PLAN_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "queries": {
            "type": "array",
            "minItems": 2,
            "maxItems": 2,
            "prefixItems": [
                {
                    "type": "object",
                    "properties": deepcopy(_QUERY_PROPERTIES),
                    "required": list(_QUERY_PROPERTIES),
                    "additionalProperties": False,
                },
                {
                    "type": "object",
                    "properties": deepcopy(_QUERY_PROPERTIES),
                    "required": list(_QUERY_PROPERTIES),
                    "additionalProperties": False,
                },
            ],
            "items": False,
        }
    },
    "required": ["queries"],
    "additionalProperties": False,
}

HISTORICAL_ARGUMENT_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "position": {
            "type": "string",
            "enum": ["supports", "opposes", "mixed", "insufficient"],
        },
        "selected_passage_ids": {
            "type": "array",
            "minItems": 0,
            "maxItems": 2,
            "items": {"type": "string"},
        },
        "counter_passage_ids": {
            "type": "array",
            "minItems": 0,
            "maxItems": 1,
            "items": {"type": "string"},
        },
        "interpretation_code": {
            "type": "string",
            "enum": [
                "ancestral_constraint",
                "qualified_change",
                "statutory_support",
                "procedural_support",
                "fiscal_support",
                "accountability_support",
                "countervailing_precedent",
                "insufficient_evidence",
            ],
        },
        "public_argument": {
            "type": "string",
            "minLength": 30,
            "maxLength": 400,
        },
    },
    "required": [
        "position",
        "selected_passage_ids",
        "counter_passage_ids",
        "interpretation_code",
        "public_argument",
    ],
    "additionalProperties": False,
}


def _canonical_json(value: object) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    )


_HISTORICAL_SEARCH_PLAN_SCHEMA_JSON = _canonical_json(
    HISTORICAL_SEARCH_PLAN_JSON_SCHEMA
)
_HISTORICAL_ARGUMENT_SCHEMA_JSON = _canonical_json(
    HISTORICAL_ARGUMENT_JSON_SCHEMA
)


def historical_search_plan_json_schema() -> dict[str, Any]:
    """Return a fresh exact schema from a module-private immutable encoding."""

    return json.loads(_HISTORICAL_SEARCH_PLAN_SCHEMA_JSON)


def historical_argument_json_schema() -> dict[str, Any]:
    """Return a fresh exact schema from a module-private immutable encoding."""

    return json.loads(_HISTORICAL_ARGUMENT_SCHEMA_JSON)


def build_historical_search_plan_messages(
    context: Mapping[str, Any],
) -> list[LLMMessage]:
    """Build the first logical call without exposing tools, paths, or world."""

    system = (
        "你为一名只读史料检索规划员。你只能为当前盲化议题提出两条有限的固定字符串"
        "检索计划，不能判断、批准、表决、授权或执行任何游戏行动。\n"
        "只返回一个 exact JSON object，不得使用 markdown。第一条 purpose 必须为 "
        "primary_basis，第二条必须为 counter_basis；字段不得缺失或增加。\n"
        "terms 只是文本，不是 regex、路径、glob、shell 参数、命令或 passage ID。"
        "只能使用 context 中列出的 work/topic/policy ID，并遵守查询和结果预算。"
    )
    payload = {
        "prompt_version": HISTORICAL_SEARCH_PLAN_PROMPT_VERSION,
        "response_schema": historical_search_plan_json_schema(),
        "context": dict(context),
    }
    user = "为 context 形成主证与反证检索计划。只返回 JSON。\n" + _canonical_json(
        payload
    )
    return [
        LLMMessage(role="system", content=system),
        LLMMessage(role="user", content=user),
    ]


def build_historical_argument_messages(
    context: Mapping[str, Any],
    *,
    search_summary: Mapping[str, Any],
    primary_passages: Sequence[Mapping[str, Any]],
    counter_passages: Sequence[Mapping[str, Any]],
) -> list[LLMMessage]:
    """Build the second logical call from backend-owned hit/read projections."""

    system = (
        "你只根据系统已检索并读取的候选史料形成一段有出处的公开理由。你不是史料"
        "搜索器、原文生成器、政策执行者、会议主持者、投票器或授权者。\n"
        "只返回一个 exact JSON object，不得使用 markdown、额外字段或推理过程。"
        "selected_passage_ids 只能取 primary_passages 中的 ID；"
        "counter_passage_ids 只能取 counter_passages 中的 ID；不得发明或重复 ID。\n"
        "public_argument 只能解释，不得直接引述或伪称“原文曰”，不得输出原文、"
        "endpoint、key、provider、model，也不得声称已经表决、授权或执行。"
    )
    payload = {
        "prompt_version": HISTORICAL_ARGUMENT_PROMPT_VERSION,
        "response_schema": historical_argument_json_schema(),
        "context": dict(context),
        "search_summary": dict(search_summary),
        "primary_passages": [dict(value) for value in primary_passages],
        "counter_passages": [dict(value) for value in counter_passages],
    }
    user = "依据候选史料形成 OfficialEvidenceArgument。只返回 JSON。\n" + (
        _canonical_json(payload)
    )
    return [
        LLMMessage(role="system", content=system),
        LLMMessage(role="user", content=user),
    ]


def historical_prompt_identity(messages: Sequence[LLMMessage]) -> str:
    """Hash a prompt without retaining its full text in acceptance evidence."""

    payload = [
        {"role": message.role, "content": message.content} for message in messages
    ]
    return sha256(_canonical_json(payload).encode("utf-8")).hexdigest()


__all__ = [
    "HISTORICAL_ARGUMENT_JSON_SCHEMA",
    "HISTORICAL_ARGUMENT_PROMPT_VERSION",
    "HISTORICAL_SEARCH_PLAN_JSON_SCHEMA",
    "HISTORICAL_SEARCH_PLAN_PROMPT_VERSION",
    "build_historical_argument_messages",
    "build_historical_search_plan_messages",
    "historical_argument_json_schema",
    "historical_prompt_identity",
    "historical_search_plan_json_schema",
]
