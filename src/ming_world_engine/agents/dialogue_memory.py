"""Deterministic dialogue and memory logs for LLM-facing agents.

This layer records what was said and how the engine classified it. It does not
turn claims into truth and must not mutate fiscal, military, region, character,
or action state.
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


@dataclass
class DialogueRecord:
    id: str
    month: int
    scene_kind: str
    speaker_id: str
    speaker_name: str
    target: str
    question: str
    answer: str
    provider: str
    model: str
    channel: str = ""
    subject_id: str | None = None
    region_id: str | None = None
    source_message_id: str | None = None
    error: str | None = None
    metadata: dict[str, Any] | None = None


@dataclass
class MemoryItem:
    id: str
    month: int
    subject: str
    speaker_id: str
    kind: str
    summary: str
    confidence: str
    source_dialogue_id: str | None
    visibility: list[str]
    status: str = "open"
    metadata: dict[str, Any] | None = None
    core_subject: str | None = None
    core_speaker_id: str | None = None
    core_subject_kind: str | None = None
    core_speaker_kind: str | None = None
    core_region_id: str | None = None
    core_power_id: str | None = None
    core_army_id: str | None = None
    core_character_id: str | None = None
    safe_summary_tags: list[str] | None = None
    source_kind: str | None = None
    truth_status: str | None = None
    system_verified: bool | None = None
    mentioned_core_entities: list[str] | None = None
    raw_player_text_forwarded: bool = False


def ensure_dialogue_memory_state(world: dict[str, Any]) -> None:
    """Ensure memory containers exist without touching other world state."""

    if not isinstance(world.get("dialogue_log"), list):
        world["dialogue_log"] = []
    if not isinstance(world.get("memory_log"), list):
        world["memory_log"] = []
    if not isinstance(world.get("npc_memory"), dict):
        world["npc_memory"] = {}
    if not isinstance(world.get("fact_log"), list):
        world["fact_log"] = []


def dialogue_to_dict(record: DialogueRecord | dict[str, Any]) -> dict[str, Any]:
    if isinstance(record, DialogueRecord):
        data = asdict(record)
    else:
        data = dict(record)
    data["metadata"] = dict(data.get("metadata") or {})
    return data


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
    mentioned = data.get("mentioned_core_entities") or _core_entities(metadata.get("mentioned_entities"))
    data["mentioned_core_entities"] = [str(item) for item in mentioned]
    data["raw_player_text_forwarded"] = bool(data.get("raw_player_text_forwarded", False))


def _safe_summary_tags(summary: str, subject_core: str | None, kind: str, status: str) -> list[str]:
    text = str(summary or "")
    tags: set[str] = set()
    if kind:
        tags.add(str(kind))
    if status:
        tags.add(f"status:{status}")
    if subject_core:
        tags.add(f"subject:{subject_core}")
    if any(token in text for token in ("unrest", "rebel", "bandit", "民", "寇", "乱", "困")):
        tags.add("unrest_risk")
    if any(token in text for token in ("frontier", "pay", "supply", "辽", "饷", "边", "军")):
        tags.add("frontier_pressure")
    if any(token in text for token in ("approved", "批红", "旨意", "edict", "queue")):
        tags.add("approved_order")
    return sorted(tags)


def attach_core_ids_to_memory(item: MemoryItem | dict[str, Any]) -> dict[str, Any]:
    """Return memory enriched with symbolic CoreID fields.

    Raw summary remains in canonical debug memory. Decision-facing payloads use
    CoreID fields plus deterministic tags instead of prose.
    """

    data = asdict(item) if isinstance(item, MemoryItem) else dict(item)
    subject_core = data.get("core_subject")
    subject_kind = data.get("core_subject_kind")
    speaker_core = data.get("core_speaker_id")
    speaker_kind = data.get("core_speaker_kind")
    if not subject_core:
        subject_core, subject_kind = to_core_entity_id(str(data.get("subject", "")))
    if not speaker_core:
        speaker_core, speaker_kind = to_core_entity_id(str(data.get("speaker_id", "")))
    data["core_subject"] = subject_core
    data["core_subject_kind"] = subject_kind
    data["core_speaker_id"] = speaker_core
    data["core_speaker_kind"] = speaker_kind
    _set_typed_core_field(data, subject_core, subject_kind)
    _set_typed_core_field(data, speaker_core, speaker_kind)
    for key in ("core_region_id", "core_power_id", "core_army_id", "core_character_id"):
        if key not in data:
            data[key] = None
    if not data.get("safe_summary_tags"):
        data["safe_summary_tags"] = _safe_summary_tags(
            str(data.get("summary", "")),
            subject_core,
            str(data.get("kind", "")),
            str(data.get("status", "")),
        )
    else:
        data["safe_summary_tags"] = [str(item) for item in data.get("safe_summary_tags", [])]
    _provenance_defaults(data)
    return data


def memory_to_dict(item: MemoryItem | dict[str, Any]) -> dict[str, Any]:
    if isinstance(item, MemoryItem):
        data = asdict(item)
    else:
        data = dict(item)
    data["metadata"] = dict(data.get("metadata") or {})
    data["visibility"] = list(data.get("visibility") or [])
    return attach_core_ids_to_memory(data)


def symbolic_memory_payload(item: MemoryItem | dict[str, Any]) -> dict[str, Any]:
    """Return decision-safe memory metadata without raw prose summary."""

    data = memory_to_dict(item)
    payload = {
        "id": data.get("id"),
        "month": data.get("month"),
        "kind": data.get("kind"),
        "status": data.get("status"),
        "confidence": data.get("confidence"),
        "visibility_scope": "court" if "court" in data.get("visibility", []) else "restricted",
        "core_subject": data.get("core_subject"),
        "core_subject_kind": data.get("core_subject_kind"),
        "core_speaker_id": data.get("core_speaker_id"),
        "core_speaker_kind": data.get("core_speaker_kind"),
        "safe_summary_tags": list(data.get("safe_summary_tags", [])),
        "source_kind": data.get("source_kind"),
        "truth_status": data.get("truth_status"),
        "system_verified": bool(data.get("system_verified")),
    }
    for key in ("core_region_id", "core_power_id", "core_army_id", "core_character_id"):
        if data.get(key):
            payload[key] = data[key]
    if data.get("mentioned_core_entities"):
        payload["mentioned_core_entities"] = list(data["mentioned_core_entities"])
    if data.get("source_kind") == SOURCE_PLAYER_CLAIM:
        payload["raw_player_text_forwarded"] = False
    return payload


def next_dialogue_id(world: dict[str, Any], prefix: str = "dlg") -> str:
    ensure_dialogue_memory_state(world)
    month = int(world.get("month", 0))
    ordinal = len(world["dialogue_log"]) + 1
    return f"{prefix}-{month:04d}-{ordinal:04d}"


def next_memory_id(world: dict[str, Any], prefix: str = "mem") -> str:
    ensure_dialogue_memory_state(world)
    month = int(world.get("month", 0))
    ordinal = len(world["memory_log"]) + 1
    return f"{prefix}-{month:04d}-{ordinal:04d}"


def _npc_profile(world: dict[str, Any], speaker_id: str) -> dict[str, Any]:
    ensure_dialogue_memory_state(world)
    profile = world["npc_memory"].setdefault(
        speaker_id,
        {
            "recent_dialogue_ids": [],
            "standing_notes": [],
            "open_items": [],
        },
    )
    if not isinstance(profile.get("recent_dialogue_ids"), list):
        profile["recent_dialogue_ids"] = []
    if not isinstance(profile.get("standing_notes"), list):
        profile["standing_notes"] = []
    if not isinstance(profile.get("open_items"), list):
        profile["open_items"] = []
    return profile


def _append_capped(values: list[Any], value: Any, limit: int = 20) -> None:
    values.append(value)
    if len(values) > limit:
        del values[: len(values) - limit]


# ── R7 L1：记忆双轨化 ─────────────────────────────────────────────────────
# speaker_id(如 "advisor:neige"/人物 id)把"人的记忆"和"职位档案"混在一个键下
# ——同一人换岗后旧话混进新岗、旧任卸任后档案跟人走反而查不到"这个位子历来如何"。
# 双轨 = 并行的新键空间(person:<cid> / office:<oid>)，旧 speaker_id 单键 API 不动、
# 不迁移不删除——person 记忆天然跟人(键=cid)，office 档案天然留任(键=oid)，
# "交接"只是各记一笔，零搬运。

_VALID_NOTE_OUTCOMES = frozenset(
    {
        "approved",
        "rejected",
        "shelved",
        "none",
        "swayed",
        "unmoved",
        "offended",
    }
)
_DIGEST_FOLD_SIZE = 5
_DIGEST_TEXT_LIMIT = 200


def _scope_profile(world: dict[str, Any], scope_key: str) -> dict[str, Any]:
    """person:<cid> / office:<oid> 档案；容器形状同 `_npc_profile`（同一个
    `npc_memory` 字典里的键空间，只是这些键带前缀，不会跟旧 speaker_id 撞车，
    除非某处把 speaker_id 恰好写成 "person:..."/"office:..."——现有调用点都不会）。
    """

    return _npc_profile(world, scope_key)


def person_profile(world: dict[str, Any], character_id: str) -> dict[str, Any]:
    """这个人本人的记忆档案（跟着人走，无论他此刻在不在任、任什么职）。"""

    return _scope_profile(world, f"person:{character_id}")


def office_profile(world: dict[str, Any], office_id: str) -> dict[str, Any]:
    """这个官职的档案（留任，历任者的记事都在这——新官上任能看见前任的事）。"""

    return _scope_profile(world, f"office:{office_id}")


def _digest_excerpt(note: dict[str, Any]) -> str:
    kind = str(note.get("kind", ""))
    text = str(note.get("text", ""))
    return f"{kind}:{text}" if kind else text


def _fold_oldest_notes_into_digest(notes: list[Any], fold_size: int = _DIGEST_FOLD_SIZE) -> None:
    """溢出折叠（只在还没有 digest 时触发一次）：把最旧 fold_size 条合成一条
    `{"kind":"digest", ...}`，取代它们原来的位置——之后的溢出就退化成
    `_append_capped` 式的逐条丢弃(丢 digest 之后最旧的一条)，不会无限套娃出第二个 digest。
    确定性字符串拼接 + 截断，不调 LLM。"""

    to_fold = [n for n in notes[:fold_size] if isinstance(n, dict)]
    if not to_fold:
        return
    digest_text = f"早年记事{len(to_fold)}条：" + "；".join(_digest_excerpt(n) for n in to_fold)
    if len(digest_text) > _DIGEST_TEXT_LIMIT:
        digest_text = digest_text[: _DIGEST_TEXT_LIMIT - 1] + "…"
    digest = {
        "month": to_fold[0].get("month", 0),
        "kind": "digest",
        "text": digest_text,
        "outcome": "none",
        "refs": [],
    }
    notes[:] = [digest] + notes[fold_size:]


def _append_note_with_folding(notes: list[Any], note: dict[str, Any], limit: int = 20) -> None:
    notes.append(note)
    if len(notes) <= limit:
        return
    has_digest = any(isinstance(n, dict) and n.get("kind") == "digest" for n in notes)
    if not has_digest:
        _fold_oldest_notes_into_digest(notes)
        return
    excess = len(notes) - limit
    # digest 固定在队首，只丢弃它之后最旧的普通条目（不重新折叠、不丢 digest 本身）。
    del notes[1 : 1 + excess]


def record_scoped_note(
    world: dict[str, Any],
    scope_key: str,
    *,
    kind: str,
    text: str,
    outcome: str = "none",
    refs: list[str] | tuple[str, ...] | None = None,
    month: int | None = None,
) -> dict[str, Any]:
    """写一条 scope 化记事(`scope_key` = `f"person:{cid}"` 或 `f"office:{oid}"`，
    直接调用方也可以自己拼，不强制走 person_profile/office_profile)。

    note 统一形状 `{"month","kind","text","outcome","refs"}`——outcome 字段现在就
    带上(approved/rejected/shelved/none 及 deliberation 三态)，是留给
    L3(记忆→行为)的缝，本身不做任何
    行为影响。容量沿用 `_append_capped(limit=20)` 同款上限，但溢出时先折叠
    （见 `_fold_oldest_notes_into_digest`），不是纯粹丢弃。
    """

    ensure_dialogue_memory_state(world)
    profile = _scope_profile(world, scope_key)
    clean_outcome = outcome if outcome in _VALID_NOTE_OUTCOMES else "none"
    note = {
        "month": int(month if month is not None else world.get("month", 0)),
        "kind": str(kind),
        "text": str(text),
        "outcome": clean_outcome,
        "refs": [str(r) for r in (refs or ())],
    }
    _append_note_with_folding(profile["standing_notes"], note)
    return note


def record_dialogue(
    world: dict[str, Any],
    *,
    scene_kind: str,
    speaker_id: str,
    speaker_name: str,
    target: str,
    question: str,
    answer: str,
    provider: str,
    model: str,
    channel: str = "",
    subject_id: str | None = None,
    region_id: str | None = None,
    source_message_id: str | None = None,
    error: str | None = None,
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Append a dialogue record and index it by speaker."""

    ensure_dialogue_memory_state(world)
    record = DialogueRecord(
        id=next_dialogue_id(world),
        month=int(world.get("month", 0)),
        scene_kind=scene_kind,
        speaker_id=speaker_id,
        speaker_name=speaker_name,
        target=target,
        question=question.strip(),
        answer=answer.strip(),
        provider=provider,
        model=model,
        channel=channel,
        subject_id=subject_id,
        region_id=region_id,
        source_message_id=source_message_id,
        error=error,
        metadata=dict(metadata or {}),
    )
    stored = dialogue_to_dict(record)
    world["dialogue_log"].append(stored)
    profile = _npc_profile(world, speaker_id)
    _append_capped(profile["recent_dialogue_ids"], stored["id"])
    from .fact_triples import append_facts, facts_from_dialogue

    append_facts(world, facts_from_dialogue(stored))
    return stored


def _excerpt(text: str, limit: int = 80) -> str:
    cleaned = " ".join(str(text).split())
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[: limit - 1] + "..."


def deterministic_dialogue_summary(dialogue: dict[str, Any]) -> str:
    """Create a deterministic, non-truth summary from a dialogue record."""

    if dialogue.get("error"):
        return f"{dialogue.get('speaker_name', '')}未能作答：{dialogue.get('error', '')}"
    question = _excerpt(str(dialogue.get("question", "")), limit=48)
    answer = _excerpt(str(dialogue.get("answer", "")), limit=90)
    if question:
        return f"{dialogue.get('speaker_name', '')}答「{question}」：{answer}"
    return f"{dialogue.get('speaker_name', '')}奏称：{answer}"


def record_memory_item(
    world: dict[str, Any],
    *,
    subject: str,
    speaker_id: str,
    kind: str,
    summary: str,
    confidence: str = "reported",
    source_dialogue_id: str | None = None,
    visibility: list[str] | tuple[str, ...] | None = None,
    status: str = "open",
    metadata: dict[str, Any] | None = None,
    source_kind: str | None = None,
    truth_status: str | None = None,
    system_verified: bool | None = None,
    safe_summary_tags: list[str] | tuple[str, ...] | None = None,
    mentioned_core_entities: list[str] | tuple[str, ...] | None = None,
    raw_player_text_forwarded: bool = False,
) -> dict[str, Any]:
    """Append a classified memory item.

    `confidence` describes provenance. For LLM text, use `reported` or
    `narrative`; do not mark it as truth.
    """

    ensure_dialogue_memory_state(world)
    item = MemoryItem(
        id=next_memory_id(world),
        month=int(world.get("month", 0)),
        subject=subject,
        speaker_id=speaker_id,
        kind=kind,
        summary=summary.strip(),
        confidence=confidence,
        source_dialogue_id=source_dialogue_id,
        visibility=list(visibility or ["court", speaker_id]),
        status=status,
        metadata=dict(metadata or {}),
        source_kind=source_kind,
        truth_status=truth_status,
        system_verified=system_verified,
        safe_summary_tags=[str(item) for item in (safe_summary_tags or [])],
        mentioned_core_entities=[str(item) for item in (mentioned_core_entities or [])],
        raw_player_text_forwarded=raw_player_text_forwarded,
    )
    stored = memory_to_dict(item)
    world["memory_log"].append(stored)
    profile = _npc_profile(world, speaker_id)
    if status == "open":
        _append_capped(profile["open_items"], stored["id"])
    if summary:
        _append_capped(
            profile["standing_notes"],
            {"month": stored["month"], "kind": kind, "summary": summary},
            limit=12,
        )
    from .fact_triples import append_facts, facts_from_approved_proposal

    append_facts(world, facts_from_approved_proposal(stored))
    return stored


_ADVISOR_SPEAKER_PREFIX = "advisor:"

# agents/advisors.py 的顾问人设用英文 id(neige/hubu/bingbu/silijian)，
# domain/offices.py 的官职注册表用中文正名——两边不是同一份数据，且不能全靠
# `Advisor.title` 字面量对上(silijian 的人设文案是"司礼监秉笔"，但 OFFICE_SPECS
# 里唯一挂着的内廷官职注册项是"司礼监掌印"，这是两个不同真实历史官职的用词，
# 光顾问 title 反查不出;显式列出这张表，别静默算错office)。
_ADVISOR_ID_TO_OFFICE_ID = {
    "neige": "内阁首辅",
    "hubu": "户部尚书",
    "bingbu": "兵部尚书",
    "silijian": "司礼监掌印",
}


def office_id_for_advisor(advisor_id: str) -> str | None:
    """公开读面：advisor_id(neige/hubu/bingbu/silijian) → 官职注册表正名，
    供 `agents/advisor_context.py` 等需要反查 office 的调用点复用，不必各自抄一份表。"""

    return _ADVISOR_ID_TO_OFFICE_ID.get(advisor_id)


# ── R7 L2：记忆进上下文 ───────────────────────────────────────────────────
# 每条截 100 字、person 最多 5 条 + office 最多 3 条(=8 条，卡住 token 预算)。
_OWN_MEMORY_PERSON_LIMIT = 5
_OWN_MEMORY_OFFICE_LIMIT = 3
_OWN_MEMORY_TEXT_LIMIT = 100


def _briefing_notes(
    npc_memory: dict[str, Any], scope_key: str, limit: int, *, include_text: bool
) -> list[dict[str, Any]]:
    profile = npc_memory.get(scope_key)
    if not isinstance(profile, dict):
        return []
    notes = profile.get("standing_notes", [])
    if not isinstance(notes, list):
        return []
    out: list[dict[str, Any]] = []
    for note in notes[-limit:]:
        if not isinstance(note, dict):
            continue
        row = {"month": note.get("month", 0), "kind": str(note.get("kind", "")), "outcome": str(note.get("outcome", "none"))}
        if include_text:
            text = str(note.get("text", ""))
            if len(text) > _OWN_MEMORY_TEXT_LIMIT:
                text = text[: _OWN_MEMORY_TEXT_LIMIT - 1] + "…"
            row["text"] = text
        out.append(row)
    return out


def own_memory_briefing(
    npc_memory: dict[str, Any],
    *,
    character_id: str = "",
    office_id: str = "",
    include_text: bool = True,
) -> dict[str, list[dict[str, Any]]]:
    """给 LLM 上下文用的"本人/本衙门过往记录"摘要（非指令，供参考）。

    `npc_memory` 是 `debug_snapshot(...)["dialogue_memory"]["npc_memory"]`（或等价的
    scope 键字典），不是原始 world——上下文 builder 本来就只该碰快照。

    `include_text=False`：盲名路径专用——scoped note 的 "text" 字段目前是普通字符串
    摘要（如"徐光启接任，杨嗣昌离任"），没有走 MemoryItem 那套 CoreID 符号化，
    含真名，不能进盲 prompt；盲路径只给 month/kind/outcome 这类结构化元数据，
    不给文字，天然通过 `assert_no_forbidden_decision_tokens`（没有自由文本可查）。
    """

    return {
        "person_notes": (
            _briefing_notes(npc_memory, f"person:{character_id}", _OWN_MEMORY_PERSON_LIMIT, include_text=include_text)
            if character_id
            else []
        ),
        "office_notes": (
            _briefing_notes(npc_memory, f"office:{office_id}", _OWN_MEMORY_OFFICE_LIMIT, include_text=include_text)
            if office_id
            else []
        ),
    }


def _resolve_person_and_office_for_speaker(world: dict[str, Any], speaker_id: str) -> tuple[str | None, str | None]:
    """R7 L1 双写路由：从既有 speaker_id 约定反查 (person_id, office_id)。

    找不到干净映射就都返回 None——宁缺毋滥，不为覆盖率硬造映射(如
    "official:<name>" 这种本地官无 character_id 时的兜底 speaker_id)。
    """

    from ming_world_engine.rules.personnel import seat_holder, seat_of_person

    if speaker_id.startswith(_ADVISOR_SPEAKER_PREFIX):
        # 阁部/司礼监等朝堂顾问：speaker_id 本身就是 office 概念，person 是反查此刻在任者。
        advisor_id = speaker_id[len(_ADVISOR_SPEAKER_PREFIX) :]
        office_id = _ADVISOR_ID_TO_OFFICE_ID.get(advisor_id)
        if office_id is None:
            return None, None
        return seat_holder(world, office_id), office_id
    if speaker_id in world.get("characters", {}):
        # 地方官等：speaker_id 直接是人物 character_id；office 是反查此刻在任官职(若有)。
        return speaker_id, seat_of_person(world, speaker_id)
    return None, None


def record_dialogue_memory(
    world: dict[str, Any],
    dialogue: dict[str, Any],
    *,
    kind: str,
    subject: str | None = None,
    status: str = "open",
    confidence: str = "reported",
    visibility: list[str] | tuple[str, ...] | None = None,
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Create a deterministic memory item from one dialogue record.

    R7 L1：在既有 speaker_id 单键写入之上，双写进 person:/office: 分账
    （找不到干净映射的调用点——如本地官无 character_id 的兜底 speaker_id——
    跳过双写，旧行为不变）。
    """

    speaker_id = str(dialogue.get("speaker_id", ""))
    stored = record_memory_item(
        world,
        subject=subject or str(dialogue.get("subject_id") or dialogue.get("region_id") or speaker_id),
        speaker_id=speaker_id,
        kind=kind,
        summary=deterministic_dialogue_summary(dialogue),
        confidence=confidence,
        source_dialogue_id=str(dialogue.get("id") or ""),
        visibility=visibility or ["court", speaker_id],
        status=status,
        metadata=metadata,
    )
    person_id, office_id = _resolve_person_and_office_for_speaker(world, speaker_id)
    scoped_text = deterministic_dialogue_summary(dialogue)
    if person_id:
        record_scoped_note(world, f"person:{person_id}", kind=kind, text=scoped_text, refs=[stored["id"]])
    if office_id:
        record_scoped_note(world, f"office:{office_id}", kind=kind, text=scoped_text, refs=[stored["id"]])
    return stored


def recent_dialogue_for_speaker(
    world: dict[str, Any],
    speaker_id: str,
    limit: int = 5,
) -> list[dict[str, Any]]:
    ensure_dialogue_memory_state(world)
    rows = [
        dialogue_to_dict(item)
        for item in world["dialogue_log"]
        if item.get("speaker_id") == speaker_id
    ]
    return rows[-limit:]


def recent_dialogue_for_subject(
    world: dict[str, Any],
    subject_id: str,
    limit: int = 5,
) -> list[dict[str, Any]]:
    ensure_dialogue_memory_state(world)
    rows = [
        dialogue_to_dict(item)
        for item in world["dialogue_log"]
        if item.get("subject_id") == subject_id or item.get("region_id") == subject_id
    ]
    return rows[-limit:]


def open_memory_items(
    world: dict[str, Any],
    *,
    speaker_id: str | None = None,
    subject_id: str | None = None,
    limit: int = 8,
) -> list[dict[str, Any]]:
    ensure_dialogue_memory_state(world)
    rows: list[dict[str, Any]] = []
    for raw in world["memory_log"]:
        item = memory_to_dict(raw)
        if item.get("status") not in {"open", "approved_to_queue", "drafted"}:
            continue
        if speaker_id is not None and item.get("speaker_id") != speaker_id:
            continue
        if subject_id is not None and item.get("subject") != subject_id:
            continue
        rows.append(item)
    return rows[-limit:]


def dialogue_memory_debug_snapshot(world: dict[str, Any]) -> dict[str, Any]:
    ensure_dialogue_memory_state(world)
    return {
        "dialogue_log": [dialogue_to_dict(item) for item in world["dialogue_log"][-20:]],
        "memory_log": [memory_to_dict(item) for item in world["memory_log"][-20:]],
        "npc_memory": {
            str(key): {
                "recent_dialogue_ids": list(value.get("recent_dialogue_ids", []))[-20:],
                "standing_notes": list(value.get("standing_notes", []))[-12:],
                "open_items": list(value.get("open_items", []))[-20:],
            }
            for key, value in world.get("npc_memory", {}).items()
            if isinstance(value, dict)
        },
    }


__all__ = [
    "DialogueRecord",
    "MemoryItem",
    "attach_core_ids_to_memory",
    "deterministic_dialogue_summary",
    "dialogue_memory_debug_snapshot",
    "dialogue_to_dict",
    "ensure_dialogue_memory_state",
    "memory_to_dict",
    "next_dialogue_id",
    "next_memory_id",
    "office_id_for_advisor",
    "office_profile",
    "open_memory_items",
    "own_memory_briefing",
    "person_profile",
    "recent_dialogue_for_speaker",
    "recent_dialogue_for_subject",
    "record_dialogue",
    "record_dialogue_memory",
    "record_memory_item",
    "record_scoped_note",
    "symbolic_memory_payload",
]
