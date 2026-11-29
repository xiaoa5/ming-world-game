"""Reusable LLM context packet builder."""

from __future__ import annotations

from typing import Any

from .dialogue_memory import (
    deterministic_dialogue_summary,
    open_memory_items,
    recent_dialogue_for_speaker,
    recent_dialogue_for_subject,
)
from .entity_cards import build_character_card, build_region_card
from .fact_triples import fact_triples_for_context
from .messages import communication_delay_months
from .offices import office_card_for_character
from .relations import relation_summary


SAFETY_BOUNDARY: list[str] = [
    "LLM is not the world judge.",
    "LLM output is text or JSON draft only.",
    "LLM must not mutate world state.",
    "LLM must not claim an edict or action has already been executed.",
    "Executable proposals require deterministic validation and player approval.",
    "Remote providers receive observed or filtered context, not full debug truth.",
]

MAX_RETRIEVAL_ROWS_PER_QUERY = 3
MAX_RETRIEVAL_TEXT_CHARS = 500


def _jsonable(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_jsonable(item) for item in value]
    if isinstance(value, float):
        return round(value, 3)
    if isinstance(value, (str, int, bool)) or value is None:
        return value
    return str(value)


def _default_channel(scene_kind: str) -> str:
    if scene_kind in {"local_report", "letter_reply"}:
        return "memorial"
    if scene_kind == "court_audience":
        return "in_person"
    return "messenger"


def _dialogue_rows(dialogues: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    for dialogue in dialogues:
        dialogue_id = str(dialogue.get("id", ""))
        if dialogue_id in seen:
            continue
        seen.add(dialogue_id)
        rows.append(
            {
                "month": dialogue.get("month"),
                "speaker_id": dialogue.get("speaker_id", ""),
                "speaker": dialogue.get("speaker_name", ""),
                "target": dialogue.get("target", ""),
                "channel": dialogue.get("channel", ""),
                "summary": deterministic_dialogue_summary(dialogue),
                "source_dialogue_id": dialogue_id,
                "source_message_id": dialogue.get("source_message_id"),
            }
        )
    return rows[-5:]


def _memory_rows(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in items:
        item_id = str(item.get("id", ""))
        if item_id in seen:
            continue
        seen.add(item_id)
        rows.append(
            {
                "id": item_id,
                "month": item.get("month"),
                "kind": item.get("kind", ""),
                "subject": item.get("subject", ""),
                "speaker_id": item.get("speaker_id", ""),
                "summary": item.get("summary", ""),
                "confidence": item.get("confidence", ""),
                "status": item.get("status", ""),
                "source_dialogue_id": item.get("source_dialogue_id"),
            }
        )
    return rows[-8:]


def _compact_text(value: Any, *, limit: int = MAX_RETRIEVAL_TEXT_CHARS) -> str:
    text = str(value or "").strip()
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 1)] + "..."


def _compact_retrieval_row(row: dict[str, Any]) -> dict[str, Any]:
    """Keep retrieval useful for prompts without embedding full row payloads."""

    title = row.get("title") or row.get("canonical_title") or row.get("blind_title") or row.get("id", "")
    text = row.get("text") or row.get("canonical_text") or row.get("blind_text") or ""
    compact = {
        "id": row.get("alias_id") or row.get("id", ""),
        "kind": row.get("kind", ""),
        "title": _compact_text(title, limit=120),
        "text": _compact_text(text),
        "tags": _jsonable(list(row.get("tags", []))[:6]) if isinstance(row.get("tags", []), list) else [],
        "source": row.get("source", ""),
        "month": row.get("month"),
    }
    if row.get("alias_id"):
        compact["alias_id"] = row.get("alias_id")
    return compact


def _compact_retrieval_bundle(bundle: dict[str, Any]) -> dict[str, Any]:
    results: dict[str, list[dict[str, Any]]] = {}
    raw_results = bundle.get("results", {})
    if isinstance(raw_results, dict):
        for query, rows in raw_results.items():
            if not isinstance(rows, list):
                results[str(query)] = []
                continue
            results[str(query)] = [
                _compact_retrieval_row(row)
                for row in rows[:MAX_RETRIEVAL_ROWS_PER_QUERY]
                if isinstance(row, dict)
            ]
    return {
        "visibility": bundle.get("visibility", ""),
        "mode": bundle.get("mode", ""),
        "visible_to": bundle.get("visible_to", ""),
        "queries": _jsonable(list(bundle.get("queries", []))[:12])
        if isinstance(bundle.get("queries", []), list)
        else [],
        "results": results,
    }


def build_context_packet(
    world: dict[str, Any],
    debug: dict,
    observed: dict,
    *,
    speaker_id: str,
    scene_kind: str,
    region_id: str | None = None,
    question: str = "",
    visibility: str = "filtered",
    channel: str | None = None,
    delay_months: int | None = None,
    current_snapshot: dict[str, Any] | None = None,
    allowed_outputs: dict[str, Any] | None = None,
    audience_id: str = "emperor",
    retrieval_bundle: dict[str, Any] | None = None,
    instruction_profile: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a JSON-serializable context packet for one LLM turn."""

    month = int(observed.get("month", world.get("month", 0)))
    blind_retrieval = (
        isinstance(retrieval_bundle, dict)
        and retrieval_bundle.get("mode") == "decision_blind"
    )
    if blind_retrieval:
        packet = {
            "scene": {
                "month": month,
                "kind": scene_kind,
                "channel": channel or _default_channel(scene_kind),
            },
            "speaker": {"kind": "blind_speaker", "id": "speaker"},
            "audience": {"id": "player", "role": "decision_owner"},
            "visibility": {
                "mode": "decision_blind",
                "uses_full_debug_truth": False,
                "notes": "blind retrieval packet; canonical entity names omitted",
            },
            "current_snapshot": _jsonable(current_snapshot or {}),
            "allowed_outputs": allowed_outputs
            or {"text": True, "proposal_json": False, "direct_player_action": False},
            "safety_boundary": [
                *SAFETY_BOUNDARY,
                "Blind decision packets must use aliases and abstract terms only.",
            ],
            "question": question.strip(),
            "retrieval": _jsonable(_compact_retrieval_bundle(retrieval_bundle)),
        }
        if instruction_profile is not None:
            packet["instruction_profile"] = {
                "id": instruction_profile.get("id", ""),
                "role": instruction_profile.get("role", ""),
                "output_contract": _jsonable(instruction_profile.get("output_contract", {})),
            }
        return _jsonable(packet)

    scene_channel = channel or _default_channel(scene_kind)
    delay = delay_months
    if delay is None and region_id:
        delay = communication_delay_months(world, region_id)
    if delay is None:
        delay = 0
    location = region_id or "北直隶/京师"

    speaker_dialogue = recent_dialogue_for_speaker(world, speaker_id, limit=5)
    subject_dialogue = recent_dialogue_for_subject(world, region_id, limit=5) if region_id else []
    speaker_memory = open_memory_items(world, speaker_id=speaker_id, limit=6)
    subject_memory = open_memory_items(world, subject_id=region_id, limit=6) if region_id else []

    relevant_places = []
    if region_id:
        place = build_region_card(debug, observed, region_id, visibility=visibility)
        place["communication_delay"] = delay
        relevant_places.append(place)

    office = office_card_for_character(debug, speaker_id)
    relations = relation_summary(world, speaker_id, visibility="court")
    facts = fact_triples_for_context(world, speaker_id=speaker_id, subject_id=region_id, limit=20)

    packet = {
        "scene": {
            "month": month,
            "kind": scene_kind,
            "location": location,
            "channel": scene_channel,
            "delay_months": delay,
        },
        "speaker": build_character_card(debug, speaker_id),
        "office": office,
        "audience": {"id": audience_id, "name": "皇帝", "role": "player"},
        "visibility": {
            "mode": visibility,
            "uses_full_debug_truth": False,
            "notes": "observed/current filtered packet; reported claims are not truth",
        },
        "relations": _jsonable(relations),
        "facts": _jsonable(facts),
        "current_snapshot": _jsonable(current_snapshot or {}),
        "relevant_places": _jsonable(relevant_places),
        "relevant_characters": [build_character_card(debug, speaker_id)],
        "recent_dialogue": _dialogue_rows(speaker_dialogue + subject_dialogue),
        "memory": _memory_rows(speaker_memory + subject_memory),
        "pending_items": _memory_rows(
            [
                item
                for item in (speaker_memory + subject_memory)
                if item.get("status") in {"open", "approved_to_queue", "drafted"}
            ]
        ),
        "allowed_outputs": allowed_outputs
        or {"text": True, "proposal_json": False, "direct_player_action": False},
        "safety_boundary": list(SAFETY_BOUNDARY),
        "question": question.strip(),
    }
    if instruction_profile is not None:
        packet["instruction_profile"] = _jsonable(instruction_profile)
    if retrieval_bundle is not None:
        packet["retrieval"] = _jsonable(_compact_retrieval_bundle(retrieval_bundle))
    return _jsonable(packet)


__all__ = ["SAFETY_BOUNDARY", "build_context_packet"]
