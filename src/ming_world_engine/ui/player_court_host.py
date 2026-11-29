"""Strict host dispatcher for the independent Player Court contract."""

from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
from dataclasses import fields
import hashlib
import json
from typing import Any

from ming_world_engine.court._session_snapshot import PlayerSessionSnapshot
from ming_world_engine.court.application import queue_structured_actions_atomically
from ming_world_engine.court.personnel import queue_personnel_command_atomically
from ming_world_engine.court.projection import (
    build_player_court_state_v1,
    build_player_court_state_v2,
)
from ming_world_engine.court.runtime import (
    MAX_COURT_MESSAGE_CHARS,
    MAX_COURT_QUESTION_CHARS,
    PLAYER_COURT_EVENT_RESULT_SCHEMA,
    PLAYER_COURT_EVENT_RESULT_SCHEMA_V2,
    PLAYER_COURT_EVENT_SCHEMA,
    PLAYER_COURT_EVENT_SCHEMA_V2,
    TERMINAL_COURT_TICKET_STATUSES,
    PlayerCourtRuntimeSession,
    ask_court_official,
    sanitize_court_text,
)
from ming_world_engine.court.ticketing import (
    CourtTicketSession,
    public_court_ticket,
    request_court_ticket,
    validate_court_ticket_proposal,
)
from ming_world_engine.domain.offices import OFFICE_SPECS
from ming_world_engine.player.llm_runtime import PlayerLLMRuntimeSession
from ming_world_engine.player.session import PlayerSession


PLAYER_COURT_EVENT_KINDS = frozenset(
    {
        "court_ask_official",
        "court_request_ticket",
        "court_queue_proposal",
        "court_reject_ticket",
        "court_shelve_ticket",
        "court_clear_conversation",
    }
)
PLAYER_COURT_EVENT_KINDS_V2 = PLAYER_COURT_EVENT_KINDS | frozenset(
    {
        "court_redraft_ticket",
        "court_select_office",
        "court_queue_appointment",
        "court_queue_dismissal",
        "court_queue_recall",
    }
)

_PAYLOAD_FIELDS: dict[str, tuple[frozenset[str], frozenset[str]]] = {
    "court_ask_official": (
        frozenset({"office_id", "question"}),
        frozenset({"office_id", "question"}),
    ),
    "court_request_ticket": (frozenset(), frozenset({"question"})),
    "court_redraft_ticket": (
        frozenset({"ticket_id"}),
        frozenset({"ticket_id", "question"}),
    ),
    "court_select_office": (
        frozenset({"office_id"}),
        frozenset({"office_id"}),
    ),
    "court_queue_appointment": (
        frozenset({"office_id", "character_id"}),
        frozenset({"office_id", "character_id"}),
    ),
    "court_queue_dismissal": (
        frozenset({"office_id"}),
        frozenset({"office_id"}),
    ),
    "court_queue_recall": (
        frozenset({"character_id"}),
        frozenset({"character_id"}),
    ),
    "court_queue_proposal": (
        frozenset({"ticket_id", "proposal_index"}),
        frozenset({"ticket_id", "proposal_index"}),
    ),
    "court_reject_ticket": (
        frozenset({"ticket_id"}),
        frozenset({"ticket_id"}),
    ),
    "court_shelve_ticket": (
        frozenset({"ticket_id"}),
        frozenset({"ticket_id"}),
    ),
    "court_clear_conversation": (
        frozenset({"conversation_id"}),
        frozenset({"conversation_id"}),
    ),
}


class CourtEventValidationError(ValueError):
    pass


def _clean_string(value: Any, *, allow_empty: bool, limit: int) -> str:
    if not isinstance(value, str):
        raise CourtEventValidationError("invalid Court event")
    clean = value.strip()
    if (
        (not allow_empty and not clean)
        or len(clean) > limit
        or any(ord(char) < 32 for char in clean)
    ):
        raise CourtEventValidationError("invalid Court event")
    return clean


def _declared_contract_version(event: Any) -> int:
    if not isinstance(event, Mapping):
        return 1
    schema = event.get("schema")
    return 2 if isinstance(schema, Mapping) and dict(schema) == PLAYER_COURT_EVENT_SCHEMA_V2 else 1


def _validate_event(event: Any) -> tuple[int, str, str, int, dict[str, Any]]:
    if not isinstance(event, Mapping) or any(not isinstance(key, str) for key in event):
        raise CourtEventValidationError("invalid Court event")
    if set(event) != {"schema", "event", "nonce", "expected_player_revision", "payload"}:
        raise CourtEventValidationError("invalid Court event")
    schema = event["schema"]
    if not isinstance(schema, Mapping):
        raise CourtEventValidationError("invalid Court event")
    normalized_schema = dict(schema)
    if normalized_schema == PLAYER_COURT_EVENT_SCHEMA:
        contract_version = 1
        allowed_kinds = PLAYER_COURT_EVENT_KINDS
    elif normalized_schema == PLAYER_COURT_EVENT_SCHEMA_V2:
        contract_version = 2
        allowed_kinds = PLAYER_COURT_EVENT_KINDS_V2
    else:
        raise CourtEventValidationError("invalid Court event")
    kind = event["event"]
    if not isinstance(kind, str) or kind not in allowed_kinds:
        raise CourtEventValidationError("invalid Court event")
    nonce = _clean_string(event["nonce"], allow_empty=False, limit=128)
    expected_revision = event["expected_player_revision"]
    if (
        isinstance(expected_revision, bool)
        or not isinstance(expected_revision, int)
        or expected_revision < 0
    ):
        raise CourtEventValidationError("invalid Court event")
    payload = event["payload"]
    if not isinstance(payload, Mapping) or any(not isinstance(key, str) for key in payload):
        raise CourtEventValidationError("invalid Court event")
    required, allowed = _PAYLOAD_FIELDS[kind]
    if set(payload).difference(allowed) or required.difference(payload):
        raise CourtEventValidationError("invalid Court event")
    normalized = dict(payload)
    for name in ("office_id", "ticket_id", "character_id"):
        if name in normalized:
            normalized[name] = _clean_string(
                normalized[name],
                allow_empty=False,
                limit=160,
            )
    if "conversation_id" in normalized:
        normalized["conversation_id"] = _clean_string(
            normalized["conversation_id"],
            allow_empty=False,
            limit=321,
        )
    if "question" in normalized:
        normalized["question"] = _clean_string(
            normalized["question"],
            allow_empty=kind in {"court_request_ticket", "court_redraft_ticket"},
            limit=MAX_COURT_QUESTION_CHARS,
        )
    if "proposal_index" in normalized and (
        isinstance(normalized["proposal_index"], bool)
        or not isinstance(normalized["proposal_index"], int)
        or normalized["proposal_index"] < 0
        or normalized["proposal_index"] > 2
    ):
        raise CourtEventValidationError("invalid Court event")
    return contract_version, kind, nonce, expected_revision, normalized


def _fingerprint(event: Mapping[str, Any]) -> str:
    payload = {
        "schema": event["schema"],
        "event": event["event"],
        "expected_player_revision": event["expected_player_revision"],
        "payload": event["payload"],
    }
    return hashlib.sha256(
        json.dumps(
            payload,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    ).hexdigest()


def _state(
    session: PlayerSession,
    court_runtime: PlayerCourtRuntimeSession,
    *,
    contract_version: int,
) -> dict[str, Any]:
    ticket = (
        public_court_ticket(session, court_runtime.ticket_private)
        if isinstance(court_runtime.ticket_private, CourtTicketSession)
        else court_runtime.ticket_public
    )
    common = {
        "selected_office_id": court_runtime.selected_office_id,
        "conversations": court_runtime.conversation_rows(),
        "ticket": ticket,
        "feedback": court_runtime.feedback,
    }
    if contract_version == 2:
        return build_player_court_state_v2(
            session,
            ticket_history=court_runtime.ticket_history_rows(),
            **common,
        )
    return build_player_court_state_v1(session, **common)


def _result(
    session: PlayerSession,
    court_runtime: PlayerCourtRuntimeSession,
    llm_runtime: PlayerLLMRuntimeSession,
    *,
    contract_version: int,
    accepted: bool,
    duplicate: bool,
    revision_before: int,
    error_code: str | None,
    message: str,
) -> dict[str, Any]:
    return {
        "schema": dict(
            PLAYER_COURT_EVENT_RESULT_SCHEMA_V2
            if contract_version == 2
            else PLAYER_COURT_EVENT_RESULT_SCHEMA
        ),
        "accepted": bool(accepted),
        "duplicate": bool(duplicate),
        "player_revision_before": revision_before,
        "player_revision_after": session.revision,
        "error_code": error_code,
        "message": sanitize_court_text(
            message,
            llm_runtime=llm_runtime,
            limit=MAX_COURT_MESSAGE_CHARS,
        ),
        "state": _state(
            session,
            court_runtime,
            contract_version=contract_version,
        ),
    }


def _clear_conversation(
    court_runtime: PlayerCourtRuntimeSession,
    conversation_id: str,
) -> tuple[bool, str | None, str]:
    if conversation_id not in court_runtime.conversations:
        return False, "unknown_conversation", "未找到该奏对线程。"
    del court_runtime.conversations[conversation_id]
    return True, None, "奏对线程已清除；人物与官署记忆未改变。"


def _select_office(
    court_runtime: PlayerCourtRuntimeSession,
    office_id: str,
) -> tuple[bool, str | None, str]:
    if office_id not in OFFICE_SPECS:
        return False, "unknown_office", "未找到该官职。"
    court_runtime.selected_office_id = office_id
    return True, None, f"已选择{office_id}。"


def _queue_personnel(
    session: PlayerSession,
    court_runtime: PlayerCourtRuntimeSession,
    *,
    kind: str,
    payload: Mapping[str, Any],
) -> tuple[bool, str | None, str]:
    action_id = {
        "court_queue_appointment": "appoint_office",
        "court_queue_dismissal": "dismiss_office",
        "court_queue_recall": "recall_person",
    }[kind]
    office_id = str(payload["office_id"]) if "office_id" in payload else None
    character_id = (
        str(payload["character_id"])
        if "character_id" in payload
        else None
    )
    queued = queue_personnel_command_atomically(
        session,
        action_id=action_id,
        office_id=office_id,
        character_id=character_id,
    )
    if not queued.accepted:
        return False, queued.error_code or "personnel_queue_failed", queued.message
    if office_id is not None:
        court_runtime.selected_office_id = office_id
    return True, None, queued.message


def _request_ticket(
    session: PlayerSession,
    court_runtime: PlayerCourtRuntimeSession,
    llm_runtime: PlayerLLMRuntimeSession,
    question: str,
    *,
    contract_version: int,
    current_ticket_id: str | None = None,
) -> tuple[bool, str | None, str]:
    current = court_runtime.ticket_private
    current_public: dict[str, Any] | None = None
    if contract_version == 2:
        if current_ticket_id is not None and (
            not isinstance(current, CourtTicketSession)
            or current.ticket_id != current_ticket_id
        ):
            return False, "unknown_ticket", "该票拟不属于当前 Court session。"
        if isinstance(current, CourtTicketSession):
            current_public = public_court_ticket(session, current)
            current_status = str(current_public.get("status", ""))
            if current_status == "drafted":
                return (
                    False,
                    "ticket_still_drafted",
                    "当前票拟尚未朱批、驳回或搁置，不能被静默覆盖。",
                )
            if current_status not in TERMINAL_COURT_TICKET_STATUSES:
                return False, "ticket_not_terminal", "当前票拟尚不能重新拟票。"
        elif current_ticket_id is not None:
            return False, "unknown_ticket", "该票拟不属于当前 Court session。"

    ticket_id = f"court-ticket-{court_runtime.next_ticket_number:06d}"
    ticket, error_code, message = request_court_ticket(
        session,
        llm_runtime,
        ticket_id=ticket_id,
        question=question,
    )
    if ticket is None:
        return False, error_code or "ticket_draft_failed", message
    if contract_version == 2 and isinstance(current, CourtTicketSession):
        if current_public is None:  # pragma: no cover - guarded above
            raise AssertionError("terminal ticket projection is required")
        court_runtime.archive_terminal_ticket(
            ticket_id=current.ticket_id,
            status=str(current_public["status"]),
            created_month=current.created_month,
            title=str(current_public.get("title", "")),
            selected_proposal_index=current.selected_proposal_index,
            closed_month=int(session.world.get("month", 0) or 0),
            replacement_ticket_id=ticket.ticket_id,
            llm_runtime=llm_runtime,
        )
    court_runtime.ticket_private = ticket
    court_runtime.ticket_public = public_court_ticket(session, ticket)
    court_runtime.next_ticket_number += 1
    court_runtime.selected_office_id = "内阁首辅"
    return True, None, message


def _set_ticket_status(
    court_runtime: PlayerCourtRuntimeSession,
    *,
    ticket_id: str,
    status: str,
) -> tuple[bool, str | None, str]:
    ticket = court_runtime.ticket_private
    if not isinstance(ticket, CourtTicketSession) or ticket.ticket_id != ticket_id:
        return False, "unknown_ticket", "该票拟不属于当前 Court session。"
    if ticket.status != "drafted":
        return False, "ticket_not_drafted", "该票拟已结束，不能再次处置。"
    ticket.status = status
    ticket.selected_proposal_index = None
    ticket.public["status"] = status
    ticket.public["selected_proposal_index"] = None
    label = "驳回" if status == "rejected" else "搁置"
    return True, None, f"本票拟已{label}；Player 队列与 revision 未改变。"


def _queue_ticket_proposal(
    session: PlayerSession,
    court_runtime: PlayerCourtRuntimeSession,
    *,
    ticket_id: str,
    proposal_index: int,
) -> tuple[bool, str | None, str]:
    ticket = court_runtime.ticket_private
    if not isinstance(ticket, CourtTicketSession) or ticket.ticket_id != ticket_id:
        return False, "unknown_ticket", "该票拟不属于当前 Court session。"
    if ticket.status != "drafted":
        return False, "ticket_not_drafted", "该票拟已结束，不能加入队列。"
    if (
        ticket.created_month != int(session.world.get("month", 0) or 0)
        or ticket.created_player_revision != session.revision
    ):
        ticket.status = "stale"
        ticket.public["status"] = "stale"
        return False, "stale_ticket", "票拟所据月份或 Player revision 已过期，请重新拟票。"

    player_before = PlayerSessionSnapshot.capture(session)
    try:
        validation = validate_court_ticket_proposal(session, ticket, proposal_index)
    except Exception:
        changed = player_before.changed(session)
        if changed:
            player_before.restore(session)
        return (
            False,
            "read_only_violation" if changed else "proposal_validation_failed",
            (
                "票拟复核改变了游戏状态，已完整恢复。"
                if changed
                else "所选方案未通过当前确定性校验。"
            ),
        )
    if player_before.changed(session):
        player_before.restore(session)
        return False, "read_only_violation", "票拟复核改变了游戏状态，已完整恢复。"
    if not validation.ok:
        return False, "proposal_validation_failed", "所选方案未通过当前确定性校验。"
    status_before = ticket.status
    selected_before = ticket.selected_proposal_index
    public_before = deepcopy(ticket.public)
    try:
        queued = queue_structured_actions_atomically(
            session,
            validation.structured_payloads,
            source="court_ticket",
        )
        if not queued.accepted:
            if player_before.changed(session):
                player_before.restore(session)
                return False, "read_only_violation", "票拟入列失败，游戏状态已完整恢复。"
            return False, queued.error_code or "atomic_queue_failed", queued.message
        ticket.status = "queued"
        ticket.selected_proposal_index = proposal_index
        ticket.public["status"] = "queued"
        ticket.public["selected_proposal_index"] = proposal_index
    except Exception:
        player_before.restore(session)
        ticket.status = status_before
        ticket.selected_proposal_index = selected_before
        ticket.public = public_before
        return False, "atomic_queue_failed", "票拟入列失败，游戏状态未改变。"
    return True, None, queued.message


_QUEUE_COMMIT_FIELDS = frozenset(
    {"pending_orders", "revision", "next_queue_number"}
)

_QUEUE_COMMIT_EVENT_KINDS = frozenset(
    {
        "court_queue_proposal",
        "court_queue_appointment",
        "court_queue_dismissal",
        "court_queue_recall",
    }
)


def _queue_commit_matches(
    snapshot: PlayerSessionSnapshot,
    session: PlayerSession,
) -> bool:
    """Accept only the exact Player mutations of one atomic Court queue commit."""

    if snapshot.changed_except(session, allowed_fields=_QUEUE_COMMIT_FIELDS):
        return False
    before_queue = snapshot.other_values["pending_orders"]
    current_queue = session.pending_orders
    if (
        current_queue is not snapshot.other_refs["pending_orders"]
        or not isinstance(before_queue, list)
        or current_queue[: len(before_queue)] != before_queue
    ):
        return False
    added = current_queue[len(before_queue) :]
    if not 1 <= len(added) <= 3:
        return False
    before_revision = snapshot.other_values["revision"]
    before_next = snapshot.other_values["next_queue_number"]
    if (
        session.revision != before_revision + 1
        or session.next_queue_number != before_next + len(added)
    ):
        return False
    expected_ids = [
        f"q-{before_next + offset:04d}" for offset in range(len(added))
    ]
    return [row.get("queue_id") for row in added] == expected_ids


def _court_runtime_values(
    court_runtime: PlayerCourtRuntimeSession,
) -> dict[str, Any]:
    return {
        item.name: deepcopy(getattr(court_runtime, item.name))
        for item in fields(court_runtime)
    }


def _restore_court_runtime(
    court_runtime: PlayerCourtRuntimeSession,
    values: Mapping[str, Any],
) -> None:
    for name, value in values.items():
        current = getattr(court_runtime, name)
        detached = deepcopy(value)
        if isinstance(current, list) and isinstance(detached, list):
            current[:] = detached
        elif isinstance(current, dict) and isinstance(detached, dict):
            current.clear()
            current.update(detached)
        else:
            setattr(court_runtime, name, detached)


def _dispatch(
    session: PlayerSession,
    court_runtime: PlayerCourtRuntimeSession,
    llm_runtime: PlayerLLMRuntimeSession,
    kind: str,
    payload: Mapping[str, Any],
    *,
    contract_version: int,
) -> tuple[bool, str | None, str]:
    if kind == "court_ask_official":
        result = ask_court_official(
            session,
            court_runtime,
            llm_runtime,
            office_id=str(payload["office_id"]),
            question=str(payload["question"]),
        )
        return result.accepted, result.error_code, result.message
    if kind == "court_clear_conversation":
        return _clear_conversation(court_runtime, str(payload["conversation_id"]))
    if kind == "court_select_office":
        return _select_office(court_runtime, str(payload["office_id"]))
    if kind == "court_request_ticket":
        return _request_ticket(
            session,
            court_runtime,
            llm_runtime,
            str(payload.get("question", "")),
            contract_version=contract_version,
        )
    if kind == "court_redraft_ticket":
        return _request_ticket(
            session,
            court_runtime,
            llm_runtime,
            str(payload.get("question", "")),
            contract_version=contract_version,
            current_ticket_id=str(payload["ticket_id"]),
        )
    if kind == "court_reject_ticket":
        return _set_ticket_status(
            court_runtime,
            ticket_id=str(payload["ticket_id"]),
            status="rejected",
        )
    if kind == "court_shelve_ticket":
        return _set_ticket_status(
            court_runtime,
            ticket_id=str(payload["ticket_id"]),
            status="shelved",
        )
    if kind == "court_queue_proposal":
        return _queue_ticket_proposal(
            session,
            court_runtime,
            ticket_id=str(payload["ticket_id"]),
            proposal_index=int(payload["proposal_index"]),
        )
    if kind in {
        "court_queue_appointment",
        "court_queue_dismissal",
        "court_queue_recall",
    }:
        return _queue_personnel(
            session,
            court_runtime,
            kind=kind,
            payload=payload,
        )
    raise AssertionError(kind)


def dispatch_player_court_event(
    session: PlayerSession,
    court_runtime: PlayerCourtRuntimeSession,
    llm_runtime: PlayerLLMRuntimeSession,
    event: Any,
) -> dict[str, Any]:
    """Dispatch one strict Court event with a private replay ledger."""

    revision_before = session.revision
    contract_version = _declared_contract_version(event)
    try:
        contract_version, kind, nonce, expected_revision, payload = _validate_event(event)
    except CourtEventValidationError:
        return _result(
            session,
            court_runtime,
            llm_runtime,
            contract_version=contract_version,
            accepted=False,
            duplicate=False,
            revision_before=revision_before,
            error_code="invalid_court_event",
            message="Court event 的 schema、字段或类型无效。",
        )

    fingerprint = _fingerprint(event)
    previous = court_runtime.processed_nonces.get(nonce)
    if previous is not None:
        if previous.fingerprint != fingerprint:
            return _result(
                session,
                court_runtime,
                llm_runtime,
                contract_version=contract_version,
                accepted=False,
                duplicate=False,
                revision_before=revision_before,
                error_code="nonce_conflict",
                message="该 nonce 已用于另一 Court event。",
            )
        return _result(
            session,
            court_runtime,
            llm_runtime,
            contract_version=contract_version,
            accepted=False,
            duplicate=True,
            revision_before=revision_before,
            error_code=previous.error_code,
            message="重复 Court event 已安全忽略。",
        )

    player_snapshot = PlayerSessionSnapshot.capture(session)
    court_values = _court_runtime_values(court_runtime)
    if expected_revision != session.revision:
        accepted, error_code, message = (
            False,
            "stale_player_revision",
            f"Court event revision {expected_revision} 已过期；当前为 {session.revision}。",
        )
    else:
        dispatch_raised = False
        try:
            accepted, error_code, message = _dispatch(
                session,
                court_runtime,
                llm_runtime,
                kind,
                payload,
                contract_version=contract_version,
            )
        except Exception:
            dispatch_raised = True
            accepted, error_code, message = (
                False,
                "court_host_error",
                "Court Host 处理异常，游戏状态未改变。",
            )

        if dispatch_raised:
            player_snapshot.restore(session)
            _restore_court_runtime(court_runtime, court_values)

    unexpected_player_change = (
        (
            accepted
            and kind in _QUEUE_COMMIT_EVENT_KINDS
            and not _queue_commit_matches(player_snapshot, session)
        )
        or (
            not (accepted and kind in _QUEUE_COMMIT_EVENT_KINDS)
            and player_snapshot.changed(session)
        )
    )
    if unexpected_player_change:
        player_snapshot.restore(session)
        _restore_court_runtime(court_runtime, court_values)
        accepted, error_code, message = (
            False,
            "read_only_violation",
            "Court event 未通过事务检查，游戏与 Court 状态已恢复。",
        )
    try:
        court_runtime.feedback = {
            "kind": "notice" if accepted else "error",
            "code": kind if accepted else str(error_code or "court_rejected"),
            "message": sanitize_court_text(
                message,
                llm_runtime=llm_runtime,
                limit=MAX_COURT_MESSAGE_CHARS,
            ),
        }
        court_runtime.remember_nonce(
            nonce,
            fingerprint=fingerprint,
            accepted=accepted,
            error_code=error_code,
            message=message,
            llm_runtime=llm_runtime,
        )
        return _result(
            session,
            court_runtime,
            llm_runtime,
            contract_version=contract_version,
            accepted=accepted,
            duplicate=False,
            revision_before=revision_before,
            error_code=error_code,
            message=message,
        )
    except Exception:
        player_snapshot.restore(session)
        _restore_court_runtime(court_runtime, court_values)
        return _result(
            session,
            court_runtime,
            llm_runtime,
            contract_version=contract_version,
            accepted=False,
            duplicate=False,
            revision_before=revision_before,
            error_code="court_transaction_failed",
            message="Court transaction 收尾失败，游戏与 Court 状态已完整恢复。",
        )


__all__ = [
    "PLAYER_COURT_EVENT_KINDS",
    "PLAYER_COURT_EVENT_KINDS_V2",
    "dispatch_player_court_event",
]
