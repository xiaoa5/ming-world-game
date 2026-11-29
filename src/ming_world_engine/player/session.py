"""Revisioned, replay-safe controller for the human player loop."""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass, field
import json
import random
from collections.abc import Callable
from typing import Any

from ming_world_engine.agents.dialogue_memory import ensure_dialogue_memory_state
from ming_world_engine.agents.edict_delivery import ensure_edict_delivery_state
from ming_world_engine.agents.fact_triples import ensure_fact_state
from ming_world_engine.agents.messages import ensure_message_state
from ming_world_engine.agents.power_agent_runtime import ensure_power_agent_state
from ming_world_engine.agents.relations import ensure_relation_state
from ming_world_engine.debugging.snapshot import debug_snapshot
from ming_world_engine.deliberation.action_governance import (
    get_action_governance_spec,
)
from ming_world_engine.deliberation.governed_action_execution import (
    PolicyLockedError,
    require_action_policy_authorization,
)
from ming_world_engine.domain.action_parser import parse_action
from ming_world_engine.domain.symbols import ACTION_CORE_IDS
from ming_world_engine.observation.visibility import observed_snapshot, reset_observer
from ming_world_engine.rules.delegated_command import DelegatedCommandActiveError
from ming_world_engine.rules.transport import TransportSourceExhaustedError
from ming_world_engine.simulation.observer_mode import ensure_observer_mode_state
from ming_world_engine.simulation.world_factory import create_world

from .actions import StructuredPlayerAction, validate_structured_player_action
from .application import (
    PlayerCampaignResult,
    PlayerMonthResult,
    execute_player_month,
    resolve_player_campaign_choice,
)
from .chapters import DEFAULT_CHAPTER_ID, get_chapter_spec


PLAYER_EVENT_SCHEMA = {"name": "mwe.player_event", "version": 1}
PLAYER_EVENT_RESULT_SCHEMA = {"name": "mwe.player_event_result", "version": 1}
PLAYER_VIEW_MODES = frozenset({"player_truth", "player_fog"})
PLAYER_EVENT_KINDS = frozenset(
    {
        "queue_add_action",
        "queue_remove",
        "queue_move",
        "queue_clear",
        "execute_month",
        "campaign_choice",
        "new_game",
    }
)
DEFAULT_PROCESSED_NONCE_LIMIT = 256
DEFAULT_HISTORY_LIMIT = 24

MonthExecutor = Callable[
    [dict[str, Any], random.Random, list[str]],
    PlayerMonthResult,
]

_EVENT_PAYLOAD_FIELDS: dict[str, tuple[frozenset[str], frozenset[str]]] = {
    "queue_add_action": (
        frozenset({"action_id"}),
        frozenset({"action_id", "region", "army", "target", "amount"}),
    ),
    "queue_remove": (frozenset({"queue_id"}), frozenset({"queue_id"})),
    "queue_move": (
        frozenset({"queue_id", "to_index"}),
        frozenset({"queue_id", "to_index"}),
    ),
    "queue_clear": (frozenset(), frozenset()),
    "execute_month": (frozenset(), frozenset()),
    "campaign_choice": (frozenset({"choice_id"}), frozenset({"choice_id"})),
    "new_game": (
        frozenset(),
        frozenset(
            {
                "profile_id",
                "scenario_pack_id",
                "seed",
                "chapter_id",
                "view_mode",
            }
        ),
    ),
}


@dataclass(slots=True)
class PlayerSession:
    """Backend-only mutable session; raw world/RNG are never serialized."""

    world: dict[str, Any]
    rng: random.Random
    profile_id: str
    scenario_pack_id: str
    seed: int
    chapter_id: str
    view_mode: str
    feature_overrides: dict[str, bool] = field(default_factory=dict)
    pending_orders: list[dict[str, Any]] = field(default_factory=list)
    revision: int = 0
    processed_nonces: OrderedDict[str, str] = field(default_factory=OrderedDict)
    observed: dict[str, Any] = field(default_factory=dict)
    observed_month: int = 0
    debug: dict[str, Any] = field(default_factory=dict)
    last_month_receipt: PlayerMonthResult | None = None
    last_campaign_result: PlayerCampaignResult | None = None
    recent_history: list[dict[str, Any]] = field(default_factory=list)
    feedback: dict[str, Any] = field(
        default_factory=lambda: {"kind": "notice", "code": "session_created", "message": "新局已建立。"}
    )
    next_queue_number: int = 1
    processed_nonce_limit: int = DEFAULT_PROCESSED_NONCE_LIMIT
    history_limit: int = DEFAULT_HISTORY_LIMIT


def _initialize_world_state(world: dict[str, Any]) -> None:
    ensure_message_state(world)
    ensure_edict_delivery_state(world)
    ensure_dialogue_memory_state(world)
    ensure_relation_state(world)
    ensure_fact_state(world)
    ensure_power_agent_state(world)
    ensure_observer_mode_state(world)


def create_player_session(
    *,
    profile_id: str = "playable_core_candidate_v0",
    scenario_pack_id: str = "balanced_base",
    seed: int = 0,
    chapter_id: str = DEFAULT_CHAPTER_ID,
    view_mode: str = "player_truth",
    feature_overrides: Mapping[str, Any] | None = None,
    processed_nonce_limit: int = DEFAULT_PROCESSED_NONCE_LIMIT,
    history_limit: int = DEFAULT_HISTORY_LIMIT,
) -> PlayerSession:
    """Create a deterministic Player App session without changing engine defaults."""

    if isinstance(seed, bool) or not isinstance(seed, int):
        raise ValueError("seed must be an integer")
    if view_mode not in PLAYER_VIEW_MODES:
        raise ValueError(f"unknown player view mode: {view_mode!r}")
    if isinstance(processed_nonce_limit, bool) or processed_nonce_limit < 1:
        raise ValueError("processed_nonce_limit must be >= 1")
    if isinstance(history_limit, bool) or history_limit < 1:
        raise ValueError("history_limit must be >= 1")
    get_chapter_spec(chapter_id)
    world = create_world(
        profile_id=profile_id,
        scenario_pack_id=scenario_pack_id,
        seed=seed,
        feature_overrides=feature_overrides,
    )
    _initialize_world_state(world)
    reset_observer(world)
    observed = observed_snapshot(world)
    debug = debug_snapshot(world, [], [])
    return PlayerSession(
        world=world,
        rng=random.Random(seed),
        profile_id=profile_id,
        scenario_pack_id=scenario_pack_id,
        seed=seed,
        chapter_id=chapter_id,
        view_mode=view_mode,
        feature_overrides=dict(feature_overrides or {}),
        observed=observed,
        observed_month=int(world.get("month", 0) or 0),
        debug=debug,
        processed_nonce_limit=processed_nonce_limit,
        history_limit=history_limit,
    )


def _refresh_snapshots(
    session: PlayerSession,
    *,
    fired_cards: tuple[str, ...] | list[str] = (),
    fired_events: tuple[Any, ...] | list[Any] = (),
) -> None:
    """Refresh truth every change and observed memory at most once per month."""

    month = int(session.world.get("month", 0) or 0)
    if session.observed_month != month:
        session.observed = observed_snapshot(session.world)
        session.observed_month = month
    session.debug = debug_snapshot(
        session.world,
        list(fired_cards),
        list(fired_events),
    )


def _append_history(session: PlayerSession, row: dict[str, Any]) -> None:
    session.recent_history.append(row)
    if len(session.recent_history) > session.history_limit:
        del session.recent_history[: len(session.recent_history) - session.history_limit]


def _record_month_history(session: PlayerSession, result: PlayerMonthResult) -> None:
    _append_history(
        session,
        {
            "kind": "month",
            "execution_month": result.execution_month,
            "month_after": result.month_after,
            "commands": list(result.commands_submitted),
            "confirmations": list(result.confirmations),
            "fired_cards": list(result.fired_cards),
            "spent": round(float(result.spent), 4),
            "executed_edict_count": len(result.executed_edicts),
            "delivered_message_count": len(result.delivered_messages),
        },
    )


def _record_campaign_history(session: PlayerSession, result: PlayerCampaignResult) -> None:
    step_result = result.step_result
    _append_history(
        session,
        {
            "kind": "campaign",
            "execution_month": result.execution_month,
            "month_after": result.month_after,
            "choice_id": result.choice_id,
            "status": str(step_result.get("status", "")),
            "resolved": bool(step_result.get("resolved", False)),
        },
    )


def _event_fingerprint(event: Mapping[str, Any]) -> str:
    return json.dumps(event, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _remember_nonce(session: PlayerSession, nonce: str, fingerprint: str) -> None:
    session.processed_nonces[nonce] = fingerprint
    session.processed_nonces.move_to_end(nonce)
    while len(session.processed_nonces) > session.processed_nonce_limit:
        session.processed_nonces.popitem(last=False)


def _validate_payload_types(kind: str, payload: Mapping[str, Any]) -> None:
    for field_name in ("action_id", "region", "army", "target", "queue_id", "choice_id"):
        if field_name in payload and (
            not isinstance(payload[field_name], str) or not payload[field_name].strip()
        ):
            raise ValueError(f"{field_name} must be a non-empty string")
    for field_name in ("amount", "to_index", "seed"):
        if field_name in payload and (
            isinstance(payload[field_name], bool) or not isinstance(payload[field_name], int)
        ):
            raise ValueError(f"{field_name} must be an integer")
    for field_name in ("profile_id", "scenario_pack_id", "chapter_id", "view_mode"):
        if field_name in payload and (
            not isinstance(payload[field_name], str) or not payload[field_name].strip()
        ):
            raise ValueError(f"{field_name} must be a non-empty string")


def _validate_event(event: Any) -> tuple[str, str, int, dict[str, Any]]:
    if not isinstance(event, Mapping):
        raise ValueError("event must be an object")
    if any(not isinstance(key, str) for key in event):
        raise ValueError("event field names must be strings")
    expected_top = {"schema", "event", "nonce", "expected_revision", "payload"}
    if set(event) != expected_top:
        unknown = set(event).difference(expected_top)
        missing = expected_top.difference(event)
        details = []
        if unknown:
            details.append(f"unknown fields: {', '.join(sorted(unknown))}")
        if missing:
            details.append(f"missing fields: {', '.join(sorted(missing))}")
        raise ValueError("; ".join(details))
    schema = event["schema"]
    if not isinstance(schema, Mapping) or dict(schema) != PLAYER_EVENT_SCHEMA:
        raise ValueError("unsupported player event schema")
    kind = event["event"]
    if not isinstance(kind, str) or kind not in PLAYER_EVENT_KINDS:
        raise ValueError(f"unknown event: {kind!r}")
    nonce = event["nonce"]
    if not isinstance(nonce, str) or not nonce.strip() or len(nonce) > 128:
        raise ValueError("nonce must be a non-empty string of at most 128 characters")
    revision = event["expected_revision"]
    if isinstance(revision, bool) or not isinstance(revision, int) or revision < 0:
        raise ValueError("expected_revision must be a non-negative integer")
    payload = event["payload"]
    if not isinstance(payload, Mapping):
        raise ValueError("payload must be an object")
    if any(not isinstance(key, str) for key in payload):
        raise ValueError("payload field names must be strings")
    required, allowed = _EVENT_PAYLOAD_FIELDS[kind]
    unknown = set(payload).difference(allowed)
    missing = required.difference(payload)
    if unknown:
        raise ValueError(f"unknown payload fields: {', '.join(sorted(unknown))}")
    if missing:
        raise ValueError(f"missing payload fields: {', '.join(sorted(missing))}")
    normalized = dict(payload)
    _validate_payload_types(kind, normalized)
    return kind, nonce.strip(), revision, normalized


def _state(session: PlayerSession) -> dict[str, Any]:
    from ming_world_engine.ui.player_contracts import build_player_state_v1

    return build_player_state_v1(session)


def _event_result(
    session: PlayerSession,
    *,
    accepted: bool,
    duplicate: bool,
    revision_before: int,
    error_code: str | None,
    message: str,
) -> dict[str, Any]:
    return {
        "schema": dict(PLAYER_EVENT_RESULT_SCHEMA),
        "accepted": accepted,
        "duplicate": duplicate,
        "revision_before": revision_before,
        "revision_after": session.revision,
        "error_code": error_code,
        "message": message,
        "state": _state(session),
    }


def _reject(
    session: PlayerSession,
    *,
    revision_before: int,
    code: str,
    message: str,
) -> dict[str, Any]:
    return _event_result(
        session,
        accepted=False,
        duplicate=False,
        revision_before=revision_before,
        error_code=code,
        message=message,
    )


def _accept(
    session: PlayerSession,
    *,
    revision_before: int,
    nonce: str,
    fingerprint: str,
    code: str,
    message: str,
) -> dict[str, Any]:
    session.revision += 1
    session.feedback = {"kind": "notice", "code": code, "message": message}
    _remember_nonce(session, nonce, fingerprint)
    return _event_result(
        session,
        accepted=True,
        duplicate=False,
        revision_before=revision_before,
        error_code=None,
        message=message,
    )


def build_player_queue_item(
    action: StructuredPlayerAction,
    *,
    queue_id: str,
) -> dict[str, Any]:
    """Build the canonical Player queue row from one backend-validated action."""

    if not isinstance(action, StructuredPlayerAction):
        raise TypeError("action must be a StructuredPlayerAction")
    if not isinstance(queue_id, str) or not queue_id.strip():
        raise ValueError("queue_id must be a non-empty string")
    return {
        "queue_id": queue_id.strip(),
        "action_id": action.action_id,
        "label": action.label,
        "canonical_command": action.canonical_command,
        "structured_payload": {
            key: value
            for key, value in action.structured_payload.items()
            if key != "action_id"
        },
        "validation_status": "valid",
        "validation_message": "",
        "estimated_cost": action.estimated_cost,
    }


def _queue_add(session: PlayerSession, payload: dict[str, Any]) -> str:
    action = validate_structured_player_action(
        session.world,
        session.debug,
        session.observed,
        payload,
    )
    queue_id = f"q-{session.next_queue_number:04d}"
    queue_item = build_player_queue_item(action, queue_id=queue_id)
    session.pending_orders.append(queue_item)
    session.next_queue_number += 1
    return f"已加入队列：{action.label}。"


def _queue_index(session: PlayerSession, queue_id: str) -> int:
    for index, item in enumerate(session.pending_orders):
        if item.get("queue_id") == queue_id:
            return index
    raise ValueError(f"unknown queue_id: {queue_id}")


def _queue_remove(session: PlayerSession, payload: dict[str, Any]) -> str:
    index = _queue_index(session, payload["queue_id"])
    item = session.pending_orders.pop(index)
    return f"已移除队列项：{item['label']}。"


def _queue_move(session: PlayerSession, payload: dict[str, Any]) -> str:
    index = _queue_index(session, payload["queue_id"])
    to_index = payload["to_index"]
    if to_index < 0 or to_index >= len(session.pending_orders):
        raise ValueError("to_index is outside the current queue")
    if to_index == index:
        raise ValueError("queue item is already at to_index")
    item = session.pending_orders.pop(index)
    session.pending_orders.insert(to_index, item)
    return f"已调整队列顺序：{item['label']}。"


def _queue_clear(session: PlayerSession) -> str:
    if not session.pending_orders:
        raise ValueError("queue is already empty")
    session.pending_orders.clear()
    return "已清空行动队列。"


def _execute_month(
    session: PlayerSession,
    month_executor: MonthExecutor,
) -> tuple[str | None, str]:
    try:
        for item in session.pending_orders:
            action = parse_action(str(item["canonical_command"]))
            action_id = ACTION_CORE_IDS.get(action.kind)
            if action_id is not None:
                try:
                    get_action_governance_spec(action_id)
                except ValueError:
                    pass
                else:
                    require_action_policy_authorization(session.world, action_id)
    except PolicyLockedError as exc:
        return str(exc.code), str(exc)

    world_before = deepcopy(session.world)
    rng_before = session.rng.getstate()
    pending_before = deepcopy(session.pending_orders)
    observed_before = deepcopy(session.observed)
    observed_month_before = session.observed_month
    debug_before = deepcopy(session.debug)
    receipt_before = session.last_month_receipt
    history_before = deepcopy(session.recent_history)

    def restore() -> None:
        session.world.clear()
        session.world.update(world_before)
        session.rng.setstate(rng_before)
        session.pending_orders[:] = pending_before
        session.observed = observed_before
        session.observed_month = observed_month_before
        session.debug = debug_before
        session.last_month_receipt = receipt_before
        session.recent_history[:] = history_before

    try:
        result = month_executor(
            session.world,
            session.rng,
            [item["canonical_command"] for item in session.pending_orders],
        )
    except Exception:
        restore()
        return "internal_execution_error", "月份执行异常，世界状态未改变。"
    if result.error is not None:
        restore()
        return result.error.code, result.error.message

    try:
        session.last_month_receipt = result
        session.pending_orders.clear()
        _refresh_snapshots(
            session,
            fired_cards=result.fired_cards,
            fired_events=result.fired_events,
        )
        if result.month_after != result.execution_month:
            _record_month_history(session, result)
    except Exception:
        restore()
        return "internal_execution_error", "月份收尾异常，世界状态未改变。"
    return None, f"第 {result.execution_month} 月行动已执行。"


def _current_campaign_choices(world: Mapping[str, Any]) -> dict[str, str]:
    active = world.get("active_campaign")
    if not isinstance(active, Mapping):
        return {}
    pending = active.get("pending_decision")
    if not isinstance(pending, Mapping):
        return {}
    return {
        str(option.get("id", "")): str(option.get("label") or "")
        for option in pending.get("options", ())
        if isinstance(option, Mapping) and str(option.get("id", ""))
    }


def _campaign_choice(session: PlayerSession, payload: dict[str, Any]) -> tuple[str | None, str]:
    choice_id = payload["choice_id"]
    choice_label = _current_campaign_choices(session.world).get(choice_id)
    if choice_label is None:
        return "invalid_campaign_choice", "当前战役没有该选项。"
    world_before = deepcopy(session.world)
    try:
        result = resolve_player_campaign_choice(session.world, choice_id)
    except Exception:
        session.world.clear()
        session.world.update(world_before)
        return "internal_campaign_error", "战役选择执行异常，世界状态未改变。"
    if result.error is not None:
        session.world.clear()
        session.world.update(world_before)
        return result.error.code, result.error.message

    session.last_campaign_result = result
    receipt = session.last_month_receipt
    _refresh_snapshots(
        session,
        fired_cards=receipt.fired_cards if receipt else (),
        fired_events=receipt.fired_events if receipt else (),
    )
    _record_campaign_history(session, result)
    if result.month_advanced and receipt is not None:
        _record_month_history(session, receipt)
    return None, f"战役选择已受理：{choice_label}。" if choice_label else "战役选择已受理。"


def apply_player_event(
    session: PlayerSession,
    event: Any,
    *,
    month_executor: MonthExecutor | None = None,
) -> dict[str, Any]:
    """Apply one strict V1 event atomically and return a V1 result with state."""

    revision_before = session.revision
    try:
        kind, nonce, expected_revision, payload = _validate_event(event)
    except ValueError as exc:
        return _reject(
            session,
            revision_before=revision_before,
            code="invalid_event",
            message=str(exc),
        )

    fingerprint = _event_fingerprint(event)
    previous = session.processed_nonces.get(nonce)
    if previous is not None:
        if previous != fingerprint:
            return _reject(
                session,
                revision_before=revision_before,
                code="nonce_conflict",
                message="该 nonce 已用于另一事件。",
            )
        return _event_result(
            session,
            accepted=False,
            duplicate=True,
            revision_before=revision_before,
            error_code=None,
            message="重复事件已忽略。",
        )
    if expected_revision != session.revision:
        return _reject(
            session,
            revision_before=revision_before,
            code="stale_revision",
            message=f"事件 revision {expected_revision} 已过期；当前为 {session.revision}。",
        )

    active_campaign = isinstance(session.world.get("active_campaign"), dict)
    game_over = bool(session.world.get("game_over"))
    if kind == "new_game":
        return _reject(
            session,
            revision_before=revision_before,
            code="host_new_game_required",
            message="new_game 由 host 创建新的 PlayerSession。",
        )
    if active_campaign and kind != "campaign_choice":
        return _reject(
            session,
            revision_before=revision_before,
            code="active_campaign",
            message="战役未处理完，当前只能提交 campaign_choice。",
        )
    if game_over and kind != "new_game":
        return _reject(
            session,
            revision_before=revision_before,
            code="game_over",
            message="完整长局已经结束，不能再修改本局。",
        )
    if kind == "campaign_choice" and not active_campaign:
        return _reject(
            session,
            revision_before=revision_before,
            code="no_active_campaign",
            message="当前没有进行中的战役。",
        )

    try:
        if kind == "queue_add_action":
            message = _queue_add(session, payload)
        elif kind == "queue_remove":
            message = _queue_remove(session, payload)
        elif kind == "queue_move":
            message = _queue_move(session, payload)
        elif kind == "queue_clear":
            message = _queue_clear(session)
        elif kind == "execute_month":
            error_code, message = _execute_month(
                session,
                month_executor or execute_player_month,
            )
            if error_code is not None:
                return _reject(
                    session,
                    revision_before=revision_before,
                    code=error_code,
                    message=message,
                )
        elif kind == "campaign_choice":
            error_code, message = _campaign_choice(session, payload)
            if error_code is not None:
                return _reject(
                    session,
                    revision_before=revision_before,
                    code=error_code,
                    message=message,
                )
        else:  # guarded by _validate_event
            raise AssertionError(kind)
    except PolicyLockedError as exc:
        return _reject(
            session,
            revision_before=revision_before,
            code=str(exc.code),
            message=str(exc),
        )
    except DelegatedCommandActiveError as exc:
        return _reject(
            session,
            revision_before=revision_before,
            code=exc.code,
            message=str(exc),
        )
    except TransportSourceExhaustedError as exc:
        return _reject(
            session,
            revision_before=revision_before,
            code=exc.code,
            message=str(exc),
        )
    except ValueError as exc:
        return _reject(
            session,
            revision_before=revision_before,
            code="event_rejected",
            message=str(exc),
        )

    return _accept(
        session,
        revision_before=revision_before,
        nonce=nonce,
        fingerprint=fingerprint,
        code=kind,
        message=message,
    )


__all__ = [
    "DEFAULT_HISTORY_LIMIT",
    "DEFAULT_PROCESSED_NONCE_LIMIT",
    "PLAYER_EVENT_KINDS",
    "PLAYER_EVENT_RESULT_SCHEMA",
    "PLAYER_EVENT_SCHEMA",
    "PLAYER_VIEW_MODES",
    "MonthExecutor",
    "PlayerSession",
    "apply_player_event",
    "build_player_queue_item",
    "create_player_session",
]
