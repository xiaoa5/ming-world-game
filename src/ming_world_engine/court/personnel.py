"""Formal Court personnel projection and queue-only application seams.

Personnel actions already exist in the deterministic engine and command
parser, but they are intentionally absent from the frozen Player V1 click
registry.  This module validates stable person/office identifiers, projects
candidate cards, and appends one canonical command to the existing Player
queue without exposing a new click action or mutating the world early.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import math
from typing import Any

from ming_world_engine.domain.action_parser import parse_action
from ming_world_engine.domain.offices import OFFICE_SPECS
from ming_world_engine.domain.symbols import ACTION_CORE_IDS
from ming_world_engine.player.actions import StructuredPlayerAction
from ming_world_engine.player.session import PlayerSession, build_player_queue_item
from ming_world_engine.rules.personnel import (
    PERSONNEL_ACTION_KINDS,
    PersonnelIntentValidation,
    seat_holder,
    seat_of_person,
    validate_personnel_intent,
)

from ._session_snapshot import PlayerSessionSnapshot


PERSONNEL_ACTION_IDS = frozenset(PERSONNEL_ACTION_KINDS)
COMPETENCE_KEYS: tuple[str, ...] = (
    "military",
    "administration",
    "fiscal",
    "logistics",
)

_BLOCKER_MESSAGES: dict[str, str] = {
    "unknown_personnel_action": "未知人事行动。",
    "unknown_office": "未知官职。",
    "character_required": "该人事行动必须指定人物。",
    "unknown_character": "未知人物。",
    "non_ming_character": "该人物不属于大明，不能任官。",
    "inactive_character": "该人物当前不在可任用状态。",
    "uncontrolled_location": "该人物身处失控地区，当前不能到任。",
    "already_holds_target": "该人物已在目标官职任上。",
    "office_occupied": "目标官职已有在任者，请先罢免。",
    "unexpected_character": "罢免行动不能另带人物字段。",
    "unexpected_office": "召回行动不能另带官职字段。",
    "office_vacant": "目标官职当前空缺，无须罢免。",
    "recall_not_required": "该人物并无在外任职，无须召回。",
}


@dataclass(frozen=True, slots=True)
class PersonnelQueueResult:
    """Public-safe receipt for one queue-only personnel transaction."""

    accepted: bool
    error_code: str | None
    message: str
    queue_id: str | None
    action_id: str
    office_id: str | None
    character_id: str | None
    revision_before: int
    revision_after: int


def _public_text(value: Any, *, limit: int = 160) -> str:
    text = "".join(char for char in str(value or "").strip() if ord(char) >= 32)
    if len(text) > limit:
        return text[: limit - 1].rstrip() + "…"
    return text


def _finite_number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def _public_character_card(
    world: dict[str, Any],
    character_id: str,
    *,
    fog: bool,
) -> dict[str, Any] | None:
    characters = world.get("characters", {})
    character = characters.get(character_id) if isinstance(characters, Mapping) else None
    if not isinstance(character, Mapping):
        return None
    competence = character.get("competence", {})
    competence = competence if isinstance(competence, Mapping) else {}
    numeric_hidden = fog
    return {
        "character_id": character_id,
        "name": _public_text(character.get("name", character_id), limit=120),
        "current_office": seat_of_person(world, character_id),
        "location": _public_text(character.get("location", "")),
        "status": _public_text(character.get("status", "unknown"), limit=40)
        or "unknown",
        "loyalty": None if numeric_hidden else _finite_number(character.get("loyalty")),
        "ability": None if numeric_hidden else _finite_number(character.get("ability")),
        "competence": {
            key: None if numeric_hidden else _finite_number(competence.get(key))
            for key in COMPETENCE_KEYS
        },
    }


def project_personnel_candidates(
    session: PlayerSession,
    office_id: str,
) -> list[dict[str, Any]]:
    """Deterministically project active Ming candidates for one office."""

    if office_id not in OFFICE_SPECS:
        return []
    world = session.world
    characters = world.get("characters", {})
    if not isinstance(characters, Mapping):
        return []
    fog = session.view_mode == "player_fog"
    rows: list[dict[str, Any]] = []
    for character_id in sorted(str(value) for value in characters):
        character = characters.get(character_id)
        if not isinstance(character, Mapping):
            continue
        if character.get("faction") != "ming" or character.get("status") != "active":
            continue
        card = _public_character_card(world, character_id, fog=fog)
        if card is None:
            continue
        validation = validate_personnel_intent(
            world,
            action_id=ACTION_CORE_IDS["任命"],
            office_id=office_id,
            character_id=character_id,
        )
        transfer_from = validation.transfer_from_office_id
        card.update(
            {
                "eligible": validation.accepted,
                "blockers": list(validation.blockers),
                "transfer_warning": (
                    f"将卸{transfer_from}职" if transfer_from is not None else None
                ),
            }
        )
        rows.append(card)
    return rows


def _pending_personnel_orders(session: PlayerSession) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for item in session.pending_orders:
        if not isinstance(item, Mapping):
            continue
        action_id = str(item.get("action_id", ""))
        if action_id not in PERSONNEL_ACTION_IDS:
            continue
        command = str(item.get("canonical_command", ""))
        rows.append(
            {
                "queue_id": _public_text(item.get("queue_id", ""), limit=160),
                "action_id": action_id,
                "label": _public_text(item.get("label", ""), limit=120),
                "canonical_command": _public_text(command, limit=600),
                # Personnel identity/office fields belong to the independent
                # Court V2 event and selected-personnel state.  Queue rows stay
                # byte-shape compatible with the frozen Player V1 contract.
                "structured_payload": {},
                "validation_status": _public_text(
                    item.get("validation_status", ""), limit=80
                ),
                "validation_message": _public_text(
                    item.get("validation_message", ""), limit=320
                ),
                "estimated_cost": _finite_number(item.get("estimated_cost")),
            }
        )
    return rows


def build_player_court_personnel_v2(
    session: PlayerSession,
    *,
    selected_office_id: str | None,
) -> dict[str, Any]:
    """Build the selected-office personnel section for Court V2 state."""

    selected = str(selected_office_id or "").strip() or None
    known = selected in OFFICE_SPECS
    holder_id = seat_holder(session.world, selected) if known and selected else None
    fog = session.view_mode == "player_fog"
    current_holder = (
        _public_character_card(session.world, holder_id, fog=fog)
        if holder_id is not None
        else None
    )
    candidates = project_personnel_candidates(session, selected) if known and selected else []
    blockers: list[str] = []
    if not known:
        blockers.append("office_not_selected" if selected is None else "unknown_office")
    if isinstance(session.world.get("active_campaign"), Mapping):
        blockers.append("active_campaign")
    if bool(session.world.get("game_over")):
        blockers.append("game_over")
    return {
        "selected_office_id": selected,
        "selected_office_status": (
            "unknown" if not known else "occupied" if holder_id is not None else "vacant"
        ),
        "current_holder": current_holder,
        "candidates": candidates,
        "pending_orders": _pending_personnel_orders(session),
        "capabilities": {
            "can_appoint": bool(
                known
                and holder_id is None
                and not blockers
                and any(row["eligible"] for row in candidates)
            ),
            "can_dismiss": bool(known and holder_id is not None and not blockers),
            "can_recall": bool(known and holder_id is not None and not blockers),
            "blockers": blockers,
        },
    }


def _queue_result(
    session: PlayerSession,
    *,
    revision_before: int,
    accepted: bool,
    error_code: str | None,
    message: str,
    queue_id: str | None,
    action_id: str,
    office_id: str | None,
    character_id: str | None,
) -> PersonnelQueueResult:
    return PersonnelQueueResult(
        accepted=accepted,
        error_code=error_code,
        message=message,
        queue_id=queue_id,
        action_id=action_id,
        office_id=office_id,
        character_id=character_id,
        revision_before=revision_before,
        revision_after=session.revision,
    )


def _rollback_result(
    snapshot: PlayerSessionSnapshot,
    session: PlayerSession,
    *,
    revision_before: int,
    error_code: str,
    message: str,
    validation: PersonnelIntentValidation,
) -> PersonnelQueueResult:
    if snapshot.changed(session):
        snapshot.restore(session)
    return _queue_result(
        session,
        revision_before=revision_before,
        accepted=False,
        error_code=error_code,
        message=message,
        queue_id=None,
        action_id=validation.action_id,
        office_id=validation.office_id,
        character_id=validation.character_id,
    )


def _command_matches_validation(
    validation: PersonnelIntentValidation,
) -> bool:
    if not validation.canonical_command or validation.kind is None:
        return False
    try:
        action = parse_action(validation.canonical_command)
    except ValueError:
        return False
    if action.kind != validation.kind:
        return False
    if validation.kind == "任命":
        return bool(
            str(action.target or "") == str(validation.office_id or "")
            and str(action.actor or "") == str(validation.character_name or "")
        )
    if validation.kind == "罢免":
        return str(action.target or "") == str(validation.office_id or "")
    return bool(
        validation.kind == "召回"
        and str(action.actor or "") == str(validation.character_name or "")
    )


def queue_personnel_command_atomically(
    session: PlayerSession,
    *,
    action_id: str,
    office_id: str | None = None,
    character_id: str | None = None,
) -> PersonnelQueueResult:
    """Validate and append one personnel command at a single commit point.

    Only the existing Player queue, its next sequence number, and Player
    revision may change.  The world (including personnel truth/logs), RNG,
    observed/debug snapshots, receipts, history, and Player nonce ledger remain
    byte-equivalent until the player later executes the month.
    """

    revision_before = session.revision
    snapshot = PlayerSessionSnapshot.capture(session)
    try:
        validation = validate_personnel_intent(
            session.world,
            action_id=action_id,
            office_id=office_id,
            character_id=character_id,
        )
    except Exception:
        if snapshot.changed(session):
            snapshot.restore(session)
        return _queue_result(
            session,
            revision_before=revision_before,
            accepted=False,
            error_code="atomic_personnel_queue_failed",
            message="人事校验失败，游戏状态未改变。",
            queue_id=None,
            action_id=str(action_id or ""),
            office_id=str(office_id) if office_id is not None else None,
            character_id=(
                str(character_id) if character_id is not None else None
            ),
        )
    if snapshot.changed(session):
        snapshot.restore(session)
        return _queue_result(
            session,
            revision_before=revision_before,
            accepted=False,
            error_code="read_only_violation",
            message="人事校验改变了游戏状态，已完整恢复。",
            queue_id=None,
            action_id=validation.action_id,
            office_id=validation.office_id,
            character_id=validation.character_id,
        )
    if isinstance(session.world.get("active_campaign"), Mapping):
        return _rollback_result(
            snapshot,
            session,
            revision_before=revision_before,
            error_code="active_campaign",
            message="战役未处理完，当前不能加入人事旨意。",
            validation=validation,
        )
    if bool(session.world.get("game_over")):
        return _rollback_result(
            snapshot,
            session,
            revision_before=revision_before,
            error_code="game_over",
            message="完整长局已经结束，不能再加入人事旨意。",
            validation=validation,
        )
    if not validation.accepted:
        error_code = validation.blockers[0]
        return _rollback_result(
            snapshot,
            session,
            revision_before=revision_before,
            error_code=error_code,
            message=_BLOCKER_MESSAGES.get(error_code, "人事行动未通过后端校验。"),
            validation=validation,
        )
    if not _command_matches_validation(validation):
        return _rollback_result(
            snapshot,
            session,
            revision_before=revision_before,
            error_code="personnel_command_invalid",
            message="人事命令不能由生产 parser 执行。",
            validation=validation,
        )

    queue_id = f"q-{session.next_queue_number:04d}"
    try:
        action = StructuredPlayerAction(
            action_id=validation.action_id,
            label=str(validation.kind),
            category="administrative",
            canonical_command=str(validation.canonical_command),
            structured_payload={"action_id": validation.action_id},
            estimated_cost=float(validation.estimated_cost),
        )
        queue_item = build_player_queue_item(action, queue_id=queue_id)
        if snapshot.changed(session):
            raise RuntimeError("personnel queue builder changed PlayerSession")

        # Sole commit point: no world execution, observation refresh, receipt,
        # history, feedback, or nonce mutation is allowed in this seam.
        session.pending_orders.append(queue_item)
        session.next_queue_number = snapshot.other_values["next_queue_number"] + 1
        session.revision = revision_before + 1

        if snapshot.changed_except(
            session,
            allowed_fields=frozenset(
                {"pending_orders", "next_queue_number", "revision"}
            ),
        ):
            raise RuntimeError("unexpected personnel transaction mutation")
        before_queue = snapshot.other_values["pending_orders"]
        if (
            session.pending_orders is not snapshot.other_refs["pending_orders"]
            or session.pending_orders[:-1] != before_queue
            or session.pending_orders[-1] != queue_item
            or session.next_queue_number
            != snapshot.other_values["next_queue_number"] + 1
            or session.revision != revision_before + 1
        ):
            raise RuntimeError("invalid personnel queue commit")
    except Exception:
        snapshot.restore(session)
        return _queue_result(
            session,
            revision_before=revision_before,
            accepted=False,
            error_code="atomic_personnel_queue_failed",
            message="人事旨意入列失败，游戏状态未改变。",
            queue_id=None,
            action_id=validation.action_id,
            office_id=validation.office_id,
            character_id=validation.character_id,
        )

    return _queue_result(
        session,
        revision_before=revision_before,
        accepted=True,
        error_code=None,
        message=f"{validation.kind}旨意已加入本月队列。",
        queue_id=queue_id,
        action_id=validation.action_id,
        office_id=validation.office_id,
        character_id=validation.character_id,
    )


__all__ = [
    "COMPETENCE_KEYS",
    "PERSONNEL_ACTION_IDS",
    "PersonnelQueueResult",
    "build_player_court_personnel_v2",
    "project_personnel_candidates",
    "queue_personnel_command_atomically",
]
