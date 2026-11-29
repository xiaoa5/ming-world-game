"""Blind power-agent intent drafts and trusted de-anonymization.

Power agents may propose one abstract military intent. The draft is not
executable until the deterministic runtime resolves aliases and validates it.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

from ming_world_engine.agents.blind_alias import unalias_army, unalias_region


ALLOWED_POWER_INTENT_KINDS: tuple[str, ...] = (
    "hold",
    "move_army",
    "attack_army",
    "recruit_army",
    "resupply_army",
)
MAX_POWER_INTENTS = 1
# recruit_army/resupply_army carry no target alias, only a positive amount
# (mirrors the greedy policy's 续力/补给 levers, see rules/power_ai.py).
AMOUNT_INTENT_KINDS = frozenset({"recruit_army", "resupply_army"})

_TOP_LEVEL_FIELDS = {"agent_alias", "agent_id", "policy", "intents"}
_INTENT_FIELDS = {
    "kind",
    "army_alias",
    "target_region_alias",
    "target_army_alias",
    "rationale_tags",
    "risk",
    "amount",
}
_CANONICAL_FIELDS = {
    "army_id",
    "army",
    "region_id",
    "target_region",
    "target_region_id",
    "target_army",
    "target_army_id",
    "actor",
    "target",
    "power_id",
    "real_name",
    "canonical_name",
}


@dataclass(frozen=True)
class PowerIntentDraft:
    kind: str
    army_alias: str
    target_region_alias: str | None = None
    target_army_alias: str | None = None
    rationale_tags: list[str] | None = None
    risk: str = "medium"
    amount: int = 0


@dataclass(frozen=True)
class PowerIntentDraftBundle:
    agent_alias: str
    policy: str
    intents: list[PowerIntentDraft]


@dataclass(frozen=True)
class PowerIntent:
    power_id: str
    kind: str
    army_id: str
    target_region_id: str | None = None
    target_army_id: str | None = None
    rationale_tags: list[str] | None = None
    risk: str = "medium"
    policy: str = "power_agent_v0"
    amount: int = 0


def _text(data: dict[str, Any], key: str, *, required: bool = True, default: str = "") -> str:
    value = data.get(key, default)
    if value is None:
        if required:
            raise ValueError(f"{key} required")
        return default
    if not isinstance(value, str):
        raise ValueError(f"{key} must be a string")
    clean = value.strip()
    if required and not clean:
        raise ValueError(f"{key} required")
    return clean or default


def _optional_text(data: dict[str, Any], key: str) -> str | None:
    value = data.get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"{key} must be a string")
    clean = value.strip()
    return clean or None


def _rationale_tags(raw: Any) -> list[str]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise ValueError("rationale_tags must be a list")
    tags: list[str] = []
    for item in raw[:5]:
        if not isinstance(item, str):
            raise ValueError("rationale_tags must contain strings")
        clean = item.strip()
        if clean:
            tags.append(clean)
    return tags


def _amount(data: dict[str, Any]) -> int:
    value = data.get("amount", 0)
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError("amount must be an integer")
    return int(value)


def _risk(value: Any) -> str:
    if value is None:
        return "medium"
    if not isinstance(value, str):
        raise ValueError("risk must be a string")
    clean = value.strip().lower() or "medium"
    if clean not in {"low", "medium", "high"}:
        raise ValueError("risk must be low, medium, or high")
    return clean


def _parse_intent(raw: Any) -> PowerIntentDraft:
    if not isinstance(raw, dict):
        raise ValueError("intent must be an object")
    canonical = sorted(_CANONICAL_FIELDS.intersection(raw))
    if canonical:
        raise ValueError(f"power intent contains canonical fields: {', '.join(canonical)}")
    extra = sorted(set(raw) - _INTENT_FIELDS)
    if extra:
        raise ValueError(f"power intent contains unsupported fields: {', '.join(extra)}")

    kind = _text(raw, "kind")
    if kind not in ALLOWED_POWER_INTENT_KINDS:
        raise ValueError(f"unknown power intent kind: {kind}")
    army_alias = _text(raw, "army_alias")
    target_region_alias = _optional_text(raw, "target_region_alias")
    target_army_alias = _optional_text(raw, "target_army_alias")
    if kind == "move_army" and not target_region_alias:
        raise ValueError("move_army requires target_region_alias")
    if kind == "attack_army" and not target_army_alias:
        raise ValueError("attack_army requires target_army_alias")
    if kind in {"hold"} | AMOUNT_INTENT_KINDS and (target_region_alias or target_army_alias):
        raise ValueError(f"{kind} must not include target aliases")
    amount = _amount(raw)
    if kind in AMOUNT_INTENT_KINDS and amount <= 0:
        raise ValueError(f"{kind} requires a positive amount")
    return PowerIntentDraft(
        kind=kind,
        army_alias=army_alias,
        target_region_alias=target_region_alias,
        target_army_alias=target_army_alias,
        rationale_tags=_rationale_tags(raw.get("rationale_tags")),
        risk=_risk(raw.get("risk")),
        amount=amount,
    )


def parse_power_intent_response(data: dict[str, Any]) -> PowerIntentDraftBundle:
    """Parse strict blind power-agent JSON."""

    if not isinstance(data, dict):
        raise ValueError("power intent payload must be an object")
    extra = sorted(set(data) - _TOP_LEVEL_FIELDS)
    if extra:
        raise ValueError(f"power intent payload contains unsupported fields: {', '.join(extra)}")
    canonical = sorted(_CANONICAL_FIELDS.intersection(data))
    if canonical:
        raise ValueError(f"power intent payload contains canonical fields: {', '.join(canonical)}")

    agent_alias = _text(data, "agent_alias", required=False, default="") or _text(
        data, "agent_id", required=False, default=""
    )
    policy = _text(data, "policy", required=False, default="power_agent_v0") or "power_agent_v0"
    intents = data.get("intents")
    if not isinstance(intents, list):
        raise ValueError("intents must be a list")
    if len(intents) > MAX_POWER_INTENTS:
        raise ValueError(f"power intent count exceeds {MAX_POWER_INTENTS}")
    parsed = [_parse_intent(item) for item in intents]
    if not parsed:
        raise ValueError("power intent payload must contain one intent")
    return PowerIntentDraftBundle(agent_alias=agent_alias, policy=policy, intents=parsed)


def deanonymize_power_intent(
    alias_map: dict,
    draft: PowerIntentDraft,
    *,
    power_id: str,
    policy: str = "power_agent_v0",
) -> PowerIntent:
    """Resolve one blind draft into canonical ids for deterministic validation."""

    army_id = unalias_army(alias_map, draft.army_alias)
    target_region_id = (
        unalias_region(alias_map, draft.target_region_alias) if draft.target_region_alias else None
    )
    target_army_id = unalias_army(alias_map, draft.target_army_alias) if draft.target_army_alias else None
    return PowerIntent(
        power_id=power_id,
        kind=draft.kind,
        army_id=army_id,
        target_region_id=target_region_id,
        target_army_id=target_army_id,
        rationale_tags=list(draft.rationale_tags or []),
        risk=draft.risk,
        policy=policy,
        amount=draft.amount,
    )


def power_intent_draft_to_dict(intent: PowerIntentDraft | dict[str, Any]) -> dict[str, Any]:
    return asdict(intent) if isinstance(intent, PowerIntentDraft) else dict(intent)


def power_intent_bundle_to_dict(bundle: PowerIntentDraftBundle | dict[str, Any]) -> dict[str, Any]:
    if isinstance(bundle, PowerIntentDraftBundle):
        return {
            "agent_alias": bundle.agent_alias,
            "policy": bundle.policy,
            "intents": [power_intent_draft_to_dict(intent) for intent in bundle.intents],
        }
    return dict(bundle)


def power_intent_to_dict(intent: PowerIntent | dict[str, Any]) -> dict[str, Any]:
    return asdict(intent) if isinstance(intent, PowerIntent) else dict(intent)


__all__ = [
    "ALLOWED_POWER_INTENT_KINDS",
    "AMOUNT_INTENT_KINDS",
    "PowerIntent",
    "PowerIntentDraft",
    "PowerIntentDraftBundle",
    "deanonymize_power_intent",
    "parse_power_intent_response",
    "power_intent_bundle_to_dict",
    "power_intent_draft_to_dict",
    "power_intent_to_dict",
]
