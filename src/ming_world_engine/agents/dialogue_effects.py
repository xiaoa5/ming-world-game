"""Proposed dialogue effects for future deterministic review.

The evaluator is intentionally non-mutating. Effects are proposals about
relationship/contact changes, not direct world edits.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any


@dataclass(frozen=True)
class DialogueEffect:
    target_id: str
    field: str
    delta: float
    reason: str
    source_dialogue_id: str | None


def effect_to_dict(effect: DialogueEffect | dict[str, Any]) -> dict[str, Any]:
    if isinstance(effect, DialogueEffect):
        data = asdict(effect)
    else:
        data = dict(effect)
    data["target_id"] = str(data.get("target_id", ""))
    data["field"] = str(data.get("field", ""))
    data["delta"] = round(float(data.get("delta", 0.0)), 3)
    data["reason"] = str(data.get("reason", ""))
    data["source_dialogue_id"] = None if data.get("source_dialogue_id") is None else str(data.get("source_dialogue_id", ""))
    return data


def evaluate_dialogue_effects(
    world: dict[str, Any],
    dialogue: dict[str, Any],
    memory_item: dict[str, Any] | None = None,
) -> list[DialogueEffect]:
    """Return proposed effects without mutating world."""

    del world
    if dialogue.get("error"):
        return []
    speaker_id = str(dialogue.get("speaker_id", ""))
    dialogue_id = str(dialogue.get("id", ""))
    scene_kind = str(dialogue.get("scene_kind", ""))
    effects: list[DialogueEffect] = []
    if speaker_id and scene_kind in {"letter_reply", "local_report"} and str(dialogue.get("answer", "")).strip():
        effects.append(
            DialogueEffect(
                target_id=speaker_id,
                field="court_contact",
                delta=0.1,
                reason="local official answered a court question",
                source_dialogue_id=dialogue_id,
            )
        )
    if memory_item is not None and memory_item.get("status") == "approved_to_queue":
        target = str(memory_item.get("speaker_id") or speaker_id)
        if target:
            effects.append(
                DialogueEffect(
                    target_id=target,
                    field="proposal_trust",
                    delta=0.1,
                    reason="proposal was approved into the pending order queue",
                    source_dialogue_id=dialogue_id or str(memory_item.get("source_dialogue_id", "")),
                )
            )
    return effects


def apply_dialogue_effects(world: dict[str, Any], effects: list[DialogueEffect | dict[str, Any]]) -> list[dict[str, Any]]:
    """Placeholder for a future deterministic relation/trust application step.

    PR-028 keeps this non-mutating so dialogue effects cannot silently change
    fiscal, military, region, official, or character state.
    """

    del world
    return [effect_to_dict(effect) for effect in effects]


__all__ = [
    "DialogueEffect",
    "apply_dialogue_effects",
    "effect_to_dict",
    "evaluate_dialogue_effects",
]
