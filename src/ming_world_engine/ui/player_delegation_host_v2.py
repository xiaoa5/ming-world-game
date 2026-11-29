"""Strict production Host for the explicit PlayerDelegation V2 contract.

The V1 Host and its public bytes remain frozen.  This adapter accepts only an
exact V2 envelope, reuses the already-audited V1 command transaction after an
explicit internal schema translation, and always publishes a fresh V2 state.
There is no payload guessing and no V1-to-V2 input upgrade path.
"""

from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
from hashlib import sha256
import json
from typing import Any

from ming_world_engine.player.delegation_runtime import (
    PlayerDelegationRuntimeSession,
    restore_player_delegation_runtime_session,
)
from ming_world_engine.player.llm_runtime import PlayerLLMRuntimeSession
from ming_world_engine.player.session import PlayerSession

from .player_delegation_host_v1 import (
    PlayerDelegationEventV1ValidationError,
    dispatch_player_delegation_event_v1,
    validate_player_delegation_event_v1,
)
from .player_delegation_projection_v1 import PLAYER_DELEGATION_EVENT_SCHEMA_V1
from .player_delegation_projection_v2 import (
    PLAYER_DELEGATION_EVENT_RESULT_SCHEMA_V2,
    PLAYER_DELEGATION_EVENT_SCHEMA_V2,
    build_player_delegation_state_v2,
)


class PlayerDelegationEventV2ValidationError(ValueError):
    """Strict V2 envelope or payload validation failure."""


def _fingerprint(event: Mapping[str, Any]) -> str:
    canonical = json.dumps(
        event,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return sha256(canonical.encode("utf-8")).hexdigest()


def _guard_result(
    session: PlayerSession,
    runtime: PlayerDelegationRuntimeSession,
    *,
    duplicate: bool,
    error_code: str,
    message: str,
) -> dict[str, Any]:
    return {
        "schema": dict(PLAYER_DELEGATION_EVENT_RESULT_SCHEMA_V2),
        "accepted": False,
        "applied": False,
        "duplicate": duplicate,
        "player_revision_before": session.revision,
        "player_revision_after": session.revision,
        "error_code": error_code,
        "message": message,
        "state": build_player_delegation_state_v2(session, runtime),
        "judgment": None,
        "fallback": False,
        "fallback_reason": None,
        "staging_events": [],
    }


def _reject_unavailable_transfer(
    session: PlayerSession,
    runtime: PlayerDelegationRuntimeSession,
    *,
    legacy_event: Mapping[str, Any],
    nonce: str,
) -> dict[str, Any]:
    fingerprint = _fingerprint(legacy_event)
    previous = runtime.nonce_record(nonce)
    if previous is not None:
        if previous.fingerprint != fingerprint:
            return _guard_result(
                session,
                runtime,
                duplicate=False,
                error_code="nonce_conflict",
                message="该 nonce 已用于另一委任事件。",
            )
        return _guard_result(
            session,
            runtime,
            duplicate=True,
            error_code=previous.error_code or "delegation_event_unavailable",
            message="重复委任事件已安全忽略。",
        )

    candidate = deepcopy(runtime)
    message = "当前委任阶段不允许该操作。"
    candidate.set_feedback(
        kind="error",
        code="delegation_event_unavailable",
        message=message,
    )
    candidate.remember_nonce(
        nonce,
        fingerprint=fingerprint,
        accepted=False,
        applied=False,
        revision_before=session.revision,
        revision_after=session.revision,
        error_code="delegation_event_unavailable",
        message=message,
    )
    before = deepcopy(runtime)
    try:
        restore_player_delegation_runtime_session(runtime, candidate)
    except Exception:
        restore_player_delegation_runtime_session(runtime, before)
        return _guard_result(
            session,
            runtime,
            duplicate=False,
            error_code="delegation_transaction_failed",
            message="委任 transaction 提交失败，游戏与对话状态均已恢复。",
        )
    return _guard_result(
        session,
        runtime,
        duplicate=False,
        error_code="delegation_event_unavailable",
        message=message,
    )


def _transfer_available(
    session: PlayerSession,
    runtime: PlayerDelegationRuntimeSession,
) -> bool:
    state = build_player_delegation_state_v2(session, runtime)
    capabilities = state.get("capabilities")
    kinds = (
        capabilities.get("event_kinds", ())
        if isinstance(capabilities, Mapping)
        else ()
    )
    return "delegation_transfer_to_current_holder" in kinds


def _legacy_event(event: Any) -> dict[str, Any]:
    if type(event) is not dict or event.get("schema") != PLAYER_DELEGATION_EVENT_SCHEMA_V2:
        raise PlayerDelegationEventV2ValidationError(
            "unsupported delegation event version"
        )
    translated = deepcopy(event)
    translated["schema"] = dict(PLAYER_DELEGATION_EVENT_SCHEMA_V1)
    return translated


def validate_player_delegation_event_v2(
    event: Any,
) -> tuple[str, str, int, dict[str, Any]]:
    """Validate only an exact V2 event; never infer or upgrade a version."""

    try:
        return validate_player_delegation_event_v1(_legacy_event(event))
    except (PlayerDelegationEventV1ValidationError, TypeError, ValueError) as exc:
        raise PlayerDelegationEventV2ValidationError(str(exc)) from exc


def _invalid_result(
    session: PlayerSession,
    runtime: PlayerDelegationRuntimeSession,
) -> dict[str, Any]:
    return {
        "schema": dict(PLAYER_DELEGATION_EVENT_RESULT_SCHEMA_V2),
        "accepted": False,
        "applied": False,
        "duplicate": False,
        "player_revision_before": session.revision,
        "player_revision_after": session.revision,
        "error_code": "invalid_delegation_event",
        "message": "委任事件的 schema、字段或类型无效。",
        "state": build_player_delegation_state_v2(session, runtime),
        "judgment": None,
        "fallback": False,
        "fallback_reason": None,
        "staging_events": [],
    }


def dispatch_player_delegation_event_v2(
    session: PlayerSession,
    runtime: PlayerDelegationRuntimeSession,
    llm_runtime: PlayerLLMRuntimeSession,
    event: Any,
) -> dict[str, Any]:
    """Atomically apply one exact V2 event and publish only V2 output."""

    if type(session) is not PlayerSession:
        raise TypeError("session must be a PlayerSession")
    if type(runtime) is not PlayerDelegationRuntimeSession:
        raise TypeError("runtime must be a PlayerDelegationRuntimeSession")
    if type(llm_runtime) is not PlayerLLMRuntimeSession:
        raise TypeError("llm_runtime must be a PlayerLLMRuntimeSession")
    try:
        translated = _legacy_event(event)
        kind, nonce, expected_revision, _payload = validate_player_delegation_event_v1(
            translated
        )
    except (PlayerDelegationEventV2ValidationError, PlayerDelegationEventV1ValidationError):
        return _invalid_result(session, runtime)

    if (
        kind == "delegation_transfer_to_current_holder"
        and expected_revision == session.revision
        and not _transfer_available(session, runtime)
    ):
        return _reject_unavailable_transfer(
            session,
            runtime,
            legacy_event=translated,
            nonce=nonce,
        )

    result = deepcopy(
        dispatch_player_delegation_event_v1(
            session,
            runtime,
            llm_runtime,
            translated,
        )
    )
    result["schema"] = dict(PLAYER_DELEGATION_EVENT_RESULT_SCHEMA_V2)
    result["state"] = build_player_delegation_state_v2(session, runtime)
    return result


__all__ = [
    "PlayerDelegationEventV2ValidationError",
    "dispatch_player_delegation_event_v2",
    "validate_player_delegation_event_v2",
]
