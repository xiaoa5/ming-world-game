"""Grand Secretary ticket draft data model and JSON parser."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

from .proposals import EdictProposal, parse_proposals_json


MAX_TICKET_PRIORITIES = 5
MAX_TICKET_PROPOSALS = 3


@dataclass(frozen=True)
class TicketDraft:
    title: str
    strategic_summary: str
    priorities: list[str]
    proposals: list[EdictProposal]
    recommended_index: int
    approval_note: str
    known_tradeoffs: str
    confidence: str


def _text(data: dict[str, Any], key: str, *, required: bool = True) -> str:
    value = data.get(key)
    if value is None:
        if required:
            raise ValueError(f"ticket missing {key}")
        return ""
    if not isinstance(value, str):
        raise ValueError(f"{key} must be a string")
    clean = value.strip()
    if required and not clean:
        raise ValueError(f"{key} must not be empty")
    return clean


def _priorities(data: dict[str, Any]) -> list[str]:
    raw = data.get("priorities")
    if not isinstance(raw, list):
        raise ValueError("priorities must be a list")
    if len(raw) > MAX_TICKET_PRIORITIES:
        raise ValueError(f"priorities exceed {MAX_TICKET_PRIORITIES}")
    priorities: list[str] = []
    for item in raw:
        if not isinstance(item, str):
            raise ValueError("priorities must contain strings")
        clean = item.strip()
        if clean:
            priorities.append(clean)
    return priorities


def _recommended_index(data: dict[str, Any], proposal_count: int) -> int:
    value = data.get("recommended_index", 0)
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError("recommended_index must be an integer")
    if value < 0 or value >= proposal_count:
        raise ValueError("recommended_index out of range")
    return value


def parse_ticket_json(data: dict[str, Any]) -> TicketDraft:
    """Parse a provider JSON object into a ticket draft."""

    if not isinstance(data, dict):
        raise ValueError("ticket payload must be an object")
    proposals = parse_proposals_json({"proposals": data.get("proposals")})
    if not proposals:
        raise ValueError("ticket must contain at least one proposal")
    if len(proposals) > MAX_TICKET_PROPOSALS:
        raise ValueError(f"ticket proposals exceed {MAX_TICKET_PROPOSALS}")
    return TicketDraft(
        title=_text(data, "title"),
        strategic_summary=_text(data, "strategic_summary"),
        priorities=_priorities(data),
        proposals=proposals,
        recommended_index=_recommended_index(data, len(proposals)),
        approval_note=_text(data, "approval_note", required=False),
        known_tradeoffs=_text(data, "known_tradeoffs", required=False),
        confidence=_text(data, "confidence", required=False) or "medium",
    )


def ticket_to_dict(ticket: TicketDraft | dict[str, Any]) -> dict[str, Any]:
    if isinstance(ticket, TicketDraft):
        data = asdict(ticket)
    else:
        data = dict(ticket)
    data["priorities"] = list(data.get("priorities") or [])
    data["proposals"] = list(data.get("proposals") or [])
    return data


__all__ = [
    "MAX_TICKET_PRIORITIES",
    "MAX_TICKET_PROPOSALS",
    "TicketDraft",
    "parse_ticket_json",
    "ticket_to_dict",
]
