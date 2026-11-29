"""Blind ticket draft model and deterministic de-anonymization.

Blind tickets are decision drafts over aliases such as R00 and A00. They are
not executable. The trusted harness converts them into the existing
``TicketDraft`` shape, then the existing deterministic validator decides
whether the result can be approved.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

from ming_world_engine.agents.blind_actions import (
    BLIND_TO_REAL_ACTION,
    NO_TARGET_AMOUNT_KINDS,
    deanonymize_action,
)
from ming_world_engine.agents.proposals import EdictProposal, ProposalAction
from ming_world_engine.agents.ticketing import MAX_TICKET_PRIORITIES, MAX_TICKET_PROPOSALS, TicketDraft


MAX_BLIND_ACTIONS_PER_PROPOSAL = 3
ALLOWED_BLIND_ACTION_KINDS: tuple[str, ...] = tuple(BLIND_TO_REAL_ACTION.keys())
_ACTION_FIELDS = {"kind", "region", "army", "actor_army", "target_army", "amount"}
_CANONICAL_ACTION_FIELDS = {
    "province",
    "target_region",
    "region_id",
    "army_id",
    "real_name",
    "canonical_name",
    "actor",
    "target",
}
_REGION_ACTION_KINDS = {
    "relief",
    "suppress_rebels",
    "pacify",
    "raise_tax",
    "frontier_pay",
    "audit",
    "fiscal_reform",
    "blockade",
    "cut_transport",
    "recruit",
    "land_survey",
    "audit_exemption",
}
_ARMY_ACTION_KINDS = {"train", "equip", "resupply"}


@dataclass(frozen=True)
class BlindProposalAction:
    kind: str
    region: str | None = None
    army: str | None = None
    actor_army: str | None = None
    target_army: str | None = None
    amount: int = 0


@dataclass(frozen=True)
class BlindProposal:
    title: str
    rationale: str
    actions: list[BlindProposalAction]
    expected_benefit: str
    known_risk: str
    confidence: str


@dataclass(frozen=True)
class BlindTicketDraft:
    title: str
    strategic_summary: str
    priorities: list[str]
    proposals: list[BlindProposal]
    recommended_index: int
    approval_note: str
    known_tradeoffs: str
    confidence: str


def _text(data: dict[str, Any], key: str, *, required: bool = True, default: str = "") -> str:
    value = data.get(key, default)
    if value is None:
        if required:
            raise ValueError(f"blind ticket missing {key}")
        return default
    if not isinstance(value, str):
        raise ValueError(f"{key} must be a string")
    clean = value.strip()
    if required and not clean:
        raise ValueError(f"{key} must not be empty")
    return clean or default


def _priorities(data: dict[str, Any]) -> list[str]:
    raw = data.get("priorities")
    if not isinstance(raw, list):
        raise ValueError("priorities must be a list")
    if len(raw) > MAX_TICKET_PRIORITIES:
        raise ValueError(f"priorities exceed {MAX_TICKET_PRIORITIES}")
    values: list[str] = []
    for item in raw:
        if not isinstance(item, str):
            raise ValueError("priorities must contain strings")
        clean = item.strip()
        if clean:
            values.append(clean)
    return values


def _recommended_index(data: dict[str, Any], proposal_count: int) -> int:
    value = data.get("recommended_index", 0)
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError("recommended_index must be an integer")
    if value < 0 or value >= proposal_count:
        raise ValueError("recommended_index out of range")
    return value


def _amount(data: dict[str, Any]) -> int:
    value = data.get("amount", 0)
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError("amount must be an integer")
    return int(value)


def _optional_alias(data: dict[str, Any], key: str) -> str | None:
    value = data.get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"{key} must be a string alias")
    clean = value.strip()
    return clean or None


def _parse_blind_action(raw: Any) -> BlindProposalAction:
    if not isinstance(raw, dict):
        raise ValueError("blind action must be an object")
    canonical = sorted(_CANONICAL_ACTION_FIELDS.intersection(raw))
    if canonical:
        raise ValueError(f"blind action contains canonical fields: {', '.join(canonical)}")
    extra = sorted(set(raw) - _ACTION_FIELDS)
    if extra:
        raise ValueError(f"blind action contains unsupported fields: {', '.join(extra)}")
    kind = _text(raw, "kind")
    if kind not in ALLOWED_BLIND_ACTION_KINDS:
        raise ValueError(f"unknown blind action kind: {kind}")
    region = _optional_alias(raw, "region")
    army = _optional_alias(raw, "army")
    actor_army = _optional_alias(raw, "actor_army")
    target_army = _optional_alias(raw, "target_army")
    if kind in _REGION_ACTION_KINDS and not region:
        raise ValueError(f"{kind} requires region alias")
    if kind in _ARMY_ACTION_KINDS and not army:
        raise ValueError(f"{kind} requires army alias")
    if kind == "march" and (not army or not region):
        raise ValueError("march requires army and region aliases")
    if kind == "attack" and (not actor_army or not target_army):
        raise ValueError("attack requires actor_army and target_army aliases")
    amount = _amount(raw)
    if kind in NO_TARGET_AMOUNT_KINDS and amount <= 0:
        raise ValueError(f"{kind} requires a positive amount")
    return BlindProposalAction(
        kind=kind,
        region=region,
        army=army,
        actor_army=actor_army,
        target_army=target_army,
        amount=amount,
    )


def _parse_blind_proposal(raw: Any) -> BlindProposal:
    if not isinstance(raw, dict):
        raise ValueError("blind proposal must be an object")
    actions = raw.get("actions")
    if not isinstance(actions, list):
        raise ValueError("blind proposal actions must be a list")
    if not actions:
        raise ValueError("blind proposal must contain at least one action")
    if len(actions) > MAX_BLIND_ACTIONS_PER_PROPOSAL:
        raise ValueError(f"blind proposal actions exceed {MAX_BLIND_ACTIONS_PER_PROPOSAL}")
    return BlindProposal(
        title=_text(raw, "title"),
        rationale=_text(raw, "rationale"),
        actions=[_parse_blind_action(item) for item in actions],
        expected_benefit=_text(raw, "expected_benefit"),
        known_risk=_text(raw, "known_risk"),
        confidence=_text(raw, "confidence", required=False, default="medium"),
    )


def parse_blind_ticket_json(data: dict[str, Any]) -> BlindTicketDraft:
    """Parse strict BlindTicketDraft JSON from a decision model."""

    if not isinstance(data, dict):
        raise ValueError("blind ticket payload must be an object")
    proposals = data.get("proposals")
    if not isinstance(proposals, list):
        raise ValueError("blind ticket must contain proposals")
    if not proposals:
        raise ValueError("blind ticket must contain at least one proposal")
    if len(proposals) > MAX_TICKET_PROPOSALS:
        raise ValueError(f"blind ticket proposals exceed {MAX_TICKET_PROPOSALS}")
    parsed = [_parse_blind_proposal(item) for item in proposals]
    return BlindTicketDraft(
        title=_text(data, "title"),
        strategic_summary=_text(data, "strategic_summary"),
        priorities=_priorities(data),
        proposals=parsed,
        recommended_index=_recommended_index(data, len(parsed)),
        approval_note=_text(data, "approval_note", required=False),
        known_tradeoffs=_text(data, "known_tradeoffs", required=False),
        confidence=_text(data, "confidence", required=False, default="medium"),
    )


def blind_ticket_to_dict(ticket: BlindTicketDraft | dict[str, Any]) -> dict[str, Any]:
    data = asdict(ticket) if isinstance(ticket, BlindTicketDraft) else dict(ticket)
    data["priorities"] = list(data.get("priorities") or [])
    data["proposals"] = list(data.get("proposals") or [])
    return data


def _action_payload(action: BlindProposalAction) -> dict[str, Any]:
    return {
        "kind": action.kind,
        "region": action.region,
        "army": action.army,
        "actor_army": action.actor_army,
        "target_army": action.target_army,
        "amount": action.amount,
    }


def blind_action_to_real_proposal_action(
    alias_map: dict,
    action: BlindProposalAction,
    world: dict,
) -> ProposalAction:
    """Convert one blind action into the existing proposal action shape."""

    from ming_sketch import parse_action

    command = deanonymize_action(alias_map, _action_payload(action), world)
    parsed = parse_action(command)
    return ProposalAction(
        kind=parsed.kind,
        province=parsed.province,
        amount=int(parsed.amount),
        actor=parsed.actor,
        target=parsed.target,
    )


def deanonymize_blind_ticket(
    alias_map: dict,
    blind_ticket: BlindTicketDraft,
    world: dict,
) -> TicketDraft:
    """Convert a blind ticket into the existing real ``TicketDraft`` model."""

    proposals: list[EdictProposal] = []
    for proposal in blind_ticket.proposals:
        proposals.append(
            EdictProposal(
                title=proposal.title,
                rationale=proposal.rationale,
                actions=[
                    blind_action_to_real_proposal_action(alias_map, action, world)
                    for action in proposal.actions
                ],
                expected_benefit=proposal.expected_benefit,
                known_risk=proposal.known_risk,
                confidence=proposal.confidence,
            )
        )
    return TicketDraft(
        title=blind_ticket.title,
        strategic_summary=blind_ticket.strategic_summary,
        priorities=list(blind_ticket.priorities),
        proposals=proposals,
        recommended_index=blind_ticket.recommended_index,
        approval_note=blind_ticket.approval_note,
        known_tradeoffs=blind_ticket.known_tradeoffs,
        confidence=blind_ticket.confidence,
    )


__all__ = [
    "ALLOWED_BLIND_ACTION_KINDS",
    "BlindProposal",
    "BlindProposalAction",
    "BlindTicketDraft",
    "blind_action_to_real_proposal_action",
    "blind_ticket_to_dict",
    "deanonymize_blind_ticket",
    "parse_blind_ticket_json",
]
