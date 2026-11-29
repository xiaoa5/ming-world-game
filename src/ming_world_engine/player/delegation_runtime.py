"""Session-only presentation and replay state for PlayerDelegation V1.

The deterministic delegation ledger remains in ``PlayerSession.world``.  This
runtime contains only bounded public outcomes and conversation presentation;
it deliberately owns no provider client, transport, or configuration.
"""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass, field
from typing import Any


DEFAULT_DELEGATION_NONCE_LIMIT = 256
DEFAULT_DELEGATION_THREAD_LIMIT = 8
DEFAULT_DELEGATION_TURN_LIMIT = 24
DEFAULT_DELEGATION_TALK_LIMIT = 2
MAX_DELEGATION_FEEDBACK_CHARS = 320
MAX_DELEGATION_TURN_CHARS = 600

_FEEDBACK_KINDS = frozenset({"notice", "success", "warning", "error"})
_OUTCOMES = frozenset({"swayed", "unmoved", "offended"})
_DOCTRINES = frozenset(
    {
        "defend_frontier",
        "relieve_capital",
        "preserve_force",
        "prioritize_supply",
        "seek_battle",
        "insufficient_evidence",
    }
)


def _identifier(value: object, *, label: str, limit: int = 160) -> str:
    if (
        type(value) is not str
        or value != value.strip()
        or not value
        or len(value) > limit
        or any(ord(char) < 32 for char in value)
    ):
        raise ValueError(f"{label} is invalid")
    return value


def _public_text(value: object, *, limit: int) -> str:
    if type(value) is not str:
        raise ValueError("public text must be a string")
    clean = " ".join(value.split())
    if not clean or len(clean) > limit or any(ord(char) < 32 for char in clean):
        raise ValueError("public text is invalid")
    return clean


def _revision(value: object, *, label: str) -> int:
    if type(value) is not int or value < 0:
        raise ValueError(f"{label} must be a non-negative integer")
    return value


@dataclass(frozen=True, slots=True)
class DelegationNonceRecord:
    """Payload-free material sufficient for exact replay classification."""

    fingerprint: str
    accepted: bool
    applied: bool
    revision_before: int
    revision_after: int
    error_code: str | None
    message: str
    judgment: dict[str, Any] | None
    fallback: bool
    fallback_reason: str | None


@dataclass(slots=True)
class PlayerDelegationRuntimeSession:
    """Private, bounded runtime for one PlayerDelegation browser session."""

    conversations: OrderedDict[str, list[dict[str, Any]]] = field(
        default_factory=OrderedDict,
        repr=False,
    )
    processed_nonces: OrderedDict[str, DelegationNonceRecord] = field(
        default_factory=OrderedDict,
        repr=False,
    )
    feedback: dict[str, str] | None = field(default=None, repr=False)
    doctrine_by_thread: dict[str, str] = field(default_factory=dict, repr=False)
    latest_report_by_thread: OrderedDict[str, dict[str, Any]] = field(
        default_factory=OrderedDict,
        repr=False,
    )
    next_turn_number: int = 1
    nonce_limit: int = DEFAULT_DELEGATION_NONCE_LIMIT
    thread_limit: int = DEFAULT_DELEGATION_THREAD_LIMIT
    turn_limit: int = DEFAULT_DELEGATION_TURN_LIMIT
    talk_limit: int = DEFAULT_DELEGATION_TALK_LIMIT

    def __post_init__(self) -> None:
        for label, value in (
            ("nonce_limit", self.nonce_limit),
            ("thread_limit", self.thread_limit),
            ("turn_limit", self.turn_limit),
            ("talk_limit", self.talk_limit),
        ):
            if type(value) is not int or value < 1:
                raise ValueError(f"{label} must be >= 1")
        if self.turn_limit < 2:
            raise ValueError("turn_limit must retain a complete exchange")

    @staticmethod
    def conversation_id(office_label: str, holder_name: str) -> str:
        """Build a public-safe holder thread key without exposing domain ids."""

        return "::".join(
            (
                _identifier(office_label, label="office_label", limit=120),
                _identifier(holder_name, label="holder_name", limit=120),
            )
        )

    def nonce_record(self, nonce: str) -> DelegationNonceRecord | None:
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
        judgment: Mapping[str, Any] | None = None,
        fallback: bool = False,
        fallback_reason: str | None = None,
    ) -> None:
        clean_nonce = _identifier(nonce, label="nonce", limit=128)
        clean_fingerprint = _identifier(
            fingerprint,
            label="fingerprint",
            limit=160,
        )
        if type(accepted) is not bool or type(applied) is not bool:
            raise ValueError("accepted and applied must be exact booleans")
        before = _revision(revision_before, label="revision_before")
        after = _revision(revision_after, label="revision_after")
        if after < before or (not applied and after != before):
            raise ValueError("revision transition contradicts applied")
        if type(fallback) is not bool:
            raise ValueError("fallback must be an exact boolean")
        clean_error = (
            None
            if error_code is None
            else _identifier(error_code, label="error_code", limit=80)
        )
        clean_message = _public_text(message, limit=MAX_DELEGATION_FEEDBACK_CHARS)
        clean_judgment: dict[str, Any] | None = None
        if judgment is not None:
            if not isinstance(judgment, Mapping) or set(judgment) != {
                "outcome",
                "doctrine_code",
                "public_reason",
            }:
                raise ValueError("judgment fields are invalid")
            outcome = _identifier(judgment["outcome"], label="outcome", limit=40)
            doctrine = _identifier(
                judgment["doctrine_code"], label="doctrine_code", limit=80
            )
            if outcome not in _OUTCOMES or doctrine not in _DOCTRINES:
                raise ValueError("judgment values are invalid")
            clean_judgment = {
                "outcome": outcome,
                "doctrine_code": doctrine,
                "public_reason": _public_text(
                    judgment["public_reason"],
                    limit=180,
                ),
            }
        clean_fallback_reason = (
            None
            if fallback_reason is None
            else _identifier(fallback_reason, label="fallback_reason", limit=80)
        )
        if fallback and (
            not applied
            or clean_fallback_reason is None
            or clean_judgment is None
            or clean_judgment["outcome"] != "unmoved"
            or clean_judgment["doctrine_code"] != "insufficient_evidence"
        ):
            raise ValueError("fallback outcome is invalid")
        if not fallback and clean_fallback_reason is not None:
            raise ValueError("non-fallback result cannot have fallback_reason")
        self.processed_nonces[clean_nonce] = DelegationNonceRecord(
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
        self.feedback = {
            "kind": kind,
            "code": _identifier(code, label="feedback code", limit=80),
            "message": _public_text(message, limit=MAX_DELEGATION_FEEDBACK_CHARS),
        }

    def record_month_report(
        self,
        conversation_id: str,
        report: Mapping[str, Any],
    ) -> None:
        """Store one public-safe report while enforcing the thread bound."""

        clean_id = _identifier(
            conversation_id,
            label="conversation_id",
            limit=260,
        )
        if not isinstance(report, Mapping) or set(report) != {
            "schema",
            "month",
            "fallback",
            "fallback_reason",
            "error_code",
            "report_focus",
            "public_report",
        }:
            raise ValueError("month report fields are invalid")
        if report.get("schema") != {
            "name": "mwe.dushi_month_summary",
            "version": 1,
        }:
            raise ValueError("month report schema is invalid")
        month = _revision(report.get("month"), label="month")
        fallback = report.get("fallback")
        if type(fallback) is not bool:
            raise ValueError("month report fallback must be a boolean")
        fallback_reason = report.get("fallback_reason")
        error_code = report.get("error_code")
        clean_fallback_reason = (
            None
            if fallback_reason is None
            else _identifier(
                fallback_reason,
                label="fallback_reason",
                limit=80,
            )
        )
        clean_error = (
            None
            if error_code is None
            else _identifier(error_code, label="error_code", limit=80)
        )
        clean_report = {
            "schema": {"name": "mwe.dushi_month_summary", "version": 1},
            "month": month,
            "fallback": fallback,
            "fallback_reason": clean_fallback_reason,
            "error_code": clean_error,
            "report_focus": _identifier(
                report.get("report_focus"),
                label="report_focus",
                limit=80,
            ),
            "public_report": _public_text(
                report.get("public_report"),
                limit=320,
            ),
        }
        self.latest_report_by_thread[clean_id] = clean_report
        self.latest_report_by_thread.move_to_end(clean_id)
        while len(self.latest_report_by_thread) > self.thread_limit:
            self.latest_report_by_thread.popitem(last=False)

    def talks_used(self, conversation_id: str) -> int:
        return sum(
            1
            for row in self.conversations.get(conversation_id, ())
            if row.get("speaker") == "emperor"
        )

    def record_exchange(
        self,
        *,
        office_label: str,
        holder_name: str,
        argument: str,
        judgment: Mapping[str, Any],
        fallback: bool,
    ) -> None:
        conversation_id = self.conversation_id(office_label, holder_name)
        if self.talks_used(conversation_id) >= self.talk_limit:
            raise ValueError("delegation talk limit is exhausted")
        clean_argument = _public_text(argument, limit=MAX_DELEGATION_TURN_CHARS)
        clean_judgment = {
            "outcome": _identifier(judgment.get("outcome"), label="outcome", limit=40),
            "doctrine_code": _identifier(
                judgment.get("doctrine_code"), label="doctrine_code", limit=80
            ),
            "public_reason": _public_text(
                judgment.get("public_reason"),
                limit=180,
            ),
        }
        if (
            clean_judgment["outcome"] not in _OUTCOMES
            or clean_judgment["doctrine_code"] not in _DOCTRINES
        ):
            raise ValueError("judgment values are invalid")
        turns = self.conversations.setdefault(conversation_id, [])
        turns.extend(
            (
                {
                    "turn_number": self.next_turn_number,
                    "speaker": "emperor",
                    "speaker_label": "皇帝",
                    "text": clean_argument,
                    "outcome": None,
                    "doctrine_code": None,
                    "fallback": False,
                },
                {
                    "turn_number": self.next_turn_number + 1,
                    "speaker": "holder",
                    "speaker_label": holder_name,
                    "text": clean_judgment["public_reason"],
                    "outcome": clean_judgment["outcome"],
                    "doctrine_code": clean_judgment["doctrine_code"],
                    "fallback": bool(fallback),
                },
            )
        )
        self.next_turn_number += 2
        if len(turns) > self.turn_limit:
            del turns[: len(turns) - self.turn_limit]
        self.conversations.move_to_end(conversation_id)
        while len(self.conversations) > self.thread_limit:
            removed, _ = self.conversations.popitem(last=False)
            self.doctrine_by_thread.pop(removed, None)
            self.latest_report_by_thread.pop(removed, None)
        self.doctrine_by_thread[conversation_id] = clean_judgment["doctrine_code"]


def create_player_delegation_runtime_session(
    *,
    nonce_limit: int = DEFAULT_DELEGATION_NONCE_LIMIT,
    thread_limit: int = DEFAULT_DELEGATION_THREAD_LIMIT,
    turn_limit: int = DEFAULT_DELEGATION_TURN_LIMIT,
    talk_limit: int = DEFAULT_DELEGATION_TALK_LIMIT,
) -> PlayerDelegationRuntimeSession:
    return PlayerDelegationRuntimeSession(
        nonce_limit=nonce_limit,
        thread_limit=thread_limit,
        turn_limit=turn_limit,
        talk_limit=talk_limit,
    )


def reset_player_delegation_runtime_session(
    runtime: PlayerDelegationRuntimeSession,
) -> None:
    if type(runtime) is not PlayerDelegationRuntimeSession:
        raise TypeError("runtime must be a PlayerDelegationRuntimeSession")
    runtime.conversations.clear()
    runtime.processed_nonces.clear()
    runtime.feedback = None
    runtime.doctrine_by_thread.clear()
    runtime.latest_report_by_thread.clear()
    runtime.next_turn_number = 1


def restore_player_delegation_runtime_session(
    target: PlayerDelegationRuntimeSession,
    snapshot: PlayerDelegationRuntimeSession,
) -> None:
    if (
        type(target) is not PlayerDelegationRuntimeSession
        or type(snapshot) is not PlayerDelegationRuntimeSession
    ):
        raise TypeError("target and snapshot must be PlayerDelegationRuntimeSession")
    target.conversations = deepcopy(snapshot.conversations)
    target.processed_nonces = deepcopy(snapshot.processed_nonces)
    target.feedback = deepcopy(snapshot.feedback)
    target.doctrine_by_thread = deepcopy(snapshot.doctrine_by_thread)
    target.latest_report_by_thread = deepcopy(snapshot.latest_report_by_thread)
    target.next_turn_number = snapshot.next_turn_number
    target.nonce_limit = snapshot.nonce_limit
    target.thread_limit = snapshot.thread_limit
    target.turn_limit = snapshot.turn_limit
    target.talk_limit = snapshot.talk_limit


__all__ = [
    "DEFAULT_DELEGATION_NONCE_LIMIT",
    "DEFAULT_DELEGATION_TALK_LIMIT",
    "DEFAULT_DELEGATION_THREAD_LIMIT",
    "DEFAULT_DELEGATION_TURN_LIMIT",
    "DelegationNonceRecord",
    "PlayerDelegationRuntimeSession",
    "create_player_delegation_runtime_session",
    "reset_player_delegation_runtime_session",
    "restore_player_delegation_runtime_session",
]
