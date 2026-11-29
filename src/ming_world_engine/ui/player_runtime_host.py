"""Strict host service for session-only Player LLM events.

The runtime host is deliberately separate from ``PlayerEventV1``.  It owns its
own nonce ledger, never increments ``PlayerSession.revision``, and exposes only
the allowlisted ``mwe.player_runtime`` projection built by
``player.llm_runtime``.
"""

from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass, fields
import hashlib
import json
from typing import Any

from ming_world_engine.agents.advisor_context import build_advisor_context
from ming_world_engine.agents.advisor_runner import ask_advisor
from ming_world_engine.agents.campaign_dushi_runner import ask_llm_campaign_decision
from ming_world_engine.court._session_snapshot import PlayerSessionSnapshot
from ming_world_engine.llm.smoke import run_json_smoke, run_text_smoke
from ming_world_engine.player.llm_runtime import (
    ADVISOR_MODES,
    CAMPAIGN_ASSISTANT_MODES,
    MAX_PUBLIC_MESSAGE_CHARS,
    OPPONENT_MODES,
    PLAYER_HOST_EVENT_RESULT_SCHEMA,
    PLAYER_HOST_EVENT_SCHEMA,
    RUNTIME_PROVIDERS,
    PlayerLLMRuntimeSession,
    RuntimeConfigurationError,
    apply_runtime_settings,
    build_player_runtime_state_v1,
    clear_runtime_settings,
    reset_runtime_game_outputs,
    sanitize_public_text,
    validate_runtime_settings,
)
from ming_world_engine.player.houjin_runtime import PlayerLLMMonthExecutor
from ming_world_engine.player.delegation_month_runtime import (
    DelegationMonthRuntimeSession,
    PlayerDelegationMonthExecutor,
)
from ming_world_engine.player.delegation_runtime import (
    PlayerDelegationRuntimeSession,
)
from ming_world_engine.player.session import (
    PLAYER_EVENT_RESULT_SCHEMA,
    PLAYER_EVENT_SCHEMA,
    PlayerSession,
)
from ming_world_engine.simulation.fingerprint import canonical_gameplay_hash
from ming_world_engine.tactical import campaign_view

from .player_contracts import build_player_state_v1
from .player_host import PlayerHostDispatchOutcome, dispatch_player_component_event


PLAYER_HOST_EVENT_KINDS = frozenset(
    {
        "llm_save_settings",
        "llm_test_connection",
        "llm_clear_settings",
        "llm_ask_advisor",
        "llm_campaign_advice",
    }
)
DEFAULT_ADVISOR_ID = "neige"
DEFAULT_ADVISOR_QUESTION = "请据当前局势指出本月最急三事与一项建议。"
MAX_ADVISOR_QUESTION_CHARS = 600
MAX_CAMPAIGN_CHOICE_HINTS = 64
_ADVISOR_IDS = frozenset({"hubu", "bingbu", "neige", "silijian"})
_SETTINGS_FIELDS = frozenset(
    {
        "provider",
        "base_url",
        "model",
        "api_key",
        "timeout_s",
        "opponent_mode",
        "advisor_mode",
        "campaign_assistant",
    }
)
_ADVISOR_FIELDS = frozenset({"advisor_id", "question"})
_CAMPAIGN_FIELDS = frozenset({"campaign_id", "choice_ids"})


class HostEventValidationError(ValueError):
    """Stable validation failure that contains no inbound value."""


@dataclass(slots=True)
class _MonthPublicationSnapshot:
    """Identity-preserving rollback state for deferred month publications.

    Provider calls cannot be undone.  Delegation plan memos are intentionally
    excluded: they contain only bounded normalized output and reserve the
    already-spent logical call slot for a fresh-nonce retry.
    """

    month_summaries_ref: list[dict[str, Any]] | None
    month_summaries: list[dict[str, Any]] | None
    presentation_reports_ref: Any
    presentation_reports: Any
    opponent_summaries_ref: list[dict[str, Any]]
    opponent_summaries: list[dict[str, Any]]
    opponent_message: str
    opponent_status: str

    @classmethod
    def capture(
        cls,
        runtime: PlayerLLMRuntimeSession,
        delegation_month_runtime: DelegationMonthRuntimeSession | None,
        delegation_presentation_runtime: PlayerDelegationRuntimeSession | None,
    ) -> _MonthPublicationSnapshot:
        month_ref = (
            delegation_month_runtime._public_summaries
            if delegation_month_runtime is not None
            else None
        )
        reports_ref = (
            delegation_presentation_runtime.latest_report_by_thread
            if delegation_presentation_runtime is not None
            else None
        )
        return cls(
            month_summaries_ref=month_ref,
            month_summaries=deepcopy(month_ref) if month_ref is not None else None,
            presentation_reports_ref=reports_ref,
            presentation_reports=(
                deepcopy(reports_ref) if reports_ref is not None else None
            ),
            opponent_summaries_ref=runtime._opponent_result_summaries,
            opponent_summaries=deepcopy(runtime._opponent_result_summaries),
            opponent_message=runtime.message,
            opponent_status=runtime.status,
        )

    def restore(self, runtime: PlayerLLMRuntimeSession) -> None:
        if self.month_summaries_ref is not None:
            self.month_summaries_ref[:] = deepcopy(self.month_summaries or [])
        if self.presentation_reports_ref is not None:
            self.presentation_reports_ref.clear()
            self.presentation_reports_ref.update(
                deepcopy(self.presentation_reports or {})
            )
        self.opponent_summaries_ref[:] = deepcopy(self.opponent_summaries)
        runtime._opponent_result_summaries = self.opponent_summaries_ref
        runtime.message = self.opponent_message
        runtime.status = self.opponent_status


@dataclass(slots=True)
class _ReadOnlySessionSnapshot:
    """Full rollback snapshot plus the explicit C2 read-only assertions."""

    world_ref: dict[str, Any]
    world: dict[str, Any]
    world_hash: str
    month: int
    revision: int
    pending_orders: list[dict[str, Any]]
    rng_ref: Any
    rng_state: object
    other_fields: dict[str, Any]

    @classmethod
    def capture(cls, session: PlayerSession) -> _ReadOnlySessionSnapshot:
        other_fields = {
            item.name: deepcopy(getattr(session, item.name))
            for item in fields(session)
            if item.name not in {"world", "rng"}
        }
        return cls(
            world_ref=session.world,
            world=deepcopy(session.world),
            world_hash=canonical_gameplay_hash(session.world),
            month=int(session.world.get("month", 0) or 0),
            revision=session.revision,
            pending_orders=deepcopy(session.pending_orders),
            rng_ref=session.rng,
            rng_state=session.rng.getstate(),
            other_fields=other_fields,
        )

    def changed(self, session: PlayerSession) -> bool:
        try:
            current_hash = canonical_gameplay_hash(session.world)
        except Exception:
            return True
        explicit_change = any(
            (
                session.world is not self.world_ref,
                current_hash != self.world_hash,
                session.world != self.world,
                int(session.world.get("month", 0) or 0) != self.month,
                session.revision != self.revision,
                session.pending_orders != self.pending_orders,
                session.rng is not self.rng_ref,
                session.rng.getstate() != self.rng_state,
            )
        )
        if explicit_change:
            return True
        return any(
            getattr(session, name) != value
            for name, value in self.other_fields.items()
        )

    def restore(self, session: PlayerSession) -> None:
        self.world_ref.clear()
        self.world_ref.update(deepcopy(self.world))
        session.world = self.world_ref
        self.rng_ref.setstate(self.rng_state)
        session.rng = self.rng_ref
        for name, value in self.other_fields.items():
            setattr(session, name, deepcopy(value))


def _validate_string(
    value: Any,
    *,
    allow_empty: bool,
    max_length: int,
) -> str:
    if not isinstance(value, str):
        raise HostEventValidationError("invalid host event")
    clean = value.strip()
    if (
        (not allow_empty and not clean)
        or len(clean) > max_length
        or any(ord(char) < 32 for char in clean)
    ):
        raise HostEventValidationError("invalid host event")
    return clean


def _validate_settings_payload(payload: Mapping[str, Any]) -> dict[str, Any]:
    if set(payload) != _SETTINGS_FIELDS:
        raise HostEventValidationError("invalid host event")
    normalized = dict(payload)
    for name in _SETTINGS_FIELDS.difference({"timeout_s"}):
        max_length = 4_096 if name == "api_key" else 2_048
        normalized[name] = _validate_string(
            normalized[name],
            allow_empty=name in {"base_url", "model", "api_key"},
            max_length=max_length,
        )
    if (
        normalized["provider"] != payload["provider"]
        or normalized["opponent_mode"] != payload["opponent_mode"]
        or normalized["advisor_mode"] != payload["advisor_mode"]
        or normalized["campaign_assistant"] != payload["campaign_assistant"]
        or normalized["provider"] not in RUNTIME_PROVIDERS
        or normalized["opponent_mode"] not in OPPONENT_MODES
        or normalized["advisor_mode"] not in ADVISOR_MODES
        or normalized["campaign_assistant"] not in CAMPAIGN_ASSISTANT_MODES
    ):
        raise HostEventValidationError("invalid host event")
    timeout = normalized["timeout_s"]
    if (
        isinstance(timeout, bool)
        or not isinstance(timeout, (int, float))
        or not float(timeout).is_integer()
        or int(timeout) < 10
        or int(timeout) > 600
    ):
        raise HostEventValidationError("invalid host event")
    return normalized


def _validate_advisor_payload(payload: Mapping[str, Any]) -> dict[str, Any]:
    if not set(payload).issubset(_ADVISOR_FIELDS):
        raise HostEventValidationError("invalid host event")
    normalized: dict[str, Any] = {}
    if "advisor_id" in payload:
        advisor_id = _validate_string(
            payload["advisor_id"],
            allow_empty=True,
            max_length=32,
        )
        if payload["advisor_id"] != advisor_id or (
            advisor_id and advisor_id not in _ADVISOR_IDS
        ):
            raise HostEventValidationError("invalid host event")
        normalized["advisor_id"] = advisor_id
    if "question" in payload:
        normalized["question"] = _validate_string(
            payload["question"],
            allow_empty=True,
            max_length=MAX_ADVISOR_QUESTION_CHARS,
        )
    return normalized


def _validate_campaign_payload(payload: Mapping[str, Any]) -> dict[str, Any]:
    if not set(payload).issubset(_CAMPAIGN_FIELDS):
        raise HostEventValidationError("invalid host event")
    normalized: dict[str, Any] = {}
    if "campaign_id" in payload:
        normalized["campaign_id"] = _validate_string(
            payload["campaign_id"],
            allow_empty=True,
            max_length=128,
        )
    if "choice_ids" in payload:
        choice_ids = payload["choice_ids"]
        if (
            not isinstance(choice_ids, list)
            or len(choice_ids) > MAX_CAMPAIGN_CHOICE_HINTS
        ):
            raise HostEventValidationError("invalid host event")
        normalized_ids = [
            _validate_string(value, allow_empty=False, max_length=128)
            for value in choice_ids
        ]
        if len(set(normalized_ids)) != len(normalized_ids):
            raise HostEventValidationError("invalid host event")
        normalized["choice_ids"] = normalized_ids
    return normalized


def _validate_host_event(event: Any) -> tuple[str, str, dict[str, Any]]:
    if not isinstance(event, Mapping) or any(not isinstance(key, str) for key in event):
        raise HostEventValidationError("invalid host event")
    if set(event) != {"schema", "event", "nonce", "payload"}:
        raise HostEventValidationError("invalid host event")
    schema = event["schema"]
    if not isinstance(schema, Mapping) or dict(schema) != PLAYER_HOST_EVENT_SCHEMA:
        raise HostEventValidationError("invalid host event")
    kind = event["event"]
    if not isinstance(kind, str) or kind not in PLAYER_HOST_EVENT_KINDS:
        raise HostEventValidationError("invalid host event")
    nonce = _validate_string(event["nonce"], allow_empty=False, max_length=128)
    payload = event["payload"]
    if not isinstance(payload, Mapping) or any(
        not isinstance(key, str) for key in payload
    ):
        raise HostEventValidationError("invalid host event")

    if kind in {"llm_save_settings", "llm_test_connection"}:
        normalized = _validate_settings_payload(payload)
    elif kind == "llm_clear_settings":
        if payload:
            raise HostEventValidationError("invalid host event")
        normalized = {}
    elif kind == "llm_ask_advisor":
        normalized = _validate_advisor_payload(payload)
    else:
        normalized = _validate_campaign_payload(payload)
    return kind, nonce, normalized


def _event_fingerprint(kind: str, payload: Mapping[str, Any]) -> str:
    encoded = json.dumps(
        {"event": kind, "payload": payload},
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _result(
    runtime: PlayerLLMRuntimeSession,
    *,
    accepted: bool,
    error_code: str | None,
    message: str,
) -> dict[str, Any]:
    return {
        "schema": dict(PLAYER_HOST_EVENT_RESULT_SCHEMA),
        "accepted": bool(accepted),
        "error_code": error_code,
        "message": sanitize_public_text(
            message,
            secrets=(runtime.api_key,),
            limit=MAX_PUBLIC_MESSAGE_CHARS,
        ),
        "runtime_state": build_player_runtime_state_v1(runtime),
    }


def _connection_failure(error: Any) -> tuple[str, str]:
    """Classify untrusted provider failures into fixed public categories."""

    if isinstance(error, (TimeoutError,)):
        return "llm_timeout", "连接测试超时，请检查服务负载或超时设置。"
    diagnostic = str(error or "").lower()
    if any(token in diagnostic for token in ("timed out", "timeout")):
        return "llm_timeout", "连接测试超时，请检查服务负载或超时设置。"
    if any(
        token in diagnostic
        for token in (
            "http error 401",
            "http error 403",
            "unauthorized",
            "forbidden",
            "authentication",
            "invalid api key",
        )
    ):
        return "llm_auth_error", "连接认证失败，请检查 API key。"
    if "model" in diagnostic and any(
        token in diagnostic
        for token in ("not found", "unknown", "invalid", "does not exist", "unsupported")
    ):
        return "llm_model_error", "模型不可用，请检查模型名。"
    if any(
        token in diagnostic
        for token in (
            "network",
            "connection",
            "dns",
            "getaddrinfo",
            "urlopen",
            "http error 5",
            "http error 404",
        )
    ):
        return "llm_network_error", "无法连接 AI 服务，请检查服务地址与运行状态。"
    if any(
        token in diagnostic
        for token in (
            "invalid json",
            "invalid provider response",
            "invalid response",
            "parse error",
        )
    ):
        return "llm_protocol_error", "AI 服务返回了不符合约束的响应。"
    return "llm_provider_error", "AI 服务暂时不可用，请稍后重试。"


def _mark_connection_failure(
    runtime: PlayerLLMRuntimeSession,
    error: Any,
) -> tuple[str, str]:
    code, message = _connection_failure(error)
    runtime.connected = False
    runtime.status = "error"
    runtime.message = message
    return code, message


def _handle_save_settings(
    runtime: PlayerLLMRuntimeSession,
    payload: Mapping[str, Any],
) -> tuple[bool, str | None, str]:
    try:
        settings = apply_runtime_settings(runtime, payload)
    except RuntimeConfigurationError as exc:
        return False, exc.code, exc.public_message
    if settings.provider == "deterministic":
        return True, None, "已恢复确定性离线模式。"
    return True, None, runtime.message


def _handle_test_connection(
    runtime: PlayerLLMRuntimeSession,
    payload: Mapping[str, Any],
) -> tuple[bool, str | None, str]:
    try:
        settings = validate_runtime_settings(payload, runtime)
        if (
            settings.provider == "openai_compatible"
            and not settings.base_url.endswith("/v1")
        ):
            raise RuntimeConfigurationError(
                "invalid_base_url",
                "连接测试要求 Base URL 以 /v1 结束。",
            )
        apply_runtime_settings(runtime, payload)
    except RuntimeConfigurationError as exc:
        return False, exc.code, exc.public_message

    if settings.provider == "deterministic":
        return True, None, "确定性离线模式无需连接测试。"
    client = runtime.client
    if client is None:  # pragma: no cover - guarded by apply_runtime_settings
        code, message = _mark_connection_failure(runtime, "missing client")
        return False, code, message

    try:
        text_result = run_text_smoke(client)
    except Exception as exc:
        code, message = _mark_connection_failure(runtime, exc)
        return False, code, message
    if not text_result.get("ok"):
        error = text_result.get("error")
        if not error:
            runtime.connected = False
            runtime.status = "error"
            runtime.message = "AI 服务返回了不符合约束的文本。"
            return False, "llm_protocol_error", runtime.message
        code, message = _mark_connection_failure(runtime, error)
        return False, code, message

    try:
        json_result = run_json_smoke(client)
    except Exception as exc:
        code, message = _mark_connection_failure(runtime, exc)
        return False, code, message
    if not json_result.get("ok"):
        error = json_result.get("error")
        if not error:
            runtime.connected = False
            runtime.status = "error"
            runtime.message = "AI 服务返回了不符合约束的 JSON。"
            return False, "llm_protocol_error", runtime.message
        code, message = _mark_connection_failure(runtime, error)
        return False, code, message

    runtime.connected = True
    runtime.status = "ready"
    runtime.message = "连接测试通过。"
    return True, None, runtime.message


def _ensure_read_only(
    snapshot: _ReadOnlySessionSnapshot,
    session: PlayerSession,
) -> bool:
    try:
        changed = snapshot.changed(session)
    except Exception:
        snapshot.restore(session)
        return False
    if changed:
        snapshot.restore(session)
        return False
    return True


def _handle_advisor(
    session: PlayerSession,
    runtime: PlayerLLMRuntimeSession,
    payload: Mapping[str, Any],
) -> tuple[bool, str | None, str]:
    if runtime.advisor_mode != "llm":
        return False, "advisor_mode_off", "请先在 AI 设置中开启首辅问策。"
    if not runtime.connected or runtime.client is None or runtime.config is None:
        return False, "llm_not_connected", "请先完成 AI 连接测试。"

    advisor_id = str(payload.get("advisor_id") or DEFAULT_ADVISOR_ID)
    question = str(payload.get("question") or "").strip() or DEFAULT_ADVISOR_QUESTION
    snapshot = _ReadOnlySessionSnapshot.capture(session)
    try:
        context = build_advisor_context(
            deepcopy(session.debug),
            deepcopy(session.observed),
            advisor_id,
        )
        response = ask_advisor(
            runtime.client,
            advisor_id=advisor_id,
            context=context,
            question=question,
            temperature=runtime.config.temperature,
            max_tokens=min(runtime.config.max_output_tokens, 1_200),
        )
    except Exception as exc:
        unchanged = _ensure_read_only(snapshot, session)
        if not unchanged:
            return False, "read_only_violation", "问策未通过只读检查，游戏状态已恢复。"
        code, _ = _connection_failure(exc)
        return False, code, "首辅问策暂时不可用，游戏状态未改变。"
    if not _ensure_read_only(snapshot, session):
        return False, "read_only_violation", "问策未通过只读检查，游戏状态已恢复。"
    if response.error:
        code, _ = _connection_failure(response.error)
        return False, code, "首辅问策暂时不可用，游戏状态未改变。"

    runtime.set_advisor_answer(response.answer)
    if not runtime.advisor_answer:
        return False, "llm_protocol_error", "首辅未返回可显示的答复。"
    runtime.message = "首辅问策已返回。"
    return True, None, runtime.message


def _campaign_options(view: Mapping[str, Any]) -> list[dict[str, str]]:
    pending = view.get("pending_decision")
    if not isinstance(pending, Mapping):
        return []
    options: list[dict[str, str]] = []
    for option in pending.get("options", ()):
        if not isinstance(option, Mapping):
            continue
        option_id = str(option.get("id", "")).strip()
        if not option_id:
            continue
        options.append(
            {
                "id": option_id,
                "label": str(option.get("label", option_id)).strip() or option_id,
            }
        )
    return options


def _handle_campaign_advice(
    session: PlayerSession,
    runtime: PlayerLLMRuntimeSession,
    payload: Mapping[str, Any],
) -> tuple[bool, str | None, str]:
    if runtime.campaign_assistant != "llm_advice":
        return False, "campaign_assistant_off", "请先在 AI 设置中开启督师参详。"
    if not runtime.connected or runtime.client is None or runtime.config is None:
        return False, "llm_not_connected", "请先完成 AI 连接测试。"
    if not isinstance(session.world.get("active_campaign"), Mapping):
        return False, "no_active_campaign", "当前没有待决战役。"

    snapshot = _ReadOnlySessionSnapshot.capture(session)
    try:
        view = campaign_view(session.world)
        options = _campaign_options(view)
        campaign_id = str(view.get("campaign_id", "")).strip()
        if not campaign_id or not options:
            if not _ensure_read_only(snapshot, session):
                return False, "read_only_violation", "参详未通过只读检查，游戏状态已恢复。"
            return False, "no_campaign_options", "当前战役没有可参详的选项。"

        hinted_campaign = str(payload.get("campaign_id", "")).strip()
        if hinted_campaign and hinted_campaign != campaign_id:
            if not _ensure_read_only(snapshot, session):
                return False, "read_only_violation", "参详未通过只读检查，游戏状态已恢复。"
            return False, "stale_campaign", "战役已变化，请刷新后重试。"
        hinted_choices = payload.get("choice_ids")
        canonical_choices = [option["id"] for option in options]
        if hinted_choices is not None and list(hinted_choices) != canonical_choices:
            if not _ensure_read_only(snapshot, session):
                return False, "read_only_violation", "参详未通过只读检查，游戏状态已恢复。"
            return False, "stale_campaign", "战役选项已变化，请刷新后重试。"

        response = ask_llm_campaign_decision(
            runtime.client,
            view,
            temperature=min(runtime.config.temperature, 0.3),
            max_tokens=min(runtime.config.max_output_tokens, 300),
        )
    except Exception as exc:
        unchanged = _ensure_read_only(snapshot, session)
        if not unchanged:
            return False, "read_only_violation", "参详未通过只读检查，游戏状态已恢复。"
        code, _ = _connection_failure(exc)
        return False, code, "督师参详暂时不可用，未替玩家作出选择。"
    if not _ensure_read_only(snapshot, session):
        return False, "read_only_violation", "参详未通过只读检查，游戏状态已恢复。"
    if response.error or not response.choice:
        code, _ = _connection_failure(response.error)
        if response.error_code in {"invalid_choice", "no_options", "invalid_json"}:
            code = "invalid_campaign_advice"
        return False, code, "督师未返回当前合法选项，未替玩家作出选择。"

    option_by_id = {option["id"]: option for option in options}
    selected = option_by_id.get(response.choice)
    if selected is None:
        return False, "invalid_campaign_advice", "督师未返回当前合法选项，未替玩家作出选择。"
    reasoning = sanitize_public_text(
        response.reasoning,
        secrets=(runtime.api_key,),
        limit=900,
    )
    advice = f"督师建议：{selected['label']}（{selected['id']}）。"
    if reasoning:
        advice += reasoning
    runtime.set_campaign_advice(advice)
    runtime.message = "督师参详已返回，请由玩家朱批决断。"
    return True, None, runtime.message


def _dispatch_validated_event(
    session: PlayerSession,
    runtime: PlayerLLMRuntimeSession,
    kind: str,
    payload: Mapping[str, Any],
) -> tuple[bool, str | None, str]:
    if kind == "llm_save_settings":
        return _handle_save_settings(runtime, payload)
    if kind == "llm_test_connection":
        return _handle_test_connection(runtime, payload)
    if kind == "llm_clear_settings":
        clear_runtime_settings(runtime)
        return True, None, "已恢复确定性离线模式。"
    if kind == "llm_ask_advisor":
        return _handle_advisor(session, runtime, payload)
    return _handle_campaign_advice(session, runtime, payload)


def dispatch_player_runtime_event(
    session: PlayerSession,
    runtime: PlayerLLMRuntimeSession,
    event: Any,
) -> dict[str, Any]:
    """Validate and dispatch one host-only event without changing revision."""

    revision_before = session.revision
    try:
        kind, nonce, payload = _validate_host_event(event)
    except HostEventValidationError:
        return _result(
            runtime,
            accepted=False,
            error_code="invalid_host_event",
            message="Host event 的 schema、字段或类型无效。",
        )

    raw_payload = event["payload"]
    fingerprint = _event_fingerprint(kind, dict(raw_payload))
    previous = runtime.nonce_record(nonce)
    if previous is not None:
        if previous.fingerprint != fingerprint:
            return _result(
                runtime,
                accepted=False,
                error_code="nonce_conflict",
                message="该 nonce 已用于另一 Host event。",
            )
        return _result(
            runtime,
            accepted=previous.accepted,
            error_code=previous.error_code,
            message="重复 Host event 已安全忽略。",
        )

    try:
        accepted, error_code, message = _dispatch_validated_event(
            session,
            runtime,
            kind,
            payload,
        )
    except Exception:
        accepted = False
        error_code = "runtime_host_error"
        message = "AI Host 处理异常，游戏状态未改变。"
    if session.revision != revision_before:
        session.revision = revision_before
        accepted = False
        error_code = "read_only_violation"
        message = "Host event 未通过只读检查，Player revision 已恢复。"
    runtime.remember_nonce(
        nonce,
        fingerprint=fingerprint,
        accepted=accepted,
        error_code=error_code,
        message=message,
    )
    return _result(
        runtime,
        accepted=accepted,
        error_code=error_code,
        message=message,
    )


def dispatch_player_host_event(
    session: PlayerSession,
    runtime: PlayerLLMRuntimeSession,
    event: Any,
) -> dict[str, Any]:
    """Compatibility alias for :func:`dispatch_player_runtime_event`."""

    return dispatch_player_runtime_event(session, runtime, event)


def _month_publication_failure_result(
    session: PlayerSession,
    *,
    revision_before: int,
) -> dict[str, Any]:
    """Build a stable PlayerEventV1 rejection after complete rollback."""

    return {
        "schema": dict(PLAYER_EVENT_RESULT_SCHEMA),
        "accepted": False,
        "duplicate": False,
        "revision_before": revision_before,
        "revision_after": session.revision,
        "error_code": "internal_execution_error",
        "message": "月份发布异常，世界状态未改变。",
        "state": build_player_state_v1(session),
    }


def dispatch_player_component_event_with_runtime(
    session: PlayerSession,
    runtime: PlayerLLMRuntimeSession,
    event: Any,
    *,
    last_event_result: Mapping[str, Any] | None = None,
    last_component_nonce: str | None = None,
    delegation_month_runtime: DelegationMonthRuntimeSession | None = None,
    delegation_presentation_runtime: (
        PlayerDelegationRuntimeSession | None
    ) = None,
) -> PlayerHostDispatchOutcome:
    """Dispatch gameplay and commit optional Dushi/Houjin summaries atomically.

    Runtime configuration remains outside ``PlayerSession``.  The delegation
    executor is bound only to a canonical ``execute_month`` event; it borrows
    the caller-owned client and composes Dushi before the optional Houjin turn.
    Summaries publish only after the full Player event, including
    snapshots/history/revision, has been accepted.
    """

    if (delegation_month_runtime is None) != (
        delegation_presentation_runtime is None
    ):
        raise ValueError("delegation runtimes must be supplied together")

    month_executor: (
        PlayerLLMMonthExecutor | PlayerDelegationMonthExecutor | None
    ) = None
    delegation_fingerprint: str | None = None
    if (
        delegation_month_runtime is not None
        and delegation_presentation_runtime is not None
        and isinstance(event, Mapping)
        and event.get("schema") == PLAYER_EVENT_SCHEMA
        and event.get("event") == "execute_month"
    ):
        try:
            canonical_event = json.dumps(
                dict(event),
                ensure_ascii=False,
                allow_nan=False,
                sort_keys=True,
                separators=(",", ":"),
            )
        except (TypeError, ValueError):
            canonical_event = ""
        if canonical_event:
            delegation_fingerprint = hashlib.sha256(
                canonical_event.encode("utf-8")
            ).hexdigest()
    if delegation_fingerprint is not None:
        month_executor = PlayerDelegationMonthExecutor(
            runtime,
            delegation_month_runtime=delegation_month_runtime,
            delegation_presentation_runtime=delegation_presentation_runtime,
            outer_event_fingerprint=delegation_fingerprint,
        )
    elif (
        runtime.provider == "openai_compatible"
        and runtime.connected
        and runtime.opponent_mode == "llm"
        and runtime.client is not None
        and isinstance(event, Mapping)
        and event.get("schema") == PLAYER_EVENT_SCHEMA
        and event.get("event") == "execute_month"
    ):
        month_executor = PlayerLLMMonthExecutor(runtime)

    session_snapshot = (
        PlayerSessionSnapshot.capture(session)
        if month_executor is not None
        else None
    )
    publication_snapshot = (
        _MonthPublicationSnapshot.capture(
            runtime,
            delegation_month_runtime,
            delegation_presentation_runtime,
        )
        if month_executor is not None
        else None
    )
    revision_before = session.revision
    outcome = dispatch_player_component_event(
        session,
        event,
        last_event_result=last_event_result,
        last_component_nonce=last_component_nonce,
        month_executor=month_executor,
    )
    result = outcome.event_result
    if (
        month_executor is not None
        and isinstance(result, Mapping)
        and result.get("accepted") is True
    ):
        try:
            month_executor.commit()
        except Exception:
            # Only the normalized, bounded Dushi memo survives: it represents
            # an already-spent provider call and enables a safe fresh-nonce
            # retry.  All gameplay and presentation publications roll back.
            if session_snapshot is not None:
                session_snapshot.restore(session)
            if publication_snapshot is not None:
                publication_snapshot.restore(runtime)
            if isinstance(month_executor, PlayerDelegationMonthExecutor):
                month_executor.discard()
            outcome = PlayerHostDispatchOutcome(
                session=session,
                event_result=_month_publication_failure_result(
                    session,
                    revision_before=revision_before,
                ),
                last_component_nonce=outcome.last_component_nonce,
                handled=True,
                rerun_required=True,
                wiring_error=outcome.wiring_error,
            )
    elif isinstance(month_executor, PlayerDelegationMonthExecutor):
        month_executor.discard()
    if outcome.session is not session and outcome.event_result is None:
        reset_runtime_game_outputs(runtime)
    return outcome


__all__ = [
    "DEFAULT_ADVISOR_ID",
    "DEFAULT_ADVISOR_QUESTION",
    "PLAYER_HOST_EVENT_KINDS",
    "dispatch_player_host_event",
    "dispatch_player_component_event_with_runtime",
    "dispatch_player_runtime_event",
]
