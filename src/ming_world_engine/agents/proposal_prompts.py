"""Prompt builders for advisor-generated edict proposal drafts."""

from __future__ import annotations

import json
from typing import Any

from ming_world_engine.domain.regions import CANONICAL_REGIONS

from .advisors import get_advisor

ALLOWED_PROPOSAL_KINDS: tuple[str, ...] = (
    "加税",
    "增饷",
    "赈济",
    "剿匪",
    "封锁",
    "裁驿",
    "核账",
    "整顿财税",
    "招抚",
    "募兵",
    "练兵",
    "配械",
    "补给",
    "进军",
    "攻击",
    "拨饷",
    "清丈",
    "核优免",
    "裁宗禄",
)

DISALLOWED_EXAMPLES: tuple[str, ...] = (
    "派官",
    "调任",
    "督师",
    "派太监",
)

INVALID_TARGET_EXAMPLES: tuple[str, ...] = (
    "全国",
    "江南/浙江",
    "川陕",
    "江北",
    "兵部",
    "辽东总兵",
)

ACTION_FIELD_RULES_TEXT = (
    "Action field rules: "
    "加税/增饷/赈济/剿匪/封锁/整顿财税/招抚/募兵/清丈/核优免 require province and positive integer amount; "
    "裁驿/核账 require province and must not include amount; "
    "裁宗禄 requires only a positive integer amount and no province or actor; "
    "练兵/配械/补给 require actor and positive integer amount, where actor is an active Ming army name; "
    "进军 requires actor and target province; "
    "攻击 requires actor and target enemy army. "
    "Never output an action with only kind, and never output an amount action without province or actor."
)

PROPOSAL_JSON_SCHEMA: dict = {
    "type": "object",
    "required": ["proposals"],
    "properties": {
        "proposals": {
            "type": "array",
            "maxItems": 3,
            "items": {
                "type": "object",
                "required": [
                    "title",
                    "rationale",
                    "actions",
                    "expected_benefit",
                    "known_risk",
                    "confidence",
                ],
                "properties": {
                    "title": {"type": "string"},
                    "rationale": {"type": "string"},
                    "actions": {
                        "type": "array",
                        "minItems": 1,
                        "maxItems": 3,
                        "items": {
                            "type": "object",
                            "required": ["kind"],
                            "description": ACTION_FIELD_RULES_TEXT,
                            "properties": {
                                "kind": {"type": "string"},
                                "province": {"type": ["string", "null"]},
                                "amount": {"type": "integer"},
                                "actor": {"type": ["string", "null"]},
                                "target": {"type": ["string", "null"]},
                            },
                        },
                    },
                    "expected_benefit": {"type": "string"},
                    "known_risk": {"type": "string"},
                    "confidence": {"type": "string", "enum": ["low", "medium", "high"]},
                },
            },
        }
    },
}


def build_proposal_system_prompt(advisor_id: str) -> str:
    advisor = get_advisor(advisor_id)
    allowed = "、".join(ALLOWED_PROPOSAL_KINDS)
    disallowed = "、".join(DISALLOWED_EXAMPLES)
    return f"""{ACTION_FIELD_RULES_TEXT}

你是晚明朝廷顾问：{advisor.title}。
你的职责重点：{advisor.focus}。

硬边界：
- 你只生成待皇帝批红的草案 JSON，不执行旨意。
- 你不是世界裁判，不能修改 world，不能声称已经执行任何旨意。
- 只能根据给定 filtered context 起草，不得编造未提供事实。
- 草案只可使用这些 action kind：{allowed}。
- 本层禁止这些 action kind：{disallowed}。
- 最多 3 个 proposal，每个 proposal 最多 3 条 action。
- 加税、增饷、赈济、剿匪、封锁、整顿财税、招抚、募兵、练兵、配械、补给、清丈、核优免必须带正整数 amount。
- 裁驿、核账、进军、攻击不要带 amount；不确定时少提或不提。
- 清丈、核优免须带 province；裁宗禄是国策，只带正整数 amount，不带 province 或 actor。
- raise_tax/加税 立即见效且不花库银，只是短期缓解；清丈、核优免能永久扩大该省税基，裁宗禄能永久裁减宗禄这项固定开支——国库长期低迷时优先用这三者而非反复加税。
- 输出必须是一个 valid JSON object；不要 markdown，不要解释文字。"""


def _active_ming_army_names(value: Any) -> list[str]:
    names: list[str] = []

    def visit(item: Any) -> None:
        if isinstance(item, dict):
            name = str(item.get("name", "")).strip()
            status = str(item.get("status", "")).strip()
            camp_id = str(item.get("camp_id", "")).strip()
            power_id = str(item.get("power_id", "")).strip()
            if (
                name
                and status == "active"
                and (camp_id == "ming_camp" or power_id in {"ming", "guanning", "dongjiang_command"})
                and name not in names
            ):
                names.append(name)
            for child in item.values():
                visit(child)
        elif isinstance(item, list):
            for child in item:
                visit(child)

    visit(value)
    return names[:8]


def _target_constraints_text(context: dict) -> str:
    snapshot = context.get("current_snapshot", context)
    army_names = _active_ming_army_names(snapshot)
    armies = "、".join(army_names) if army_names else "当前 context 未提供可用明军名称"
    return "\n".join(
        [
            "Deterministic target constraints:",
            ACTION_FIELD_RULES_TEXT,
            "province 必须精确使用这些大明行政区之一：" + "、".join(CANONICAL_REGIONS),
            "不要使用这些泛称/非规范目标：" + "、".join(INVALID_TARGET_EXAMPLES),
            "金额类 action 必须带正整数 amount：加税、增饷、赈济、剿匪、封锁、整顿财税、招抚、募兵、练兵、配械、补给、清丈、核优免。",
            "非金额 action 不要带 amount：裁驿、核账、进军、攻击。",
            "裁宗禄是国策：只带正整数 amount，不带 province 或 actor。",
            "练兵/配械/补给/进军/攻击必须使用 context 中可见的 active 明军名称；若没有可用明军名称，就不要生成军队动作。",
            "当前可用 active 明军名称：" + armies,
        ]
    )


def build_proposal_user_prompt(context: dict, question: str) -> str:
    context_text = json.dumps(context, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    schema_text = json.dumps(PROPOSAL_JSON_SCHEMA, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    example = {
        "proposals": [
            {
                "title": "先赈陕西并稳边饷",
                "rationale": "陕西民困与边防支出同时牵动大局。",
                "actions": [
                    {"kind": "赈济", "province": "陕西", "amount": 50},
                    {"kind": "增饷", "province": "辽东/关宁", "amount": 80},
                ],
                "expected_benefit": "压低民怨并稳住辽东军心。",
                "known_risk": "耗银较多，若库银不足会挤压下月空间。",
                "confidence": "medium",
            }
        ]
    }
    example_text = json.dumps(example, ensure_ascii=False, separators=(",", ":"))
    return f"""皇帝的垂询：
{question.strip()}

advisor filtered context：
{context_text}

JSON schema：
{schema_text}

{_target_constraints_text(context)}

示例格式：
{example_text}

请只输出一个 JSON object，顶层必须是 proposals。"""


__all__ = [
    "ALLOWED_PROPOSAL_KINDS",
    "DISALLOWED_EXAMPLES",
    "PROPOSAL_JSON_SCHEMA",
    "build_proposal_system_prompt",
    "build_proposal_user_prompt",
]
