"""Run the Grand Secretary ticketing workflow through the LLM harness."""

from __future__ import annotations

from dataclasses import dataclass
import json
from typing import Any

from ming_world_engine.llm.provider import LLMClient, LLMMessage

from .grand_secretary_prompts import (
    TICKET_JSON_SCHEMA,
    build_grand_secretary_system_prompt,
    build_grand_secretary_user_prompt,
)
from .proposals import EdictProposal, ProposalAction
from .ticketing import TicketDraft, parse_ticket_json, ticket_to_dict


@dataclass(frozen=True)
class GrandSecretaryTicketResponse:
    question: str
    ticket: TicketDraft | None
    raw_text: str
    provider: str
    model: str
    error: str | None = None


def _mock_ticket() -> TicketDraft:
    return TicketDraft(
        title="本月票拟：稳辽东与陕西",
        strategic_summary="府库尚可，但辽东军心与陕西民困同时牵动大局。",
        priorities=["稳住辽东军心", "压低陕西民困", "避免本月过度加派"],
        proposals=[
            EdictProposal(
                title="稳边抚民",
                rationale="先以有限库银稳住辽东边饷与陕西民困。",
                actions=[
                    ProposalAction(kind="赈济", province="陕西", amount=50),
                    ProposalAction(kind="增饷", province="辽东/关宁", amount=80),
                ],
                expected_benefit="稳住边防军心，并压低陕西民变风险。",
                known_risk="本月耗银较多，会压缩其他财政余地。",
                confidence="medium",
            ),
            EdictProposal(
                title="先核中原再小赈陕西",
                rationale="先查河南账目，兼以小额赈济稳住陕西。",
                actions=[
                    ProposalAction(kind="核账", province="河南"),
                    ProposalAction(kind="赈济", province="陕西", amount=40),
                ],
                expected_benefit="兼顾财政整顿与西北民困。",
                known_risk="见效较慢，辽东压力未被直接缓解。",
                confidence="medium",
            ),
        ],
        recommended_index=0,
        approval_note="臣请陛下先批第一案。",
        known_tradeoffs="耗银较多，但可避免边防与民变同时恶化。",
        confidence="medium",
    )


def _action_title(action: dict[str, Any]) -> str:
    if not isinstance(action, dict):
        return "旨意"
    pieces = [str(action.get("kind", "")).strip()]
    province = str(action.get("province") or action.get("region") or "").strip()
    amount = action.get("amount")
    if province:
        pieces.append(province)
    if isinstance(amount, int) and amount > 0:
        pieces.append(str(amount))
    return " ".join(piece for piece in pieces if piece) or "旨意"


def _repair_remote_ticket_json(data: dict[str, Any]) -> dict[str, Any]:
    """Repair provider omissions in display-only ticket/proposal fields.

    This must not invent or modify executable action semantics. Missing action
    kind/province/amount still fails deterministic parsing and validation.
    """

    repaired = dict(data)
    raw_proposals = repaired.get("proposals")
    if not isinstance(raw_proposals, list):
        return repaired

    if not str(repaired.get("title", "")).strip():
        repaired["title"] = "本月票拟"
    if not str(repaired.get("strategic_summary", "")).strip():
        repaired["strategic_summary"] = "根据本月 filtered context 起草。"
    if not isinstance(repaired.get("priorities"), list):
        repaired["priorities"] = ["稳住本月主要风险"]

    proposals: list[Any] = []
    for index, raw in enumerate(raw_proposals, start=1):
        if not isinstance(raw, dict):
            proposals.append(raw)
            continue
        proposal = dict(raw)
        actions = proposal.get("actions")
        action_title = "、".join(_action_title(item) for item in actions[:2]) if isinstance(actions, list) else "旨意"
        if not str(proposal.get("title", "")).strip():
            proposal["title"] = f"方案 {index}：{action_title}"
        if not str(proposal.get("rationale", "")).strip():
            proposal["rationale"] = str(repaired.get("strategic_summary", "")).strip() or "根据本月 filtered context 起草。"
        if not str(proposal.get("expected_benefit", "")).strip():
            proposal["expected_benefit"] = "缓解本月主要风险。"
        if not str(proposal.get("known_risk", "")).strip():
            proposal["known_risk"] = str(repaired.get("known_tradeoffs", "")).strip() or "仍需批红并经 deterministic validator。"
        if not str(proposal.get("confidence", "")).strip():
            proposal["confidence"] = "medium"
        proposals.append(proposal)
    repaired["proposals"] = proposals
    return repaired


def ask_grand_secretary_for_ticket(
    client: LLMClient,
    *,
    context_packet: dict[str, Any],
    question: str,
    temperature: float = 0.2,
    max_tokens: int = 1600,
) -> GrandSecretaryTicketResponse:
    """Draft a monthly ticket; never mutates world or executes actions."""

    clean_question = question.strip()
    provider_name = getattr(client, "provider_name", "unknown")
    model = getattr(client, "model", "")
    if not clean_question:
        return GrandSecretaryTicketResponse(
            question="",
            ticket=None,
            raw_text="",
            provider=provider_name,
            model=model,
            error="question required",
        )

    if provider_name == "mock" and getattr(client, "canned_json", None) is None:
        ticket = _mock_ticket()
        return GrandSecretaryTicketResponse(
            question=clean_question,
            ticket=ticket,
            raw_text=json.dumps(ticket_to_dict(ticket), ensure_ascii=False),
            provider="mock",
            model=model,
        )

    messages = [
        LLMMessage(role="system", content=build_grand_secretary_system_prompt()),
        LLMMessage(role="user", content=build_grand_secretary_user_prompt(context_packet, clean_question)),
    ]
    data, response = client.generate_json(
        messages,
        schema=TICKET_JSON_SCHEMA,
        temperature=temperature,
        max_tokens=max_tokens,
    )
    if response.error:
        return GrandSecretaryTicketResponse(
            question=clean_question,
            ticket=None,
            raw_text=response.text,
            provider=response.provider,
            model=response.model,
            error=response.error,
        )
    if data is None:
        return GrandSecretaryTicketResponse(
            question=clean_question,
            ticket=None,
            raw_text=response.text,
            provider=response.provider,
            model=response.model,
            error="LLM returned invalid JSON",
        )
    try:
        ticket = parse_ticket_json(data)
    except ValueError as exc:
        repaired = _repair_remote_ticket_json(data)
        if repaired != data:
            try:
                ticket = parse_ticket_json(repaired)
            except ValueError:
                ticket = None
            if ticket is not None:
                return GrandSecretaryTicketResponse(
                    question=clean_question,
                    ticket=ticket,
                    raw_text=response.text or json.dumps(data, ensure_ascii=False),
                    provider=response.provider,
                    model=response.model,
                )
        return GrandSecretaryTicketResponse(
            question=clean_question,
            ticket=None,
            raw_text=response.text or json.dumps(data, ensure_ascii=False),
            provider=response.provider,
            model=response.model,
            error=f"invalid ticket JSON: {exc}",
        )
    return GrandSecretaryTicketResponse(
        question=clean_question,
        ticket=ticket,
        raw_text=response.text or json.dumps(data, ensure_ascii=False),
        provider=response.provider,
        model=response.model,
    )


__all__ = ["GrandSecretaryTicketResponse", "ask_grand_secretary_for_ticket"]
