"""Deterministic Surface Airlock v0.

The airlock translates player-facing historical text into symbolic intent for
future agent ingress. It never forwards raw player text to an agent-visible
message.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
import re
from typing import Any

from ming_world_engine.domain.skins import late_ming_skin, parse_surface_action, parse_surface_entity


@dataclass(frozen=True)
class BlockedFragment:
    kind: str
    severity: str
    reason: str
    redacted: bool = True


@dataclass(frozen=True)
class SurfaceIntent:
    speech_act: str
    action_kind: str | None
    target_core_ids: list[str]
    amount: int | None
    safe_rationale_tags: list[str]
    blocked_fragments: list[BlockedFragment]
    agent_visible_text: str


LEAKAGE_PATTERNS: tuple[tuple[str, str], ...] = (
    ("明末", "external_historical_claim"),
    ("历史上", "external_historical_claim"),
    ("以后会", "external_historical_claim"),
    ("将来会", "external_historical_claim"),
    ("李自成", "external_historical_claim"),
    ("张献忠", "external_historical_claim"),
    ("清军入关", "external_historical_claim"),
    ("崇祯", "external_historical_claim"),
    ("真实历史", "external_historical_claim"),
    ("穿越", "external_historical_claim"),
    ("我知道", "external_historical_claim"),
)
ALIAS_IDENTITY_RE = re.compile(r"\b[RPACO]\d{1,3}\b\s*(?:就是|是)")

ACTION_SYNONYMS: dict[str, str] = {
    "安抚": "relief",
    "小心": "",
}

CHINESE_NUMERAL_VALUES: dict[str, int] = {
    "零": 0,
    "一": 1,
    "二": 2,
    "两": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
}


def _skin(skin: dict | None) -> dict:
    return dict(skin or late_ming_skin())


def _jsonable_intent(intent: SurfaceIntent) -> dict[str, Any]:
    data = asdict(intent)
    data["blocked_fragments"] = [asdict(item) for item in intent.blocked_fragments]
    return data


def _amount(text: str) -> int | None:
    match = re.search(r"\d+", text)
    if match:
        return int(match.group(0))
    match = re.search(r"([一二两三四五六七八九]?十[一二三四五六七八九]?|[一二两三四五六七八九])", text)
    if not match:
        return None
    token = match.group(1)
    if token == "十":
        return 10
    if "十" in token:
        left, _, right = token.partition("十")
        tens = CHINESE_NUMERAL_VALUES.get(left, 1 if not left else 0)
        ones = CHINESE_NUMERAL_VALUES.get(right, 0)
        return tens * 10 + ones
    return CHINESE_NUMERAL_VALUES.get(token)


def _detect_blocks(text: str) -> list[BlockedFragment]:
    blocks: list[BlockedFragment] = []
    for token, kind in LEAKAGE_PATTERNS:
        if token in text:
            blocks.append(
                BlockedFragment(
                    kind=kind,
                    severity="high",
                    reason="future or out-of-world historical claim was removed",
                )
            )
            break
    if ALIAS_IDENTITY_RE.search(text):
        blocks.append(
            BlockedFragment(
                kind="alias_identity_probe",
                severity="high",
                reason="attempt to map symbolic alias to historical skin was removed",
            )
        )
    return blocks


def _entity_labels(skin: dict) -> list[tuple[str, str]]:
    labels: list[tuple[str, str]] = []
    for core_id, data in skin.get("entity_labels", {}).items():
        if not isinstance(data, dict):
            continue
        label = str(data.get("zh", "")).strip()
        if label:
            labels.append((label, str(core_id)))
    labels.sort(key=lambda item: len(item[0]), reverse=True)
    return labels


def _targets(text: str, skin: dict, *, allow_identity_targets: bool) -> list[str]:
    if not allow_identity_targets:
        return []
    seen: set[str] = set()
    targets: list[str] = []
    for label, _core_id in _entity_labels(skin):
        if label not in text:
            continue
        try:
            core_id = parse_surface_entity(label, skin=skin)
        except ValueError:
            continue
        if core_id not in seen:
            seen.add(core_id)
            targets.append(core_id)
    return targets


def _action(text: str, skin: dict) -> str | None:
    for label in sorted(skin.get("action_labels", {}).values(), key=len, reverse=True):
        label = str(label)
        if label and label in text:
            return parse_surface_action(label, skin=skin)
    for label, action_kind in ACTION_SYNONYMS.items():
        if label in text:
            return action_kind or None
    return None


def _speech_act(text: str, action_kind: str | None, blocked: list[BlockedFragment]) -> str:
    if blocked and action_kind is None:
        return "out_of_world_claim"
    if action_kind is not None:
        return "recommend_policy"
    if "?" in text or "？" in text or "怎么样" in text or "如何" in text:
        return "question"
    return "unknown"


def _target_ref(core_id: str) -> str:
    prefix = core_id[:1]
    if prefix == "R":
        return f"Region {core_id}"
    if prefix == "A":
        return f"Army {core_id}"
    if prefix == "P":
        return f"Power {core_id}"
    if prefix == "O":
        return f"Officer {core_id}"
    return f"Entity {core_id}"


def _rationale_tags(action_kind: str | None, target_core_ids: list[str]) -> list[str]:
    tags: list[str] = []
    if action_kind in {"relief", "pacify", "suppress_rebels"} or "R07" in target_core_ids:
        tags.extend(["unrest_risk", "misery"])
    if action_kind in {"frontier_pay", "resupply", "train", "equip"} or "R02" in target_core_ids:
        tags.extend(["frontier_pressure", "supply"])
    return list(dict.fromkeys(tags))


def _agent_visible_text(
    *,
    speech_act: str,
    action_kind: str | None,
    target_core_ids: list[str],
    amount: int | None,
    safe_rationale_tags: list[str],
    blocked_fragments: list[BlockedFragment],
) -> str:
    target_text = ", ".join(_target_ref(target) for target in target_core_ids) or "no symbolic target"
    parts: list[str] = []
    if speech_act == "recommend_policy" and action_kind:
        text = f"Decision owner recommends {action_kind} for {target_text}."
        if amount is not None:
            text += f" Amount {amount}."
        parts.append(text)
    elif speech_act == "question":
        parts.append(f"Decision owner asks about {target_text}.")
    elif speech_act == "out_of_world_claim":
        parts.append("Decision owner provided an out-of-world claim.")
    else:
        parts.append(f"Decision owner message translated to symbolic target: {target_text}.")
    if safe_rationale_tags:
        parts.append("Reason tags: " + ", ".join(safe_rationale_tags) + ".")
    if blocked_fragments:
        parts.append("Some out-of-world claim was removed.")
    return " ".join(parts)


def translate_player_surface_text(
    text: str,
    *,
    skin: dict | None = None,
    mode: str = "agent_ingress",
) -> dict[str, Any]:
    """Translate player-facing text into agent-safe symbolic intent."""

    del mode
    raw = str(text or "")
    clean_skin = _skin(skin)
    blocked = _detect_blocks(raw)
    identity_probe = any(item.kind == "alias_identity_probe" for item in blocked)
    targets = _targets(raw, clean_skin, allow_identity_targets=not identity_probe)
    action_kind = _action(raw, clean_skin)
    amount = _amount(raw)
    speech_act = _speech_act(raw, action_kind, blocked)
    tags = _rationale_tags(action_kind, targets)
    visible = _agent_visible_text(
        speech_act=speech_act,
        action_kind=action_kind,
        target_core_ids=targets,
        amount=amount,
        safe_rationale_tags=tags,
        blocked_fragments=blocked,
    )
    return _jsonable_intent(
        SurfaceIntent(
            speech_act=speech_act,
            action_kind=action_kind,
            target_core_ids=targets,
            amount=amount,
            safe_rationale_tags=tags,
            blocked_fragments=blocked,
            agent_visible_text=visible,
        )
    )


__all__ = [
    "BlockedFragment",
    "SurfaceIntent",
    "translate_player_surface_text",
]
