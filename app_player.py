"""Formal Player App over Player V1, Deliberation V3, and Delegation V2.

The authoritative Streamlit game state is one ``PlayerSession``.  The formal
component receives only the public Player V1 objects plus the separate
host-only runtime projection; raw worlds, debug snapshots, provider secrets,
prompts, and feature toggles never cross the component boundary.

Run with::

    streamlit run app_player.py
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from collections.abc import MutableMapping
import hashlib
import os
from pathlib import Path
import sys
from typing import Any


_ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(_ROOT))
sys.path.insert(0, str(_ROOT / "src"))

import streamlit as st
import streamlit.components.v1 as components

from ming_world_engine.court.runtime import (
    PLAYER_COURT_EVENT_SCHEMA,
    PLAYER_COURT_EVENT_SCHEMA_V2,
    PlayerCourtRuntimeSession,
    create_player_court_runtime_session,
)
from ming_world_engine.domain.action_parser import parse_action
from ming_world_engine.domain.armies import canonical_army_reference
from ming_world_engine.domain.symbols import ACTION_CORE_IDS, CORE_ACTION_IDS
from ming_world_engine.player.actions import (
    required_action_fields,
    validate_structured_player_action,
)
from ming_world_engine.player.session import (
    PLAYER_EVENT_SCHEMA,
    PlayerSession,
    apply_player_event,
    create_player_session,
)
from ming_world_engine.player.llm_runtime import (
    PLAYER_HOST_EVENT_SCHEMA,
    PlayerLLMRuntimeSession,
    build_player_runtime_state_v1,
    create_player_llm_runtime_session,
)
from ming_world_engine.agents.source_aware_deliberation import (
    source_aware_runtime_view,
)
from ming_world_engine.player.deliberation_runtime import (
    PlayerDeliberationRuntimeSession,
    create_player_deliberation_runtime_session,
)
from ming_world_engine.player.delegation_runtime import (
    PlayerDelegationRuntimeSession,
    create_player_delegation_runtime_session,
)
from ming_world_engine.player.delegation_month_runtime import (
    DelegationMonthRuntimeSession,
    create_delegation_month_runtime_session,
)
from ming_world_engine.ui.player_contracts import (
    DEFAULT_PLAYER_PROFILE_ID,
    DEFAULT_PLAYER_SCENARIO_ID,
    build_player_bootstrap_v1,
    build_player_state_v1,
    player_state_v1_to_legacy_campaign_state,
    player_state_v1_to_legacy_main_ui_state,
)
from ming_world_engine.ui.click_edicts import ALLOWED_CLICK_KINDS
from ming_world_engine.ui.chatgpt_subscription_panel import render_chatgpt_subscription
from ming_world_engine.ui.player_court_host import dispatch_player_court_event
from ming_world_engine.ui.player_deliberation_host_v3 import (
    dispatch_player_deliberation_event_v3,
)
from ming_world_engine.ui.player_deliberation_projection_v3 import (
    PLAYER_DELIBERATION_EVENT_SCHEMA_V3,
    build_player_deliberation_state_v3,
)
from ming_world_engine.ui.player_delegation_host_v2 import (
    dispatch_player_delegation_event_v2,
)
from ming_world_engine.ui.player_delegation_projection_v2 import (
    PLAYER_DELEGATION_EVENT_SCHEMA_V2,
    build_player_delegation_state_v2,
)
from ming_world_engine.ui.player_court_integration import (
    build_player_court_component_state,
    component_callback_fingerprint,
)
from ming_world_engine.ui.player_runtime_host import (
    dispatch_player_component_event_with_runtime,
    dispatch_player_runtime_event,
)
from ming_world_engine.persistence.slot_store import FixedSlotStore, SLOT_IDS
from ming_world_engine.persistence.load_session import RestoredPlayerState
from ming_world_engine.ui.player_load_host import (
    HostGeneration, LoadReceipt, PlayerHostHandle, read_bounded_upload,
)
from ming_world_engine.ui.player_save_host import (
    build_current_save_preview,
    inspect_save_slot,
    read_save_slot_bundle,
    safe_inspection_preview,
    save_player_snapshot_v2 as save_player_snapshot,
)


DEFAULT_PLAYER_SEED = 0
DEFAULT_PLAYER_VIEW_MODE = "player_truth"
_PLAYER_SESSION_KEY = "player_session"
_LAST_EVENT_RESULT_KEY = "player_last_event_result"
_LAST_COMPONENT_NONCE_KEY = "player_last_component_nonce"
_PLAYER_RUNTIME_KEY = "player_llm_runtime"
_LAST_RUNTIME_RESULT_KEY = "player_last_runtime_result"
_LAST_RUNTIME_COMPONENT_NONCE_KEY = "player_last_runtime_component_nonce"
_PLAYER_COURT_RUNTIME_KEY = "player_court_runtime"
_LAST_COURT_RESULT_KEY = "player_last_court_result"
_LAST_COURT_CALLBACK_GUARD_KEY = "player_last_court_callback_guard"
_PLAYER_DELIBERATION_RUNTIME_KEY = "player_deliberation_runtime"
_LAST_DELIBERATION_RESULT_KEY = "player_last_deliberation_result"
_LAST_DELIBERATION_CALLBACK_GUARD_KEY = "player_last_deliberation_callback_guard"
_PLAYER_DELEGATION_RUNTIME_KEY = "player_delegation_runtime"
_PLAYER_DELEGATION_MONTH_RUNTIME_KEY = "player_delegation_month_runtime"
_LAST_DELEGATION_RESULT_KEY = "player_last_delegation_result"
_LAST_DELEGATION_CALLBACK_GUARD_KEY = "player_last_delegation_callback_guard"
_FORMAL_PLAYER_UI_VERSION = "1.11.6"
_SOURCE_DEMO_ENV = "MWE_HISTORICAL_SOURCE_GREP_IN_DELIBERATION"
_SAVE_ROOT_ENV = "MWE_SAVE_ROOT"
_SAVE_SLOT_LABELS = {"slot-1": "槽位一", "slot-2": "槽位二", "slot-3": "槽位三"}
_LAST_SAVE_RECEIPT_KEY = "player_last_save_receipt"
_LOAD_PREVIEW_REQUEST_KEY = "player_load_preview_requested"
_LOAD_PREVIEW_FEEDBACK_KEY = "player_load_preview_feedback"
_HOST_HANDLE_KEY = "player_host_generation_handle_v2"
_RECOVERY_VIEW_KEY = "player_recovery_view"
_OWNER_KEYS = {
    _PLAYER_SESSION_KEY: "player", _PLAYER_COURT_RUNTIME_KEY: "court",
    _PLAYER_DELIBERATION_RUNTIME_KEY: "deliberation",
    _PLAYER_DELEGATION_RUNTIME_KEY: "delegation",
    _PLAYER_DELEGATION_MONTH_RUNTIME_KEY: "delegation_month",
}
_LEGACY_HOST_KEYS = (*_OWNER_KEYS, _PLAYER_RUNTIME_KEY, _LAST_EVENT_RESULT_KEY,
    _LAST_COMPONENT_NONCE_KEY, _LAST_RUNTIME_RESULT_KEY, _LAST_RUNTIME_COMPONENT_NONCE_KEY,
    _LAST_COURT_RESULT_KEY, _LAST_COURT_CALLBACK_GUARD_KEY, _LAST_DELIBERATION_RESULT_KEY,
    _LAST_DELIBERATION_CALLBACK_GUARD_KEY, _LAST_DELEGATION_RESULT_KEY,
    _LAST_DELEGATION_CALLBACK_GUARD_KEY, _LAST_SAVE_RECEIPT_KEY, "_player_host_error")
_MAX_LEGACY_QUEUE_LENGTH = 64
_MAX_LEGACY_COMMAND_LENGTH = 256
_HTML_COMPONENTS_DIR = _ROOT / "src" / "ming_world_engine" / "ui" / "components"

_formal_player_component = components.declare_component(
    "mwe_formal_player_ui_v1",
    path=str(_HTML_COMPONENTS_DIR / "mwe_player_ui_v1"),
)


def _source_demo_enabled() -> bool:
    return os.environ.get(_SOURCE_DEMO_ENV, "").strip() == "1"


class _GenerationState(MutableMapping):
    """Compatibility names route to the aggregate, never stale legacy owners."""
    def __init__(self, generation: HostGeneration):
        self.generation = generation

    def __getitem__(self, key):
        if key in _OWNER_KEYS:
            return getattr(self.generation.state, _OWNER_KEYS[key])
        if key == _PLAYER_RUNTIME_KEY:
            return self.generation.llm
        return self.generation.notifications[key]

    def __setitem__(self, key, value):
        if key in _OWNER_KEYS:
            self.generation.state = replace(self.generation.state, **{_OWNER_KEYS[key]: value})
        elif key == _PLAYER_RUNTIME_KEY:
            self.generation.llm = value
        else:
            self.generation.notifications[key] = value

    def __delitem__(self, key):
        if key in _OWNER_KEYS or key == _PLAYER_RUNTIME_KEY:
            raise KeyError("state owners cannot be removed")
        del self.generation.notifications[key]

    def __iter__(self):
        return iter((*_OWNER_KEYS, _PLAYER_RUNTIME_KEY, *self.generation.notifications))

    def __len__(self):
        return 6 + len(self.generation.notifications)


def _host_state():
    handle = st.session_state.get(_HOST_HANDLE_KEY)
    return _GenerationState(handle.generation) if isinstance(handle, PlayerHostHandle) else st.session_state


def ensure_player_host_handle() -> PlayerHostHandle:
    current = st.session_state.get(_HOST_HANDLE_KEY)
    if isinstance(current, PlayerHostHandle):
        # Resume-safe cleanup of only the obsolete names owned by this Host.
        # A framework yield may interrupt this loop; the aggregate is already
        # authoritative and the next render completes any remaining removals.
        for key in _LEGACY_HOST_KEYS:
            st.session_state.pop(key, None)
        return current
    # One-time adoption supports an already open H5-A host without replacing
    # its live owners. Once published, the legacy keys are no longer authority.
    state = RestoredPlayerState(ensure_player_session(), ensure_player_court_runtime(),
        ensure_player_deliberation_runtime(), ensure_player_delegation_runtime(),
        ensure_player_delegation_month_runtime())
    runtime = ensure_player_runtime()
    notifications = {key: st.session_state[key] for key in _LEGACY_HOST_KEYS
        if key not in _OWNER_KEYS and key != _PLAYER_RUNTIME_KEY and key in st.session_state}
    handle = PlayerHostHandle(HostGeneration(state, runtime, notifications=notifications))
    st.session_state[_HOST_HANDLE_KEY] = handle
    for key in _LEGACY_HOST_KEYS:
        st.session_state.pop(key, None)
    return handle


def _publish_new_player(session: PlayerSession) -> None:
    handle = ensure_player_host_handle()
    deliberation = create_player_deliberation_runtime_session()
    deliberation.historical_source_grep_in_deliberation = _source_demo_enabled()
    handle.publish_new_game_locked(RestoredPlayerState(session, create_player_court_runtime_session(),
        deliberation, create_player_delegation_runtime_session(),
        create_delegation_month_runtime_session()))


@dataclass(frozen=True, slots=True)
class LegacyDispatchOutcome:
    """Result of adapting one frozen-component callback to V1 events."""

    session: PlayerSession
    handled: bool
    changed: bool
    result: Mapping[str, Any] | None = None
    error: str = ""


def _army_id(session: PlayerSession, reference: str | None) -> str:
    clean = str(reference or "").strip()
    canonical = canonical_army_reference(clean)
    armies = session.world.get("armies", {})
    if canonical in armies:
        return canonical
    if clean in armies:
        return clean
    for army_id, army in armies.items():
        if isinstance(army, Mapping) and str(army.get("name", "")).strip() == clean:
            return str(army_id)
    return canonical


def raw_command_to_player_payload(
    session: PlayerSession,
    command: str,
) -> dict[str, Any]:
    """Reverse one legacy command into the strict structured V1 action shape.

    Parser-only actions outside the V1 click surface are intentionally
    rejected.  This function is a host compatibility boundary, not a public
    raw-command event.
    """

    clean = str(command or "").strip()
    if not clean:
        raise ValueError("空命令")
    if len(clean) > _MAX_LEGACY_COMMAND_LENGTH:
        raise ValueError("命令过长")
    parsed = parse_action(clean)
    action_id = ACTION_CORE_IDS.get(parsed.kind)
    if not action_id or action_id not in CORE_ACTION_IDS:
        raise ValueError(f"命令不属于 PlayerAction V1：{parsed.kind}")
    canonical_kind = CORE_ACTION_IDS[action_id]
    if canonical_kind not in ALLOWED_CLICK_KINDS:
        raise ValueError(f"命令不属于 PlayerAction V1：{canonical_kind}")
    fields = set(required_action_fields(canonical_kind))
    payload: dict[str, Any] = {"action_id": action_id}
    if "region" in fields:
        if not parsed.province:
            raise ValueError(f"{canonical_kind} 缺少地区")
        payload["region"] = parsed.province
    if "army" in fields:
        payload["army"] = _army_id(session, parsed.actor)
    if "target" in fields:
        payload["target"] = _army_id(session, parsed.target)
    if "amount" in fields:
        payload["amount"] = int(parsed.amount)
    return payload


def build_player_event(
    session: PlayerSession,
    *,
    event: str,
    nonce: str,
    payload: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Build one strict V1 event against the session's current revision."""

    return {
        "schema": dict(PLAYER_EVENT_SCHEMA),
        "event": event,
        "nonce": nonce,
        "expected_revision": session.revision,
        "payload": dict(payload or {}),
    }


def _component_prefix(source: str, raw_nonce: str) -> str:
    digest = hashlib.sha256(f"{source}\0{raw_nonce}".encode("utf-8")).hexdigest()[:24]
    return f"ui:{digest}:"


def _component_was_processed(session: PlayerSession, prefix: str) -> bool:
    return any(nonce.startswith(prefix) for nonce in session.processed_nonces)


def _v1_nonce(prefix: str, session: PlayerSession, ordinal: int) -> str:
    return f"{prefix}r{session.revision}:{ordinal}"


def _apply_component_event(
    session: PlayerSession,
    *,
    prefix: str,
    ordinal: int,
    event: str,
    payload: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    return apply_player_event(
        session,
        build_player_event(
            session,
            event=event,
            nonce=_v1_nonce(prefix, session, ordinal),
            payload=payload,
        ),
    )


def _legacy_commands(
    value: Any,
    *,
    field_name: str,
) -> list[str]:
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise ValueError(f"{field_name} 必须是命令数组")
    if len(value) > _MAX_LEGACY_QUEUE_LENGTH:
        raise ValueError("命令队列过长")
    commands: list[str] = []
    for raw in value:
        if not isinstance(raw, str) or not raw.strip():
            raise ValueError(f"{field_name} 只能包含非空字符串")
        commands.append(raw.strip())
    return commands


def _prepare_legacy_queue(
    session: PlayerSession,
    commands: Sequence[str],
) -> list[tuple[dict[str, Any], str]]:
    prepared: list[tuple[dict[str, Any], str]] = []
    for command in commands:
        payload = raw_command_to_player_payload(session, command)
        validated = validate_structured_player_action(
            session.world,
            session.debug,
            session.observed,
            payload,
        )
        prepared.append((payload, validated.canonical_command))
    return prepared


def _sync_legacy_queue(
    session: PlayerSession,
    commands: Sequence[str],
    *,
    prefix: str,
    ordinal: int,
) -> tuple[int, dict[str, Any] | None, str]:
    """Map a frozen component queue to clear/add V1 events."""

    prepared = _prepare_legacy_queue(session, commands)
    desired = [canonical for _, canonical in prepared]
    current = [str(item.get("canonical_command", "")) for item in session.pending_orders]
    if desired == current:
        return ordinal, None, ""

    last_result: dict[str, Any] | None = None
    if current:
        last_result = _apply_component_event(
            session,
            prefix=prefix,
            ordinal=ordinal,
            event="queue_clear",
        )
        ordinal += 1
        if not last_result.get("accepted"):
            return ordinal, last_result, str(last_result.get("message", "队列清空失败"))

    for payload, _canonical in prepared:
        last_result = _apply_component_event(
            session,
            prefix=prefix,
            ordinal=ordinal,
            event="queue_add_action",
            payload=payload,
        )
        ordinal += 1
        if not last_result.get("accepted"):
            return ordinal, last_result, str(last_result.get("message", "命令入列失败"))
    return ordinal, last_result, ""


def dispatch_legacy_component_event(
    session: PlayerSession,
    event: Any,
    *,
    source: str,
) -> LegacyDispatchOutcome:
    """Strictly adapt one frozen HTML callback without exposing raw V1 events."""

    if not isinstance(event, Mapping):
        return LegacyDispatchOutcome(session, handled=False, changed=False)
    raw_nonce = str(event.get("nonce", "")).strip()
    if not raw_nonce:
        return LegacyDispatchOutcome(
            session,
            handled=False,
            changed=False,
            error="组件事件缺少 nonce。",
        )
    prefix = _component_prefix(source, raw_nonce)
    if _component_was_processed(session, prefix):
        return LegacyDispatchOutcome(session, handled=True, changed=False)

    kind = str(event.get("event", "")).strip()
    changed_before_result = False
    try:
        if kind == "ming_ui_add_order":
            payload = raw_command_to_player_payload(session, str(event.get("command", "")))
            result = _apply_component_event(
                session,
                prefix=prefix,
                ordinal=0,
                event="queue_add_action",
                payload=payload,
            )
        elif kind == "ming_ui_queue_changed":
            commands = _legacy_commands(
                event.get("pending_orders"),
                field_name="pending_orders",
            )
            _ordinal, result, error = _sync_legacy_queue(
                session,
                commands,
                prefix=prefix,
                ordinal=0,
            )
            if error:
                return LegacyDispatchOutcome(
                    session,
                    handled=True,
                    changed=bool(result and result.get("accepted")),
                    result=result,
                    error=error,
                )
            if result is None:
                return LegacyDispatchOutcome(session, handled=True, changed=False)
        elif kind == "ming_ui_execute_month":
            raw_orders = event.get(
                "orders",
                [item.get("canonical_command", "") for item in session.pending_orders],
            )
            commands = _legacy_commands(raw_orders, field_name="orders")
            ordinal, sync_result, error = _sync_legacy_queue(
                session,
                commands,
                prefix=prefix,
                ordinal=0,
            )
            if error:
                return LegacyDispatchOutcome(
                    session,
                    handled=True,
                    changed=bool(sync_result and sync_result.get("accepted")),
                    result=sync_result,
                    error=error,
                )
            changed_before_result = bool(sync_result and sync_result.get("accepted"))
            result = _apply_component_event(
                session,
                prefix=prefix,
                ordinal=ordinal,
                event="execute_month",
            )
        elif kind in {"ming_ui_campaign_choice", "ming_campaign_choice_confirm"}:
            result = _apply_component_event(
                session,
                prefix=prefix,
                ordinal=0,
                event="campaign_choice",
                payload={"choice_id": str(event.get("choice", "")).strip()},
            )
        elif kind == "ming_ui_new_game":
            seed = event.get("seed", session.seed)
            if isinstance(seed, bool) or not isinstance(seed, int):
                raise ValueError("seed 必须是整数")
            replacement = create_player_session(
                profile_id=session.profile_id,
                scenario_pack_id=session.scenario_pack_id,
                seed=seed,
                chapter_id=session.chapter_id,
                view_mode=session.view_mode,
                feature_overrides=session.feature_overrides,
                processed_nonce_limit=session.processed_nonce_limit,
                history_limit=session.history_limit,
            )
            marker = f"{prefix}r{session.revision}:host"
            replacement.processed_nonces[marker] = "host_new_game"
            replacement.feedback = {
                "kind": "notice",
                "code": "host_new_game",
                "message": f"已由 host 新建 seed={seed} 的玩家局。",
            }
            return LegacyDispatchOutcome(replacement, handled=True, changed=True)
        elif kind in {"ming_ui_toggle", "ming_ui_view_mode"}:
            # Frozen component controls are display-only here.  Technical run
            # settings are applied solely by creating a fresh PlayerSession.
            return LegacyDispatchOutcome(session, handled=True, changed=False)
        else:
            return LegacyDispatchOutcome(session, handled=False, changed=False)
    except (TypeError, ValueError) as exc:
        return LegacyDispatchOutcome(
            session,
            handled=True,
            changed=False,
            error=str(exc),
        )

    accepted = bool(result.get("accepted"))
    return LegacyDispatchOutcome(
        session,
        handled=True,
        changed=accepted or changed_before_result,
        result=result,
        error="" if accepted or result.get("duplicate") else str(result.get("message", "事件被拒绝")),
    )


def ensure_player_session() -> PlayerSession:
    """Return the sole authoritative game object held by Streamlit."""

    current = _host_state().get(_PLAYER_SESSION_KEY)
    if isinstance(current, PlayerSession):
        _host_state().setdefault(_LAST_EVENT_RESULT_KEY, None)
        _host_state().setdefault(_LAST_COMPONENT_NONCE_KEY, None)
        return current
    created = create_player_session(
        profile_id=DEFAULT_PLAYER_PROFILE_ID,
        scenario_pack_id=DEFAULT_PLAYER_SCENARIO_ID,
        seed=DEFAULT_PLAYER_SEED,
        view_mode=DEFAULT_PLAYER_VIEW_MODE,
    )
    _host_state()[_PLAYER_SESSION_KEY] = created
    _host_state()[_LAST_EVENT_RESULT_KEY] = None
    _host_state()[_LAST_COMPONENT_NONCE_KEY] = None
    return created


def ensure_player_runtime() -> PlayerLLMRuntimeSession:
    """Return the private, memory-only LLM runtime for this browser session."""

    current = _host_state().get(_PLAYER_RUNTIME_KEY)
    if isinstance(current, PlayerLLMRuntimeSession):
        _host_state().setdefault(_LAST_RUNTIME_RESULT_KEY, None)
        _host_state().setdefault(_LAST_RUNTIME_COMPONENT_NONCE_KEY, None)
        return current
    runtime = create_player_llm_runtime_session()
    _host_state()[_PLAYER_RUNTIME_KEY] = runtime
    _host_state()[_LAST_RUNTIME_RESULT_KEY] = None
    _host_state()[_LAST_RUNTIME_COMPONENT_NONCE_KEY] = None
    return runtime


def ensure_player_court_runtime() -> PlayerCourtRuntimeSession:
    """Return the private, game-specific Court runtime for this browser session."""

    current = _host_state().get(_PLAYER_COURT_RUNTIME_KEY)
    if isinstance(current, PlayerCourtRuntimeSession):
        _host_state().setdefault(_LAST_COURT_RESULT_KEY, None)
        _host_state().setdefault(_LAST_COURT_CALLBACK_GUARD_KEY, None)
        return current
    court_runtime = create_player_court_runtime_session()
    _host_state()[_PLAYER_COURT_RUNTIME_KEY] = court_runtime
    _host_state()[_LAST_COURT_RESULT_KEY] = None
    _host_state()[_LAST_COURT_CALLBACK_GUARD_KEY] = None
    return court_runtime


def _reset_player_court_runtime() -> PlayerCourtRuntimeSession:
    """Bind a fresh Court runtime to a newly created PlayerSession."""

    court_runtime = create_player_court_runtime_session()
    _host_state()[_PLAYER_COURT_RUNTIME_KEY] = court_runtime
    _host_state()[_LAST_COURT_RESULT_KEY] = None
    _host_state()[_LAST_COURT_CALLBACK_GUARD_KEY] = None
    return court_runtime


def ensure_player_deliberation_runtime() -> PlayerDeliberationRuntimeSession:
    """Return the private, game-bound transcript/replay runtime."""

    current = _host_state().get(_PLAYER_DELIBERATION_RUNTIME_KEY)
    if isinstance(current, PlayerDeliberationRuntimeSession):
        _host_state().setdefault(_LAST_DELIBERATION_RESULT_KEY, None)
        _host_state().setdefault(_LAST_DELIBERATION_CALLBACK_GUARD_KEY, None)
        return current
    runtime = create_player_deliberation_runtime_session()
    runtime.historical_source_grep_in_deliberation = _source_demo_enabled()
    _host_state()[_PLAYER_DELIBERATION_RUNTIME_KEY] = runtime
    _host_state()[_LAST_DELIBERATION_RESULT_KEY] = None
    _host_state()[_LAST_DELIBERATION_CALLBACK_GUARD_KEY] = None
    return runtime


def _reset_player_deliberation_runtime() -> PlayerDeliberationRuntimeSession:
    """Bind a fresh session-only deliberation runtime to a new game."""

    runtime = create_player_deliberation_runtime_session()
    runtime.historical_source_grep_in_deliberation = _source_demo_enabled()
    _host_state()[_PLAYER_DELIBERATION_RUNTIME_KEY] = runtime
    _host_state()[_LAST_DELIBERATION_RESULT_KEY] = None
    _host_state()[_LAST_DELIBERATION_CALLBACK_GUARD_KEY] = None
    return runtime


def ensure_player_delegation_runtime() -> PlayerDelegationRuntimeSession:
    """Return the private, game-bound delegation presentation runtime."""

    current = _host_state().get(_PLAYER_DELEGATION_RUNTIME_KEY)
    if isinstance(current, PlayerDelegationRuntimeSession):
        _host_state().setdefault(_LAST_DELEGATION_RESULT_KEY, None)
        _host_state().setdefault(_LAST_DELEGATION_CALLBACK_GUARD_KEY, None)
        return current
    runtime = create_player_delegation_runtime_session()
    _host_state()[_PLAYER_DELEGATION_RUNTIME_KEY] = runtime
    _host_state()[_LAST_DELEGATION_RESULT_KEY] = None
    _host_state()[_LAST_DELEGATION_CALLBACK_GUARD_KEY] = None
    return runtime


def ensure_player_delegation_month_runtime() -> DelegationMonthRuntimeSession:
    """Return the bounded, client-free Dushi monthly replay runtime."""

    current = _host_state().get(_PLAYER_DELEGATION_MONTH_RUNTIME_KEY)
    if isinstance(current, DelegationMonthRuntimeSession):
        return current
    runtime = create_delegation_month_runtime_session()
    _host_state()[_PLAYER_DELEGATION_MONTH_RUNTIME_KEY] = runtime
    return runtime


def _reset_player_delegation_runtimes() -> tuple[
    PlayerDelegationRuntimeSession,
    DelegationMonthRuntimeSession,
]:
    """Bind fresh delegation presentation and month runtimes to a new game."""

    presentation = create_player_delegation_runtime_session()
    month = create_delegation_month_runtime_session()
    _host_state()[_PLAYER_DELEGATION_RUNTIME_KEY] = presentation
    _host_state()[_PLAYER_DELEGATION_MONTH_RUNTIME_KEY] = month
    _host_state()[_LAST_DELEGATION_RESULT_KEY] = None
    _host_state()[_LAST_DELEGATION_CALLBACK_GUARD_KEY] = None
    return presentation, month


def _component_schema(event: Any) -> dict[str, Any] | None:
    if not isinstance(event, Mapping):
        return None
    schema = event.get("schema")
    return dict(schema) if isinstance(schema, Mapping) else None


def _default_save_root() -> Path:
    """Return the trusted Host-owned save root; never a Player input."""

    configured = os.environ.get(_SAVE_ROOT_ENV, "").strip()
    if configured:
        root = Path(configured).expanduser()
        if not root.is_absolute():
            raise ValueError(f"{_SAVE_ROOT_ENV} must be an absolute path")
        return root
    if os.name == "nt":
        local_app_data = os.environ.get("LOCALAPPDATA", "").strip()
        base = Path(local_app_data) if local_app_data else Path.home() / "AppData" / "Local"
    else:
        xdg_data_home = os.environ.get("XDG_DATA_HOME", "").strip()
        base = Path(xdg_data_home) if xdg_data_home else Path.home() / ".local" / "share"
    return base / "MingWorldEngine" / "saves" / "v1"


def _preview_lines(preview: Mapping[str, Any]) -> tuple[str, ...]:
    def activity_label(key: str) -> str:
        value = preview.get(key)
        return ("进行中" if value else "无") if type(value) is bool else "未知"

    return (
        f"月份：{preview.get('month', '—')} · 章节：{preview.get('chapter_title') or preview.get('chapter_id', '—')}",
        f"都城：{preview.get('capital', '—')} · Profile：{preview.get('profile_id', '—')}",
        "战役：{} · 军令：{}".format(
            activity_label("has_active_campaign"),
            activity_label("has_active_order"),
        ),
    )


def _render_save_surface(
    session: PlayerSession,
    court_runtime: PlayerCourtRuntimeSession,
    deliberation_runtime: PlayerDeliberationRuntimeSession,
    delegation_runtime: PlayerDelegationRuntimeSession,
    delegation_month_runtime: DelegationMonthRuntimeSession,
    *,
    store: FixedSlotStore | None = None,
) -> None:
    """Render the native save-only sidebar without touching gameplay events."""

    sidebar = getattr(st, "sidebar", None)
    if sidebar is None:
        # Keeps non-Streamlit Host fakes focused on the formal component seam.
        return
    try:
        fixed_store = store if store is not None else FixedSlotStore(_default_save_root())
    except (OSError, TypeError, ValueError):
        sidebar.error("存档目录不可用；未改变当前游戏。")
        return

    handle = ensure_player_host_handle()
    rendered = handle.generation
    widget_suffix = rendered.widget_suffix
    with sidebar.expander("存档 · Save / Load", expanded=False):
        st.caption(
            "进度不会自动保存。点击“保存当前局”后，请确认保存结果，并核对“槽位内存档”的月份。"
        )
        st.caption(
            "浏览器整页刷新可能进入新会话，未保存进度不会自动恢复。"
            "找回已保存进度：选择槽位 → 检查并预览读档 → 确认读档；读档后模型保持离线。"
        )
        slot_id = st.selectbox(
            "固定槽位",
            SLOT_IDS,
            format_func=lambda slot: _SAVE_SLOT_LABELS[slot],
            key="h5a_save_slot" + widget_suffix,
        )
        _render_load_surface(fixed_store, slot_id)

        current_preview = build_current_save_preview(session).public_record()
        st.markdown("**当前局预览**")
        for line in _preview_lines(current_preview):
            st.caption(line)

        slot_view = inspect_save_slot(fixed_store, slot_id)
        if not slot_view.exists:
            st.info("该槽位尚无存档。")
        elif slot_view.valid:
            st.markdown("**槽位内存档**")
            for line in _preview_lines(dict(slot_view.preview or {})):
                st.caption(line)
        else:
            st.warning(slot_view.message)

        confirm_overwrite = False
        if slot_view.exists:
            confirm_overwrite = st.checkbox(
                "确认覆盖该槽位（不可撤销）",
                value=False,
                key=f"h5a_confirm_{slot_id}" + widget_suffix,
            )
        if st.button("保存当前局", key="h5a_save_submit" + widget_suffix, use_container_width=True):
            with handle.mutation(rendered) as admitted:
                if not admitted:
                    st.warning("当前局正在处理另一操作，未开始保存。")
                    return
                receipt = save_player_snapshot(
                    session, court_runtime, deliberation_runtime, delegation_runtime,
                    delegation_month_runtime, fixed_store, slot_id=slot_id,
                    confirm_overwrite=confirm_overwrite,
                )
            _host_state()[_LAST_SAVE_RECEIPT_KEY] = receipt.public_record()
            st.rerun()

        raw_receipt = _host_state().get(_LAST_SAVE_RECEIPT_KEY)
        if isinstance(raw_receipt, Mapping) and raw_receipt.get("slot_id") == slot_id:
            if raw_receipt.get("accepted"):
                st.success(str(raw_receipt.get("message", "存档成功。")))
                if raw_receipt.get("warning"):
                    st.warning(str(raw_receipt["warning"]))
            elif raw_receipt.get("status") == "rejected":
                st.warning(str(raw_receipt.get("message", "存档请求被拒绝。")))
            else:
                st.error(str(raw_receipt.get("message", "存档失败。")))

        if slot_view.valid:
            try:
                download_bytes = read_save_slot_bundle(fixed_store, slot_id)
            except (OSError, TypeError, ValueError):
                st.warning("槽位内容当前无法安全下载。")
            else:
                st.download_button(
                    "下载该槽位 .mwesave",
                    data=download_bytes,
                    file_name=f"ming-world-engine-{slot_id}.mwesave",
                    mime="application/zip",
                    key=f"h5a_download_{slot_id}" + widget_suffix,
                    use_container_width=True,
                )
        st.caption("新保存使用 V2，保留原执行顺序；V1 仅检查、预览和下载，不提供迁移。")


def _request_load_preview(rendered: HostGeneration) -> None:
    """Latch one native click before the next render can yield again."""
    rendered.notifications[_LOAD_PREVIEW_REQUEST_KEY] = True


def _render_load_surface(store: FixedSlotStore, slot_id: str) -> None:
    # Small legacy test hosts need not implement receiver widgets. The formal
    # Streamlit host always supplies the native, receiver-bounded uploader.
    if not callable(getattr(st, "file_uploader", None)):
        return
    handle = ensure_player_host_handle()
    rendered = handle.generation
    epoch = rendered.widget_identity
    notices = rendered.notifications
    source = st.radio("读档来源", ("当前固定槽位", "导入 .mwesave"), key=f"h5b_source_{epoch}")
    upload_mode = source == "导入 .mwesave"
    uploaded = None
    if upload_mode:
        uploaded = st.file_uploader("选择存档（最多 4 MiB）", type=["mwesave"],
            accept_multiple_files=False, key=f"h5b_upload_{epoch}")
    # Fixed slots share one enabled control so a previous empty slot cannot
    # disable a click meant for the newly selected slot.
    st.button(
        "检查并预览读档",
        disabled=upload_mode and uploaded is None,
        key=f"h5b_prepare_{epoch}",
        on_click=_request_load_preview,
        args=(rendered,),
    )

    handle.invalidate_changed_preview()
    source_id = "upload" if upload_mode else f"slot:{slot_id}"
    data = None
    read_error = False
    try:
        if uploaded is not None:
            data = read_bounded_upload(uploaded)
        elif not upload_mode and store.slot_exists(slot_id):
            data = store.read_slot_bytes(slot_id)
    except (OSError, ValueError, TypeError):
        read_error = True
    digest = hashlib.sha256(data).hexdigest() if data is not None else ""
    selection = (source_id, digest)
    pending = handle.pending
    if pending is not None and (pending.source_id, pending.bundle_sha256) != selection:
        handle.cancel()
    if notices.pop(_LOAD_PREVIEW_REQUEST_KEY, False):
        # Avoid framework calls between consuming the click and publishing the
        # validation result, so an intervening rerun cannot drop either one.
        if data is not None:
            receipt = handle.prepare(data, source_id=source_id)
        elif read_error:
            receipt = LoadReceipt(False, "load_invalid_source", "输入不可用或超过安全上限。")
        else:
            message = "请先选择要导入的存档。" if upload_mode else "该槽位没有可预览的存档。"
            receipt = LoadReceipt(False, "load_empty_source", message)
        notices[_LOAD_PREVIEW_FEEDBACK_KEY] = (selection, receipt)
    pending = handle.pending
    feedback = notices.get(_LOAD_PREVIEW_FEEDBACK_KEY)
    if feedback is not None:
        feedback_selection, receipt = feedback
        if feedback_selection != selection or (receipt.accepted and pending is None):
            notices.pop(_LOAD_PREVIEW_FEEDBACK_KEY)
        elif receipt.accepted:
            st.info(receipt.message)
        else:
            st.warning(receipt.message)
    elif read_error:
        st.warning("输入不可用或超过安全上限；当前局和槽位未改变。")
    if pending is not None:
        source_label = "导入存档" if pending.source_id == "upload" else _SAVE_SLOT_LABELS[slot_id]
        st.markdown(f"**待恢复存档预览 · {source_label} · V2**")
        for line in _preview_lines(safe_inspection_preview(pending.loaded.inspection) or {}):
            st.caption(line)
        confirmed = st.checkbox("确认以此存档替换当前局（未保存进度将丢失）",
            key=f"h5b_confirm_{pending.token}")
        if st.button("确认读档", disabled=not confirmed, key=f"h5b_commit_{pending.token}"):
            receipt = handle.commit(token=pending.token, source_id=source_id, source_digest=digest)
            if receipt.accepted:
                st.rerun()
                return
            st.warning(receipt.message)
        if st.button("取消读档", key=f"h5b_cancel_{pending.token}"):
            handle.cancel()
            notices.pop(_LOAD_PREVIEW_FEEDBACK_KEY, None)
            st.rerun()
            return
    if handle.last_receipt is not None:
        st.success(handle.last_receipt.message)
        if handle.last_receipt.warning_code:
            st.warning("旧模型资源的释放未能确认；新局已恢复且保持离线。")


def _render_settings(session: PlayerSession, bootstrap: Mapping[str, Any]) -> None:
    st.sidebar.header("技术开局设置")
    profiles = [dict(row) for row in bootstrap.get("profiles", ())]
    scenarios = [dict(row) for row in bootstrap.get("scenarios", ())]
    chapters = [dict(row) for row in bootstrap.get("chapters", ())]
    profile_ids = [row["id"] for row in profiles]
    scenario_ids = [row["id"] for row in scenarios]
    chapter_ids = [row["id"] for row in chapters]
    profile_labels = {row["id"]: row["label"] for row in profiles}
    scenario_labels = {row["id"]: row["label"] for row in scenarios}
    chapter_labels = {row["id"]: row["title"] for row in chapters}

    with st.sidebar.form("player_host_new_session"):
        profile_id = st.selectbox(
            "Profile",
            profile_ids,
            index=profile_ids.index(session.profile_id),
            format_func=lambda value: f"{profile_labels[value]} · {value}",
        )
        scenario_id = st.selectbox(
            "Scenario",
            scenario_ids,
            index=scenario_ids.index(session.scenario_pack_id),
            format_func=lambda value: f"{scenario_labels[value]} · {value}",
        )
        chapter_id = st.selectbox(
            "Chapter",
            chapter_ids,
            index=chapter_ids.index(session.chapter_id),
            format_func=lambda value: f"{chapter_labels[value]} · {value}",
        )
        seed = st.number_input("Seed", value=session.seed, step=1)
        view_mode = st.selectbox(
            "View mode",
            ("player_truth", "player_fog"),
            index=0 if session.view_mode == "player_truth" else 1,
        )
        submitted = st.form_submit_button("按设置新建 PlayerSession", use_container_width=True)
    st.sidebar.caption(
        "这些设置只在 host 新建 session 时生效；不会改动引擎默认 profile。"
    )
    if submitted:
        handle = ensure_player_host_handle()
        with handle.mutation(handle.generation) as admitted:
            if not admitted:
                st.warning("当前局正在处理另一操作，未开始新局。")
                return
            new_session = create_player_session(
                profile_id=profile_id, scenario_pack_id=scenario_id,
                seed=int(seed), chapter_id=chapter_id, view_mode=view_mode,
            )
            _publish_new_player(new_session)
        st.rerun()


def completed_chapter_display_v1(state: Mapping[str, Any]) -> dict[str, Any] | None:
    """Return the completed/failed chapter fields shown outside frozen HTML."""

    chapter = state.get("chapter")
    if not isinstance(chapter, Mapping) or chapter.get("status") == "active":
        return None
    summary = chapter.get("summary")
    if not isinstance(summary, Mapping):
        return None
    return {
        "status": str(summary.get("status", chapter.get("status", ""))),
        "major_outcome_label": str(summary.get("major_outcome_label", "")),
        "capital": str(summary.get("capital", "")),
        "treasury": summary.get("treasury"),
        "liao_pressure": summary.get("liao_pressure"),
        "campaign_count": int(summary.get("campaign_count", 0) or 0),
        "continue_available": bool(summary.get("continue_available", False)),
    }


def _render_chapter(state: Mapping[str, Any]) -> None:
    chapter = state["chapter"]
    calendar = state["calendar"]
    st.subheader(str(chapter["title"]))
    st.caption(str(chapter["subtitle"]))
    st.progress(float(calendar["chapter_progress"]))
    st.caption(
        f"章节进度：第 {calendar['month']} / {chapter['target_month']} 月 · "
        f"{chapter['status']}"
    )
    with st.expander("章节目标", expanded=False):
        for goal in chapter.get("goal_text", ()):
            st.write(f"- {goal}")
    completed = completed_chapter_display_v1(state)
    if completed is None:
        return
    message = completed["major_outcome_label"] or completed["status"]
    if completed["status"] == "failed":
        st.error(message)
    else:
        st.success(message)
    columns = st.columns(4)
    columns[0].metric("都城", completed["capital"] or "—")
    columns[1].metric("章节库银", completed["treasury"])
    columns[2].metric("辽东压力", completed["liao_pressure"])
    columns[3].metric("已结战役", completed["campaign_count"])
    if completed["continue_available"]:
        st.caption("章节已经完成；本局仍可继续走向既有 96 月长局终局。")


def _render_receipts(state: Mapping[str, Any]) -> None:
    receipt = state.get("receipt")
    if not isinstance(receipt, Mapping):
        return
    st.subheader("结构化回执")
    month = receipt.get("month")
    if isinstance(month, Mapping):
        cols = st.columns(4)
        cols[0].metric("执行月", int(month.get("execution_month", 0)))
        cols[1].metric("月末", int(month.get("month_after", 0)))
        cols[2].metric("旨意净支出", round(float(month.get("spent", 0.0)), 2))
        st.caption("税收、军饷等常例收支另计。")
        cols[3].metric("触发卡", len(month.get("fired_cards", ())))
        commands = [str(value) for value in month.get("commands_submitted", ())]
        confirmations = [str(value) for value in month.get("confirmations", ())]
        if commands:
            st.write("本月命令：" + "；".join(commands))
        if confirmations:
            with st.expander("执行确认", expanded=False):
                for confirmation in confirmations:
                    st.write(f"- {confirmation}")
        st.caption(
            f"事件 {len(month.get('fired_events', ())) } · "
            f"旨意 {len(month.get('executed_edicts', ())) } · "
            f"奏报 {len(month.get('delivered_messages', ())) }"
        )
    campaign = receipt.get("campaign")
    if isinstance(campaign, Mapping) and (
        not isinstance(month, Mapping) or campaign.get("month_after", 0) >= month.get("month_after", 0)
    ):
        text = (
            f"{campaign.get('choice_label', '战役决断')} · "
            f"{'已结案' if campaign.get('resolved') else '进行中'}"
        )
        st.write(text)
        battle = campaign.get("battle")
        if isinstance(battle, Mapping):
            st.caption(
                f"战果：{battle.get('outcome', '—')} · {battle.get('summary', '')}"
            )


def _render_recent_history(state: Mapping[str, Any]) -> None:
    history = state.get("history", ())
    if not history:
        return
    with st.expander("最近进程", expanded=False):
        for row in reversed(list(history)[-8:]):
            if row.get("kind") == "month":
                st.write(
                    f"- 月份 {row.get('execution_month')} → {row.get('month_after')} · "
                    f"旨意净支出 {row.get('spent', 0)}"
                )
            else:
                st.write(
                    f"- {row.get('choice_label', '战役决断')} · "
                    f"{'已结算' if row.get('resolved') else '进行中'}"
                )


def _render_outcome(state: Mapping[str, Any]) -> None:
    outcome = state.get("outcome")
    if not isinstance(outcome, Mapping):
        return
    st.error("本局已终结；执行与队列操作已禁用。")
    labels = {
        "outcome": "结局",
        "reason": "原因",
        "survival_months": "存续月数",
        "capital": "都城",
        "treasury": "库银",
        "leader": "主政者",
    }
    for key, label in labels.items():
        if outcome.get(key) is not None:
            st.write(f"{label}：{outcome[key]}")


def _legacy_campaign_component_state(state: Mapping[str, Any]) -> dict[str, Any] | None:
    """Finish the public-to-frozen-component shape conversion."""

    legacy = player_state_v1_to_legacy_campaign_state(state)
    if legacy is None:
        return None
    for option in legacy.get("options", ()):
        if not isinstance(option, dict):
            continue
        option["receipt"] = [
            [str(row.get("subject", "")), str(row.get("effect", ""))]
            for row in option.get("receipt", ())
            if isinstance(row, Mapping)
        ]
    return legacy


def _handle_component_outcome(outcome: LegacyDispatchOutcome) -> None:
    if outcome.error and outcome.changed:
        _host_state()["_player_host_error"] = outcome.error
    elif outcome.error:
        st.error(outcome.error)
    if outcome.changed:
        _host_state()[_PLAYER_SESSION_KEY] = outcome.session
        st.rerun()


def _request_display_recheck(generation_identity: str) -> None:
    """Request a fresh view, never replay the interrupted component value.

    The native button runs before the next ScriptRunner render. Only a bounded
    presentation marker is changed; the original operation still owns its lock.
    A late recovery click from an older game cannot affect the current game.
    """
    handle = st.session_state.get(_HOST_HANDLE_KEY)
    if not isinstance(handle, PlayerHostHandle):
        return
    if handle.generation.widget_identity != generation_identity:
        return
    previous = st.session_state.get(_RECOVERY_VIEW_KEY)
    count = previous[1] if isinstance(previous, tuple) and previous[0] == generation_identity else 0
    st.session_state[_RECOVERY_VIEW_KEY] = (generation_identity, count + 1)


def _formal_component_key(generation: HostGeneration) -> str:
    """Keep a recovered view stable across ordinary reruns, outside game state."""
    recovery = st.session_state.get(_RECOVERY_VIEW_KEY)
    if isinstance(recovery, tuple) and recovery[0] == generation.widget_identity:
        return f"{generation.component_key}:display:{recovery[1]}"
    return generation.component_key


def _render_busy_recovery(handle: PlayerHostHandle) -> None:
    generation_identity = handle.generation.widget_identity
    st.subheader("当前局正在处理上一操作")
    st.info(
        "请稍候，再点击“重新检查 / 恢复显示”。若操作仍在处理，会继续显示此提示；"
        "结束后将重新显示当前会话。"
    )
    st.button(
        "重新检查 / 恢复显示",
        key=f"player_display_recheck:{generation_identity}",
        on_click=_request_display_recheck,
        args=(generation_identity,),
    )
    st.caption(
        "此按钮不会重新提交上一操作，也不代表上一操作成功。恢复后请核对实际结果；"
        "界面中尚未提交的输入和展开状态可能丢失。"
    )
    st.caption(
        "请先使用上面的按钮，不要用浏览器整页刷新代替。整页刷新可能进入新会话，"
        "未保存进度不会自动恢复。当前忙碌时不能保存或读档；恢复后可在侧栏"
        "“存档 · Save / Load”保存，或预览并确认读取已有存档。"
    )


def main() -> None:
    st.set_page_config(
        page_title="Ming World Engine · Player App",
        layout="wide",
        initial_sidebar_state="collapsed",
    )
    st.markdown(
        """
        <style>
        #MainMenu, header[data-testid="stHeader"], footer { visibility: hidden; }
        header[data-testid="stHeader"] [data-testid="stExpandSidebarButton"] {
            visibility: visible !important;
        }
        [data-testid="stMainBlockContainer"] {
            max-width: 100%;
            padding: 0;
        }
        iframe[data-testid="stCustomComponentV1"][title$=".mwe_formal_player_ui_v1"] {
            height: min(900px, calc(100vh - 16px)) !important;
            max-height: min(900px, calc(100vh - 16px)) !important;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )
    handle = ensure_player_host_handle()
    with handle.render_scope() as render_admitted:
        if not render_admitted:
            _render_busy_recovery(handle)
            return
        rendered_generation = handle.generation
        session = ensure_player_session()
        runtime = ensure_player_runtime()
        court_runtime = ensure_player_court_runtime()
        deliberation_runtime = ensure_player_deliberation_runtime()
        delegation_runtime = ensure_player_delegation_runtime()
        delegation_month_runtime = ensure_player_delegation_month_runtime()
        _render_save_surface(
            session,
            court_runtime,
            deliberation_runtime,
            delegation_runtime,
            delegation_month_runtime,
        )
        if not handle.accepts_epoch(rendered_generation):
            return
        render_chatgpt_subscription(handle)
        bootstrap = build_player_bootstrap_v1()
        state = build_player_state_v1(session)
        last_event_result = _host_state().get(_LAST_EVENT_RESULT_KEY)
        last_component_nonce = _host_state().get(_LAST_COMPONENT_NONCE_KEY)
        last_runtime_result = _host_state().get(_LAST_RUNTIME_RESULT_KEY)
        last_runtime_nonce = _host_state().get(_LAST_RUNTIME_COMPONENT_NONCE_KEY)
        last_court_result = _host_state().get(_LAST_COURT_RESULT_KEY)
        last_court_callback_guard = _host_state().get(
            _LAST_COURT_CALLBACK_GUARD_KEY
        )
        last_deliberation_result = _host_state().get(_LAST_DELIBERATION_RESULT_KEY)
        last_deliberation_callback_guard = _host_state().get(
            _LAST_DELIBERATION_CALLBACK_GUARD_KEY
        )
        last_delegation_result = _host_state().get(_LAST_DELEGATION_RESULT_KEY)
        last_delegation_callback_guard = _host_state().get(
            _LAST_DELEGATION_CALLBACK_GUARD_KEY
        )
        event = _formal_player_component(
            bootstrap=bootstrap,
            state=state,
            event_result=last_event_result,
            runtime_state=build_player_runtime_state_v1(runtime),
            runtime_result=last_runtime_result,
            court_state=build_player_court_component_state(session, court_runtime),
            court_result=last_court_result,
            deliberation_state=build_player_deliberation_state_v3(
                session,
                deliberation_runtime,
            ),
            deliberation_result=last_deliberation_result,
            delegation_state=build_player_delegation_state_v2(
                session,
                delegation_runtime,
            ),
            delegation_result=last_delegation_result,
            config={
                "package_version": _FORMAL_PLAYER_UI_VERSION,
                "component_mode": "production",
            },
            key=_formal_component_key(rendered_generation),
            default=None,
        )
        if not handle.accepts_epoch(rendered_generation):
            return
        # All result envelopes are one-render notifications. The current backend
        # projections remain authoritative on every subsequent render, while the
        # local result values below still classify a sticky callback exactly once.
        _host_state()[_LAST_EVENT_RESULT_KEY] = None
        _host_state()[_LAST_RUNTIME_RESULT_KEY] = None
        _host_state()[_LAST_COURT_RESULT_KEY] = None
        _host_state()[_LAST_DELIBERATION_RESULT_KEY] = None
        _host_state()[_LAST_DELEGATION_RESULT_KEY] = None
        if event is None:
            return
        with handle.mutation(rendered_generation) as admitted:
            if not admitted:
                st.warning("当前局正在处理另一操作，请稍后重试。")
                return
            schema = _component_schema(event)
            if schema == PLAYER_HOST_EVENT_SCHEMA:
                raw_nonce = event.get("nonce") if isinstance(event, Mapping) else None
                if isinstance(raw_nonce, str) and raw_nonce:
                    runtime_callback_guard = raw_nonce
                else:
                    runtime_callback_guard = "invalid:" + hashlib.sha256(
                        repr(event).encode("utf-8", errors="replace")
                    ).hexdigest()
                if runtime_callback_guard == last_runtime_nonce:
                    return
                runtime_result = dispatch_player_runtime_event(session, runtime, event)
                _host_state()[_LAST_RUNTIME_RESULT_KEY] = runtime_result
                _host_state()[_LAST_RUNTIME_COMPONENT_NONCE_KEY] = runtime_callback_guard
                st.rerun()
            if schema in (PLAYER_COURT_EVENT_SCHEMA, PLAYER_COURT_EVENT_SCHEMA_V2):
                court_callback_guard = component_callback_fingerprint(event)
                if court_callback_guard == last_court_callback_guard:
                    return
                court_result = dispatch_player_court_event(
                    session,
                    court_runtime,
                    runtime,
                    event,
                )
                _host_state()[_LAST_COURT_RESULT_KEY] = court_result
                _host_state()[_LAST_COURT_CALLBACK_GUARD_KEY] = court_callback_guard
                st.rerun()
            if schema == PLAYER_DELIBERATION_EVENT_SCHEMA_V3:
                callback_guard = component_callback_fingerprint(event)
                if callback_guard == last_deliberation_callback_guard:
                    return
                result = dispatch_player_deliberation_event_v3(
                    session,
                    deliberation_runtime,
                    source_aware_runtime_view(
                        runtime,
                        enabled=(
                            deliberation_runtime.historical_source_grep_in_deliberation
                        ),
                    ),
                    event,
                )
                _host_state()[_LAST_DELIBERATION_RESULT_KEY] = result
                _host_state()[_LAST_DELIBERATION_CALLBACK_GUARD_KEY] = callback_guard
                st.rerun()
                return
            if schema == PLAYER_DELEGATION_EVENT_SCHEMA_V2:
                callback_guard = component_callback_fingerprint(event)
                if callback_guard == last_delegation_callback_guard:
                    return
                result = dispatch_player_delegation_event_v2(
                    session,
                    delegation_runtime,
                    runtime,
                    event,
                )
                _host_state()[_LAST_DELEGATION_RESULT_KEY] = result
                _host_state()[_LAST_DELEGATION_CALLBACK_GUARD_KEY] = callback_guard
                st.rerun()
                return
            if schema != PLAYER_EVENT_SCHEMA:
                st.error("正式 Player UI 返回了不支持的事件 schema。")
                return

            old_session = session
            outcome = dispatch_player_component_event_with_runtime(
                session,
                runtime,
                event,
                delegation_month_runtime=delegation_month_runtime,
                delegation_presentation_runtime=delegation_runtime,
                last_event_result=last_event_result,
                last_component_nonce=(
                    last_component_nonce if isinstance(last_component_nonce, str) else None
                ),
            )
            if outcome.wiring_error:
                st.error(outcome.wiring_error)
            if not outcome.rerun_required:
                return
            if outcome.session is not old_session:
                _publish_new_player(outcome.session)
            else:
                _host_state()[_PLAYER_SESSION_KEY] = outcome.session
            _host_state()[_LAST_EVENT_RESULT_KEY] = outcome.event_result
            _host_state()[_LAST_COMPONENT_NONCE_KEY] = outcome.last_component_nonce
            st.rerun()


if __name__ == "__main__":
    main()
