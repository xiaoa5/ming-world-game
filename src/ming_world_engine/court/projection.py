"""Public, JSON-safe projection for the standalone Player Court contract.

The projector reads only the snapshots already cached on ``PlayerSession``.
It never refreshes observation, mutates personnel state, or serializes raw
world/debug/memory/provider objects.  Every returned object is assembled from
an explicit allowlist.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import math
import re
from typing import Any

from ming_world_engine.agents.dialogue_memory import office_id_for_advisor
from ming_world_engine.agents.local_officials import build_local_official_context
from ming_world_engine.domain.offices import OFFICE_ORDER, OFFICE_SPECS, office_kind_label
from ming_world_engine.player.llm_runtime import sanitize_public_text
from ming_world_engine.player.session import PlayerSession

from .knowledge import build_official_briefing
from .personnel import build_player_court_personnel_v2
from .runtime import TERMINAL_COURT_TICKET_STATUSES


PLAYER_COURT_STATE_SCHEMA = {"name": "mwe.player_court_state", "version": 1}
PLAYER_COURT_STATE_SCHEMA_V2 = {"name": "mwe.player_court_state", "version": 2}
COMPETENCE_KEYS: tuple[str, ...] = (
    "military",
    "administration",
    "fiscal",
    "logistics",
)
MAX_PUBLIC_CONVERSATION_TURNS = 12
MAX_PUBLIC_TICKET_HISTORY = 8

SPECIALIZED_OFFICE_TO_ADVISOR: dict[str, str] = {
    office_id_for_advisor(advisor_id) or "": advisor_id
    for advisor_id in ("neige", "hubu", "bingbu", "silijian")
}
SPECIALIZED_OFFICE_TO_ADVISOR.pop("", None)

_OFFICE_INDEX = {office_id: index for index, office_id in enumerate(OFFICE_ORDER)}
_URL_RE = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE)
_EMAIL_RE = re.compile(
    r"(?i)(?<![\w.+-])[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}(?![\w.-])"
)
_BLIND_ALIAS_RE = re.compile(
    r"(?<![A-Za-z0-9_])(?:OFF|[RPAOW])\d{2,}(?![A-Za-z0-9_])"
)


def conversation_id_for(office_id: str, character_id: str) -> str:
    """Return the stable office-and-incumbent conversation identity."""

    if not isinstance(office_id, str) or not office_id.strip():
        raise ValueError("office_id must be a non-empty string")
    if not isinstance(character_id, str) or not character_id.strip():
        raise ValueError("character_id must be a non-empty string")
    return f"{office_id.strip()}::{character_id.strip()}"


def _split_conversation_id(value: str) -> tuple[str, str] | None:
    if not isinstance(value, str) or "::" not in value:
        return None
    office_id, character_id = value.split("::", 1)
    if not office_id or not character_id:
        return None
    return office_id, character_id


def _public_text(value: Any, *, limit: int) -> str:
    """Bound provider/user prose and hide every URL from the Court surface."""

    text = sanitize_public_text(value, limit=limit)
    text = _URL_RE.sub("[地址已隐藏]", text)
    text = _EMAIL_RE.sub("[邮箱已隐藏]", text)
    return _BLIND_ALIAS_RE.sub("[代称已隐藏]", text)


def _public_id(value: Any, *, limit: int = 160) -> str:
    if not isinstance(value, str):
        return ""
    clean = "".join(char for char in value.strip() if ord(char) >= 32)
    return clean[:limit]


def _finite_number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _integer(value: Any, *, default: int = 0) -> int:
    if isinstance(value, bool):
        return default
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return default


def _holder_projection(
    character_id: str,
    character: Mapping[str, Any],
    *,
    office_id: str,
    fog: bool,
) -> dict[str, Any]:
    competence = character.get("competence", {})
    if not isinstance(competence, Mapping):
        competence = {}
    if fog:
        loyalty = None
        ability = None
        public_competence = {key: None for key in COMPETENCE_KEYS}
        tags: list[str] = []
    else:
        loyalty = _finite_number(character.get("loyalty"))
        ability = _finite_number(character.get("ability"))
        public_competence = {
            key: _finite_number(competence.get(key)) for key in COMPETENCE_KEYS
        }
        raw_tags = character.get("tags", ())
        if not isinstance(raw_tags, (list, tuple, set, frozenset)):
            raw_tags = ()
        tags = sorted({_public_id(item, limit=80) for item in raw_tags if _public_id(item, limit=80)})
    return {
        "character_id": character_id,
        "name": _public_text(character.get("name", character_id), limit=120),
        "status": _public_id(character.get("status", "unknown"), limit=40) or "unknown",
        "faction": _public_id(character.get("faction", "unknown"), limit=80) or "unknown",
        "location": _public_text(character.get("location", ""), limit=160),
        "office_label": office_id,
        "loyalty": loyalty,
        "ability": ability,
        "competence": public_competence,
        "tags": tags,
    }


def _local_dialogue_capability(
    session: PlayerSession,
    *,
    office_id: str,
    character_id: str,
) -> tuple[bool, str]:
    spec = OFFICE_SPECS[office_id]
    region_id = spec.region_scope[0] if spec.region_scope else None
    try:
        context = build_local_official_context(
            session.debug,
            session.observed,
            character_id,
            region_id,
        )
    except Exception:
        return False, "地方奏报上下文不可用。"
    region = context.get("region", {})
    if not isinstance(region, Mapping):
        return False, "地方奏报上下文不可用。"
    limitations = region.get("limitations", ())
    if not isinstance(limitations, (list, tuple)):
        limitations = ()
    reason = "；".join(
        _public_text(item, limit=180) for item in limitations if _public_text(item, limit=180)
    )
    # An occupied official is not a current truth oracle, but the existing
    # filtered context is explicitly safe for a stale/delayed奏报. Keep the
    # dialogue open so the model can state that limitation instead of silently
    # fabricating current facts. Other limited states remain unavailable.
    if region.get("report_status") == "occupied_stale":
        return True, reason or "本地已失控，只能据旧闻奏报。"
    return bool(region.get("can_serve_as_reporter")), reason


def project_court_offices(session: PlayerSession) -> list[dict[str, Any]]:
    """Project all registered offices in exact ``OFFICE_ORDER`` order."""

    debug = session.debug if isinstance(session.debug, Mapping) else {}
    raw_seats = debug.get("seats", ())
    seat_by_office = {
        str(row.get("office_id")): row
        for row in raw_seats
        if isinstance(row, Mapping) and row.get("office_id") in OFFICE_SPECS
    } if isinstance(raw_seats, (list, tuple)) else {}
    raw_characters = debug.get("characters", {})
    characters = raw_characters if isinstance(raw_characters, Mapping) else {}
    fog = getattr(session, "view_mode", "player_truth") == "player_fog"

    offices: list[dict[str, Any]] = []
    for office_id in OFFICE_ORDER:
        spec = OFFICE_SPECS[office_id]
        seat = seat_by_office.get(office_id, {})
        raw_person_id = seat.get("person_id") if isinstance(seat, Mapping) else None
        character_id = _public_id(raw_person_id, limit=160)
        vacant = not bool(character_id)
        raw_character = characters.get(character_id) if character_id else None
        character = raw_character if isinstance(raw_character, Mapping) else None

        holder: dict[str, Any] | None = None
        dialogue_mode = "unavailable"
        can_dialogue = False
        unavailable_reason = ""

        if vacant:
            unavailable_reason = "官职空缺。"
        elif character is None:
            unavailable_reason = "在任者资料缺失。"
        else:
            faction = str(character.get("faction", ""))
            status = str(character.get("status", ""))
            # A non-Ming value in a Ming institutional seat is unsafe input. In
            # fog mode, do not reveal even its person card.
            if not (fog and faction != "ming"):
                holder = _holder_projection(
                    character_id,
                    character,
                    office_id=office_id,
                    fog=fog,
                )
            if faction != "ming":
                unavailable_reason = "在任者不属于可安全开放的大明官员。"
            elif status != "active":
                unavailable_reason = f"在任者当前状态为{_public_text(status or 'unknown', limit=40)}。"
            elif office_id in SPECIALIZED_OFFICE_TO_ADVISOR:
                dialogue_mode = "specialized_advisor"
                can_dialogue = True
            elif spec.kind == "local":
                dialogue_mode = "local_official"
                can_dialogue, unavailable_reason = _local_dialogue_capability(
                    session,
                    office_id=office_id,
                    character_id=character_id,
                )
                if not can_dialogue and not unavailable_reason:
                    unavailable_reason = "该地方官当前不能提供有效奏报。"
            else:
                dialogue_mode = "generic_official"
                can_dialogue = True

        offices.append(
            {
                "office_id": office_id,
                "kind": spec.kind,
                "kind_label": office_kind_label(spec.kind),
                "description": _public_text(spec.description, limit=240),
                "region_scope": list(spec.region_scope),
                "army_id": spec.army_id,
                "vacant": vacant,
                "holder": holder,
                "dialogue_mode": dialogue_mode,
                "can_dialogue": can_dialogue,
                "can_request_ticket": bool(can_dialogue and office_id == "内阁首辅"),
                "unavailable_reason": unavailable_reason,
            }
        )
    return offices


def _turn_projection(
    raw: Mapping[str, Any],
    *,
    office_id: str,
    character_id: str,
    ordinal: int,
) -> dict[str, Any] | None:
    speaker = _public_id(raw.get("speaker"), limit=16)
    if speaker not in {"player", "official"}:
        return None
    raw_turn_id = _public_id(raw.get("turn_id"), limit=160)
    turn_id = raw_turn_id or f"turn-{ordinal:04d}"
    return {
        "turn_id": turn_id,
        "speaker": speaker,
        "office_id": office_id,
        "character_id": character_id,
        "display_name": _public_text(raw.get("display_name", ""), limit=120),
        "text": _public_text(raw.get("text", ""), limit=600 if speaker == "player" else 2_400),
        "month": max(0, _integer(raw.get("month"), default=0)),
    }


def _conversation_rows(
    conversations: Any,
    *,
    characters: Mapping[str, Any],
    fog: bool,
) -> list[dict[str, Any]]:
    candidates: list[tuple[str, Any]] = []
    if isinstance(conversations, Mapping):
        candidates = [(str(key), value) for key, value in conversations.items()]
    elif isinstance(conversations, Sequence) and not isinstance(conversations, (str, bytes, bytearray)):
        for value in conversations:
            if isinstance(value, Mapping):
                candidates.append((str(value.get("conversation_id", "")), value))

    normalized: dict[str, dict[str, Any]] = {}
    for candidate_id, value in candidates:
        if isinstance(value, Mapping):
            conversation_id = str(value.get("conversation_id", candidate_id))
            parsed = _split_conversation_id(conversation_id)
            office_id = str(value.get("office_id", parsed[0] if parsed else ""))
            character_id = str(value.get("character_id", parsed[1] if parsed else ""))
            raw_turns = value.get("turns", ())
        else:
            conversation_id = candidate_id
            parsed = _split_conversation_id(conversation_id)
            office_id = parsed[0] if parsed else ""
            character_id = parsed[1] if parsed else ""
            raw_turns = value
        if (
            office_id not in OFFICE_SPECS
            or not character_id
            or conversation_id != conversation_id_for(office_id, character_id)
        ):
            continue
        character = characters.get(character_id)
        if not isinstance(character, Mapping):
            continue
        if fog and character.get("faction") != "ming":
            continue
        if not isinstance(raw_turns, Sequence) or isinstance(raw_turns, (str, bytes, bytearray)):
            continue
        turns: list[tuple[int, dict[str, Any]]] = []
        for ordinal, raw_turn in enumerate(raw_turns, start=1):
            if not isinstance(raw_turn, Mapping):
                continue
            turn = _turn_projection(
                raw_turn,
                office_id=office_id,
                character_id=character_id,
                ordinal=ordinal,
            )
            if turn is not None:
                turns.append((ordinal, turn))
        turns.sort(key=lambda item: (item[1]["month"], item[1]["turn_id"], item[0]))
        normalized[conversation_id] = {
            "conversation_id": conversation_id,
            "office_id": office_id,
            "character_id": character_id,
            "turns": [turn for _, turn in turns[-MAX_PUBLIC_CONVERSATION_TURNS:]],
        }
    return sorted(
        normalized.values(),
        key=lambda row: (
            _OFFICE_INDEX[row["office_id"]],
            row["character_id"],
            row["conversation_id"],
        ),
    )


def _string_list(value: Any, *, item_limit: int = 600) -> list[str]:
    if not isinstance(value, (list, tuple)):
        return []
    return [_public_text(item, limit=item_limit) for item in value if _public_text(item, limit=item_limit)]


def _structured_payload(value: Any) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        return {}
    payload: dict[str, Any] = {}
    for key in ("region", "army", "target"):
        if key in value and isinstance(value[key], str):
            payload[key] = _public_text(value[key], limit=160)
    if "amount" in value:
        raw_amount = value["amount"]
        if isinstance(raw_amount, int) and not isinstance(raw_amount, bool):
            payload["amount"] = raw_amount
        else:
            amount = _finite_number(raw_amount)
            if amount is not None:
                payload["amount"] = amount
    return payload


def _ticket_action(value: Any) -> dict[str, Any] | None:
    if not isinstance(value, Mapping):
        return None
    return {
        "action_id": _public_id(value.get("action_id"), limit=160),
        "label": _public_text(value.get("label", ""), limit=240),
        "canonical_command": _public_text(value.get("canonical_command", ""), limit=600),
        "structured_payload": _structured_payload(value.get("structured_payload")),
        "estimated_cost": _finite_number(value.get("estimated_cost")),
        "validation_status": _public_id(value.get("validation_status"), limit=80),
        "validation_message": _public_text(value.get("validation_message", ""), limit=600),
    }


def _ticket_proposal(value: Any) -> dict[str, Any] | None:
    if not isinstance(value, Mapping):
        return None
    raw_actions = value.get("actions", ())
    actions = [
        action
        for item in raw_actions
        if (action := _ticket_action(item)) is not None
    ] if isinstance(raw_actions, (list, tuple)) else []
    return {
        "proposal_index": max(0, _integer(value.get("proposal_index"), default=0)),
        "title": _public_text(value.get("title", ""), limit=240),
        "rationale": _public_text(value.get("rationale", ""), limit=1_200),
        "expected_benefit": _public_text(value.get("expected_benefit", ""), limit=800),
        "known_risk": _public_text(value.get("known_risk", ""), limit=800),
        "confidence": _public_id(value.get("confidence"), limit=40),
        "recommended": bool(value.get("recommended", False)),
        "actions": actions[:3],
        "estimated_total_cost": _finite_number(value.get("estimated_total_cost")),
        "validator_ok": bool(value.get("validator_ok", False)),
        "validator_errors": _string_list(value.get("validator_errors"), item_limit=600),
        "validator_warnings": _string_list(value.get("validator_warnings"), item_limit=600),
    }


def _ticket_projection(ticket: Any) -> dict[str, Any] | None:
    if not isinstance(ticket, Mapping):
        return None
    raw_proposals = ticket.get("proposals", ())
    proposals = [
        proposal
        for item in raw_proposals
        if (proposal := _ticket_proposal(item)) is not None
    ] if isinstance(raw_proposals, (list, tuple)) else []
    proposals.sort(key=lambda row: row["proposal_index"])
    recommended = ticket.get("recommended_index")
    recommended_index = None if recommended is None else max(0, _integer(recommended, default=0))
    selected = ticket.get("selected_proposal_index")
    selected_proposal_index = (
        None if selected is None else max(0, _integer(selected, default=0))
    )
    return {
        "ticket_id": _public_id(ticket.get("ticket_id"), limit=160),
        "status": _public_id(ticket.get("status"), limit=40),
        "created_month": max(0, _integer(ticket.get("created_month"), default=0)),
        "created_player_revision": max(
            0, _integer(ticket.get("created_player_revision"), default=0)
        ),
        "title": _public_text(ticket.get("title", ""), limit=240),
        "strategic_summary": _public_text(ticket.get("strategic_summary", ""), limit=1_200),
        "priorities": _string_list(ticket.get("priorities"), item_limit=400),
        "recommended_index": recommended_index,
        "approval_note": _public_text(ticket.get("approval_note", ""), limit=800),
        "known_tradeoffs": _public_text(ticket.get("known_tradeoffs", ""), limit=800),
        "confidence": _public_id(ticket.get("confidence"), limit=40),
        "selected_proposal_index": selected_proposal_index,
        "proposals": proposals,
    }


def _feedback_projection(feedback: Any) -> dict[str, str] | None:
    if not isinstance(feedback, Mapping):
        return None
    return {
        "kind": _public_id(feedback.get("kind"), limit=40),
        "code": _public_id(feedback.get("code"), limit=80),
        "message": _public_text(feedback.get("message", ""), limit=320),
    }


def project_court_ticket_history(history: Any) -> list[dict[str, Any]]:
    """Project at most eight terminal ticket summaries and no archived prose."""

    if not isinstance(history, Sequence) or isinstance(
        history, (str, bytes, bytearray)
    ):
        return []
    rows: list[dict[str, Any]] = []
    for value in history:
        if not isinstance(value, Mapping):
            continue
        ticket_id = _public_id(value.get("ticket_id"), limit=160)
        replacement_ticket_id = _public_id(
            value.get("replacement_ticket_id"),
            limit=160,
        )
        status = _public_id(value.get("status"), limit=40)
        selected = value.get("selected_proposal_index")
        if (
            not ticket_id
            or not replacement_ticket_id
            or status not in TERMINAL_COURT_TICKET_STATUSES
            or isinstance(selected, bool)
            or (selected is not None and not isinstance(selected, int))
            or (isinstance(selected, int) and selected < 0)
        ):
            continue
        rows.append(
            {
                "ticket_id": ticket_id,
                "status": status,
                "created_month": max(
                    0,
                    _integer(value.get("created_month"), default=0),
                ),
                "title": _public_text(value.get("title", ""), limit=240),
                "selected_proposal_index": selected,
                "closed_month": max(
                    0,
                    _integer(value.get("closed_month"), default=0),
                ),
                "replacement_ticket_id": replacement_ticket_id,
            }
        )
    return rows[-MAX_PUBLIC_TICKET_HISTORY:]


def build_player_court_state_v1(
    session: PlayerSession,
    *,
    selected_office_id: str | None = None,
    conversations: Any = None,
    ticket: Any = None,
    feedback: Any = None,
) -> dict[str, Any]:
    """Build the exact public Player Court state allowlist."""

    offices = project_court_offices(session)
    by_office = {row["office_id"]: row for row in offices}
    selected = by_office.get(selected_office_id) if selected_office_id is not None else None
    if selected is None:
        selected_capabilities = {
            "office_id": None,
            "conversation_id": None,
            "dialogue_mode": "unavailable",
            "can_dialogue": False,
            "can_request_ticket": False,
            "unavailable_reason": "未选择官职。" if selected_office_id is None else "未知官职。",
        }
    else:
        holder = selected.get("holder")
        character_id = (
            str(holder.get("character_id", ""))
            if isinstance(holder, Mapping)
            else ""
        )
        selected_capabilities = {
            "office_id": selected["office_id"],
            "conversation_id": (
                conversation_id_for(selected["office_id"], character_id)
                if character_id
                else None
            ),
            "dialogue_mode": selected["dialogue_mode"],
            "can_dialogue": selected["can_dialogue"],
            "can_request_ticket": selected["can_request_ticket"],
            "unavailable_reason": selected["unavailable_reason"],
        }

    debug = session.debug if isinstance(session.debug, Mapping) else {}
    raw_characters = debug.get("characters", {})
    characters = raw_characters if isinstance(raw_characters, Mapping) else {}
    month = max(0, _integer(debug.get("month", session.world.get("month", 0)), default=0))
    return {
        "schema": dict(PLAYER_COURT_STATE_SCHEMA),
        "player_revision": max(0, _integer(session.revision, default=0)),
        "month": month,
        "selected_capabilities": selected_capabilities,
        "offices": offices,
        "conversations": _conversation_rows(
            conversations,
            characters=characters,
            fog=getattr(session, "view_mode", "player_truth") == "player_fog",
        ),
        "ticket": _ticket_projection(ticket),
        "feedback": _feedback_projection(feedback),
    }


def build_player_court_state_v2(
    session: PlayerSession,
    *,
    selected_office_id: str | None = None,
    conversations: Any = None,
    ticket: Any = None,
    ticket_history: Any = None,
    feedback: Any = None,
) -> dict[str, Any]:
    """Build the V2 ticket-lifecycle slice while later V2 sections stay additive."""

    v1 = build_player_court_state_v1(
        session,
        selected_office_id=selected_office_id,
        conversations=conversations,
        ticket=ticket,
        feedback=feedback,
    )
    return {
        "schema": dict(PLAYER_COURT_STATE_SCHEMA_V2),
        "player_revision": v1["player_revision"],
        "month": v1["month"],
        "selected_capabilities": v1["selected_capabilities"],
        "offices": v1["offices"],
        "conversations": v1["conversations"],
        "ticket": v1["ticket"],
        "ticket_history": project_court_ticket_history(ticket_history),
        "personnel": build_player_court_personnel_v2(
            session,
            selected_office_id=selected_office_id,
        ),
        "briefing": build_official_briefing(
            session.world,
            selected_office_id,
            view_mode=session.view_mode,
        ),
        "feedback": v1["feedback"],
    }


__all__ = [
    "COMPETENCE_KEYS",
    "MAX_PUBLIC_CONVERSATION_TURNS",
    "MAX_PUBLIC_TICKET_HISTORY",
    "PLAYER_COURT_STATE_SCHEMA",
    "PLAYER_COURT_STATE_SCHEMA_V2",
    "SPECIALIZED_OFFICE_TO_ADVISOR",
    "build_player_court_state_v1",
    "build_player_court_state_v2",
    "conversation_id_for",
    "project_court_offices",
    "project_court_ticket_history",
]
