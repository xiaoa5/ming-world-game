"""Deterministic fact triples for LLM context packets.

Fact triples record provenance and visibility. They do not convert LLM prose
claims into truth.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

from ming_world_engine.domain.symbols import to_core_entity_id

from .provenance import (
    SOURCE_PLAYER_CLAIM,
    source_kind_from_confidence,
    system_verified_for_source,
    truth_status_for_source,
)


ALLOWED_CONFIDENCE: set[str] = {
    "truth",
    "observed",
    "reported",
    "rumor",
    "narrative",
    "deterministic",
    "player_claim",
}


@dataclass(frozen=True)
class FactTriple:
    subject: str
    predicate: str
    object: str
    month: int
    source: str
    confidence: str
    visibility: list[str]
    metadata: dict[str, Any] | None = None
    core_subject: str | None = None
    core_object: str | None = None
    core_subject_kind: str | None = None
    core_object_kind: str | None = None
    core_region_id: str | None = None
    core_power_id: str | None = None
    core_army_id: str | None = None
    core_character_id: str | None = None
    source_kind: str | None = None
    truth_status: str | None = None
    system_verified: bool | None = None
    safe_tags: list[str] | None = None
    mentioned_core_entities: list[str] | None = None


def ensure_fact_state(world: dict[str, Any]) -> None:
    if not isinstance(world.get("fact_log"), list):
        world["fact_log"] = []


def _set_typed_core_field(data: dict[str, Any], core_id: str | None, kind: str | None) -> None:
    if not core_id or not kind:
        return
    field = {
        "region": "core_region_id",
        "power": "core_power_id",
        "army": "core_army_id",
        "character": "core_character_id",
    }.get(kind)
    if field and not data.get(field):
        data[field] = core_id


def _core_entities(values: Any) -> list[str]:
    if values is None:
        return []
    if isinstance(values, str):
        raw_values = [values]
    else:
        raw_values = list(values) if isinstance(values, (list, tuple, set)) else [values]
    cores: list[str] = []
    for value in raw_values:
        core_id, _kind = to_core_entity_id(str(value))
        if core_id and core_id not in cores:
            cores.append(core_id)
    return cores


def _provenance_defaults(data: dict[str, Any]) -> None:
    metadata = dict(data.get("metadata") or {})
    source_kind = data.get("source_kind") or metadata.get("source_kind")
    if not source_kind:
        source_kind = source_kind_from_confidence(str(data.get("confidence", "reported")))
    truth_status = data.get("truth_status") or metadata.get("truth_status")
    if not truth_status:
        truth_status = truth_status_for_source(str(source_kind), str(data.get("confidence", "")))
    if data.get("system_verified") is None:
        data["system_verified"] = bool(system_verified_for_source(str(source_kind), str(truth_status)))
    else:
        data["system_verified"] = bool(data["system_verified"])
    data["source_kind"] = str(source_kind)
    data["truth_status"] = str(truth_status)
    safe_tags = data.get("safe_tags") or metadata.get("safe_tags") or []
    data["safe_tags"] = [str(item) for item in safe_tags]
    mentioned = data.get("mentioned_core_entities") or _core_entities(metadata.get("mentioned_entities"))
    data["mentioned_core_entities"] = [str(item) for item in mentioned]


def attach_core_ids_to_fact(fact: FactTriple | dict[str, Any]) -> dict[str, Any]:
    """Return a fact dict enriched with symbolic CoreID fields.

    Canonical subject/object are preserved for debug provenance. The symbolic
    fields are what agent-facing stores and blind retrieval should prefer.
    """

    data = asdict(fact) if isinstance(fact, FactTriple) else dict(fact)
    subject_core = data.get("core_subject")
    subject_kind = data.get("core_subject_kind")
    object_core = data.get("core_object")
    object_kind = data.get("core_object_kind")
    if not subject_core:
        subject_core, subject_kind = to_core_entity_id(str(data.get("subject", "")))
    if not object_core:
        object_core, object_kind = to_core_entity_id(str(data.get("object", "")))
    data["core_subject"] = subject_core
    data["core_subject_kind"] = subject_kind
    data["core_object"] = object_core
    data["core_object_kind"] = object_kind
    _set_typed_core_field(data, subject_core, subject_kind)
    _set_typed_core_field(data, object_core, object_kind)
    for key in ("core_region_id", "core_power_id", "core_army_id", "core_character_id"):
        if key not in data:
            data[key] = None
    _provenance_defaults(data)
    return data


def fact_to_dict(fact: FactTriple | dict[str, Any]) -> dict[str, Any]:
    if isinstance(fact, FactTriple):
        data = asdict(fact)
    else:
        data = dict(fact)
    confidence = str(data.get("confidence", "reported"))
    if confidence not in ALLOWED_CONFIDENCE:
        confidence = "reported"
    data["subject"] = str(data.get("subject", ""))
    data["predicate"] = str(data.get("predicate", ""))
    data["object"] = str(data.get("object", ""))
    data["month"] = int(data.get("month", 0))
    data["source"] = str(data.get("source", ""))
    data["confidence"] = confidence
    data["visibility"] = [str(item) for item in (data.get("visibility") or [])]
    data["metadata"] = dict(data.get("metadata") or {})
    return attach_core_ids_to_fact(data)


def symbolic_fact_payload(fact: FactTriple | dict[str, Any]) -> dict[str, Any]:
    """Return the decision-safe symbolic payload for a fact.

    This intentionally omits canonical subject/object and free-form metadata.
    """

    data = fact_to_dict(fact)
    payload = {
        "predicate": data["predicate"],
        "month": data["month"],
        "source": data["source"],
        "confidence": data["confidence"],
        "visibility_scope": "court" if "court" in data["visibility"] else "restricted",
        "core_subject": data.get("core_subject"),
        "core_subject_kind": data.get("core_subject_kind"),
        "core_object": data.get("core_object"),
        "core_object_kind": data.get("core_object_kind"),
        "source_kind": data.get("source_kind"),
        "truth_status": data.get("truth_status"),
        "system_verified": bool(data.get("system_verified")),
    }
    for key in ("core_region_id", "core_power_id", "core_army_id", "core_character_id"):
        if data.get(key):
            payload[key] = data[key]
    if data.get("id"):
        payload["id"] = str(data["id"])
    if data.get("safe_tags"):
        payload["safe_tags"] = list(data["safe_tags"])
    if data.get("mentioned_core_entities"):
        payload["mentioned_core_entities"] = list(data["mentioned_core_entities"])
    if data.get("source_kind") == SOURCE_PLAYER_CLAIM:
        payload["raw_player_text_forwarded"] = False
    return payload


def make_fact(
    subject: str,
    predicate: str,
    object: str,
    *,
    month: int,
    source: str,
    confidence: str,
    visibility: list[str] | tuple[str, ...],
    metadata: dict[str, Any] | None = None,
    source_kind: str | None = None,
    truth_status: str | None = None,
    system_verified: bool | None = None,
    safe_tags: list[str] | tuple[str, ...] | None = None,
    mentioned_core_entities: list[str] | tuple[str, ...] | None = None,
) -> dict[str, Any]:
    if confidence not in ALLOWED_CONFIDENCE:
        raise ValueError(f"unsupported confidence: {confidence}")
    return fact_to_dict(
        FactTriple(
            subject=str(subject),
            predicate=str(predicate),
            object=str(object),
            month=int(month),
            source=str(source),
            confidence=confidence,
            visibility=[str(item) for item in visibility],
            metadata=dict(metadata or {}),
            source_kind=source_kind,
            truth_status=truth_status,
            system_verified=system_verified,
            safe_tags=[str(item) for item in (safe_tags or [])],
            mentioned_core_entities=[str(item) for item in (mentioned_core_entities or [])],
        )
    )


def facts_from_dialogue(dialogue: dict[str, Any]) -> list[dict[str, Any]]:
    """Create safe provenance facts from one dialogue record."""

    dialogue_id = str(dialogue.get("id", ""))
    speaker_id = str(dialogue.get("speaker_id", ""))
    month = int(dialogue.get("month", 0))
    visibility = ["court", speaker_id]
    facts = [
        make_fact(
            speaker_id,
            "asked_or_answered",
            str(dialogue.get("target", "")),
            month=month,
            source=dialogue_id,
            confidence="deterministic",
            visibility=visibility,
            metadata={"scene_kind": dialogue.get("scene_kind", ""), "error": bool(dialogue.get("error"))},
        )
    ]
    if dialogue.get("subject_id"):
        facts.append(
            make_fact(
                speaker_id,
                "discussed_subject",
                str(dialogue.get("subject_id")),
                month=month,
                source=dialogue_id,
                confidence="reported",
                visibility=visibility,
                metadata={"source_kind": "dialogue_subject"},
            )
        )
    if dialogue.get("region_id"):
        facts.append(
            make_fact(
                speaker_id,
                "reported_on_region",
                str(dialogue.get("region_id")),
                month=month,
                source=dialogue_id,
                confidence="reported",
                visibility=visibility,
                metadata={"source_kind": "dialogue_region"},
            )
        )
    return facts


def facts_from_approved_proposal(memory_item: dict[str, Any]) -> list[dict[str, Any]]:
    """Create safe facts from deterministic proposal approval memory."""

    status = str(memory_item.get("status", ""))
    kind = str(memory_item.get("kind", ""))
    if status != "approved_to_queue" and kind != "approved_proposal":
        return []
    speaker_id = str(memory_item.get("speaker_id", ""))
    source = str(memory_item.get("id") or memory_item.get("source_dialogue_id") or "")
    return [
        make_fact(
            speaker_id,
            "proposal_approved_to_queue",
            str(memory_item.get("subject", "")),
            month=int(memory_item.get("month", 0)),
            source=source,
            confidence="deterministic",
            visibility=list(memory_item.get("visibility") or ["court", speaker_id]),
            metadata={"memory_kind": kind, "memory_status": status},
        )
    ]


def facts_from_delivered_message(message: dict[str, Any]) -> list[dict[str, Any]]:
    """Create safe facts from deterministic message delivery."""

    message_id = str(message.get("id", ""))
    source = str(message.get("source", ""))
    target = str(message.get("target", "court"))
    region_id = message.get("region_id")
    visibility = ["court", source]
    facts = [
        make_fact(
            source,
            "message_delivered_to",
            target,
            month=int(message.get("due_month", message.get("created_month", 0))),
            source=message_id,
            confidence="deterministic",
            visibility=visibility,
            metadata={"channel": message.get("channel", "")},
        )
    ]
    if region_id:
        facts.append(
            make_fact(
                source,
                "delivered_report_on_region",
                str(region_id),
                month=int(message.get("due_month", message.get("created_month", 0))),
                source=message_id,
                confidence="deterministic",
                visibility=visibility,
                metadata={"channel": message.get("channel", "")},
            )
        )
    return facts


def facts_from_issued_edict(edict: dict[str, Any]) -> list[dict[str, Any]]:
    """Create deterministic provenance facts from an issued edict record."""

    edict_id = str(edict.get("id", ""))
    command = str(edict.get("command", ""))
    month = int(edict.get("issued_month", 0))
    source = edict_id
    target_region = edict.get("target_region")
    visibility = ["court", str(edict.get("source", ""))]
    facts = [
        make_fact(
            "emperor",
            "issued_edict",
            command,
            month=month,
            source=source,
            confidence="deterministic",
            visibility=visibility,
            metadata={
                "edict_id": edict_id,
                "approval_path": edict.get("approval_path", ""),
                "source": edict.get("source", ""),
                "source_dialogue_id": edict.get("source_dialogue_id", ""),
                "title": edict.get("title", ""),
            },
        ),
        make_fact(
            edict_id,
            "due_month",
            str(edict.get("due_month", month)),
            month=month,
            source=source,
            confidence="deterministic",
            visibility=visibility,
            metadata={"command": command},
        ),
    ]
    if target_region:
        facts.append(
            make_fact(
                edict_id,
                "targets_region",
                str(target_region),
                month=month,
                source=source,
                confidence="deterministic",
                visibility=visibility,
                metadata={"command": command},
            )
        )
    return facts


def facts_from_executed_edict(edict: dict[str, Any]) -> list[dict[str, Any]]:
    """Create deterministic facts after an edict has been consumed for execution."""

    edict_id = str(edict.get("id", ""))
    command = str(edict.get("command", ""))
    month = int(edict.get("executed_month", edict.get("due_month", edict.get("issued_month", 0))))
    return [
        make_fact(
            edict_id,
            "executed_edict",
            command,
            month=month,
            source=edict_id,
            confidence="deterministic",
            visibility=["court", str(edict.get("source", ""))],
            metadata={
                "approval_path": edict.get("approval_path", ""),
                "target_region": edict.get("target_region", ""),
                "title": edict.get("title", ""),
            },
        )
    ]


def append_facts(world: dict[str, Any], facts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    ensure_fact_state(world)
    stored: list[dict[str, Any]] = []
    existing_keys = {
        (
            item.get("subject"),
            item.get("predicate"),
            item.get("object"),
            item.get("source"),
        )
        for item in world["fact_log"]
        if isinstance(item, dict)
    }
    for fact in facts:
        data = fact_to_dict(fact)
        key = (data["subject"], data["predicate"], data["object"], data["source"])
        if key in existing_keys:
            continue
        world["fact_log"].append(data)
        existing_keys.add(key)
        stored.append(data)
    return stored


def fact_triples_for_context(
    world: dict[str, Any],
    speaker_id: str | None = None,
    subject_id: str | None = None,
    limit: int = 20,
) -> list[dict[str, Any]]:
    ensure_fact_state(world)
    rows: list[dict[str, Any]] = []
    for raw in world["fact_log"]:
        fact = fact_to_dict(raw)
        if speaker_id is not None and speaker_id not in {fact.get("subject"), fact.get("object")}:
            if speaker_id not in fact.get("visibility", []):
                continue
        if subject_id is not None and subject_id not in {fact.get("subject"), fact.get("object")}:
            continue
        rows.append(fact)
    return rows[-limit:]


__all__ = [
    "ALLOWED_CONFIDENCE",
    "FactTriple",
    "attach_core_ids_to_fact",
    "append_facts",
    "ensure_fact_state",
    "fact_to_dict",
    "fact_triples_for_context",
    "facts_from_approved_proposal",
    "facts_from_delivered_message",
    "facts_from_dialogue",
    "facts_from_executed_edict",
    "facts_from_issued_edict",
    "make_fact",
    "symbolic_fact_payload",
]
