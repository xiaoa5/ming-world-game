"""Session-only Court conversations over filtered, read-only Player inputs."""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass, field
import json
import re
from typing import Any

from ming_world_engine.agents.advisor_context import build_advisor_context
from ming_world_engine.agents.advisor_runner import ask_advisor
from ming_world_engine.agents.dialogue_memory import own_memory_briefing
from ming_world_engine.agents.local_official_runner import ask_local_official
from ming_world_engine.agents.local_officials import build_local_official_context
from ming_world_engine.domain.offices import OFFICE_SPECS
from ming_world_engine.llm.provider import LLMMessage
from ming_world_engine.player.llm_runtime import (
    PlayerLLMRuntimeSession,
    sanitize_public_text,
)
from ming_world_engine.player.session import PlayerSession

from ._session_snapshot import PlayerSessionSnapshot
from .knowledge import build_official_briefing


PLAYER_COURT_EVENT_SCHEMA = {"name": "mwe.player_court_event", "version": 1}
PLAYER_COURT_EVENT_SCHEMA_V2 = {"name": "mwe.player_court_event", "version": 2}
PLAYER_COURT_EVENT_RESULT_SCHEMA = {
    "name": "mwe.player_court_event_result",
    "version": 1,
}
PLAYER_COURT_EVENT_RESULT_SCHEMA_V2 = {
    "name": "mwe.player_court_event_result",
    "version": 2,
}
DEFAULT_COURT_NONCE_LIMIT = 256
DEFAULT_THREAD_TURN_LIMIT = 12
DEFAULT_PROMPT_TURN_LIMIT = 8
DEFAULT_TICKET_HISTORY_LIMIT = 8
TERMINAL_COURT_TICKET_STATUSES = frozenset(
    {"queued", "rejected", "shelved", "stale"}
)
MAX_COURT_QUESTION_CHARS = 600
MAX_COURT_ANSWER_CHARS = 2_400
MAX_COURT_MESSAGE_CHARS = 320

_URL_RE = re.compile(r"(?i)https?://[^\s<>\"']+")
_EMAIL_RE = re.compile(r"(?i)(?<![\w.+-])[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}(?![\w.-])")
_BLIND_ALIAS_RE = re.compile(r"(?<![A-Za-z0-9_])(?:OFF|[RPAOW])\d{2,}(?![A-Za-z0-9_])")

SPECIALIZED_ADVISOR_BY_OFFICE = {
    "内阁首辅": "neige",
    "户部尚书": "hubu",
    "兵部尚书": "bingbu",
    "司礼监掌印": "silijian",
}


@dataclass(frozen=True, slots=True)
class CourtNonceRecord:
    fingerprint: str
    accepted: bool
    error_code: str | None
    message: str


@dataclass(frozen=True, slots=True)
class CourtHandlerResult:
    accepted: bool
    error_code: str | None
    message: str


@dataclass(slots=True)
class PlayerCourtRuntimeSession:
    """Private Court state; provider/client configuration stays in LLM runtime."""

    conversations: OrderedDict[str, list[dict[str, Any]]] = field(
        default_factory=OrderedDict,
        repr=False,
    )
    selected_office_id: str | None = None
    ticket_public: dict[str, Any] | None = field(default=None, repr=False)
    ticket_private: Any = field(default=None, repr=False)
    ticket_history: list[dict[str, Any]] = field(default_factory=list, repr=False)
    feedback: dict[str, Any] | None = None
    processed_nonces: OrderedDict[str, CourtNonceRecord] = field(
        default_factory=OrderedDict,
        repr=False,
    )
    next_turn_number: int = 1
    next_ticket_number: int = 1
    nonce_limit: int = DEFAULT_COURT_NONCE_LIMIT
    thread_turn_limit: int = DEFAULT_THREAD_TURN_LIMIT
    prompt_turn_limit: int = DEFAULT_PROMPT_TURN_LIMIT
    ticket_history_limit: int = DEFAULT_TICKET_HISTORY_LIMIT

    def __post_init__(self) -> None:
        for label, value in (
            ("nonce_limit", self.nonce_limit),
            ("thread_turn_limit", self.thread_turn_limit),
            ("prompt_turn_limit", self.prompt_turn_limit),
        ):
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise ValueError(f"{label} must be >= 1")
        if (
            isinstance(self.ticket_history_limit, bool)
            or not isinstance(self.ticket_history_limit, int)
            or not 1 <= self.ticket_history_limit <= DEFAULT_TICKET_HISTORY_LIMIT
        ):
            raise ValueError(
                f"ticket_history_limit must be between 1 and "
                f"{DEFAULT_TICKET_HISTORY_LIMIT}"
            )
        if self.prompt_turn_limit > self.thread_turn_limit:
            raise ValueError("prompt_turn_limit cannot exceed thread_turn_limit")

    def remember_nonce(
        self,
        nonce: str,
        *,
        fingerprint: str,
        accepted: bool,
        error_code: str | None,
        message: str,
        llm_runtime: PlayerLLMRuntimeSession,
    ) -> None:
        self.processed_nonces[nonce] = CourtNonceRecord(
            fingerprint=fingerprint,
            accepted=bool(accepted),
            error_code=error_code,
            message=sanitize_court_text(
                message,
                llm_runtime=llm_runtime,
                limit=MAX_COURT_MESSAGE_CHARS,
            ),
        )
        self.processed_nonces.move_to_end(nonce)
        while len(self.processed_nonces) > self.nonce_limit:
            self.processed_nonces.popitem(last=False)

    def conversation_rows(self) -> OrderedDict[str, list[dict[str, Any]]]:
        return OrderedDict(
            (conversation_id, deepcopy(turns))
            for conversation_id, turns in self.conversations.items()
        )

    def archive_terminal_ticket(
        self,
        *,
        ticket_id: str,
        status: str,
        created_month: int,
        title: str,
        selected_proposal_index: int | None,
        closed_month: int,
        replacement_ticket_id: str,
        llm_runtime: PlayerLLMRuntimeSession,
    ) -> None:
        """Retain only the bounded, public-safe summary of a replaced ticket."""

        if status not in TERMINAL_COURT_TICKET_STATUSES:
            raise ValueError("only terminal Court tickets can enter history")
        if (
            isinstance(selected_proposal_index, bool)
            or (
                selected_proposal_index is not None
                and (
                    not isinstance(selected_proposal_index, int)
                    or selected_proposal_index < 0
                )
            )
        ):
            raise ValueError("selected_proposal_index must be null or non-negative")
        self.ticket_history.append(
            {
                "ticket_id": str(ticket_id),
                "status": status,
                "created_month": max(0, int(created_month)),
                "title": sanitize_court_text(
                    title,
                    llm_runtime=llm_runtime,
                    limit=240,
                ),
                "selected_proposal_index": selected_proposal_index,
                "closed_month": max(0, int(closed_month)),
                "replacement_ticket_id": str(replacement_ticket_id),
            }
        )
        if len(self.ticket_history) > self.ticket_history_limit:
            del self.ticket_history[: -self.ticket_history_limit]

    def ticket_history_rows(self) -> list[dict[str, Any]]:
        return deepcopy(self.ticket_history)


def create_player_court_runtime_session(
    *,
    nonce_limit: int = DEFAULT_COURT_NONCE_LIMIT,
    thread_turn_limit: int = DEFAULT_THREAD_TURN_LIMIT,
    prompt_turn_limit: int = DEFAULT_PROMPT_TURN_LIMIT,
    ticket_history_limit: int = DEFAULT_TICKET_HISTORY_LIMIT,
) -> PlayerCourtRuntimeSession:
    return PlayerCourtRuntimeSession(
        nonce_limit=nonce_limit,
        thread_turn_limit=thread_turn_limit,
        prompt_turn_limit=prompt_turn_limit,
        ticket_history_limit=ticket_history_limit,
    )


def sanitize_court_text(
    value: Any,
    *,
    llm_runtime: PlayerLLMRuntimeSession,
    limit: int,
) -> str:
    """Remove reasoning, credentials, endpoints and blind aliases from Court text."""

    text = sanitize_public_text(
        value,
        secrets=(llm_runtime.api_key, llm_runtime.base_url),
        limit=max(limit * 2, limit),
    )
    text = _URL_RE.sub("[地址已隐藏]", text)
    text = _EMAIL_RE.sub("[邮箱已隐藏]", text)
    text = _BLIND_ALIAS_RE.sub("[代称已隐藏]", text)
    text = text.strip()
    if len(text) > limit:
        text = text[: limit - 1].rstrip() + "…"
    return text


def _recent_prompt_turns(
    court_runtime: PlayerCourtRuntimeSession,
    conversation_id: str,
) -> list[dict[str, Any]]:
    rows = court_runtime.conversations.get(conversation_id, [])
    return [
        {
            "speaker": str(row.get("speaker", "")),
            "display_name": str(row.get("display_name", "")),
            "text": str(row.get("text", "")),
            "month": int(row.get("month", 0) or 0),
        }
        for row in rows[-court_runtime.prompt_turn_limit :]
    ]


def _memory_briefing(
    session: PlayerSession,
    *,
    character_id: str,
    office_id: str,
) -> dict[str, Any]:
    dialogue_memory = session.debug.get("dialogue_memory", {})
    npc_memory = (
        dialogue_memory.get("npc_memory", {})
        if isinstance(dialogue_memory, Mapping)
        else {}
    )
    return own_memory_briefing(
        dict(npc_memory) if isinstance(npc_memory, Mapping) else {},
        character_id=character_id,
        office_id=office_id,
    )


def _observed_region_rows(
    session: PlayerSession,
    region_scope: Sequence[str],
) -> list[dict[str, Any]]:
    observed_regions = session.observed.get("regions", {})
    if not isinstance(observed_regions, Mapping):
        observed_regions = {}
    rows: list[dict[str, Any]] = []
    for region_id in region_scope:
        source = observed_regions.get(region_id, {})
        source = source if isinstance(source, Mapping) else {}
        rows.append(
            {
                "region_id": region_id,
                "observed_unrest": source.get("observed_unrest"),
                "unrest_band": str(source.get("unrest_band", "未知")),
                "rebel_band": str(source.get("rebel_band", "未知")),
                "misery_band": str(source.get("misery_band", "未知")),
                "devastation_band": str(source.get("devastation_band", "未知")),
                "control_note": str(source.get("control_note", "")),
                "report_note": str(source.get("note", "")),
            }
        )
    return rows


def build_generic_official_context(
    session: PlayerSession,
    *,
    office: Mapping[str, Any],
    recent_conversation: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Build an explicit generic-official allowlist without raw world/debug."""

    holder = office.get("holder")
    if not isinstance(holder, Mapping):
        raise ValueError("generic official requires a holder")
    office_id = str(office["office_id"])
    spec = OFFICE_SPECS[office_id]
    consensus = session.observed.get("consensus", {})
    consensus = consensus if isinstance(consensus, Mapping) else {}
    liao = session.observed.get("liao", {})
    liao = liao if isinstance(liao, Mapping) else {}
    return {
        "month": int(session.world.get("month", 0) or 0),
        "input_boundary": "filtered generic official context; not full debug truth",
        "official": {
            "character_id": str(holder.get("character_id", "")),
            "name": str(holder.get("name", "")),
            "office_id": office_id,
            "office_label": str(holder.get("office_label", office_id)),
            "kind": spec.kind,
            "description": spec.description,
            "region_scope": list(spec.region_scope),
            "army_id": spec.army_id,
            "status": str(holder.get("status", "")),
            "faction": str(holder.get("faction", "")),
            "location": str(holder.get("location", "")),
        },
        "observed_scope": _observed_region_rows(session, spec.region_scope),
        "court_public": {
            "treasury": session.observed.get("treasury"),
            "liao_warning_band": str(liao.get("warning_band", "未知")),
            "orthodoxy_band": str(consensus.get("orthodoxy_band", "未知")),
            "reform_band": str(consensus.get("reform_band", "未知")),
            "eunuch_tolerance_band": str(
                consensus.get("eunuch_tolerance_band", "未知")
            ),
        },
        "own_memory": _memory_briefing(
            session,
            character_id=str(holder.get("character_id", "")),
            office_id=office_id,
        ),
        "recent_conversation": [dict(row) for row in recent_conversation],
        "safety_boundary": [
            "answer only from the filtered context",
            "do not emit action JSON",
            "do not execute or claim to execute an edict",
            "the player remains the sole approver",
        ],
    }


def _ask_generic_official(
    llm_runtime: PlayerLLMRuntimeSession,
    *,
    office: Mapping[str, Any],
    context: Mapping[str, Any],
    question: str,
) -> tuple[str, str | None]:
    client = llm_runtime.client
    config = llm_runtime.config
    if client is None or config is None:
        return "", "llm_not_connected"
    holder = office.get("holder")
    holder_name = str(holder.get("name", "该官员")) if isinstance(holder, Mapping) else "该官员"
    office_id = str(office.get("office_id", ""))
    messages = [
        LLMMessage(
            role="system",
            content=(
                f"你是大明{office_id}在任者{holder_name}。只能据过滤后的奏报回答皇帝，"
                "不得输出 action JSON，不得执行、声称执行或自动批准任何旨意。"
                "不确定或奏报迟误时必须明说。"
            ),
        ),
        LLMMessage(
            role="user",
            content=(
                json.dumps(context, ensure_ascii=False, sort_keys=True)
                + "\n\n陛下所问："
                + question
            ),
        ),
    ]
    response = client.generate_text(
        messages,
        temperature=min(float(config.temperature), 0.4),
        max_tokens=min(int(config.max_output_tokens), 1_200),
    )
    if response.error:
        return "", "llm_provider_error"
    return str(response.text or ""), None


def ask_court_official(
    session: PlayerSession,
    court_runtime: PlayerCourtRuntimeSession,
    llm_runtime: PlayerLLMRuntimeSession,
    *,
    office_id: str,
    question: str,
) -> CourtHandlerResult:
    """Append one player/official exchange only after a read-only provider call."""

    if not llm_runtime.connected or llm_runtime.client is None or llm_runtime.config is None:
        return CourtHandlerResult(False, "llm_not_connected", "请先完成 AI 连接测试。")

    from .projection import conversation_id_for, project_court_offices

    office = next(
        (row for row in project_court_offices(session) if row["office_id"] == office_id),
        None,
    )
    if office is None:
        return CourtHandlerResult(False, "unknown_office", "未找到该官职。")
    if not office["can_dialogue"] or not isinstance(office.get("holder"), Mapping):
        return CourtHandlerResult(
            False,
            "official_unavailable",
            str(office.get("unavailable_reason") or "该官职当前不可奏对。"),
        )

    holder = office["holder"]
    holder_id = str(holder["character_id"])
    holder_name = str(holder["name"])
    conversation_id = conversation_id_for(office_id, holder_id)
    clean_question = sanitize_court_text(
        question,
        llm_runtime=llm_runtime,
        limit=MAX_COURT_QUESTION_CHARS,
    )
    if not clean_question:
        return CourtHandlerResult(False, "question_required", "奏对问题不能为空。")
    recent = _recent_prompt_turns(court_runtime, conversation_id)
    snapshot = PlayerSessionSnapshot.capture(session)
    try:
        official_briefing = build_official_briefing(
            session.world,
            office_id,
            view_mode=session.view_mode,
        )
        mode = str(office["dialogue_mode"])
        if mode == "specialized_advisor":
            advisor_id = SPECIALIZED_ADVISOR_BY_OFFICE[office_id]
            context = build_advisor_context(
                deepcopy(session.debug),
                deepcopy(session.observed),
                advisor_id,
            )
            context["recent_conversation"] = recent
            context["official_briefing"] = deepcopy(official_briefing)
            response = ask_advisor(
                llm_runtime.client,
                advisor_id=advisor_id,
                context=context,
                question=clean_question,
                temperature=min(float(llm_runtime.config.temperature), 0.4),
                max_tokens=min(int(llm_runtime.config.max_output_tokens), 1_200),
            )
            answer, response_error = response.answer, response.error
        elif mode == "local_official":
            spec = OFFICE_SPECS[office_id]
            context = build_local_official_context(
                deepcopy(session.debug),
                deepcopy(session.observed),
                holder_id,
                spec.region_scope[0] if spec.region_scope else None,
            )
            context["own_memory"] = _memory_briefing(
                session,
                character_id=holder_id,
                office_id=office_id,
            )
            context["recent_conversation"] = recent
            context["official_briefing"] = deepcopy(official_briefing)
            response = ask_local_official(
                llm_runtime.client,
                context=context,
                question=clean_question,
                temperature=min(float(llm_runtime.config.temperature), 0.4),
                max_tokens=min(int(llm_runtime.config.max_output_tokens), 1_200),
            )
            answer, response_error = response.answer, response.error
        elif mode == "generic_official":
            context = build_generic_official_context(
                session,
                office=office,
                recent_conversation=recent,
            )
            context["official_briefing"] = deepcopy(official_briefing)
            answer, response_error = _ask_generic_official(
                llm_runtime,
                office=office,
                context=context,
                question=clean_question,
            )
        else:  # guarded by projection
            return CourtHandlerResult(False, "official_unavailable", "该官职当前不可奏对。")
    except Exception:
        if snapshot.changed(session):
            snapshot.restore(session)
            return CourtHandlerResult(
                False,
                "read_only_violation",
                "奏对未通过只读检查，游戏状态已恢复。",
            )
        return CourtHandlerResult(False, "llm_provider_error", "官员奏对暂时不可用。")

    if snapshot.changed(session):
        snapshot.restore(session)
        return CourtHandlerResult(
            False,
            "read_only_violation",
            "奏对未通过只读检查，游戏状态已恢复。",
        )
    if response_error:
        return CourtHandlerResult(False, "llm_provider_error", "官员奏对暂时不可用。")
    clean_answer = sanitize_court_text(
        answer,
        llm_runtime=llm_runtime,
        limit=MAX_COURT_ANSWER_CHARS,
    )
    if not clean_answer:
        return CourtHandlerResult(False, "llm_protocol_error", "官员未返回可显示的奏对。")

    month = int(session.world.get("month", 0) or 0)
    player_turn = {
        "turn_id": f"court-turn-{court_runtime.next_turn_number:06d}",
        "speaker": "player",
        "office_id": office_id,
        "character_id": holder_id,
        "display_name": "皇帝",
        "text": clean_question,
        "month": month,
    }
    official_turn = {
        "turn_id": f"court-turn-{court_runtime.next_turn_number + 1:06d}",
        "speaker": "official",
        "office_id": office_id,
        "character_id": holder_id,
        "display_name": holder_name,
        "text": clean_answer,
        "month": month,
    }
    turns = court_runtime.conversations.setdefault(conversation_id, [])
    turns.extend((player_turn, official_turn))
    if len(turns) > court_runtime.thread_turn_limit:
        del turns[: len(turns) - court_runtime.thread_turn_limit]
    court_runtime.next_turn_number += 2
    court_runtime.selected_office_id = office_id
    return CourtHandlerResult(True, None, f"{holder_name}已奏对。")


__all__ = [
    "CourtHandlerResult",
    "CourtNonceRecord",
    "DEFAULT_COURT_NONCE_LIMIT",
    "DEFAULT_TICKET_HISTORY_LIMIT",
    "MAX_COURT_ANSWER_CHARS",
    "MAX_COURT_MESSAGE_CHARS",
    "MAX_COURT_QUESTION_CHARS",
    "PLAYER_COURT_EVENT_RESULT_SCHEMA",
    "PLAYER_COURT_EVENT_RESULT_SCHEMA_V2",
    "PLAYER_COURT_EVENT_SCHEMA",
    "PLAYER_COURT_EVENT_SCHEMA_V2",
    "PlayerCourtRuntimeSession",
    "SPECIALIZED_ADVISOR_BY_OFFICE",
    "TERMINAL_COURT_TICKET_STATUSES",
    "ask_court_official",
    "build_generic_official_context",
    "create_player_court_runtime_session",
    "sanitize_court_text",
]
