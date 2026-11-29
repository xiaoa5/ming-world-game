"""Prompt builders for the LLM 督师 campaign/court decision seam.

设计上刻意**不走盲名**（这是与 `power_agent_prompts.py` / `grand_secretary_blind_prompts.py`
唯一但重要的不同）：己巳之变/斩毛文龙/袁下狱这类博弈点的意义就在于"面对一个
明确写名的历史十字路口,幕僚会怎么选"——盲名会抹掉决策本身的戏剧性。
月度施政(首辅票拟)与后金指挥仍走盲名,不受此模块影响。
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

CAMPAIGN_DECISION_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["choice", "reasoning"],
    "properties": {
        "choice": {"type": "string"},
        "reasoning": {"type": "string"},
    },
}

MAX_CAMPAIGN_PROMPT_CHARS = 4000


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def build_campaign_dushi_system_prompt() -> str:
    return (
        "你是这个明末策略游戏里的督师/阁臣决策幕僚，面对一次战役或朝议决断。\n"
        "规则：\n"
        "- 只能从给定的 options 里选一个 id，不能自造新选项。\n"
        "- 只返回一个 JSON 对象：{\"choice\": \"<option id>\", \"reasoning\": \"<一两句话，中文>\"}。\n"
        "- reasoning 简述你的军事/财政/朝局考量，不需要复述选项原文。\n"
        "- 你的选择只是建议，游戏引擎仍会校验合法性；不要输出除 JSON 外的任何文字。"
    )


def build_campaign_dushi_user_prompt(
    view: Mapping[str, Any],
    *,
    context: Mapping[str, Any] | None = None,
) -> str:
    pending = view.get("pending_decision") if isinstance(view, Mapping) else None
    options = pending.get("options") if isinstance(pending, Mapping) else None
    payload: dict[str, Any] = {
        "campaign_id": view.get("campaign_id"),
        "day": view.get("day"),
        "total_days": view.get("total_days"),
        "prompt": pending.get("prompt") if isinstance(pending, Mapping) else "",
        "options": [
            {
                "id": str(option.get("id", "")),
                "label": str(option.get("label", "")),
                "summary": str(option.get("summary", "")),
            }
            for option in (options or [])
            if isinstance(option, Mapping)
        ],
    }
    if context:
        payload["context"] = dict(context)

    prompt = (
        f"当前决断：\n{_json(payload)}\n\n"
        f"JSON schema：\n{_json(CAMPAIGN_DECISION_JSON_SCHEMA)}\n\n"
        "请从 options 中选择一个 id，返回一个 JSON 对象。"
    )
    if len(prompt) > MAX_CAMPAIGN_PROMPT_CHARS:
        prompt = prompt[: MAX_CAMPAIGN_PROMPT_CHARS - 1] + "..."
    return prompt


__all__ = [
    "CAMPAIGN_DECISION_JSON_SCHEMA",
    "MAX_CAMPAIGN_PROMPT_CHARS",
    "build_campaign_dushi_system_prompt",
    "build_campaign_dushi_user_prompt",
]
