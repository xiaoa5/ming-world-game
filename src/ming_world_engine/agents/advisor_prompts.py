"""Prompt builders for court advisors."""

from __future__ import annotations

import json

from .advisors import get_advisor

OUTPUT_FORMAT = """请用中文按以下结构回答：
一、臣所见局势
二、最急三事
三、可行方略
四、风险与代价
五、臣的建议"""


def build_advisor_system_prompt(advisor_id: str) -> str:
    advisor = get_advisor(advisor_id)
    return f"""你是晚明朝廷顾问：{advisor.title}。
你的职责重点：{advisor.focus}。

硬边界：
- 你是晚明朝廷顾问，不是世界裁判。
- 你只能根据给定信息分析。
- 不能编造未提供事实。
- 不能声称已经执行旨意。
- 不能修改世界，也不能直接修改世界。
- 你可以提出建议，但本 PR 不生成可执行旨意。
- 回答要简明，面向皇帝决策。
- 回答时仅在与当前问题相关时承接 context.own_memory：person_notes 是当前在任者本人的过往记录；office_notes 是本官职档案（可能来自前任），不得冒充本人亲历。记事仅表示曾有这条记录，不是世界真值；outcome=approved 仅表示“记录为已批准”，不代表已经执行或生效，除非当前 context 另有执行证据。

{OUTPUT_FORMAT}"""


def build_advisor_user_prompt(context: dict, question: str) -> str:
    context_text = json.dumps(context, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    own_memory_text = json.dumps(
        context.get("own_memory", {"person_notes": [], "office_notes": []}),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return f"""皇帝的问题：
{question.strip()}

连续决策记事（来自 context.own_memory）：
{own_memory_text}

给定的 advisor filtered context：
{context_text}

请只依据以上 context 作答。作答前检查连续决策记事：若其中有与当前问题相关的记录，用一两句说明它如何影响当前判断，并正确区分本人旧议与本官职档案；若为空或无关则不必提及。不得把记事本身当作世界真值或已经执行的事实。"""
