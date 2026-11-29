"""Run local official Q&A through the provider-neutral LLM harness."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ming_world_engine.llm.provider import LLMClient, LLMMessage

from .local_official_prompts import (
    build_local_official_system_prompt,
    build_local_official_user_prompt,
)


@dataclass(frozen=True)
class LocalOfficialResponse:
    official_name: str
    region_id: str
    question: str
    answer: str
    provider: str
    model: str
    error: str | None = None


def _mock_local_official_answer(context: dict[str, Any]) -> str:
    snapshot = context.get("current_snapshot", context)
    official = snapshot.get("official", {}) or context.get("speaker", {})
    if "region" in snapshot:
        region = snapshot.get("region", {})
    else:
        places = context.get("relevant_places", [])
        region = places[0] if places else {}
    observed = region.get("observed", {})
    court_public = snapshot.get("court_public", {})
    limitations = region.get("limitations", [])
    limitation_text = "；".join(str(item) for item in limitations) or "暂无额外迟误。"
    return (
        f"【mock {official.get('name', '地方官')}】臣据{region.get('id', '本地')}所见奏对。\n\n"
        "一、本地实情\n"
        f"本地奏报状态为{region.get('report_status', '未知')}；民情为"
        f"{observed.get('unrest_band', '未知')}，流寇为{observed.get('rebel_band', '未知')}，"
        f"民困为{observed.get('misery_band', '未知')}。\n\n"
        "二、臣所忧\n"
        f"{limitation_text} 辽东警讯为{court_public.get('liao_warning_band', '未知')}，"
        f"府库为{court_public.get('treasury_band', '未知')}。\n\n"
        "三、可行旨意\n"
        "若陛下准允，可先小额赈济、剿匪或补给，仍须经批红与 deterministic validator。\n\n"
        "四、风险\n"
        "臣只据本地所见奏报，交战或失控地区可能迟误失真。\n\n"
        "五、臣请陛下裁断\n"
        "请陛下以朝廷全局再裁，臣不能自行执行旨意。"
    )


def ask_local_official(
    client: LLMClient,
    *,
    context: dict[str, Any],
    question: str,
    temperature: float = 0.4,
    max_tokens: int = 1200,
) -> LocalOfficialResponse:
    """Ask one local official for a report/reply only.

    This does not mutate world, does not create PlayerAction, and does not
    validate or execute proposals. Callers may enqueue the returned text as a
    CourtMessage after applying deterministic communication delay.
    """

    clean_question = question.strip()
    snapshot = context.get("current_snapshot", context)
    official = snapshot.get("official", {}) or context.get("speaker", {})
    if "region" in snapshot:
        region = snapshot.get("region", {})
    else:
        places = context.get("relevant_places", [])
        region = places[0] if places else {}
    official_name = str(official.get("name", ""))
    region_id = str(region.get("id", region.get("region_id", "")))
    provider_name = getattr(client, "provider_name", "unknown")
    model = getattr(client, "model", "")
    if not clean_question:
        return LocalOfficialResponse(
            official_name=official_name,
            region_id=region_id,
            question="",
            answer="",
            provider=provider_name,
            model=model,
            error="question required",
        )

    messages = [
        LLMMessage(role="system", content=build_local_official_system_prompt()),
        LLMMessage(role="user", content=build_local_official_user_prompt(context, clean_question)),
    ]
    response = client.generate_text(messages, temperature=temperature, max_tokens=max_tokens)
    if response.error:
        return LocalOfficialResponse(
            official_name=official_name,
            region_id=region_id,
            question=clean_question,
            answer="",
            provider=response.provider,
            model=response.model,
            error=response.error,
        )

    answer = _mock_local_official_answer(context) if response.provider == "mock" else response.text
    return LocalOfficialResponse(
        official_name=official_name,
        region_id=region_id,
        question=clean_question,
        answer=answer,
        provider=response.provider,
        model=response.model,
    )


__all__ = ["LocalOfficialResponse", "ask_local_official"]
