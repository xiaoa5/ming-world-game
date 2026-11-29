"""Structured advisor proposal drafts.

LLM advisors may draft these objects, but they are not executable by
themselves. A deterministic validator must approve a proposal before its action
strings can enter the existing player order queue.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

MAX_PROPOSALS = 3
MAX_ACTIONS_PER_PROPOSAL = 3


@dataclass(frozen=True)
class ProposalAction:
    kind: str
    province: str | None = None
    amount: int = 0
    actor: str | None = None
    target: str | None = None


@dataclass(frozen=True)
class EdictProposal:
    title: str
    rationale: str
    actions: list[ProposalAction]
    expected_benefit: str
    known_risk: str
    confidence: str


def _text(data: dict[str, Any], key: str, *, required: bool = True) -> str:
    value = data.get(key)
    if value is None:
        if required:
            raise ValueError(f"proposal missing {key}")
        return ""
    if not isinstance(value, str):
        raise ValueError(f"{key} must be a string")
    clean = value.strip()
    if required and not clean:
        raise ValueError(f"{key} must not be empty")
    return clean


def _optional_text(data: dict[str, Any], key: str) -> str | None:
    value = data.get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"{key} must be a string")
    clean = value.strip()
    return clean or None


def _optional_province(data: dict[str, Any]) -> str | None:
    """Normalize remote-model location aliases into the existing province field."""

    province = _optional_text(data, "province")
    if province:
        return province
    return _optional_text(data, "region")


def _amount(data: dict[str, Any]) -> int:
    value = data.get("amount", 0)
    if isinstance(value, bool):
        raise ValueError("amount must be an integer")
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        clean = value.strip()
        if not clean:
            return 0
        try:
            return int(clean)
        except ValueError as exc:
            raise ValueError("amount must be an integer") from exc
    raise ValueError("amount must be an integer")


def _parse_action(data: Any) -> ProposalAction:
    if not isinstance(data, dict):
        raise ValueError("action must be an object")
    return ProposalAction(
        kind=_text(data, "kind"),
        province=_optional_province(data),
        amount=_amount(data),
        actor=_optional_text(data, "actor"),
        target=_optional_text(data, "target"),
    )


def _parse_proposal(data: Any) -> EdictProposal:
    if not isinstance(data, dict):
        raise ValueError("proposal must be an object")

    raw_actions = data.get("actions")
    if not isinstance(raw_actions, list):
        raise ValueError("proposal actions must be a list")
    if not raw_actions:
        raise ValueError("proposal must contain at least one action")
    if len(raw_actions) > MAX_ACTIONS_PER_PROPOSAL:
        raise ValueError(f"proposal actions exceed {MAX_ACTIONS_PER_PROPOSAL}")

    return EdictProposal(
        title=_text(data, "title"),
        rationale=_text(data, "rationale"),
        actions=[_parse_action(item) for item in raw_actions],
        expected_benefit=_text(data, "expected_benefit"),
        known_risk=_text(data, "known_risk"),
        confidence=_text(data, "confidence"),
    )


def parse_proposals_json(data: dict[str, Any]) -> list[EdictProposal]:
    """Parse the provider JSON envelope into proposal dataclasses.

    The top-level object must be ``{"proposals": [...]}``. Invalid structure is
    rejected here; gameplay legality is checked later by ``validate_proposal``.
    """

    if not isinstance(data, dict):
        raise ValueError("proposal payload must be an object")
    raw_proposals = data.get("proposals")
    if not isinstance(raw_proposals, list):
        raise ValueError("proposal payload must contain a proposals list")
    if len(raw_proposals) > MAX_PROPOSALS:
        raise ValueError(f"proposal payload exceeds {MAX_PROPOSALS} proposals")
    return [_parse_proposal(item) for item in raw_proposals]


__all__ = [
    "EdictProposal",
    "MAX_ACTIONS_PER_PROPOSAL",
    "MAX_PROPOSALS",
    "ProposalAction",
    "parse_proposals_json",
]
