"""Session-only public transcript state for Player deliberation.

The deterministic central and local state machines remain authoritative in
``ming_world_engine.deliberation``.  This module stores only the small amount
of presentation state that must not enter the world: bounded public turns,
bounded nonce replay outcomes and public feedback.  Provider configuration,
prompts and raw responses are deliberately outside this object.
"""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal

from ming_world_engine.agents.deliberation_judge import (
    DeliberationJudgmentParseError,
    parse_deliberation_judgment,
)
from ming_world_engine.agents.deliberation_prompts import concern_codes_for_scope
from ming_world_engine.agents.deliberation_text_safety import (
    DeliberationTextSafetyError,
    canonicalize_deliberation_argument,
    contains_endpoint_or_secret_shape,
    normalize_deliberation_text,
    redact_deliberation_unsafe_text,
    sanitize_deliberation_metadata,
)
from ming_world_engine.bureau.model import JudgmentOutcome

if TYPE_CHECKING:
    from ming_world_engine.agents.source_aware_deliberation import OfficialSourceTrace


PLAYER_DELIBERATION_EVENT_SCHEMA = {
    "name": "mwe.player_deliberation_event",
    "version": 1,
}
PLAYER_DELIBERATION_EVENT_RESULT_SCHEMA = {
    "name": "mwe.player_deliberation_event_result",
    "version": 1,
}
PLAYER_DELIBERATION_STATE_SCHEMA = {
    "name": "mwe.player_deliberation_state",
    "version": 1,
}

# V1 constants remain frozen for the historical exporter and compatibility
# helpers.  Production V2 callers import these explicit versioned constants;
# no dispatcher infers contract semantics from a payload shape.
PLAYER_DELIBERATION_EVENT_SCHEMA_V2 = {
    "name": "mwe.player_deliberation_event",
    "version": 2,
}
PLAYER_DELIBERATION_EVENT_RESULT_SCHEMA_V2 = {
    "name": "mwe.player_deliberation_event_result",
    "version": 2,
}
PLAYER_DELIBERATION_STATE_SCHEMA_V2 = {
    "name": "mwe.player_deliberation_state",
    "version": 2,
}

DELIBERATION_EVENT_KINDS: tuple[str, ...] = (
    "deliberation_start_policy",
    "deliberation_talk_central",
    "deliberation_convene_central",
    "deliberation_resolve_vote",
    "deliberation_shelve_central",
    "deliberation_bypass_policy",
    "deliberation_start_local",
    "deliberation_talk_local",
    "deliberation_request_local",
    "deliberation_abandon_local",
    "deliberation_queue_operation",
)

DEFAULT_DELIBERATION_NONCE_LIMIT = 256
DEFAULT_DELIBERATION_THREAD_LIMIT = 16
DEFAULT_DELIBERATION_TURN_LIMIT = 12
MAX_DELIBERATION_FEEDBACK_CHARS = 320
MAX_DELIBERATION_PUBLIC_REASON_CHARS = 180
MAX_DELIBERATION_PUBLIC_LABEL_CHARS = 120
MAX_DELIBERATION_PROJECTED_TURNS = 48

_FEEDBACK_KINDS = frozenset({"notice", "success", "warning", "error"})
_SCOPES = frozenset({"central", "local"})


def _bounded_public_text(value: object, *, limit: int) -> str:
    """Return a single bounded public string with metadata shapes redacted."""

    if type(value) is not str:
        return ""
    try:
        normalized = normalize_deliberation_text(value)
    except DeliberationTextSafetyError:
        normalized = redact_deliberation_unsafe_text(value, limit=limit * 2)
    clean = " ".join(normalized.split())
    if contains_endpoint_or_secret_shape(clean):
        clean = " ".join(
            redact_deliberation_unsafe_text(clean, limit=limit * 2).split()
        )
    if len(clean) > limit:
        clean = clean[: limit - 1].rstrip() + "…"
    return clean


def _public_identifier(value: object, *, label: str, limit: int = 160) -> str:
    if type(value) is not str:
        raise ValueError(f"{label} must be an exact string")
    clean = value.strip()
    if not clean or len(clean) > limit or any(ord(char) < 32 for char in clean):
        raise ValueError(f"{label} must be a bounded non-empty identifier")
    return clean


def _public_label(value: object, *, default: str) -> str:
    return sanitize_deliberation_metadata(
        value,
        default=default,
        max_chars=MAX_DELIBERATION_PUBLIC_LABEL_CHARS,
    )


def _checked_month(value: object) -> int:
    if type(value) is not int or value < 0:
        raise ValueError("month must be a non-negative integer")
    return value


@dataclass(frozen=True, slots=True)
class DeliberationNonceRecord:
    """Replay material containing only a fingerprint and public result fields."""

    fingerprint: str
    accepted: bool
    applied: bool
    revision_before: int
    revision_after: int
    error_code: str | None
    message: str
    judgment: dict[str, str] | None
    fallback: bool
    fallback_reason: str | None


@dataclass(slots=True)
class PlayerDeliberationRuntimeSession:
    """Private, bounded Player deliberation presentation state.

    Conversation keys include the deterministic session, institutional slot
    and holder identity.  Projection may combine successive holder threads for
    one public session without ever confusing their provenance.
    """

    central_conversations: OrderedDict[str, list[dict[str, Any]]] = field(
        default_factory=OrderedDict,
        repr=False,
    )
    local_conversations: OrderedDict[str, list[dict[str, Any]]] = field(
        default_factory=OrderedDict,
        repr=False,
    )
    processed_nonces: OrderedDict[str, DeliberationNonceRecord] = field(
        default_factory=OrderedDict,
        repr=False,
    )
    source_traces: OrderedDict[str, "OfficialSourceTrace"] = field(
        default_factory=OrderedDict,
        repr=False,
    )
    feedback: dict[str, str] | None = field(default=None, repr=False)
    historical_source_grep_in_deliberation: bool = False
    next_turn_number: int = 1
    nonce_limit: int = DEFAULT_DELIBERATION_NONCE_LIMIT
    thread_limit: int = DEFAULT_DELIBERATION_THREAD_LIMIT
    turn_limit: int = DEFAULT_DELIBERATION_TURN_LIMIT

    def __post_init__(self) -> None:
        for label, value in (
            ("nonce_limit", self.nonce_limit),
            ("thread_limit", self.thread_limit),
            ("turn_limit", self.turn_limit),
        ):
            if type(value) is not int or value < 1:
                raise ValueError(f"{label} must be >= 1")
        if self.turn_limit < 2:
            raise ValueError("turn_limit must retain at least one complete exchange")
        if type(self.historical_source_grep_in_deliberation) is not bool:
            raise ValueError(
                "historical_source_grep_in_deliberation must be an exact bool"
            )
        if type(self.source_traces) is not OrderedDict:
            raise ValueError("source_traces must be an OrderedDict")

    @staticmethod
    def central_conversation_id(
        session_id: str,
        seat_id: str,
        holder_id: str,
    ) -> str:
        return "::".join(
            (
                _public_identifier(session_id, label="session_id"),
                _public_identifier(seat_id, label="seat_id"),
                _public_identifier(holder_id, label="holder_id"),
            )
        )

    @staticmethod
    def local_conversation_id(
        session_id: str,
        office_id: str,
        holder_id: str,
    ) -> str:
        return "::".join(
            (
                _public_identifier(session_id, label="session_id"),
                _public_identifier(office_id, label="office_id"),
                _public_identifier(holder_id, label="holder_id"),
            )
        )

    def nonce_record(self, nonce: str) -> DeliberationNonceRecord | None:
        """Return the immutable replay record without changing LRU order."""

        record = self.processed_nonces.get(nonce)
        return None if record is None else deepcopy(record)

    def remember_nonce(
        self,
        nonce: str,
        *,
        fingerprint: str,
        accepted: bool,
        applied: bool,
        revision_before: int,
        revision_after: int,
        error_code: str | None,
        message: str,
        judgment: Mapping[str, object] | None = None,
        fallback: bool = False,
        fallback_reason: str | None = None,
    ) -> None:
        """Remember a bounded, payload-free event outcome for nonce replay."""

        clean_nonce = _public_identifier(nonce, label="nonce", limit=128)
        clean_fingerprint = _public_identifier(
            fingerprint,
            label="fingerprint",
            limit=160,
        )
        if type(accepted) is not bool or type(applied) is not bool:
            raise ValueError("accepted and applied must be exact booleans")
        before = _checked_month(revision_before)
        after = _checked_month(revision_after)
        if after < before:
            raise ValueError("revision_after cannot precede revision_before")
        if not applied and after != before:
            raise ValueError("an unapplied result cannot advance revision")
        if type(fallback) is not bool:
            raise ValueError("fallback must be an exact boolean")
        clean_error = (
            None
            if error_code is None
            else _public_identifier(error_code, label="error_code", limit=80)
        )
        clean_message = _bounded_public_text(
            message,
            limit=MAX_DELIBERATION_FEEDBACK_CHARS,
        )
        clean_judgment = _normalize_public_judgment(judgment)
        clean_fallback_reason = (
            None
            if fallback_reason is None
            else _bounded_public_text(fallback_reason, limit=80)
        )
        if fallback and not applied:
            raise ValueError("fallback is meaningful only for an applied result")
        if fallback and not clean_fallback_reason:
            raise ValueError("fallback requires a public fallback_reason")
        if not fallback and clean_fallback_reason is not None:
            raise ValueError("non-fallback result cannot carry fallback_reason")
        if applied and clean_judgment is None and not accepted:
            raise ValueError("an applied semantic fallback requires a judgment")
        if fallback and (
            clean_judgment is None
            or clean_judgment["outcome"] != JudgmentOutcome.UNMOVED.value
            or clean_judgment["concern_code"] != "insufficient_evidence"
        ):
            raise ValueError(
                "semantic fallback must be unmoved / insufficient_evidence"
            )

        self.processed_nonces[clean_nonce] = DeliberationNonceRecord(
            fingerprint=clean_fingerprint,
            accepted=accepted,
            applied=applied,
            revision_before=before,
            revision_after=after,
            error_code=clean_error,
            message=clean_message,
            judgment=clean_judgment,
            fallback=fallback,
            fallback_reason=clean_fallback_reason,
        )
        self.processed_nonces.move_to_end(clean_nonce)
        while len(self.processed_nonces) > self.nonce_limit:
            self.processed_nonces.popitem(last=False)

    def set_feedback(self, *, kind: str, code: str, message: str) -> None:
        if kind not in _FEEDBACK_KINDS:
            raise ValueError("unknown feedback kind")
        clean_code = _public_identifier(code, label="feedback code", limit=80)
        self.feedback = {
            "kind": kind,
            "code": clean_code,
            "message": _bounded_public_text(
                message,
                limit=MAX_DELIBERATION_FEEDBACK_CHARS,
            ),
        }

    def record_talk_exchange(
        self,
        *,
        scope: Literal["central", "local"],
        session_id: str,
        office_id: str,
        office_label: str,
        holder_id: str,
        holder_name: str,
        player_argument: object,
        judgment: Mapping[str, object] | None,
        month: int,
        applied: bool,
        fallback: bool = False,
        seat_id: str | None = None,
    ) -> bool:
        """Atomically append a complete applied player/official exchange.

        ``applied`` is the sole consumption switch.  Provider and protocol
        failures therefore cannot leave a player half-turn.  A semantic
        fallback has ``applied=True`` and is recorded like every other complete
        exchange, including its canonical player argument and official reason.
        """

        if scope not in _SCOPES:
            raise ValueError("scope must be central or local")
        if type(applied) is not bool or type(fallback) is not bool:
            raise ValueError("applied and fallback must be exact booleans")
        from ming_world_engine.agents.source_aware_deliberation import (
            consume_pending_source_exchange,
        )

        pending_source = consume_pending_source_exchange()
        if not applied:
            return False
        checked_month = _checked_month(month)
        checked_session = _public_identifier(session_id, label="session_id")
        checked_office = _public_identifier(office_id, label="office_id")
        checked_holder = _public_identifier(holder_id, label="holder_id")
        if scope == "central":
            checked_seat = _public_identifier(seat_id, label="seat_id")
            conversation_id = self.central_conversation_id(
                checked_session,
                checked_seat,
                checked_holder,
            )
            store = self.central_conversations
        else:
            if seat_id is not None:
                raise ValueError("local exchanges cannot name a central seat")
            checked_seat = None
            conversation_id = self.local_conversation_id(
                checked_session,
                checked_office,
                checked_holder,
            )
            store = self.local_conversations

        canonical_argument = canonicalize_deliberation_argument(player_argument)
        public_argument = _bounded_public_text(canonical_argument, limit=600)
        if not public_argument:
            raise ValueError("player argument has no public-safe text")
        clean_judgment = _normalize_public_judgment(judgment, expected_scope=scope)
        if clean_judgment is None:
            raise ValueError("an applied exchange requires a public judgment")
        if fallback and (
            clean_judgment["outcome"] != JudgmentOutcome.UNMOVED.value
            or clean_judgment["concern_code"] != "insufficient_evidence"
        ):
            raise ValueError(
                "semantic fallback must be unmoved / insufficient_evidence"
            )

        clean_office_label = _public_label(office_label, default=checked_office)
        clean_holder_name = _public_label(holder_name, default="在任官员")
        source_attachment = None
        if pending_source is not None:
            if not (
                self.historical_source_grep_in_deliberation
                and scope == "central"
                and checked_seat is not None
                and pending_source.trace.office_id == checked_seat
            ):
                raise ValueError(
                    "pending source attachment does not match this applied exchange"
                )
            source_attachment = pending_source
        official_text = clean_judgment["public_reason"]
        if source_attachment is not None and source_attachment.citation_labels:
            official_text = " ".join(
                (official_text, *source_attachment.citation_labels)
            )
            if len(official_text) > 600:
                raise ValueError("source-aware official turn exceeds public bound")
        common = {
            "session_id": checked_session,
            "seat_id": checked_seat,
            "office_id": checked_office,
            "office_label": clean_office_label,
            "holder_id": checked_holder,
            "holder_name": clean_holder_name,
            "month": checked_month,
        }
        player_turn = {
            "turn_id": f"deliberation-turn-{self.next_turn_number:06d}",
            "speaker": "player",
            "text": public_argument,
            "outcome": None,
            "concern_code": None,
            "fallback": False,
            **common,
        }
        official_turn = {
            "turn_id": f"deliberation-turn-{self.next_turn_number + 1:06d}",
            "speaker": "official",
            "text": official_text,
            "outcome": clean_judgment["outcome"],
            "concern_code": clean_judgment["concern_code"],
            "fallback": fallback,
            **common,
        }

        # Build and trim detached candidates before touching session state.
        candidate_store = deepcopy(store)
        candidate = deepcopy(candidate_store.get(conversation_id, []))
        candidate.extend((player_turn, official_turn))
        keep = max(2, self.turn_limit - (self.turn_limit % 2))
        if len(candidate) > keep:
            del candidate[: len(candidate) - keep]
        candidate_store[conversation_id] = candidate
        candidate_store.move_to_end(conversation_id)
        while len(candidate_store) > self.thread_limit:
            candidate_store.popitem(last=False)

        candidate_traces = deepcopy(self.source_traces)
        if source_attachment is not None:
            candidate_traces[official_turn["turn_id"]] = source_attachment.trace
        retained_turn_ids = {
            str(turn.get("turn_id", ""))
            for conversation_store in (
                candidate_store,
                (
                    self.local_conversations
                    if scope == "central"
                    else self.central_conversations
                ),
            )
            for turns in conversation_store.values()
            for turn in turns
        }
        candidate_traces = OrderedDict(
            (turn_id, trace)
            for turn_id, trace in candidate_traces.items()
            if turn_id in retained_turn_ids
        )

        if scope == "central":
            self.central_conversations = candidate_store
        else:
            self.local_conversations = candidate_store
        self.source_traces = candidate_traces
        self.next_turn_number += 2
        return True

    # Integration-friendly spelling: the host records only after the world FSM
    # reports that the judgment was applied.
    append_applied_exchange = record_talk_exchange

    def central_transcript(
        self,
        *,
        session_id: str | None,
        seat_id: str,
    ) -> list[dict[str, Any]]:
        if not session_id:
            return []
        prefix = f"{session_id}::{seat_id}::"
        return _combined_turns(self.central_conversations, prefix=prefix)

    def local_transcript(self, *, session_id: str | None) -> list[dict[str, Any]]:
        if not session_id:
            return []
        return _combined_turns(self.local_conversations, prefix=f"{session_id}::")

    def source_trace(self, turn_id: str) -> "OfficialSourceTrace | None":
        """Return one detached session-only trace by official turn ID."""

        checked_turn_id = _public_identifier(turn_id, label="turn_id")
        trace = self.source_traces.get(checked_turn_id)
        return None if trace is None else deepcopy(trace)

    @property
    def official_source_traces(self) -> tuple["OfficialSourceTrace", ...]:
        """Return detached source traces in retained official-turn order."""

        return tuple(deepcopy(trace) for trace in self.source_traces.values())


def _normalize_public_judgment(
    value: Mapping[str, object] | None,
    *,
    expected_scope: str | None = None,
) -> dict[str, str] | None:
    if value is None:
        return None
    if not isinstance(value, Mapping) or any(type(key) is not str for key in value):
        raise ValueError("judgment must be a string-keyed mapping")
    expected = {"scope", "outcome", "concern_code", "public_reason"}
    if set(value) != expected:
        raise ValueError("judgment fields differ from the public contract")
    scope = value.get("scope")
    outcome = value.get("outcome")
    concern = value.get("concern_code")
    reason = value.get("public_reason")
    if scope not in _SCOPES or (expected_scope is not None and scope != expected_scope):
        raise ValueError("judgment scope is invalid")
    if outcome not in {member.value for member in JudgmentOutcome}:
        raise ValueError("judgment outcome is invalid")
    if type(concern) is not str or concern not in concern_codes_for_scope(str(scope)):
        raise ValueError("judgment concern is invalid for its scope")
    try:
        parsed = parse_deliberation_judgment(
            {
                "outcome": outcome,
                "concern_code": concern,
                "public_reason": reason,
            },
            scope=str(scope),
        )
    except DeliberationJudgmentParseError as exc:
        raise ValueError("judgment is not public-safe") from exc
    return {
        "scope": str(scope),
        "outcome": parsed.outcome.value,
        "concern_code": parsed.concern_code,
        "public_reason": parsed.public_reason,
    }


def _combined_turns(
    conversations: Mapping[str, list[dict[str, Any]]],
    *,
    prefix: str,
) -> list[dict[str, Any]]:
    turns = [
        deepcopy(turn)
        for conversation_id, rows in conversations.items()
        if conversation_id.startswith(prefix)
        for turn in rows
    ]
    turns.sort(key=lambda row: str(row.get("turn_id", "")))
    return turns[-MAX_DELIBERATION_PROJECTED_TURNS:]


def create_player_deliberation_runtime_session(
    *,
    nonce_limit: int = DEFAULT_DELIBERATION_NONCE_LIMIT,
    thread_limit: int = DEFAULT_DELIBERATION_THREAD_LIMIT,
    turn_limit: int = DEFAULT_DELIBERATION_TURN_LIMIT,
    historical_source_grep_in_deliberation: bool = False,
) -> PlayerDeliberationRuntimeSession:
    return PlayerDeliberationRuntimeSession(
        nonce_limit=nonce_limit,
        thread_limit=thread_limit,
        turn_limit=turn_limit,
        historical_source_grep_in_deliberation=(
            historical_source_grep_in_deliberation
        ),
    )


def reset_player_deliberation_runtime_session(
    runtime: PlayerDeliberationRuntimeSession,
) -> None:
    """Clear game-bound presentation state while preserving object identity."""

    runtime.central_conversations.clear()
    runtime.local_conversations.clear()
    runtime.processed_nonces.clear()
    runtime.source_traces.clear()
    runtime.feedback = None
    runtime.next_turn_number = 1


def restore_player_deliberation_runtime_session(
    target: PlayerDeliberationRuntimeSession,
    snapshot: PlayerDeliberationRuntimeSession,
) -> None:
    """Restore a captured runtime into ``target`` without replacing identity."""

    if (
        type(target) is not PlayerDeliberationRuntimeSession
        or type(snapshot) is not PlayerDeliberationRuntimeSession
    ):
        raise TypeError("target and snapshot must be PlayerDeliberationRuntimeSession")
    target.central_conversations = deepcopy(snapshot.central_conversations)
    target.local_conversations = deepcopy(snapshot.local_conversations)
    target.processed_nonces = deepcopy(snapshot.processed_nonces)
    target.source_traces = deepcopy(snapshot.source_traces)
    target.feedback = deepcopy(snapshot.feedback)
    target.historical_source_grep_in_deliberation = (
        snapshot.historical_source_grep_in_deliberation
    )
    target.next_turn_number = snapshot.next_turn_number
    target.nonce_limit = snapshot.nonce_limit
    target.thread_limit = snapshot.thread_limit
    target.turn_limit = snapshot.turn_limit


# Short aliases used by host integration code.
PlayerDeliberationRuntime = PlayerDeliberationRuntimeSession
create_player_deliberation_runtime = create_player_deliberation_runtime_session
reset_player_deliberation_runtime = reset_player_deliberation_runtime_session


__all__ = [
    "DEFAULT_DELIBERATION_NONCE_LIMIT",
    "DEFAULT_DELIBERATION_THREAD_LIMIT",
    "DEFAULT_DELIBERATION_TURN_LIMIT",
    "DELIBERATION_EVENT_KINDS",
    "DeliberationNonceRecord",
    "MAX_DELIBERATION_FEEDBACK_CHARS",
    "MAX_DELIBERATION_PROJECTED_TURNS",
    "PLAYER_DELIBERATION_EVENT_RESULT_SCHEMA",
    "PLAYER_DELIBERATION_EVENT_RESULT_SCHEMA_V2",
    "PLAYER_DELIBERATION_EVENT_SCHEMA",
    "PLAYER_DELIBERATION_EVENT_SCHEMA_V2",
    "PLAYER_DELIBERATION_STATE_SCHEMA",
    "PLAYER_DELIBERATION_STATE_SCHEMA_V2",
    "PlayerDeliberationRuntime",
    "PlayerDeliberationRuntimeSession",
    "create_player_deliberation_runtime",
    "create_player_deliberation_runtime_session",
    "reset_player_deliberation_runtime",
    "reset_player_deliberation_runtime_session",
    "restore_player_deliberation_runtime_session",
]
