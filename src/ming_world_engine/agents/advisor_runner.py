"""Run court advisors through the provider-neutral LLM harness."""

from __future__ import annotations

from dataclasses import dataclass
import json
from typing import Any

from ming_world_engine.llm.provider import LLMClient, LLMMessage

from .advisor_prompts import build_advisor_system_prompt, build_advisor_user_prompt
from .advisors import get_advisor
from .proposal_prompts import (
    PROPOSAL_JSON_SCHEMA,
    build_proposal_system_prompt,
    build_proposal_user_prompt,
)
from .proposals import EdictProposal, ProposalAction, parse_proposals_json


@dataclass(frozen=True)
class AdvisorResponse:
    advisor_id: str
    advisor_title: str
    question: str
    answer: str
    provider: str
    model: str
    error: str | None = None


@dataclass(frozen=True)
class AdvisorProposalResponse:
    advisor_id: str
    advisor_title: str
    question: str
    proposals: list[EdictProposal]
    raw_text: str
    provider: str
    model: str
    error: str | None = None


def _mock_answer(advisor_title: str) -> str:
    return (
        f"【mock {advisor_title}】臣以为当先看财政、辽东与流寇三端。\n\n"
        "一、臣所见局势\n"
        "库银、辽东与地方民困相互牵动，不能只看一端。\n\n"
        "二、最急三事\n"
        "财政承压、边防支应、陕西流寇火势。\n\n"
        "三、可行方略\n"
        "先稳库银和辽饷，再择高风险地区小步试行。\n\n"
        "四、风险与代价\n"
        "急政会伤共识，缓政会拖大危机。\n\n"
        "五、臣的建议\n"
        "请陛下先定优先级，再令有司细拟章程。"
    )


def _mock_proposals(advisor_id: str) -> list[EdictProposal]:
    if advisor_id == "bingbu":
        return [
            EdictProposal(
                title="先补关宁再小练兵",
                rationale="辽东军心与补给是边防承压的先手约束。",
                actions=[
                    ProposalAction(kind="补给", actor="关宁军", amount=60),
                    ProposalAction(kind="练兵", actor="关宁军", amount=40),
                ],
                expected_benefit="稳住关宁军补给与训练，不直接触发进攻。",
                known_risk="耗银一百，若库银不足会挤压赈济空间。",
                confidence="medium",
            )
        ]
    if advisor_id == "neige":
        return [
            EdictProposal(
                title="先查河南再赈陕西",
                rationale="以内阁视角先压财政漏损，再托住西北民困。",
                actions=[
                    ProposalAction(kind="核账", province="河南"),
                    ProposalAction(kind="赈济", province="陕西", amount=40),
                ],
                expected_benefit="兼顾改革占理与民生缓冲。",
                known_risk="核账触动地方，赈济仍需库银。",
                confidence="medium",
            )
        ]
    if advisor_id == "silijian":
        return [
            EdictProposal(
                title="封锁陕西并核河南账",
                rationale="非常手段只作草案，先围住流寇机动，再查中原漏损。",
                actions=[
                    ProposalAction(kind="封锁", province="陕西", amount=40),
                    ProposalAction(kind="核账", province="河南"),
                ],
                expected_benefit="降低流寇机动，并给后续财政整顿留证据。",
                known_risk="封锁伤民望，核账触官场。",
                confidence="low",
            )
        ]
    return [
        EdictProposal(
            title="先赈陕西并稳辽饷",
            rationale="户部先看库银、民困与边饷三端的联动。",
            actions=[
                ProposalAction(kind="赈济", province="陕西", amount=50),
                ProposalAction(kind="增饷", province="辽东/关宁", amount=80),
            ],
            expected_benefit="压低陕西民怨，并稳住辽东军心。",
            known_risk="合计耗银较多，若连续执行会压缩下月余地。",
            confidence="medium",
        )
    ]


def _proposal_payload(proposals: list[EdictProposal]) -> dict[str, Any]:
    return {
        "proposals": [
            {
                "title": proposal.title,
                "rationale": proposal.rationale,
                "actions": [
                    {
                        "kind": action.kind,
                        "province": action.province,
                        "amount": action.amount,
                        "actor": action.actor,
                        "target": action.target,
                    }
                    for action in proposal.actions
                ],
                "expected_benefit": proposal.expected_benefit,
                "known_risk": proposal.known_risk,
                "confidence": proposal.confidence,
            }
            for proposal in proposals
        ]
    }


def ask_advisor(
    client: LLMClient,
    *,
    advisor_id: str,
    context: dict[str, Any],
    question: str,
    temperature: float = 0.4,
    max_tokens: int = 1200,
) -> AdvisorResponse:
    """Ask one court advisor for analysis only.

    This does not mutate world, does not create PlayerAction, and does not
    validate or execute proposals.
    """

    advisor = get_advisor(advisor_id)
    clean_question = question.strip()
    if not clean_question:
        return AdvisorResponse(
            advisor_id=advisor.id,
            advisor_title=advisor.title,
            question="",
            answer="",
            provider=getattr(client, "provider_name", "unknown"),
            model=getattr(client, "model", ""),
            error="question required",
        )

    messages = [
        LLMMessage(role="system", content=build_advisor_system_prompt(advisor.id)),
        LLMMessage(role="user", content=build_advisor_user_prompt(context, clean_question)),
    ]
    response = client.generate_text(messages, temperature=temperature, max_tokens=max_tokens)
    if response.error:
        return AdvisorResponse(
            advisor_id=advisor.id,
            advisor_title=advisor.title,
            question=clean_question,
            answer="",
            provider=response.provider,
            model=response.model,
            error=response.error,
        )

    answer = _mock_answer(advisor.title) if response.provider == "mock" else response.text
    return AdvisorResponse(
        advisor_id=advisor.id,
        advisor_title=advisor.title,
        question=clean_question,
        answer=answer,
        provider=response.provider,
        model=response.model,
    )


def ask_advisor_for_proposals(
    client: LLMClient,
    *,
    advisor_id: str,
    context: dict[str, Any],
    question: str,
    temperature: float = 0.2,
    max_tokens: int = 1200,
) -> AdvisorProposalResponse:
    """Ask one advisor to draft structured proposals only.

    This does not mutate world, does not execute PlayerAction, and does not
    approve proposals. Callers must run deterministic validation before a
    proposal can enter the player order queue.
    """

    advisor = get_advisor(advisor_id)
    clean_question = question.strip()
    provider_name = getattr(client, "provider_name", "unknown")
    model = getattr(client, "model", "")
    if not clean_question:
        return AdvisorProposalResponse(
            advisor_id=advisor.id,
            advisor_title=advisor.title,
            question="",
            proposals=[],
            raw_text="",
            provider=provider_name,
            model=model,
            error="question required",
        )

    if provider_name == "mock" and getattr(client, "canned_json", None) is None:
        proposals = _mock_proposals(advisor.id)
        return AdvisorProposalResponse(
            advisor_id=advisor.id,
            advisor_title=advisor.title,
            question=clean_question,
            proposals=proposals,
            raw_text=json.dumps(_proposal_payload(proposals), ensure_ascii=False),
            provider="mock",
            model=model,
        )

    messages = [
        LLMMessage(role="system", content=build_proposal_system_prompt(advisor.id)),
        LLMMessage(role="user", content=build_proposal_user_prompt(context, clean_question)),
    ]
    data, response = client.generate_json(
        messages,
        schema=PROPOSAL_JSON_SCHEMA,
        temperature=temperature,
        max_tokens=max_tokens,
    )
    if response.error:
        return AdvisorProposalResponse(
            advisor_id=advisor.id,
            advisor_title=advisor.title,
            question=clean_question,
            proposals=[],
            raw_text=response.text,
            provider=response.provider,
            model=response.model,
            error=response.error,
        )
    if data is None:
        return AdvisorProposalResponse(
            advisor_id=advisor.id,
            advisor_title=advisor.title,
            question=clean_question,
            proposals=[],
            raw_text=response.text,
            provider=response.provider,
            model=response.model,
            error="LLM returned invalid JSON",
        )

    try:
        proposals = parse_proposals_json(data)
    except ValueError as exc:
        return AdvisorProposalResponse(
            advisor_id=advisor.id,
            advisor_title=advisor.title,
            question=clean_question,
            proposals=[],
            raw_text=response.text or json.dumps(data, ensure_ascii=False),
            provider=response.provider,
            model=response.model,
            error=f"invalid proposal JSON: {exc}",
        )

    return AdvisorProposalResponse(
        advisor_id=advisor.id,
        advisor_title=advisor.title,
        question=clean_question,
        proposals=proposals,
        raw_text=response.text or json.dumps(data, ensure_ascii=False),
        provider=response.provider,
        model=response.model,
    )
