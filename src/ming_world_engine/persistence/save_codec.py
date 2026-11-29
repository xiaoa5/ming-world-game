"""Explicit, save-only codecs for the H5-A atomic snapshot contract.

This module deliberately stops at capture.  It does not open files, construct a
ZIP archive, load state, migrate records, or rebuild a live session.  Every
non-plain value accepted by the encoder is named in ``_TYPED_ENCODERS``; there
is no generic object reflection, import-by-name, or stringification fallback.
"""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Callable, Mapping
from hashlib import sha256
import json
import math
import random
import re
from types import MappingProxyType
from typing import Any
import unicodedata

from ming_world_engine.agents.proposals import EdictProposal, ProposalAction
from ming_world_engine.agents.proposal_validator import proposal_action_to_command
from ming_world_engine.agents.source_aware_deliberation import OfficialSourceTrace
from ming_world_engine.agents.ticketing import TicketDraft
from ming_world_engine.court.runtime import CourtNonceRecord, PlayerCourtRuntimeSession
from ming_world_engine.court.ticketing import CourtTicketSession, _validation_text
from ming_world_engine.debugging.snapshot import debug_snapshot
from ming_world_engine.domain.regions import canonical_region_id
from ming_world_engine.domain.symbols import ACTION_CORE_IDS, CORE_ACTION_IDS
from ming_world_engine.player.application import (
    PlayerApplicationError,
    PlayerCampaignResult,
    PlayerMonthResult,
)
from ming_world_engine.player.delegation_month_runtime import (
    DELEGATION_MONTH_MEMO_SCHEMA,
    DELEGATION_MONTH_SUMMARY_SCHEMA,
    DelegationMonthRuntimeSession,
)
from ming_world_engine.player.delegation_runtime import (
    DelegationNonceRecord,
    PlayerDelegationRuntimeSession,
)
from ming_world_engine.player.deliberation_runtime import (
    DeliberationNonceRecord,
    PlayerDeliberationRuntimeSession,
)
from ming_world_engine.player.session import PLAYER_VIEW_MODES, PlayerSession
from ming_world_engine.player.actions import (
    required_action_fields,
    validate_structured_player_action,
)
from ming_world_engine.rules.army_actions import find_army_id
from ming_world_engine.rules.action_execution import order_cost
from ming_world_engine.rules.events import EventLogEntry


SAVE_DOCUMENT_PATHS = (
    "state/world.json",
    "state/rng.json",
    "state/player_session.json",
    "runtime/court.json",
    "runtime/deliberation.json",
    "runtime/delegation.json",
    "runtime/delegation_month.json",
    "preview.json",
)

# Closed V1 domain-authority surface.  The world record remains the sole
# authority for gameplay state, but a V1 reader must never silently accept a
# new top-level truth that its published schema cannot describe.  Dynamic
# entity keys remain permitted inside the named maps and are validated by the
# explicit codec graph below.
WORLD_V1_FIELDS = (
    "active_campaign",
    "active_central_deliberation",
    "active_issues",
    "active_local_cooperation",
    "ai_powers_enabled",
    "armies",
    "audience_signals",
    "bankruptcy_streak",
    "battle_log",
    "campaign_history",
    "campaign_log",
    "capital",
    "capital_history",
    "central_authorization_grants",
    "central_deliberation_cooldowns",
    "central_deliberation_history",
    "characters",
    "cities",
    "consensus",
    "control_log",
    "delegated_command",
    "dialogue_log",
    "dushi_budget_enabled",
    "edict_log",
    "edict_queue",
    "event_flags",
    "event_layer_enabled",
    "event_log",
    "experiment",
    "experiment_log",
    "fact_log",
    "features",
    "fiscal_effect_log",
    "fixed_claims",
    "flags",
    "fog_level",
    "game_over",
    "gentry_flight_log",
    "grant_consumption_ledger",
    "interactive_campaign",
    "issue_log",
    "last_fiscal",
    "last_reserve_ledger",
    "last_seen",
    "legitimacy",
    "liao",
    "liao_cost_enabled",
    "local_cooperation_grants",
    "local_cooperation_history",
    "memory_log",
    "message_log",
    "message_queue",
    "month",
    "npc_memory",
    "observer_log",
    "occupation_log",
    "officials",
    "pending_orders",
    "personnel_log",
    "policy_authorization_ledger",
    "policy_authorizations",
    "power_agent_log",
    "powers",
    "procedural_legitimacy_ledger",
    "provinces",
    "rebel_peak",
    "regions",
    "relations",
    "run_config",
    "run_id",
    "seats",
    "seed",
    "survival_target_months",
    "tech",
    "tech_gating_enabled",
    "trade_routes",
    "transport_cut_receipts",
    "transport_reform",
    "treasury",
    "unit_tier",
)
WORLD_V1_REQUIRED_FIELDS = ("month", "game_over", "capital", "run_config", "seed")

PLAYER_SESSION_SAVED_FIELDS = (
    "profile_id",
    "scenario_pack_id",
    "seed",
    "chapter_id",
    "view_mode",
    "feature_overrides",
    "pending_orders",
    "revision",
    "processed_nonces",
    "observed",
    "observed_month",
    "last_month_receipt",
    "last_campaign_result",
    "recent_history",
    "feedback",
    "next_queue_number",
    "processed_nonce_limit",
    "history_limit",
)
PLAYER_SESSION_EXCLUDED_FIELDS = ("world", "rng", "debug")
COURT_RUNTIME_SAVED_FIELDS = (
    "conversations",
    "selected_office_id",
    "ticket_public",
    "ticket_private",
    "ticket_history",
    "feedback",
    "processed_nonces",
    "next_turn_number",
    "next_ticket_number",
    "nonce_limit",
    "thread_turn_limit",
    "prompt_turn_limit",
    "ticket_history_limit",
)
DELIBERATION_RUNTIME_SAVED_FIELDS = (
    "central_conversations",
    "local_conversations",
    "processed_nonces",
    "source_traces",
    "feedback",
    "historical_source_grep_in_deliberation",
    "next_turn_number",
    "nonce_limit",
    "thread_limit",
    "turn_limit",
)
DELEGATION_RUNTIME_SAVED_FIELDS = (
    "conversations",
    "processed_nonces",
    "feedback",
    "doctrine_by_thread",
    "latest_report_by_thread",
    "next_turn_number",
    "nonce_limit",
    "thread_limit",
    "turn_limit",
    "talk_limit",
)
DELEGATION_MONTH_RUNTIME_SAVED_FIELDS = (
    "memo_limit",
    "summary_limit",
    "_plan_memos",
    "_public_summaries",
)
_DELEGATION_MONTH_DOCUMENT_FIELDS = (
    "memo_limit",
    "summary_limit",
    "plan_memos",
    "public_summaries",
)

CODEC_TAGS = (
    "mwe.codec.tuple",
    "mwe.codec.ordered_dict",
    "mwe.rules.EventLogEntry",
    "mwe.player.PlayerApplicationError",
    "mwe.player.PlayerMonthResult",
    "mwe.player.PlayerCampaignResult",
    "mwe.agents.ProposalAction",
    "mwe.agents.EdictProposal",
    "mwe.agents.TicketDraft",
    "mwe.court.CourtTicketSession",
    "mwe.court.CourtNonceRecord",
    "mwe.player.DeliberationNonceRecord",
    "mwe.agents.OfficialSourceTrace",
    "mwe.player.DelegationNonceRecord",
    "mwe.player.DelegationMonthSafeMemo",
    "mwe.player.DelegationMonthPublicSummary",
)

_SHAPE_COMPLETE_REGISTRATION = "shape_complete"
CODEC_TAG_VALIDATION_REGISTRY: Mapping[str, str] = MappingProxyType(
    {
        "mwe.codec.tuple": _SHAPE_COMPLETE_REGISTRATION,
        "mwe.codec.ordered_dict": _SHAPE_COMPLETE_REGISTRATION,
        "mwe.rules.EventLogEntry": "semantic:_validate_event_log_entry_tag",
        "mwe.player.PlayerApplicationError": (
            "semantic:_validate_player_application_error_tag"
        ),
        "mwe.player.PlayerMonthResult": (
            "semantic:_validate_player_month_result_tag"
        ),
        "mwe.player.PlayerCampaignResult": (
            "semantic:_validate_player_campaign_result_tag"
        ),
        "mwe.agents.ProposalAction": "semantic:_validate_proposal_action_tag",
        "mwe.agents.EdictProposal": "semantic:_validate_edict_proposal_tag",
        "mwe.agents.TicketDraft": "semantic:_validate_ticket_draft_tag",
        "mwe.court.CourtTicketSession": (
            "semantic:_validate_court_ticket_session_tag"
        ),
        "mwe.court.CourtNonceRecord": (
            "semantic:_validate_court_nonce_record_tag"
        ),
        "mwe.player.DeliberationNonceRecord": (
            "semantic:_validate_deliberation_nonce_record_tag"
        ),
        "mwe.agents.OfficialSourceTrace": (
            "semantic:_validate_official_source_trace_tag"
        ),
        "mwe.player.DelegationNonceRecord": (
            "semantic:_validate_delegation_nonce_record_tag"
        ),
        "mwe.player.DelegationMonthSafeMemo": (
            "semantic:_validate_delegation_month_safe_memo_tag"
        ),
        "mwe.player.DelegationMonthPublicSummary": (
            "semantic:_validate_delegation_month_public_summary_tag"
        ),
    }
)

_TYPE_FIELD = "$mwe_type"
_VERSION_FIELD = "$mwe_version"
_RESERVED_FIELDS = frozenset({_TYPE_FIELD, _VERSION_FIELD})
_HEX_DIGEST = re.compile(r"^[0-9a-f]{64}$")
_MT_STATE_WORDS = 624
_MT_VECTOR_LENGTH = _MT_STATE_WORDS + 1

# These are deliberately high-confidence runtime/storage names rather than a
# substring blacklist.  Domain state legitimately contains such keys as
# ``endpoints``, ``recruit_pool`` and ``run_config``.
_SENSITIVE_EXACT_KEYS = frozenset(
    {
        "api_key",
        "apikey",
        "openai_api_key",
        "anthropic_api_key",
        "gemini_api_key",
        "base_url",
        "baseurl",
        "endpoint",
        "endpoint_url",
        "api_endpoint",
        "provider_endpoint",
        "hostname",
        "host_name",
        "provider_host",
        "api_host",
        "bearer",
        "bearer_token",
        "access_token",
        "auth_token",
        "secret",
        "password",
        "passphrase",
        "credential",
        "credentials",
        "client_secret",
        "api_secret",
        "private_key",
        "access_key",
        "session_token",
        "token",
        "cookie",
        "set_cookie",
        "authorization_header",
        "auth_header",
        "client",
        "provider_client",
        "llm_client",
        "http_client",
        "pool",
        "client_pool",
        "connection_pool",
        "http_pool",
        "config",
        "provider_config",
        "llm_config",
        "model_config",
        "player_llm_runtime_session",
        "llm_runtime",
        "provider_runtime",
        "full_provider_prompt",
        "provider_prompt",
        "system_prompt",
        "raw_prompt",
        "provider_messages",
        "raw_response",
        "raw_response_summary",
        "provider_raw_response",
        "response_raw",
        "chain_of_thought",
        "in_flight",
        "inflight",
        "background",
        "background_task",
        "background_tasks",
        "streamlit_callback",
        "callback",
        "on_click",
        "on_change",
        "debug",
        "debug_state",
        "debug_snapshot",
        "temp_world",
        "temporary_world",
        "world_before",
    }
)
_SENSITIVE_ERROR_KEYS = frozenset(
    {
        "provider_error",
        "provider_exception",
        "raw_error",
        "exception",
        "exception_message",
    }
)
_SENSITIVE_COMPACT_KEYS = frozenset(
    key.replace("_", "") for key in _SENSITIVE_EXACT_KEYS
)
_SENSITIVE_COMPACT_ERROR_KEYS = frozenset(
    key.replace("_", "") for key in _SENSITIVE_ERROR_KEYS
)
_NETWORK_VALUE_RE = re.compile(r"(?i)(?:https?|wss?)://")
_BEARER_VALUE_RE = re.compile(r"(?i)\bbearer\s+[a-z0-9._~+/=-]{8,}")
_CREDENTIAL_ASSIGNMENT_RE = re.compile(
    r"(?i)\b(?:api[_ -]?key|base[_ -]?url|authorization|auth[_ -]?token)\s*[:=]"
)
_SECRET_TOKEN_RE = re.compile(
    r"(?i)(?:\bsk-(?:proj-)?[a-z0-9_-]{12,}|\bAIza[a-z0-9_-]{20,}|"
    r"\bghp_[a-z0-9]{20,}|\bxox[baprs]-[a-z0-9-]{12,})"
)
_PRIVATE_KEY_VALUE_RE = re.compile(
    r"-----BEGIN (?:RSA |EC |OPENSSH |ENCRYPTED )?PRIVATE KEY-----"
)
_HOSTNAME_VALUE_RE = re.compile(
    r"(?i)(?<![a-z0-9_.-])(?:localhost|"
    r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+"
    r"(?:com|net|org|io|ai|dev|cloud|app|de|cn|co|uk|us|xyz|local|internal|test))"
    r"(?::[0-9]{1,5})?(?![a-z0-9_.-])"
)
_IP_ADDRESS_VALUE_RE = re.compile(
    r"(?<![0-9.])(?:[0-9]{1,3}\.){3}[0-9]{1,3}(?::[0-9]{1,5})?(?![0-9.])|"
    r"(?i:\[(?:[0-9a-f]{0,4}:){2,}[0-9a-f]{0,4}\](?::[0-9]{1,5})?)"
)
_RUNTIME_REPR_RE = re.compile(
    r"(?i)(?:PlayerLLMRuntimeSession|(?:OpenAI|Anthropic|Gemini|HTTPX?)Client|"
    r"ConnectionPool|AsyncClient)"
)

_FEEDBACK_FIELDS = frozenset({"kind", "code", "message"})
_FEEDBACK_KINDS = frozenset({"notice", "success", "warning", "error"})
_QUEUE_ROW_FIELDS = frozenset(
    {
        "queue_id",
        "action_id",
        "label",
        "canonical_command",
        "structured_payload",
        "validation_status",
        "validation_message",
        "estimated_cost",
    }
)
_PUBLIC_ACTION_FIELDS = _QUEUE_ROW_FIELDS - {"queue_id"}
_STRUCTURED_PAYLOAD_FIELDS = frozenset({"region", "amount", "army", "target"})
_COURT_TURN_FIELDS = frozenset(
    {
        "turn_id",
        "speaker",
        "office_id",
        "character_id",
        "display_name",
        "text",
        "month",
    }
)
_COURT_HISTORY_FIELDS = frozenset(
    {
        "ticket_id",
        "status",
        "created_month",
        "title",
        "selected_proposal_index",
        "closed_month",
        "replacement_ticket_id",
    }
)
_COURT_PUBLIC_TICKET_FIELDS = frozenset(
    {
        "ticket_id",
        "status",
        "created_month",
        "created_player_revision",
        "title",
        "strategic_summary",
        "priorities",
        "recommended_index",
        "approval_note",
        "known_tradeoffs",
        "confidence",
        "selected_proposal_index",
        "proposals",
    }
)
_COURT_PUBLIC_PROPOSAL_FIELDS = frozenset(
    {
        "proposal_index",
        "title",
        "rationale",
        "expected_benefit",
        "known_risk",
        "confidence",
        "recommended",
        "actions",
        "estimated_total_cost",
        "validator_ok",
        "validator_errors",
        "validator_warnings",
    }
)
_DELIBERATION_TURN_FIELDS = frozenset(
    {
        "turn_id",
        "speaker",
        "text",
        "outcome",
        "concern_code",
        "fallback",
        "session_id",
        "seat_id",
        "office_id",
        "office_label",
        "holder_id",
        "holder_name",
        "month",
    }
)
_DELEGATION_TURN_FIELDS = frozenset(
    {
        "turn_number",
        "speaker",
        "speaker_label",
        "text",
        "outcome",
        "doctrine_code",
        "fallback",
    }
)
_DELEGATION_REPORT_FIELDS = frozenset(
    {
        "schema",
        "month",
        "fallback",
        "fallback_reason",
        "error_code",
        "report_focus",
        "public_report",
    }
)
_DELEGATION_DOCTRINES = frozenset(
    {
        "defend_frontier",
        "relieve_capital",
        "preserve_force",
        "prioritize_supply",
        "seek_battle",
        "insufficient_evidence",
    }
)
_DELEGATION_OUTCOMES = frozenset({"swayed", "unmoved", "offended"})


class SaveCodecError(ValueError):
    """The live state cannot be represented by the closed H5-A codec."""


def validate_codec_tag_registry(
    registry: Mapping[str, str] | None = None,
) -> None:
    """Prove every V1 codec tag has one explicit validation owner."""

    candidate = CODEC_TAG_VALIDATION_REGISTRY if registry is None else registry
    if not isinstance(candidate, Mapping) or tuple(candidate) != CODEC_TAGS:
        raise SaveCodecError(
            "codec tag validation registry must exactly cover CODEC_TAGS in order"
        )
    for tag, registration in candidate.items():
        if type(tag) is not str or type(registration) is not str:
            raise SaveCodecError(f"codec tag validation registration is invalid: {tag!r}")
        validator = _CODEC_TAG_SEMANTIC_VALIDATORS.get(tag)
        expected = (
            _SHAPE_COMPLETE_REGISTRATION
            if validator is None
            else f"semantic:{validator.__name__}"
        )
        if registration != expected:
            raise SaveCodecError(f"codec tag validation registration is invalid: {tag!r}")
    shape_complete = {
        tag
        for tag, registration in candidate.items()
        if registration == _SHAPE_COMPLETE_REGISTRATION
    }
    if shape_complete != {"mwe.codec.tuple", "mwe.codec.ordered_dict"}:
        raise SaveCodecError(
            "only the closed tuple and ordered-dict codecs are shape-complete"
        )
    if set(_CODEC_TAG_SEMANTIC_VALIDATORS) != set(CODEC_TAGS) - shape_complete:
        raise SaveCodecError(
            "codec tag semantic-validator dispatch does not match the registry"
        )


class _EncodeContext:
    __slots__ = ("active",)

    def __init__(self) -> None:
        self.active: dict[int, str] = {}


TypedEncoder = Callable[[Any, "_EncodeContext", str], dict[str, Any]]
_TYPED_ENCODERS: dict[type[Any], TypedEncoder] = {}


def _schema(name: str) -> dict[str, Any]:
    return {"name": name, "version": 1}


def _path_for_key(path: str, key: str) -> str:
    encoded = json.dumps(key, ensure_ascii=False)
    return f"{path}[{encoded}]"


def _normalized_security_label(value: str) -> str:
    normalized = unicodedata.normalize("NFKC", value).strip().casefold()
    normalized = re.sub(r"[\s.\-]+", "_", normalized)
    return re.sub(r"[^a-z0-9_]", "", normalized).strip("_")


def _sensitive_string_reason(value: str) -> str | None:
    normalized = unicodedata.normalize("NFKC", value)
    folded = normalized.casefold()
    # Cheap C-level substring gates keep multi-megabyte legitimate domain
    # strings linear without running every regular expression over them.
    if "://" in folded and _NETWORK_VALUE_RE.search(normalized):
        return "network URL"
    if "bearer" in folded and _BEARER_VALUE_RE.search(normalized):
        return "authorization bearer token"
    if (":" in folded or "=" in folded) and any(
        marker in folded
        for marker in ("api", "key", "url", "authorization", "auth", "token")
    ) and _CREDENTIAL_ASSIGNMENT_RE.search(normalized):
        return "credential assignment"
    if any(
        marker in folded for marker in ("sk-", "aiza", "ghp_", "xox")
    ) and _SECRET_TOKEN_RE.search(normalized):
        return "credential-shaped token"
    if "private key" in folded and _PRIVATE_KEY_VALUE_RE.search(normalized):
        return "private key material"
    if ("." in folded or "localhost" in folded) and _HOSTNAME_VALUE_RE.search(
        normalized
    ):
        return "network hostname"
    if ("." in folded or "[" in folded) and _IP_ADDRESS_VALUE_RE.search(normalized):
        return "network address"
    if any(
        marker in folded
        for marker in ("runtime", "client", "connectionpool", "asyncclient")
    ) and _RUNTIME_REPR_RE.search(normalized):
        return "provider runtime/client representation"
    return None


def _campaign_public_prompt_path(segments: tuple[str | int, ...]) -> bool:
    return (
        bool(segments)
        and segments[-1] == "prompt"
        and "pending_decision" in segments
    )


def _policy_authorization_path(
    document_path: str,
    segments: tuple[str | int, ...],
) -> bool:
    return (
        document_path == "state/world.json"
        and bool(segments)
        and segments[-1] == "authorization"
        and "policy_authorization_ledger" in segments
    )


def _scan_sensitive_material(
    value: Any,
    *,
    document_path: str,
    segments: tuple[str | int, ...] = (),
) -> None:
    """Reject model/network/runtime material from any captured or parsed graph.

    The scanner is intentionally called by ``validate_save_documents`` so the
    capture path, deterministic builder and read-only inspector all enforce the
    identical rule.  It examines normalized exact keys and high-confidence
    value signatures, while retaining explicitly public campaign/domain data.
    """

    if type(value) is str:
        reason = _sensitive_string_reason(value)
        if reason is not None:
            raise SaveCodecError(
                f"sensitive {reason} at {document_path}:{segments!r}"
            )
        return
    if type(value) is list:
        for index, item in enumerate(value):
            _scan_sensitive_material(
                item,
                document_path=document_path,
                segments=(*segments, index),
            )
        return
    if type(value) is not dict:
        return
    for key, item in value.items():
        if type(key) is not str:  # the closed graph validator reports this too
            continue
        child_segments = (*segments, key)
        normalized_key = _normalized_security_label(key)
        compact_key = normalized_key.replace("_", "")
        if (
            normalized_key in _SENSITIVE_EXACT_KEYS
            or compact_key in _SENSITIVE_COMPACT_KEYS
        ):
            raise SaveCodecError(
                f"sensitive runtime field {key!r} at {document_path}:{child_segments!r}"
            )
        if (
            normalized_key in _SENSITIVE_ERROR_KEYS
            or compact_key in _SENSITIVE_COMPACT_ERROR_KEYS
        ) and item not in (None, ""):
            raise SaveCodecError(
                f"unsanitized provider error at {document_path}:{child_segments!r}"
            )
        if compact_key == "llmerror":
            if item is not None and (
                type(item) is not str
                or re.fullmatch(r"[a-z][a-z0-9_]{0,79}", item) is None
            ):
                raise SaveCodecError(
                    f"unsanitized provider error at {document_path}:{child_segments!r}"
                )
        elif compact_key == "reasoning":
            if item != "":
                raise SaveCodecError(
                    f"model reasoning is not saveable at {document_path}:{child_segments!r}"
                )
        elif compact_key == "prompt":
            if not (
                _campaign_public_prompt_path(child_segments)
                and type(item) is str
                and 0 < len(item) <= 1_200
            ):
                raise SaveCodecError(
                    f"provider prompt is not saveable at {document_path}:{child_segments!r}"
                )
        elif compact_key == "authorization":
            if not (
                _policy_authorization_path(document_path, child_segments)
                and type(item) is dict
            ):
                raise SaveCodecError(
                    f"authorization material is not saveable at "
                    f"{document_path}:{child_segments!r}"
                )
        _scan_sensitive_material(
            item,
            document_path=document_path,
            segments=child_segments,
        )


def _enter(value: object, context: _EncodeContext, path: str) -> None:
    identity = id(value)
    origin = context.active.get(identity)
    if origin is not None:
        raise SaveCodecError(f"cycle detected at {path}; object began at {origin}")
    context.active[identity] = path


def _leave(value: object, context: _EncodeContext) -> None:
    del context.active[id(value)]


def _tagged(
    type_name: str,
    fields: Mapping[str, Any],
    context: _EncodeContext,
    path: str,
) -> dict[str, Any]:
    encoded: dict[str, Any] = {
        _TYPE_FIELD: type_name,
        _VERSION_FIELD: 1,
    }
    for key, value in fields.items():
        encoded[key] = _encode_value(value, context, _path_for_key(path, key))
    return encoded


def _encode_dict(
    value: dict[str, Any], context: _EncodeContext, path: str
) -> dict[str, Any]:
    if any(type(key) is not str for key in value):
        raise SaveCodecError(f"mapping keys must be exact strings at {path}")
    collision = _RESERVED_FIELDS.intersection(value)
    if collision:
        raise SaveCodecError(
            f"reserved codec field {sorted(collision)[0]!r} appears at {path}"
        )
    return {
        key: _encode_value(item, context, _path_for_key(path, key))
        for key, item in value.items()
    }


def _encode_list(
    value: list[Any], context: _EncodeContext, path: str
) -> list[Any]:
    return [
        _encode_value(item, context, f"{path}[{index}]")
        for index, item in enumerate(value)
    ]


def _encode_tuple(
    value: tuple[Any, ...], context: _EncodeContext, path: str
) -> dict[str, Any]:
    return _tagged(
        "mwe.codec.tuple",
        {"items": list(value)},
        context,
        path,
    )


def _encode_ordered_dict(
    value: OrderedDict[str, Any], context: _EncodeContext, path: str
) -> dict[str, Any]:
    if any(type(key) is not str for key in value):
        raise SaveCodecError(f"ordered mapping keys must be exact strings at {path}")
    pairs = [
        [
            key,
            _encode_value(item, context, f"{path}.pairs[{index}][1]"),
        ]
        for index, (key, item) in enumerate(value.items())
    ]
    return {
        _TYPE_FIELD: "mwe.codec.ordered_dict",
        _VERSION_FIELD: 1,
        "pairs": pairs,
    }


def _encode_value(value: Any, context: _EncodeContext, path: str) -> Any:
    value_type = type(value)
    if value is None or value_type in (str, bool, int):
        return value
    if value_type is float:
        if not math.isfinite(value):
            raise SaveCodecError(f"non-finite float at {path}")
        return value

    if value_type is dict:
        encoder: Callable[[Any, _EncodeContext, str], Any] = _encode_dict
    elif value_type is list:
        encoder = _encode_list
    elif value_type is tuple:
        encoder = _encode_tuple
    elif value_type is OrderedDict:
        encoder = _encode_ordered_dict
    else:
        encoder = _TYPED_ENCODERS.get(value_type)  # type: ignore[assignment]
        if encoder is None:
            qualified = f"{value_type.__module__}.{value_type.__qualname__}"
            raise SaveCodecError(f"unsupported exact type at {path}: {qualified}")

    _enter(value, context, path)
    try:
        return encoder(value, context, path)
    finally:
        _leave(value, context)


def _encode_event_log_entry(
    value: EventLogEntry, context: _EncodeContext, path: str
) -> dict[str, Any]:
    return _tagged(
        "mwe.rules.EventLogEntry",
        {
            "event_id": value.event_id,
            "title": value.title,
            "kind": value.kind,
            "month": value.month,
            "year": value.year,
            "period": value.period,
            "visible": value.visible,
            "summary": value.summary,
        },
        context,
        path,
    )


def _encode_player_application_error(
    value: PlayerApplicationError, context: _EncodeContext, path: str
) -> dict[str, Any]:
    return _tagged(
        "mwe.player.PlayerApplicationError",
        {"code": value.code, "message": value.message},
        context,
        path,
    )


def _encode_player_month_result(
    value: PlayerMonthResult, context: _EncodeContext, path: str
) -> dict[str, Any]:
    return _tagged(
        "mwe.player.PlayerMonthResult",
        {
            "execution_month": value.execution_month,
            "commands_submitted": value.commands_submitted,
            "confirmations": value.confirmations,
            "fired_cards": value.fired_cards,
            "fired_events": value.fired_events,
            "spent": value.spent,
            "executed_edicts": value.executed_edicts,
            "delivered_messages": value.delivered_messages,
            "month_after": value.month_after,
            "active_campaign": value.active_campaign,
            "transport_cut_receipts": value.transport_cut_receipts,
            "error": value.error,
        },
        context,
        path,
    )


def _encode_player_campaign_result(
    value: PlayerCampaignResult, context: _EncodeContext, path: str
) -> dict[str, Any]:
    return _tagged(
        "mwe.player.PlayerCampaignResult",
        {
            "choice_id": value.choice_id,
            "execution_month": value.execution_month,
            "month_after": value.month_after,
            "step_result": value.step_result,
            "active_campaign": value.active_campaign,
            "error": value.error,
        },
        context,
        path,
    )


def _encode_proposal_action(
    value: ProposalAction, context: _EncodeContext, path: str
) -> dict[str, Any]:
    return _tagged(
        "mwe.agents.ProposalAction",
        {
            "kind": value.kind,
            "province": value.province,
            "amount": value.amount,
            "actor": value.actor,
            "target": value.target,
        },
        context,
        path,
    )


def _encode_edict_proposal(
    value: EdictProposal, context: _EncodeContext, path: str
) -> dict[str, Any]:
    return _tagged(
        "mwe.agents.EdictProposal",
        {
            "title": value.title,
            "rationale": value.rationale,
            "actions": value.actions,
            "expected_benefit": value.expected_benefit,
            "known_risk": value.known_risk,
            "confidence": value.confidence,
        },
        context,
        path,
    )


def _encode_ticket_draft(
    value: TicketDraft, context: _EncodeContext, path: str
) -> dict[str, Any]:
    return _tagged(
        "mwe.agents.TicketDraft",
        {
            "title": value.title,
            "strategic_summary": value.strategic_summary,
            "priorities": value.priorities,
            "proposals": value.proposals,
            "recommended_index": value.recommended_index,
            "approval_note": value.approval_note,
            "known_tradeoffs": value.known_tradeoffs,
            "confidence": value.confidence,
        },
        context,
        path,
    )


def _encode_court_ticket_session(
    value: CourtTicketSession, context: _EncodeContext, path: str
) -> dict[str, Any]:
    public = _current_court_ticket_public(value)
    return _tagged(
        "mwe.court.CourtTicketSession",
        {
            "ticket_id": value.ticket_id,
            "draft": value.draft,
            "public": public,
            "created_month": value.created_month,
            "created_player_revision": value.created_player_revision,
            "status": value.status,
            "selected_proposal_index": value.selected_proposal_index,
        },
        context,
        path,
    )


def _current_court_ticket_public(value: CourtTicketSession) -> dict[str, Any]:
    if type(value.public) is not dict:
        raise SaveCodecError("court ticket public projection must be an exact object")
    public = dict(value.public)
    public["status"] = value.status
    public["selected_proposal_index"] = value.selected_proposal_index
    return public


def _encode_court_nonce(
    value: CourtNonceRecord, context: _EncodeContext, path: str
) -> dict[str, Any]:
    return _tagged(
        "mwe.court.CourtNonceRecord",
        {
            "fingerprint": value.fingerprint,
            "accepted": value.accepted,
            "error_code": value.error_code,
            "message": value.message,
        },
        context,
        path,
    )


def _encode_deliberation_nonce(
    value: DeliberationNonceRecord, context: _EncodeContext, path: str
) -> dict[str, Any]:
    return _tagged(
        "mwe.player.DeliberationNonceRecord",
        {
            "fingerprint": value.fingerprint,
            "accepted": value.accepted,
            "applied": value.applied,
            "revision_before": value.revision_before,
            "revision_after": value.revision_after,
            "error_code": value.error_code,
            "message": value.message,
            "judgment": value.judgment,
            "fallback": value.fallback,
            "fallback_reason": value.fallback_reason,
        },
        context,
        path,
    )


def _encode_official_source_trace(
    value: OfficialSourceTrace, context: _EncodeContext, path: str
) -> dict[str, Any]:
    return _tagged(
        "mwe.agents.OfficialSourceTrace",
        {
            "issue_id": value.issue_id,
            "office_id": value.office_id,
            "queries": value.queries,
            "hit_passage_ids": value.hit_passage_ids,
            "read_passage_ids": value.read_passage_ids,
            "search_status": value.search_status,
            "source_pack_id": value.source_pack_id,
            "source_pack_sha256": value.source_pack_sha256,
            "plan_fallback": value.plan_fallback,
        },
        context,
        path,
    )


def _encode_delegation_nonce(
    value: DelegationNonceRecord, context: _EncodeContext, path: str
) -> dict[str, Any]:
    return _tagged(
        "mwe.player.DelegationNonceRecord",
        {
            "fingerprint": value.fingerprint,
            "accepted": value.accepted,
            "applied": value.applied,
            "revision_before": value.revision_before,
            "revision_after": value.revision_after,
            "error_code": value.error_code,
            "message": value.message,
            "judgment": value.judgment,
            "fallback": value.fallback,
            "fallback_reason": value.fallback_reason,
        },
        context,
        path,
    )


_TYPED_ENCODERS.update(
    {
        EventLogEntry: _encode_event_log_entry,
        PlayerApplicationError: _encode_player_application_error,
        PlayerMonthResult: _encode_player_month_result,
        PlayerCampaignResult: _encode_player_campaign_result,
        ProposalAction: _encode_proposal_action,
        EdictProposal: _encode_edict_proposal,
        TicketDraft: _encode_ticket_draft,
        CourtTicketSession: _encode_court_ticket_session,
        CourtNonceRecord: _encode_court_nonce,
        DeliberationNonceRecord: _encode_deliberation_nonce,
        OfficialSourceTrace: _encode_official_source_trace,
        DelegationNonceRecord: _encode_delegation_nonce,
    }
)


def _encode_root(value: Any, *, path: str) -> Any:
    return _encode_value(value, _EncodeContext(), path)


def _require_exact_runtime(value: Any, expected: type[Any], label: str) -> None:
    if type(value) is not expected:
        raise TypeError(f"{label} must be an exact {expected.__name__}")


def _rng_document(rng: random.Random) -> dict[str, Any]:
    if type(rng) is not random.Random:
        raise SaveCodecError("session.rng must be an exact random.Random")
    state = rng.getstate()
    if type(state) is not tuple or len(state) != 3:
        raise SaveCodecError("random state must be a three-item tuple")
    state_version, vector, gauss_next = state
    if type(state_version) is not int or state_version != 3:
        raise SaveCodecError("unsupported Python random state version")
    if type(vector) is not tuple or len(vector) != _MT_VECTOR_LENGTH:
        raise SaveCodecError("MT19937 state vector has an invalid shape")
    for index, word in enumerate(vector[:-1]):
        if type(word) is not int or not 0 <= word <= 0xFFFFFFFF:
            raise SaveCodecError(f"MT19937 word {index} is invalid")
    position = vector[-1]
    if type(position) is not int or not 0 <= position <= _MT_STATE_WORDS:
        raise SaveCodecError("MT19937 position is invalid")
    if gauss_next is not None and (
        type(gauss_next) is not float or not math.isfinite(gauss_next)
    ):
        raise SaveCodecError("MT19937 Gaussian cache is invalid")
    return {
        "schema": _schema("mwe.save.rng"),
        "algorithm": "python_random_mt19937",
        "state_version": state_version,
        "state_vector": list(vector),
        "gauss_next": gauss_next,
    }


def _player_session_document(session: PlayerSession) -> dict[str, Any]:
    # ``world``, ``rng`` and derived ``debug`` intentionally have other owners.
    values = {
        "profile_id": session.profile_id,
        "scenario_pack_id": session.scenario_pack_id,
        "seed": session.seed,
        "chapter_id": session.chapter_id,
        "view_mode": session.view_mode,
        "feature_overrides": session.feature_overrides,
        "pending_orders": session.pending_orders,
        "revision": session.revision,
        "processed_nonces": session.processed_nonces,
        "observed": session.observed,
        "observed_month": session.observed_month,
        "last_month_receipt": session.last_month_receipt,
        "last_campaign_result": session.last_campaign_result,
        "recent_history": session.recent_history,
        "feedback": session.feedback,
        "next_queue_number": session.next_queue_number,
        "processed_nonce_limit": session.processed_nonce_limit,
        "history_limit": session.history_limit,
    }
    encoded = _encode_root(values, path="$.state.player_session")
    assert type(encoded) is dict
    return {"schema": _schema("mwe.save.player_session"), **encoded}


def _court_document(runtime: PlayerCourtRuntimeSession) -> dict[str, Any]:
    if runtime.ticket_private is not None and type(runtime.ticket_private) is not CourtTicketSession:
        raise SaveCodecError("court ticket_private has an unsupported exact type")
    values = {
        "conversations": runtime.conversations,
        "selected_office_id": runtime.selected_office_id,
        "ticket_public": (
            _current_court_ticket_public(runtime.ticket_private)
            if type(runtime.ticket_private) is CourtTicketSession
            else runtime.ticket_public
        ),
        "ticket_private": runtime.ticket_private,
        "ticket_history": runtime.ticket_history,
        "feedback": runtime.feedback,
        "processed_nonces": runtime.processed_nonces,
        "next_turn_number": runtime.next_turn_number,
        "next_ticket_number": runtime.next_ticket_number,
        "nonce_limit": runtime.nonce_limit,
        "thread_turn_limit": runtime.thread_turn_limit,
        "prompt_turn_limit": runtime.prompt_turn_limit,
        "ticket_history_limit": runtime.ticket_history_limit,
    }
    encoded = _encode_root(values, path="$.runtime.court")
    assert type(encoded) is dict
    return {"schema": _schema("mwe.save.court_runtime"), **encoded}


def _deliberation_document(
    runtime: PlayerDeliberationRuntimeSession,
) -> dict[str, Any]:
    values = {
        "central_conversations": runtime.central_conversations,
        "local_conversations": runtime.local_conversations,
        "processed_nonces": runtime.processed_nonces,
        "source_traces": runtime.source_traces,
        "feedback": runtime.feedback,
        "historical_source_grep_in_deliberation": (
            runtime.historical_source_grep_in_deliberation
        ),
        "next_turn_number": runtime.next_turn_number,
        "nonce_limit": runtime.nonce_limit,
        "thread_limit": runtime.thread_limit,
        "turn_limit": runtime.turn_limit,
    }
    encoded = _encode_root(values, path="$.runtime.deliberation")
    assert type(encoded) is dict
    return {"schema": _schema("mwe.save.deliberation_runtime"), **encoded}


def _delegation_document(
    runtime: PlayerDelegationRuntimeSession,
) -> dict[str, Any]:
    values = {
        "conversations": runtime.conversations,
        "processed_nonces": runtime.processed_nonces,
        "feedback": runtime.feedback,
        "doctrine_by_thread": runtime.doctrine_by_thread,
        "latest_report_by_thread": runtime.latest_report_by_thread,
        "next_turn_number": runtime.next_turn_number,
        "nonce_limit": runtime.nonce_limit,
        "thread_limit": runtime.thread_limit,
        "turn_limit": runtime.turn_limit,
        "talk_limit": runtime.talk_limit,
    }
    encoded = _encode_root(values, path="$.runtime.delegation")
    assert type(encoded) is dict
    return {"schema": _schema("mwe.save.delegation_runtime"), **encoded}


def _exact_dict(value: Any, *, path: str, fields: frozenset[str]) -> dict[str, Any]:
    if type(value) is not dict or any(type(key) is not str for key in value):
        raise SaveCodecError(f"{path} must be an exact string-keyed object")
    if frozenset(value) != fields:
        raise SaveCodecError(f"{path} fields differ from the closed contract")
    return value


def _exact_int(value: Any, *, path: str, minimum: int = 0) -> int:
    if type(value) is not int or value < minimum:
        raise SaveCodecError(f"{path} must be an integer >= {minimum}")
    return value


def _exact_optional_string(value: Any, *, path: str) -> str | None:
    if value is None:
        return None
    if type(value) is not str:
        raise SaveCodecError(f"{path} must be a string or null")
    return value


def _safe_memo_record(token: str, value: Any, *, path: str) -> dict[str, Any]:
    if type(token) is not str or _HEX_DIGEST.fullmatch(token) is None:
        raise SaveCodecError(f"{path} token must be a lowercase SHA-256 digest")
    record = _exact_dict(
        value,
        path=path,
        fields=frozenset({"scope", "key", "result"}),
    )
    scope = _exact_dict(
        record["scope"],
        path=f"{path}.scope",
        fields=frozenset({"month", "mandate_id"}),
    )
    month = _exact_int(scope["month"], path=f"{path}.scope.month")
    mandate_id = scope["mandate_id"]
    if type(mandate_id) is not str or not mandate_id or len(mandate_id) > 160:
        raise SaveCodecError(f"{path}.scope.mandate_id is invalid")
    canonical_scope = json.dumps(
        scope,
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    if sha256(canonical_scope).hexdigest() != token:
        raise SaveCodecError(f"{path} token does not match its scope")

    key = _exact_dict(
        record["key"],
        path=f"{path}.key",
        fields=frozenset(
            {"month", "mandate_id", "state_digest", "affordance_digest", "input_digest"}
        ),
    )
    key_month = _exact_int(key["month"], path=f"{path}.key.month")
    if key_month != month or key["mandate_id"] != mandate_id:
        raise SaveCodecError(f"{path}.key does not match its scope")
    for digest_name in ("state_digest", "affordance_digest", "input_digest"):
        digest = key[digest_name]
        if type(digest) is not str or _HEX_DIGEST.fullmatch(digest) is None:
            raise SaveCodecError(f"{path}.key.{digest_name} is invalid")

    result = _exact_dict(
        record["result"],
        path=f"{path}.result",
        fields=frozenset(
            {"schema", "accepted", "fallback", "fallback_reason", "error_code", "plan"}
        ),
    )
    _validate_schema(
        result["schema"],
        DELEGATION_MONTH_MEMO_SCHEMA["name"],
        path=f"{path}.result.schema",
    )
    if type(result["accepted"]) is not bool or type(result["fallback"]) is not bool:
        raise SaveCodecError(f"{path}.result booleans are invalid")
    _exact_optional_string(result["fallback_reason"], path=f"{path}.result.fallback_reason")
    _exact_optional_string(result["error_code"], path=f"{path}.result.error_code")
    plan = _exact_dict(
        result["plan"],
        path=f"{path}.result.plan",
        fields=frozenset({"intents", "report_focus", "public_report"}),
    )
    intents = plan["intents"]
    if type(intents) is not list or len(intents) > 2:
        raise SaveCodecError(f"{path}.result.plan.intents is invalid")
    for index, raw_intent in enumerate(intents):
        intent = _exact_dict(
            raw_intent,
            path=f"{path}.result.plan.intents[{index}]",
            fields=frozenset({"intent_id", "public_reason"}),
        )
        if any(type(intent[field]) is not str for field in ("intent_id", "public_reason")):
            raise SaveCodecError(f"{path}.result.plan.intents[{index}] text is invalid")
    if any(type(plan[field]) is not str for field in ("report_focus", "public_report")):
        raise SaveCodecError(f"{path}.result.plan report is invalid")

    return {
        _TYPE_FIELD: "mwe.player.DelegationMonthSafeMemo",
        _VERSION_FIELD: 1,
        "scope": _encode_root(scope, path=f"{path}.scope"),
        "key": _encode_root(key, path=f"{path}.key"),
        "result": _encode_root(result, path=f"{path}.result"),
    }


def _public_summary_record(value: Any, *, path: str) -> dict[str, Any]:
    record = _exact_dict(
        value,
        path=path,
        fields=frozenset(
            {
                "schema",
                "month",
                "memo_hit",
                "logical_call_made",
                "fallback",
                "fallback_reason",
                "error_code",
                "report_focus",
                "public_report",
                "selected_intent_ids",
            }
        ),
    )
    _validate_schema(
        record["schema"],
        DELEGATION_MONTH_SUMMARY_SCHEMA["name"],
        path=f"{path}.schema",
    )
    _exact_int(record["month"], path=f"{path}.month")
    for field in ("memo_hit", "logical_call_made", "fallback"):
        if type(record[field]) is not bool:
            raise SaveCodecError(f"{path}.{field} must be an exact bool")
    _exact_optional_string(record["fallback_reason"], path=f"{path}.fallback_reason")
    _exact_optional_string(record["error_code"], path=f"{path}.error_code")
    if any(type(record[field]) is not str for field in ("report_focus", "public_report")):
        raise SaveCodecError(f"{path} report fields are invalid")
    selected = record["selected_intent_ids"]
    if type(selected) is not list or len(selected) > 2 or any(type(item) is not str for item in selected):
        raise SaveCodecError(f"{path}.selected_intent_ids is invalid")
    return {
        _TYPE_FIELD: "mwe.player.DelegationMonthPublicSummary",
        _VERSION_FIELD: 1,
        **_encode_root(record, path=path),
    }


def _delegation_month_document(
    runtime: DelegationMonthRuntimeSession,
) -> dict[str, Any]:
    if type(runtime.memo_limit) is not int or runtime.memo_limit < 1:
        raise SaveCodecError("delegation month memo_limit is invalid")
    if type(runtime.summary_limit) is not int or runtime.summary_limit < 1:
        raise SaveCodecError("delegation month summary_limit is invalid")
    if type(runtime._plan_memos) is not OrderedDict:
        raise SaveCodecError("delegation month plan memos must be an OrderedDict")
    if type(runtime._public_summaries) is not list:
        raise SaveCodecError("delegation month public summaries must be a list")
    if len(runtime._plan_memos) > runtime.memo_limit:
        raise SaveCodecError("delegation month plan memos exceed memo_limit")
    if len(runtime._public_summaries) > runtime.summary_limit:
        raise SaveCodecError("delegation month public summaries exceed summary_limit")
    memos = [
        {
            "scope_token": token,
            "memo": _safe_memo_record(
                token,
                record,
                path=f"$.runtime.delegation_month.plan_memos[{index}]",
            ),
        }
        for index, (token, record) in enumerate(runtime._plan_memos.items())
    ]
    summaries = [
        _public_summary_record(
            record,
            path=f"$.runtime.delegation_month.public_summaries[{index}]",
        )
        for index, record in enumerate(runtime._public_summaries)
    ]
    return {
        "schema": _schema("mwe.save.delegation_month_runtime"),
        "memo_limit": runtime.memo_limit,
        "summary_limit": runtime.summary_limit,
        "plan_memos": memos,
        "public_summaries": summaries,
    }


def _preview_document(session: PlayerSession) -> dict[str, Any]:
    world = session.world
    capital_state = world.get("capital")
    if type(capital_state) is not dict or type(capital_state.get("ming")) is not str:
        raise SaveCodecError("world.capital.ming must be a string")
    active_campaign_value = world.get("active_campaign")
    if active_campaign_value is not None and type(active_campaign_value) is not dict:
        raise SaveCodecError("world.active_campaign must be an object or absent")
    delegated = world.get("delegated_command")
    active_order = False
    if delegated is not None:
        if type(delegated) is not dict:
            raise SaveCodecError("world.delegated_command must be an object")
        orders = delegated.get("operational_orders")
        if type(orders) is not dict:
            raise SaveCodecError("delegated operational_orders must be an object")
        for order in orders.values():
            if type(order) is not dict:
                raise SaveCodecError("delegated operational order must be an object")
            if order.get("status") in {"active", "returning"}:
                active_order = True
                break
    return {
        "schema": _schema("mwe.save.preview"),
        "month": _exact_int(world.get("month"), path="$.world.month"),
        "chapter_id": _encode_root(session.chapter_id, path="$.preview.chapter_id"),
        "capital": capital_state["ming"],
        "profile_id": _encode_root(session.profile_id, path="$.preview.profile_id"),
        "active_campaign": type(active_campaign_value) is dict,
        "active_order": active_order,
    }


_TAG_FIELD_SETS: dict[str, frozenset[str]] = {
    "mwe.codec.tuple": frozenset({_TYPE_FIELD, _VERSION_FIELD, "items"}),
    "mwe.codec.ordered_dict": frozenset({_TYPE_FIELD, _VERSION_FIELD, "pairs"}),
    "mwe.rules.EventLogEntry": frozenset(
        {
            _TYPE_FIELD,
            _VERSION_FIELD,
            "event_id",
            "title",
            "kind",
            "month",
            "year",
            "period",
            "visible",
            "summary",
        }
    ),
    "mwe.player.PlayerApplicationError": frozenset(
        {_TYPE_FIELD, _VERSION_FIELD, "code", "message"}
    ),
    "mwe.player.PlayerMonthResult": frozenset(
        {
            _TYPE_FIELD,
            _VERSION_FIELD,
            "execution_month",
            "commands_submitted",
            "confirmations",
            "fired_cards",
            "fired_events",
            "spent",
            "executed_edicts",
            "delivered_messages",
            "month_after",
            "active_campaign",
            "transport_cut_receipts",
            "error",
        }
    ),
    "mwe.player.PlayerCampaignResult": frozenset(
        {
            _TYPE_FIELD,
            _VERSION_FIELD,
            "choice_id",
            "execution_month",
            "month_after",
            "step_result",
            "active_campaign",
            "error",
        }
    ),
    "mwe.agents.ProposalAction": frozenset(
        {_TYPE_FIELD, _VERSION_FIELD, "kind", "province", "amount", "actor", "target"}
    ),
    "mwe.agents.EdictProposal": frozenset(
        {
            _TYPE_FIELD,
            _VERSION_FIELD,
            "title",
            "rationale",
            "actions",
            "expected_benefit",
            "known_risk",
            "confidence",
        }
    ),
    "mwe.agents.TicketDraft": frozenset(
        {
            _TYPE_FIELD,
            _VERSION_FIELD,
            "title",
            "strategic_summary",
            "priorities",
            "proposals",
            "recommended_index",
            "approval_note",
            "known_tradeoffs",
            "confidence",
        }
    ),
    "mwe.court.CourtTicketSession": frozenset(
        {
            _TYPE_FIELD,
            _VERSION_FIELD,
            "ticket_id",
            "draft",
            "public",
            "created_month",
            "created_player_revision",
            "status",
            "selected_proposal_index",
        }
    ),
    "mwe.court.CourtNonceRecord": frozenset(
        {_TYPE_FIELD, _VERSION_FIELD, "fingerprint", "accepted", "error_code", "message"}
    ),
    "mwe.player.DeliberationNonceRecord": frozenset(
        {
            _TYPE_FIELD,
            _VERSION_FIELD,
            "fingerprint",
            "accepted",
            "applied",
            "revision_before",
            "revision_after",
            "error_code",
            "message",
            "judgment",
            "fallback",
            "fallback_reason",
        }
    ),
    "mwe.agents.OfficialSourceTrace": frozenset(
        {
            _TYPE_FIELD,
            _VERSION_FIELD,
            "issue_id",
            "office_id",
            "queries",
            "hit_passage_ids",
            "read_passage_ids",
            "search_status",
            "source_pack_id",
            "source_pack_sha256",
            "plan_fallback",
        }
    ),
    "mwe.player.DelegationNonceRecord": frozenset(
        {
            _TYPE_FIELD,
            _VERSION_FIELD,
            "fingerprint",
            "accepted",
            "applied",
            "revision_before",
            "revision_after",
            "error_code",
            "message",
            "judgment",
            "fallback",
            "fallback_reason",
        }
    ),
    "mwe.player.DelegationMonthSafeMemo": frozenset(
        {_TYPE_FIELD, _VERSION_FIELD, "scope", "key", "result"}
    ),
    "mwe.player.DelegationMonthPublicSummary": frozenset(
        {
            _TYPE_FIELD,
            _VERSION_FIELD,
            "schema",
            "month",
            "memo_hit",
            "logical_call_made",
            "fallback",
            "fallback_reason",
            "error_code",
            "report_focus",
            "public_report",
            "selected_intent_ids",
        }
    ),
}


def _validation_enter(value: object, active: dict[int, str], path: str) -> None:
    identity = id(value)
    if identity in active:
        raise SaveCodecError(f"cycle detected at {path}; object began at {active[identity]}")
    active[identity] = path


def _require_encoded_tuple(value: Any, *, path: str) -> dict[str, Any]:
    expected_fields = _TAG_FIELD_SETS["mwe.codec.tuple"]
    if (
        type(value) is not dict
        or value.get(_TYPE_FIELD) != "mwe.codec.tuple"
        or value.get(_VERSION_FIELD) != 1
        or frozenset(value) != expected_fields
    ):
        raise SaveCodecError(f"{path} must use the tuple codec")
    return value


def _require_encoded_tag(value: Any, tag: str, *, path: str) -> dict[str, Any]:
    expected_fields = _TAG_FIELD_SETS.get(tag)
    if (
        type(value) is not dict
        or value.get(_TYPE_FIELD) != tag
        or value.get(_VERSION_FIELD) != 1
        or expected_fields is None
        or frozenset(value) != expected_fields
    ):
        raise SaveCodecError(f"{path} must use {tag}")
    return value


def _validate_official_source_trace(
    value: dict[str, Any],
    *,
    path: str,
) -> None:
    """Apply the exact live ``OfficialSourceTrace`` constructor contract."""

    tuple_values: dict[str, tuple[str, ...]] = {}
    for field in ("queries", "hit_passage_ids", "read_passage_ids"):
        encoded = _require_encoded_tuple(value[field], path=f"{path}.{field}")
        items = encoded["items"]
        if type(items) is not list:
            raise SaveCodecError(f"{path}.{field} is invalid")
        tuple_values[field] = tuple(items)
    try:
        OfficialSourceTrace(
            issue_id=value["issue_id"],
            office_id=value["office_id"],
            queries=tuple_values["queries"],
            hit_passage_ids=tuple_values["hit_passage_ids"],
            read_passage_ids=tuple_values["read_passage_ids"],
            search_status=value["search_status"],
            source_pack_id=value["source_pack_id"],
            source_pack_sha256=value["source_pack_sha256"],
            plan_fallback=value["plan_fallback"],
        )
    except (TypeError, ValueError) as exc:
        raise SaveCodecError(
            f"{path} violates the OfficialSourceTrace constructor contract"
        ) from exc


def _validate_typed_nonce_fallback(
    value: dict[str, Any],
    tag: str,
    *,
    path: str,
) -> None:
    if not value["fallback"]:
        if value["fallback_reason"] is not None:
            raise SaveCodecError(f"{path} non-fallback record has a fallback reason")
        return
    judgment = value["judgment"]
    if (
        not value["applied"]
        or value["fallback_reason"] is None
        or type(judgment) is not dict
        or judgment.get("outcome") != "unmoved"
    ):
        raise SaveCodecError(
            f"{path} fallback must be applied unmoved / insufficient_evidence"
        )
    evidence_field = (
        "concern_code"
        if tag == "mwe.player.DeliberationNonceRecord"
        else "doctrine_code"
    )
    if judgment.get(evidence_field) != "insufficient_evidence":
        raise SaveCodecError(
            f"{path} fallback must be applied unmoved / insufficient_evidence"
        )


def _validate_tag_scalar_shapes(value: dict[str, Any], tag: str, path: str) -> None:
    def strings(*fields: str) -> None:
        if any(type(value[field]) is not str for field in fields):
            raise SaveCodecError(f"{path} has an invalid string field")

    def integers(*fields: str) -> None:
        if any(type(value[field]) is not int for field in fields):
            raise SaveCodecError(f"{path} has an invalid integer field")

    def booleans(*fields: str) -> None:
        if any(type(value[field]) is not bool for field in fields):
            raise SaveCodecError(f"{path} has an invalid boolean field")

    def optional_strings(*fields: str) -> None:
        if any(item is not None and type(item) is not str for item in (value[field] for field in fields)):
            raise SaveCodecError(f"{path} has an invalid optional string field")

    if tag == "mwe.rules.EventLogEntry":
        strings("event_id", "title", "kind", "summary")
        integers("month")
        _require_nonnegative_int(value["month"], path=f"{path}.month")
        booleans("visible")
        for field in ("year", "period"):
            if value[field] is not None:
                _require_nonnegative_int(value[field], path=f"{path}.{field}")
    elif tag == "mwe.player.PlayerApplicationError":
        strings("code", "message")
    elif tag == "mwe.player.PlayerMonthResult":
        integers("execution_month", "month_after")
        _require_nonnegative_int(value["execution_month"], path=f"{path}.execution_month")
        _require_nonnegative_int(value["month_after"], path=f"{path}.month_after")
        booleans("active_campaign")
        _require_finite_number(value["spent"], path=f"{path}.spent")
        for field in (
            "commands_submitted",
            "confirmations",
            "fired_cards",
            "fired_events",
            "executed_edicts",
            "delivered_messages",
            "transport_cut_receipts",
        ):
            _require_encoded_tuple(value[field], path=f"{path}.{field}")
        if value["error"] is not None:
            _require_encoded_tag(
                value["error"], "mwe.player.PlayerApplicationError", path=f"{path}.error"
            )
    elif tag == "mwe.player.PlayerCampaignResult":
        strings("choice_id")
        integers("execution_month", "month_after")
        _require_nonnegative_int(value["execution_month"], path=f"{path}.execution_month")
        _require_nonnegative_int(value["month_after"], path=f"{path}.month_after")
        booleans("active_campaign")
        if type(value["step_result"]) is not dict:
            raise SaveCodecError(f"{path}.step_result is invalid")
        if value["error"] is not None:
            _require_encoded_tag(
                value["error"], "mwe.player.PlayerApplicationError", path=f"{path}.error"
            )
    elif tag == "mwe.agents.ProposalAction":
        strings("kind")
        integers("amount")
        optional_strings("province", "actor", "target")
    elif tag == "mwe.agents.EdictProposal":
        strings("title", "rationale", "expected_benefit", "known_risk", "confidence")
        if type(value["actions"]) is not list or any(
            type(item) is not dict or item.get(_TYPE_FIELD) != "mwe.agents.ProposalAction"
            for item in value["actions"]
        ):
            raise SaveCodecError(f"{path}.actions is invalid")
        if not 1 <= len(value["actions"]) <= 3:
            raise SaveCodecError(f"{path}.actions count is invalid")
    elif tag == "mwe.agents.TicketDraft":
        strings(
            "title",
            "strategic_summary",
            "approval_note",
            "known_tradeoffs",
            "confidence",
        )
        integers("recommended_index")
        if type(value["priorities"]) is not list or any(type(item) is not str for item in value["priorities"]):
            raise SaveCodecError(f"{path}.priorities is invalid")
        if len(value["priorities"]) > 5:
            raise SaveCodecError(f"{path}.priorities count is invalid")
        if type(value["proposals"]) is not list or any(
            type(item) is not dict or item.get(_TYPE_FIELD) != "mwe.agents.EdictProposal"
            for item in value["proposals"]
        ):
            raise SaveCodecError(f"{path}.proposals is invalid")
        if not 1 <= len(value["proposals"]) <= 3:
            raise SaveCodecError(f"{path}.proposals count is invalid")
        if not 0 <= value["recommended_index"] < len(value["proposals"]):
            raise SaveCodecError(f"{path}.recommended_index is outside proposals")
    elif tag == "mwe.court.CourtTicketSession":
        strings("ticket_id", "status")
        if value["status"] not in {
            "drafted",
            "stale",
            "queued",
            "rejected",
            "shelved",
        }:
            raise SaveCodecError(f"{path}.status is invalid")
        integers("created_month", "created_player_revision")
        _require_nonnegative_int(value["created_month"], path=f"{path}.created_month")
        _require_nonnegative_int(
            value["created_player_revision"], path=f"{path}.created_player_revision"
        )
        if value["selected_proposal_index"] is not None:
            _require_nonnegative_int(
                value["selected_proposal_index"],
                path=f"{path}.selected_proposal_index",
            )
        _require_encoded_tag(value["draft"], "mwe.agents.TicketDraft", path=f"{path}.draft")
        if type(value["public"]) is not dict:
            raise SaveCodecError(f"{path}.public is invalid")
        _validate_court_public_ticket(value["public"], path=f"{path}.public")
        public = value["public"]
        draft = value["draft"]
        if (
            value["selected_proposal_index"] is not None
            and value["selected_proposal_index"] >= len(draft["proposals"])
        ):
            raise SaveCodecError(f"{path}.selected_proposal_index is outside proposals")
        if (
            public["ticket_id"] != value["ticket_id"]
            or public["status"] != value["status"]
            or public["created_month"] != value["created_month"]
            or public["created_player_revision"] != value["created_player_revision"]
            or public["selected_proposal_index"]
            != value["selected_proposal_index"]
            or public["title"] != draft["title"]
            or public["strategic_summary"] != draft["strategic_summary"]
            or public["priorities"] != draft["priorities"]
            or public["recommended_index"] != draft["recommended_index"]
            or public["approval_note"] != draft["approval_note"]
            or public["known_tradeoffs"] != draft["known_tradeoffs"]
            or public["confidence"] != draft["confidence"]
            or len(public["proposals"]) != len(draft["proposals"])
        ):
            raise SaveCodecError(f"{path} public projection differs from its private ticket")
        for index, (public_proposal, draft_proposal) in enumerate(
            zip(public["proposals"], draft["proposals"], strict=True)
        ):
            if any(
                public_proposal[field] != draft_proposal[field]
                for field in (
                    "title",
                    "rationale",
                    "expected_benefit",
                    "known_risk",
                    "confidence",
                )
            ) or len(public_proposal["actions"]) != len(draft_proposal["actions"]):
                raise SaveCodecError(
                    f"{path}.public.proposals[{index}] differs from its private proposal"
                )
            for action_index, (public_action, private_action) in enumerate(
                zip(
                    public_proposal["actions"],
                    draft_proposal["actions"],
                    strict=True,
                )
            ):
                expected_action_id = ACTION_CORE_IDS.get(private_action["kind"], "")
                expected_label = CORE_ACTION_IDS.get(
                    expected_action_id, private_action["kind"]
                )
                if (
                    public_action["action_id"] != expected_action_id
                    or public_action["label"] != expected_label
                ):
                    raise SaveCodecError(
                        f"{path}.public.proposals[{index}].actions[{action_index}] "
                        "differs from its private action identity"
                    )
                payload = public_action["structured_payload"]
                if "amount" in payload and payload["amount"] != private_action["amount"]:
                    raise SaveCodecError(
                        f"{path}.public.proposals[{index}].actions[{action_index}] "
                        "differs from its private amount"
                    )
                if (
                    "region" in payload
                    and payload["region"] != private_action["province"]
                ):
                    raise SaveCodecError(
                        f"{path}.public.proposals[{index}].actions[{action_index}] "
                        "differs from its private region"
                    )
    elif tag == "mwe.court.CourtNonceRecord":
        strings("fingerprint", "message")
        optional_strings("error_code")
        booleans("accepted")
    elif tag in {
        "mwe.player.DeliberationNonceRecord",
        "mwe.player.DelegationNonceRecord",
    }:
        strings("fingerprint", "message")
        optional_strings("error_code", "fallback_reason")
        integers("revision_before", "revision_after")
        before = _require_nonnegative_int(
            value["revision_before"], path=f"{path}.revision_before"
        )
        after = _require_nonnegative_int(
            value["revision_after"], path=f"{path}.revision_after"
        )
        if after < before or (not value["applied"] and after != before):
            raise SaveCodecError(f"{path} has an invalid revision transition")
        booleans("accepted", "applied", "fallback")
        if value["judgment"] is not None and type(value["judgment"]) is not dict:
            raise SaveCodecError(f"{path}.judgment is invalid")
        if value["judgment"] is not None:
            if tag == "mwe.player.DeliberationNonceRecord":
                _validate_deliberation_judgment(
                    value["judgment"], path=f"{path}.judgment"
                )
            else:
                _validate_delegation_judgment(
                    value["judgment"], path=f"{path}.judgment"
                )
        _validate_typed_nonce_fallback(value, tag, path=path)
    elif tag == "mwe.agents.OfficialSourceTrace":
        strings("issue_id", "office_id", "search_status", "source_pack_id", "source_pack_sha256")
        booleans("plan_fallback")
        for field, limit in (("queries", 2), ("hit_passage_ids", 10), ("read_passage_ids", 2)):
            encoded_tuple = _require_encoded_tuple(value[field], path=f"{path}.{field}")
            items = encoded_tuple["items"]
            if type(items) is not list or len(items) > limit or any(type(item) is not str for item in items):
                raise SaveCodecError(f"{path}.{field} is invalid")
        _validate_official_source_trace(value, path=path)
    elif tag == "mwe.player.DelegationMonthSafeMemo":
        for field in ("scope", "key", "result"):
            if type(value[field]) is not dict:
                raise SaveCodecError(f"{path}.{field} is invalid")
        canonical_scope = json.dumps(
            value["scope"],
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        derived_token = sha256(canonical_scope).hexdigest()
        raw = {key: item for key, item in value.items() if key not in _RESERVED_FIELDS}
        if _safe_memo_record(derived_token, raw, path=path) != value:
            raise SaveCodecError(f"{path} is not a canonical safe memo")
    elif tag == "mwe.player.DelegationMonthPublicSummary":
        _public_summary_record(
            {key: item for key, item in value.items() if key not in _RESERVED_FIELDS},
            path=path,
        )
    elif tag not in {"mwe.codec.tuple", "mwe.codec.ordered_dict"}:
        raise SaveCodecError(f"codec tag has no semantic validator: {tag!r}")


def _validate_event_log_entry_tag(value: dict[str, Any], *, path: str) -> None:
    _validate_tag_scalar_shapes(value, "mwe.rules.EventLogEntry", path)


def _validate_player_application_error_tag(
    value: dict[str, Any], *, path: str
) -> None:
    _validate_tag_scalar_shapes(value, "mwe.player.PlayerApplicationError", path)


def _validate_player_month_result_tag(
    value: dict[str, Any], *, path: str
) -> None:
    _validate_tag_scalar_shapes(value, "mwe.player.PlayerMonthResult", path)


def _validate_player_campaign_result_tag(
    value: dict[str, Any], *, path: str
) -> None:
    _validate_tag_scalar_shapes(value, "mwe.player.PlayerCampaignResult", path)


def _validate_proposal_action_tag(value: dict[str, Any], *, path: str) -> None:
    _validate_tag_scalar_shapes(value, "mwe.agents.ProposalAction", path)


def _validate_edict_proposal_tag(value: dict[str, Any], *, path: str) -> None:
    _validate_tag_scalar_shapes(value, "mwe.agents.EdictProposal", path)


def _validate_ticket_draft_tag(value: dict[str, Any], *, path: str) -> None:
    _validate_tag_scalar_shapes(value, "mwe.agents.TicketDraft", path)


def _validate_court_ticket_session_tag(
    value: dict[str, Any], *, path: str
) -> None:
    _validate_tag_scalar_shapes(value, "mwe.court.CourtTicketSession", path)


def _validate_court_nonce_record_tag(
    value: dict[str, Any], *, path: str
) -> None:
    _validate_tag_scalar_shapes(value, "mwe.court.CourtNonceRecord", path)


def _validate_deliberation_nonce_record_tag(
    value: dict[str, Any], *, path: str
) -> None:
    _validate_tag_scalar_shapes(value, "mwe.player.DeliberationNonceRecord", path)


def _validate_official_source_trace_tag(
    value: dict[str, Any], *, path: str
) -> None:
    _validate_tag_scalar_shapes(value, "mwe.agents.OfficialSourceTrace", path)


def _validate_delegation_nonce_record_tag(
    value: dict[str, Any], *, path: str
) -> None:
    _validate_tag_scalar_shapes(value, "mwe.player.DelegationNonceRecord", path)


def _validate_delegation_month_safe_memo_tag(
    value: dict[str, Any], *, path: str
) -> None:
    _validate_tag_scalar_shapes(value, "mwe.player.DelegationMonthSafeMemo", path)


def _validate_delegation_month_public_summary_tag(
    value: dict[str, Any], *, path: str
) -> None:
    _validate_tag_scalar_shapes(
        value,
        "mwe.player.DelegationMonthPublicSummary",
        path,
    )


_CODEC_TAG_SEMANTIC_VALIDATORS: Mapping[
    str, Callable[..., None]
] = MappingProxyType(
    {
        "mwe.rules.EventLogEntry": _validate_event_log_entry_tag,
        "mwe.player.PlayerApplicationError": _validate_player_application_error_tag,
        "mwe.player.PlayerMonthResult": _validate_player_month_result_tag,
        "mwe.player.PlayerCampaignResult": _validate_player_campaign_result_tag,
        "mwe.agents.ProposalAction": _validate_proposal_action_tag,
        "mwe.agents.EdictProposal": _validate_edict_proposal_tag,
        "mwe.agents.TicketDraft": _validate_ticket_draft_tag,
        "mwe.court.CourtTicketSession": _validate_court_ticket_session_tag,
        "mwe.court.CourtNonceRecord": _validate_court_nonce_record_tag,
        "mwe.player.DeliberationNonceRecord": (
            _validate_deliberation_nonce_record_tag
        ),
        "mwe.agents.OfficialSourceTrace": _validate_official_source_trace_tag,
        "mwe.player.DelegationNonceRecord": _validate_delegation_nonce_record_tag,
        "mwe.player.DelegationMonthSafeMemo": (
            _validate_delegation_month_safe_memo_tag
        ),
        "mwe.player.DelegationMonthPublicSummary": (
            _validate_delegation_month_public_summary_tag
        ),
    }
)

validate_codec_tag_registry()


def _validate_encoded_value(
    value: Any, *, path: str, active: dict[int, str],
    plain_dict_ids: frozenset[int] = frozenset(),
) -> None:
    value_type = type(value)
    if value is None or value_type in (str, bool, int):
        return
    if value_type is float:
        if not math.isfinite(value):
            raise SaveCodecError(f"non-finite float at {path}")
        return
    if value_type is list:
        _validation_enter(value, active, path)
        try:
            for index, item in enumerate(value):
                _validate_encoded_value(item, path=f"{path}[{index}]", active=active,
                                        plain_dict_ids=plain_dict_ids)
        finally:
            del active[id(value)]
        return
    if value_type is not dict:
        qualified = f"{value_type.__module__}.{value_type.__qualname__}"
        raise SaveCodecError(f"non-JSON value at {path}: {qualified}")
    if any(type(key) is not str for key in value):
        raise SaveCodecError(f"mapping keys must be exact strings at {path}")
    _validation_enter(value, active, path)
    try:
        has_type = _TYPE_FIELD in value and id(value) not in plain_dict_ids
        has_version = _VERSION_FIELD in value and id(value) not in plain_dict_ids
        if has_type != has_version:
            raise SaveCodecError(f"incomplete typed tag at {path}")
        if has_type:
            tag = value[_TYPE_FIELD]
            if type(tag) is not str or tag not in _TAG_FIELD_SETS:
                raise SaveCodecError(f"unknown typed tag at {path}: {tag!r}")
            if type(value[_VERSION_FIELD]) is not int or value[_VERSION_FIELD] != 1:
                raise SaveCodecError(f"unsupported typed tag version at {path}")
            if frozenset(value) != _TAG_FIELD_SETS[tag]:
                raise SaveCodecError(f"typed tag fields differ at {path}")
            if tag == "mwe.codec.tuple":
                if type(value["items"]) is not list:
                    raise SaveCodecError(f"tuple items must be an array at {path}")
            elif tag == "mwe.codec.ordered_dict":
                pairs = value["pairs"]
                if type(pairs) is not list:
                    raise SaveCodecError(f"ordered pairs must be an array at {path}")
                seen: set[str] = set()
                for index, pair in enumerate(pairs):
                    if type(pair) is not list or len(pair) != 2 or type(pair[0]) is not str:
                        raise SaveCodecError(f"ordered pair {index} is invalid at {path}")
                    if pair[0] in seen:
                        raise SaveCodecError(f"duplicate ordered key at {path}: {pair[0]!r}")
                    seen.add(pair[0])
            semantic_validator = _CODEC_TAG_SEMANTIC_VALIDATORS.get(tag)
            if semantic_validator is not None:
                semantic_validator(value, path=path)
            elif CODEC_TAG_VALIDATION_REGISTRY[tag] != _SHAPE_COMPLETE_REGISTRATION:
                raise SaveCodecError(f"codec tag validation owner is missing: {tag!r}")
        for key, item in value.items():
            _validate_encoded_value(item, path=_path_for_key(path, key), active=active,
                                    plain_dict_ids=plain_dict_ids)
    finally:
        del active[id(value)]


def _validate_schema(value: Any, expected_name: str, *, path: str) -> None:
    if (
        type(value) is not dict
        or frozenset(value) != {"name", "version"}
        or type(value["name"]) is not str
        or value["name"] != expected_name
        or type(value["version"]) is not int
        or value["version"] != 1
    ):
        raise SaveCodecError(f"{path} schema must be {expected_name} v1")


def _ordered_pair_count(value: Any, *, path: str) -> int:
    tagged = _require_encoded_tag(value, "mwe.codec.ordered_dict", path=path)
    pairs = tagged["pairs"]
    if type(pairs) is not list:  # defensive; graph validation checks this first
        raise SaveCodecError(f"{path}.pairs must be an array")
    return len(pairs)


def _ordered_pairs(value: Any, *, path: str) -> list[list[Any]]:
    tagged = _require_encoded_tag(value, "mwe.codec.ordered_dict", path=path)
    pairs = tagged["pairs"]
    if type(pairs) is not list:
        raise SaveCodecError(f"{path}.pairs must be an array")
    return pairs


def _require_positive_limit(document: dict[str, Any], field: str, *, path: str) -> int:
    value = document[field]
    if type(value) is not int or value < 1:
        raise SaveCodecError(f"{path}.{field} must be a positive integer")
    return value


def _require_nonnegative_int(value: Any, *, path: str) -> int:
    if type(value) is not int or value < 0:
        raise SaveCodecError(f"{path} must be a non-negative integer")
    return value


def _require_string(value: Any, *, path: str, allow_empty: bool = False) -> str:
    if type(value) is not str or (not allow_empty and not value):
        raise SaveCodecError(f"{path} must be a{' possibly empty' if allow_empty else ' non-empty'} string")
    return value


def _require_optional_string_field(value: Any, *, path: str) -> str | None:
    if value is None:
        return None
    return _require_string(value, path=path)


def _require_finite_nonnegative_number(value: Any, *, path: str) -> float:
    if type(value) not in (int, float):
        raise SaveCodecError(f"{path} must be a finite non-negative number")
    number = float(value)
    if not math.isfinite(number) or number < 0.0:
        raise SaveCodecError(f"{path} must be a finite non-negative number")
    return number


def _require_finite_number(value: Any, *, path: str) -> float:
    if type(value) not in (int, float) or not math.isfinite(float(value)):
        raise SaveCodecError(f"{path} must be a finite number")
    return float(value)


def _validate_feedback(value: Any, *, path: str, optional: bool) -> None:
    if value is None and optional:
        return
    row = _exact_dict(value, path=path, fields=_FEEDBACK_FIELDS)
    if row["kind"] not in _FEEDBACK_KINDS:
        raise SaveCodecError(f"{path}.kind is invalid")
    _require_string(row["code"], path=f"{path}.code")
    _require_string(row["message"], path=f"{path}.message", allow_empty=True)


def _validate_string_list(value: Any, *, path: str) -> None:
    if type(value) is not list or any(type(item) is not str for item in value):
        raise SaveCodecError(f"{path} must be an array of strings")


def _validate_structured_payload(value: Any, *, path: str) -> None:
    if type(value) is not dict or any(type(key) is not str for key in value):
        raise SaveCodecError(f"{path} must be an exact string-keyed object")
    if not set(value).issubset(_STRUCTURED_PAYLOAD_FIELDS):
        raise SaveCodecError(f"{path} has an unknown action field")
    for key, item in value.items():
        if key == "amount":
            if type(item) is not int:
                raise SaveCodecError(f"{path}.amount must be an exact integer")
        elif type(item) is not str or not item:
            raise SaveCodecError(f"{path}.{key} must be a non-empty string")


def _validate_action_row(value: Any, *, path: str, queued: bool) -> None:
    fields = _QUEUE_ROW_FIELDS if queued else _PUBLIC_ACTION_FIELDS
    row = _exact_dict(value, path=path, fields=fields)
    if queued:
        _require_string(row["queue_id"], path=f"{path}.queue_id")
    for field in (
        "action_id",
        "label",
        "canonical_command",
        "validation_status",
    ):
        _require_string(row[field], path=f"{path}.{field}")
    _require_string(
        row["validation_message"],
        path=f"{path}.validation_message",
        allow_empty=True,
    )
    if row["validation_status"] not in {"valid", "invalid"}:
        raise SaveCodecError(f"{path}.validation_status is invalid")
    _validate_structured_payload(
        row["structured_payload"], path=f"{path}.structured_payload"
    )
    _require_finite_nonnegative_number(
        row["estimated_cost"], path=f"{path}.estimated_cost"
    )
    if queued and row["validation_status"] != "valid":
        raise SaveCodecError(f"{path} queued action must remain valid")
    if row["validation_status"] == "valid" and row["validation_message"] != "":
        raise SaveCodecError(f"{path} valid action cannot retain an error message")
    if row["validation_status"] == "invalid" and (
        row["structured_payload"] != {} or float(row["estimated_cost"]) != 0.0
    ):
        raise SaveCodecError(f"{path} invalid action must retain no executable payload")
    if row["validation_status"] == "invalid" and not row["validation_message"]:
        raise SaveCodecError(f"{path} invalid action must retain its public error")


def _validate_player_history(value: Any, *, path: str) -> None:
    if type(value) is not list:
        raise SaveCodecError(f"{path} must be an array")
    month_fields = frozenset(
        {
            "kind",
            "execution_month",
            "month_after",
            "commands",
            "confirmations",
            "fired_cards",
            "spent",
            "executed_edict_count",
            "delivered_message_count",
        }
    )
    campaign_fields = frozenset(
        {
            "kind",
            "execution_month",
            "month_after",
            "choice_id",
            "status",
            "resolved",
        }
    )
    for index, item in enumerate(value):
        item_path = f"{path}[{index}]"
        if type(item) is not dict:
            raise SaveCodecError(f"{item_path} must be an object")
        kind = item.get("kind")
        fields = month_fields if kind == "month" else campaign_fields if kind == "campaign" else None
        if fields is None or frozenset(item) != fields:
            raise SaveCodecError(f"{item_path} fields differ from the history contract")
        _require_nonnegative_int(item["execution_month"], path=f"{item_path}.execution_month")
        _require_nonnegative_int(item["month_after"], path=f"{item_path}.month_after")
        if kind == "month":
            for field in ("commands", "confirmations", "fired_cards"):
                _validate_string_list(item[field], path=f"{item_path}.{field}")
            _require_finite_number(item["spent"], path=f"{item_path}.spent")
            _require_nonnegative_int(
                item["executed_edict_count"],
                path=f"{item_path}.executed_edict_count",
            )
            _require_nonnegative_int(
                item["delivered_message_count"],
                path=f"{item_path}.delivered_message_count",
            )
        else:
            _require_string(item["choice_id"], path=f"{item_path}.choice_id")
            _require_string(item["status"], path=f"{item_path}.status", allow_empty=True)
            if type(item["resolved"]) is not bool:
                raise SaveCodecError(f"{item_path}.resolved must be an exact bool")


def _validate_court_public_ticket(value: Any, *, path: str) -> None:
    ticket = _exact_dict(value, path=path, fields=_COURT_PUBLIC_TICKET_FIELDS)
    for field in (
        "ticket_id",
        "status",
        "title",
        "strategic_summary",
        "approval_note",
        "known_tradeoffs",
        "confidence",
    ):
        _require_string(ticket[field], path=f"{path}.{field}", allow_empty=True)
    if not ticket["ticket_id"]:
        raise SaveCodecError(f"{path}.ticket_id must be non-empty")
    if ticket["status"] not in {
        "drafted",
        "stale",
        "queued",
        "rejected",
        "shelved",
    }:
        raise SaveCodecError(f"{path}.status is invalid")
    _require_nonnegative_int(ticket["created_month"], path=f"{path}.created_month")
    _require_nonnegative_int(
        ticket["created_player_revision"], path=f"{path}.created_player_revision"
    )
    recommended = _require_nonnegative_int(
        ticket["recommended_index"], path=f"{path}.recommended_index"
    )
    selected = ticket["selected_proposal_index"]
    if selected is not None:
        _require_nonnegative_int(selected, path=f"{path}.selected_proposal_index")
    _validate_string_list(ticket["priorities"], path=f"{path}.priorities")
    proposals = ticket["proposals"]
    if type(proposals) is not list or not proposals:
        raise SaveCodecError(f"{path}.proposals must be a non-empty array")
    if recommended >= len(proposals) or (
        selected is not None and selected >= len(proposals)
    ):
        raise SaveCodecError(f"{path} proposal index is outside proposals")
    for index, raw_proposal in enumerate(proposals):
        proposal_path = f"{path}.proposals[{index}]"
        proposal = _exact_dict(
            raw_proposal,
            path=proposal_path,
            fields=_COURT_PUBLIC_PROPOSAL_FIELDS,
        )
        if proposal["proposal_index"] != index:
            raise SaveCodecError(f"{proposal_path}.proposal_index is not canonical")
        for field in (
            "title",
            "rationale",
            "expected_benefit",
            "known_risk",
            "confidence",
        ):
            _require_string(proposal[field], path=f"{proposal_path}.{field}", allow_empty=True)
        for field in ("recommended", "validator_ok"):
            if type(proposal[field]) is not bool:
                raise SaveCodecError(f"{proposal_path}.{field} must be an exact bool")
        if proposal["recommended"] is not (index == recommended):
            raise SaveCodecError(f"{proposal_path}.recommended is inconsistent")
        _require_finite_nonnegative_number(
            proposal["estimated_total_cost"],
            path=f"{proposal_path}.estimated_total_cost",
        )
        for field in ("validator_errors", "validator_warnings"):
            _validate_string_list(proposal[field], path=f"{proposal_path}.{field}")
        actions = proposal["actions"]
        if type(actions) is not list:
            raise SaveCodecError(f"{proposal_path}.actions must be an array")
        for action_index, action in enumerate(actions):
            _validate_action_row(
                action,
                path=f"{proposal_path}.actions[{action_index}]",
                queued=False,
            )
        expected_total = sum(float(action["estimated_cost"]) for action in actions)
        if float(proposal["estimated_total_cost"]) != expected_total:
            raise SaveCodecError(
                f"{proposal_path}.estimated_total_cost differs from its actions"
            )
        computed_ok = bool(actions) and not proposal["validator_errors"] and all(
            action["validation_status"] == "valid" for action in actions
        )
        if proposal["validator_ok"] is not computed_ok:
            raise SaveCodecError(
                f"{proposal_path}.validator_ok differs from public validation fields"
            )


def _private_action_value(value: Any, *, path: str) -> ProposalAction:
    action = _require_encoded_tag(value, "mwe.agents.ProposalAction", path=path)
    return ProposalAction(
        kind=action["kind"],
        province=action["province"],
        amount=action["amount"],
        actor=action["actor"],
        target=action["target"],
    )


def _private_proposal_value(value: Any, *, path: str) -> EdictProposal:
    proposal = _require_encoded_tag(value, "mwe.agents.EdictProposal", path=path)
    return EdictProposal(
        title=proposal["title"],
        rationale=proposal["rationale"],
        actions=[
            _private_action_value(item, path=f"{path}.actions[{index}]")
            for index, item in enumerate(proposal["actions"])
        ],
        expected_benefit=proposal["expected_benefit"],
        known_risk=proposal["known_risk"],
        confidence=proposal["confidence"],
    )


def _expected_current_court_action(
    action: ProposalAction,
    *,
    world: dict[str, Any],
    debug: dict[str, Any],
    observed: dict[str, Any],
    ordinal: int,
) -> tuple[dict[str, Any], str | None]:
    """Reapply the formal, read-only action projection to current save authority."""

    action_id = ACTION_CORE_IDS.get(str(action.kind).strip(), "")
    label = CORE_ACTION_IDS.get(action_id, str(action.kind).strip())
    try:
        command = proposal_action_to_command(action, world)
    except ValueError:
        command = ""
    try:
        if action_id not in CORE_ACTION_IDS:
            raise ValueError(f"action is not in the Player V1 registry: {action.kind}")
        real_kind = CORE_ACTION_IDS[action_id]
        fields = required_action_fields(real_kind)
        payload: dict[str, Any] = {"action_id": action_id}
        if "region" in fields:
            region = canonical_region_id(str(action.province or ""))
            if not region:
                raise ValueError(f"{real_kind} requires a region")
            payload["region"] = region
        if "army" in fields:
            payload["army"] = find_army_id(world, str(action.actor or ""))
        if "target" in fields:
            payload["target"] = find_army_id(world, str(action.target or ""))
        if "amount" in fields:
            if type(action.amount) is not int:
                raise ValueError("amount must be an integer")
            payload["amount"] = action.amount
        validated = validate_structured_player_action(world, debug, observed, payload)
    except ValueError as exc:
        error = _validation_text(
            f"action {ordinal}: structured player validation failed: {exc}"
        )
        return (
            {
                "action_id": action_id,
                "label": label,
                "canonical_command": command,
                "structured_payload": {},
                "estimated_cost": 0.0,
                "validation_status": "invalid",
                "validation_message": error,
            },
            error,
        )
    return (
        {
            "action_id": validated.action_id,
            "label": validated.label,
            "canonical_command": validated.canonical_command,
            "structured_payload": {
                key: item
                for key, item in validated.structured_payload.items()
                if key != "action_id"
            },
            "estimated_cost": float(validated.estimated_cost),
            "validation_status": "valid",
            "validation_message": "",
        },
        None,
    )


def _validate_static_court_action_projection(
    ticket: dict[str, Any],
    *,
    world: dict[str, Any],
) -> None:
    """Bind cached action identity/command/payload/cost without live revalidation."""

    draft = _require_encoded_tag(
        ticket["draft"], "mwe.agents.TicketDraft", path="$.court.ticket_private.draft"
    )
    for proposal_index, (private_encoded, public_proposal) in enumerate(
        zip(draft["proposals"], ticket["public"]["proposals"], strict=True)
    ):
        private_proposal = _private_proposal_value(
            private_encoded,
            path=f"$.court.ticket_private.draft.proposals[{proposal_index}]",
        )
        for action_index, (action, public_action) in enumerate(
            zip(private_proposal.actions, public_proposal["actions"], strict=True)
        ):
            action_path = (
                f"$.court.ticket_private.public.proposals[{proposal_index}]"
                f".actions[{action_index}]"
            )
            action_id = ACTION_CORE_IDS.get(str(action.kind).strip(), "")
            if action_id not in CORE_ACTION_IDS:
                if public_action["validation_status"] != "invalid":
                    raise SaveCodecError(f"{action_path} unknown private action is executable")
                continue
            try:
                expected_command = proposal_action_to_command(action, world)
            except ValueError:
                expected_command = ""
            if public_action["canonical_command"] != expected_command:
                raise SaveCodecError(
                    f"{action_path}.canonical_command differs from private intent"
                )
            if public_action["validation_status"] != "valid":
                continue
            real_kind = CORE_ACTION_IDS[action_id]
            expected_payload: dict[str, Any] = {}
            try:
                for field in required_action_fields(real_kind):
                    if field == "region":
                        region = canonical_region_id(str(action.province or ""))
                        if not region:
                            raise ValueError("region is absent")
                        expected_payload[field] = region
                    elif field == "army":
                        expected_payload[field] = find_army_id(
                            world, str(action.actor or "")
                        )
                    elif field == "target":
                        expected_payload[field] = find_army_id(
                            world, str(action.target or "")
                        )
                    else:
                        expected_payload[field] = action.amount
            except ValueError as exc:
                raise SaveCodecError(
                    f"{action_path} cannot derive its executable payload"
                ) from exc
            if public_action["structured_payload"] != expected_payload:
                raise SaveCodecError(
                    f"{action_path}.structured_payload differs from private intent"
                )
            base_cost = (
                float(action.amount)
                if real_kind in {"募兵", "练兵", "配械", "补给", "拨饷"}
                else float(order_cost(real_kind, action.amount))
            )
            allowed_costs = {base_cost}
            if action_id in {
                "land_survey",
                "audit_exemption",
                "fiscal_reform",
                "cut_stipends",
            }:
                allowed_costs.add(base_cost * 0.5)
            if float(public_action["estimated_cost"]) not in allowed_costs:
                raise SaveCodecError(
                    f"{action_path}.estimated_cost differs from formal cost semantics"
                )


def _validate_current_court_projection(
    ticket: dict[str, Any],
    *,
    world: dict[str, Any],
    observed: dict[str, Any],
) -> None:
    """Bind a current ticket's complete public actions to private typed intent."""

    draft = _require_encoded_tag(
        ticket["draft"], "mwe.agents.TicketDraft", path="$.court.ticket_private.draft"
    )
    public = ticket["public"]
    rebuilt_debug = debug_snapshot(world, [], [])
    for proposal_index, (private_encoded, public_proposal) in enumerate(
        zip(draft["proposals"], public["proposals"], strict=True)
    ):
        private_proposal = _private_proposal_value(
            private_encoded,
            path=f"$.court.ticket_private.draft.proposals[{proposal_index}]",
        )
        expected_actions: list[dict[str, Any]] = []
        for ordinal, action in enumerate(private_proposal.actions, start=1):
            expected, _error = _expected_current_court_action(
                action,
                world=world,
                debug=rebuilt_debug,
                observed=observed,
                ordinal=ordinal,
            )
            expected_actions.append(expected)
        if public_proposal["actions"] != expected_actions:
            raise SaveCodecError(
                f"$.court.ticket_private.public.proposals[{proposal_index}].actions "
                "differ from the formal current action projection"
            )


def _validate_court_state(
    court: dict[str, Any],
    *,
    world: dict[str, Any],
    player: dict[str, Any],
) -> None:
    conversations = _ordered_pairs(court["conversations"], path="$.court.conversations")
    for pair_index, pair in enumerate(conversations):
        _require_string(pair[0], path=f"$.court.conversations[{pair_index}].key")
        turns = pair[1]
        if type(turns) is not list or len(turns) > court["thread_turn_limit"]:
            raise SaveCodecError("court conversation exceeds thread_turn_limit")
        for turn_index, raw_turn in enumerate(turns):
            turn_path = f"$.court.conversations[{pair_index}].turns[{turn_index}]"
            turn = _exact_dict(raw_turn, path=turn_path, fields=_COURT_TURN_FIELDS)
            for field in (
                "turn_id",
                "office_id",
                "character_id",
                "display_name",
                "text",
            ):
                _require_string(turn[field], path=f"{turn_path}.{field}", allow_empty=field == "text")
            if turn["speaker"] not in {"player", "official"}:
                raise SaveCodecError(f"{turn_path}.speaker is invalid")
            _require_nonnegative_int(turn["month"], path=f"{turn_path}.month")

    selected = court["selected_office_id"]
    if selected is not None:
        _require_string(selected, path="$.court.selected_office_id")
    public = court["ticket_public"]
    if public is not None:
        _validate_court_public_ticket(public, path="$.court.ticket_public")
    private = court["ticket_private"]
    if private is not None:
        tagged = _require_encoded_tag(
            private,
            "mwe.court.CourtTicketSession",
            path="$.court.ticket_private",
        )
        _validate_court_public_ticket(tagged["public"], path="$.court.ticket_private.public")
        if public is None or public != tagged["public"]:
            raise SaveCodecError("court public ticket is not linked to its private ticket")
        current_ticket = (
            tagged["created_month"] == world["month"]
            and tagged["created_player_revision"] == player["revision"]
        )
        selected_index = tagged["selected_proposal_index"]
        if (tagged["status"] == "queued") is not (selected_index is not None):
            raise SaveCodecError("court ticket selection differs from its lifecycle status")
        _validate_static_court_action_projection(tagged, world=world)
        if current_ticket:
            observed = player["observed"]
            assert type(observed) is dict
            _validate_current_court_projection(
                tagged,
                world=world,
                observed=observed,
            )
    elif public is not None:
        raise SaveCodecError("court public ticket has no private ticket owner")
    history = court["ticket_history"]
    if type(history) is not list:
        raise SaveCodecError("$.court.ticket_history must be an array")
    for index, raw_row in enumerate(history):
        row_path = f"$.court.ticket_history[{index}]"
        row = _exact_dict(raw_row, path=row_path, fields=_COURT_HISTORY_FIELDS)
        for field in ("ticket_id", "status", "title", "replacement_ticket_id"):
            _require_string(row[field], path=f"{row_path}.{field}", allow_empty=field == "title")
        for field in ("created_month", "closed_month"):
            _require_nonnegative_int(row[field], path=f"{row_path}.{field}")
        if row["selected_proposal_index"] is not None:
            _require_nonnegative_int(
                row["selected_proposal_index"],
                path=f"{row_path}.selected_proposal_index",
            )
    _validate_feedback(court["feedback"], path="$.court.feedback", optional=True)
    for field in ("next_turn_number", "next_ticket_number"):
        _require_positive_limit(court, field, path="$.court")


def _validate_deliberation_judgment(value: Any, *, path: str) -> None:
    judgment = _exact_dict(
        value,
        path=path,
        fields=frozenset({"scope", "outcome", "concern_code", "public_reason"}),
    )
    if judgment["scope"] not in {"central", "local"}:
        raise SaveCodecError(f"{path}.scope is invalid")
    if judgment["outcome"] not in _DELEGATION_OUTCOMES:
        raise SaveCodecError(f"{path}.outcome is invalid")
    for field in ("concern_code", "public_reason"):
        _require_string(judgment[field], path=f"{path}.{field}")


def _validate_deliberation_state(deliberation: dict[str, Any]) -> None:
    if type(deliberation["historical_source_grep_in_deliberation"]) is not bool:
        raise SaveCodecError("deliberation historical-source flag must be an exact bool")
    _validate_feedback(deliberation["feedback"], path="$.deliberation.feedback", optional=True)
    _require_positive_limit(deliberation, "next_turn_number", path="$.deliberation")
    retained_turns: dict[str, dict[str, Any]] = {}
    for field, scope in (
        ("central_conversations", "central"),
        ("local_conversations", "local"),
    ):
        pairs = _ordered_pairs(deliberation[field], path=f"$.deliberation.{field}")
        if len(pairs) > deliberation["thread_limit"]:
            raise SaveCodecError(f"deliberation {field} exceeds thread_limit")
        for pair_index, pair in enumerate(pairs):
            conversation_id = _require_string(
                pair[0], path=f"$.deliberation.{field}[{pair_index}].key"
            )
            turns = pair[1]
            if type(turns) is not list or len(turns) > deliberation["turn_limit"]:
                raise SaveCodecError(f"deliberation {field} exceeds turn_limit")
            for turn_index, raw_turn in enumerate(turns):
                turn_path = f"$.deliberation.{field}[{pair_index}].turns[{turn_index}]"
                turn = _exact_dict(
                    raw_turn, path=turn_path, fields=_DELIBERATION_TURN_FIELDS
                )
                for text_field in (
                    "turn_id",
                    "text",
                    "session_id",
                    "office_id",
                    "office_label",
                    "holder_id",
                    "holder_name",
                ):
                    _require_string(turn[text_field], path=f"{turn_path}.{text_field}")
                if turn["speaker"] not in {"player", "official"}:
                    raise SaveCodecError(f"{turn_path}.speaker is invalid")
                if type(turn["fallback"]) is not bool:
                    raise SaveCodecError(f"{turn_path}.fallback must be an exact bool")
                _require_nonnegative_int(turn["month"], path=f"{turn_path}.month")
                expected_key_part = turn["seat_id"] if scope == "central" else turn["office_id"]
                if scope == "central":
                    _require_string(turn["seat_id"], path=f"{turn_path}.seat_id")
                elif turn["seat_id"] is not None:
                    raise SaveCodecError(f"{turn_path}.seat_id must be null for local scope")
                expected_id = "::".join(
                    (turn["session_id"], expected_key_part, turn["holder_id"])
                )
                if conversation_id != expected_id:
                    raise SaveCodecError(f"{turn_path} does not match its conversation key")
                if turn["speaker"] == "player":
                    if turn["outcome"] is not None or turn["concern_code"] is not None or turn["fallback"]:
                        raise SaveCodecError(f"{turn_path} player outcome fields are invalid")
                else:
                    if turn["outcome"] not in _DELEGATION_OUTCOMES:
                        raise SaveCodecError(f"{turn_path}.outcome is invalid")
                    _require_string(turn["concern_code"], path=f"{turn_path}.concern_code")
                    if turn["fallback"] and (
                        turn["outcome"] != "unmoved"
                        or turn["concern_code"] != "insufficient_evidence"
                    ):
                        raise SaveCodecError(
                            f"{turn_path} fallback must be "
                            "unmoved / insufficient_evidence"
                        )
                if turn["turn_id"] in retained_turns:
                    raise SaveCodecError("duplicate deliberation turn_id")
                retained_turns[turn["turn_id"]] = turn
    traces = _ordered_pairs(
        deliberation["source_traces"], path="$.deliberation.source_traces"
    )
    for index, pair in enumerate(traces):
        turn = retained_turns.get(pair[0])
        if turn is None or turn["speaker"] != "official":
            raise SaveCodecError("source trace is not owned by a retained official turn")
        _require_encoded_tag(
            pair[1],
            "mwe.agents.OfficialSourceTrace",
            path=f"$.deliberation.source_traces[{index}]",
        )


def _validate_delegation_judgment(value: Any, *, path: str) -> None:
    judgment = _exact_dict(
        value,
        path=path,
        fields=frozenset({"outcome", "doctrine_code", "public_reason"}),
    )
    if judgment["outcome"] not in _DELEGATION_OUTCOMES:
        raise SaveCodecError(f"{path}.outcome is invalid")
    if judgment["doctrine_code"] not in _DELEGATION_DOCTRINES:
        raise SaveCodecError(f"{path}.doctrine_code is invalid")
    _require_string(judgment["public_reason"], path=f"{path}.public_reason")


def _validate_delegation_report(value: Any, *, path: str) -> None:
    report = _exact_dict(value, path=path, fields=_DELEGATION_REPORT_FIELDS)
    _validate_schema(report["schema"], "mwe.dushi_month_summary", path=f"{path}.schema")
    _require_nonnegative_int(report["month"], path=f"{path}.month")
    if type(report["fallback"]) is not bool:
        raise SaveCodecError(f"{path}.fallback must be an exact bool")
    for field in ("fallback_reason", "error_code"):
        _require_optional_string_field(report[field], path=f"{path}.{field}")
    for field in ("report_focus", "public_report"):
        _require_string(report[field], path=f"{path}.{field}")


def _validate_delegation_state(delegation: dict[str, Any]) -> None:
    _validate_feedback(delegation["feedback"], path="$.delegation.feedback", optional=True)
    _require_positive_limit(delegation, "next_turn_number", path="$.delegation")
    conversations = _ordered_pairs(
        delegation["conversations"], path="$.delegation.conversations"
    )
    if len(conversations) > delegation["thread_limit"]:
        raise SaveCodecError("delegation conversations exceed thread_limit")
    for pair_index, pair in enumerate(conversations):
        conversation_id = _require_string(
            pair[0], path=f"$.delegation.conversations[{pair_index}].key"
        )
        turns = pair[1]
        if type(turns) is not list or len(turns) > delegation["turn_limit"]:
            raise SaveCodecError("delegation conversations exceed turn_limit")
        emperor_turns = 0
        for turn_index, raw_turn in enumerate(turns):
            turn_path = f"$.delegation.conversations[{pair_index}].turns[{turn_index}]"
            turn = _exact_dict(raw_turn, path=turn_path, fields=_DELEGATION_TURN_FIELDS)
            _require_nonnegative_int(turn["turn_number"], path=f"{turn_path}.turn_number")
            for field in ("speaker_label", "text"):
                _require_string(turn[field], path=f"{turn_path}.{field}")
            if type(turn["fallback"]) is not bool:
                raise SaveCodecError(f"{turn_path}.fallback must be an exact bool")
            if turn["speaker"] == "emperor":
                emperor_turns += 1
                if turn["outcome"] is not None or turn["doctrine_code"] is not None or turn["fallback"]:
                    raise SaveCodecError(f"{turn_path} emperor outcome fields are invalid")
            elif turn["speaker"] == "holder":
                if turn["outcome"] not in _DELEGATION_OUTCOMES:
                    raise SaveCodecError(f"{turn_path}.outcome is invalid")
                if turn["doctrine_code"] not in _DELEGATION_DOCTRINES:
                    raise SaveCodecError(f"{turn_path}.doctrine_code is invalid")
                if turn["fallback"] and (
                    turn["outcome"] != "unmoved"
                    or turn["doctrine_code"] != "insufficient_evidence"
                ):
                    raise SaveCodecError(
                        f"{turn_path} fallback must be "
                        "unmoved / insufficient_evidence"
                    )
            else:
                raise SaveCodecError(f"{turn_path}.speaker is invalid")
        if emperor_turns > delegation["talk_limit"]:
            raise SaveCodecError("delegation conversation exceeds talk_limit")
        if "::" not in conversation_id:
            raise SaveCodecError("delegation conversation key is invalid")
    doctrine = delegation["doctrine_by_thread"]
    if type(doctrine) is not dict or any(
        type(key) is not str
        or not key
        or type(item) is not str
        or item not in _DELEGATION_DOCTRINES
        for key, item in doctrine.items()
    ):
        raise SaveCodecError("delegation doctrine map is invalid")
    reports = _ordered_pairs(
        delegation["latest_report_by_thread"],
        path="$.delegation.latest_report_by_thread",
    )
    if len(reports) > delegation["thread_limit"]:
        raise SaveCodecError("delegation latest reports exceed thread_limit")
    for index, pair in enumerate(reports):
        _require_string(pair[0], path=f"$.delegation.latest_report_by_thread[{index}].key")
        _validate_delegation_report(
            pair[1], path=f"$.delegation.latest_report_by_thread[{index}].report"
        )


def _validate_nonce_semantics(documents: Mapping[str, Any]) -> None:
    court = documents["runtime/court.json"]
    deliberation = documents["runtime/deliberation.json"]
    delegation = documents["runtime/delegation.json"]
    assert type(court) is dict and type(deliberation) is dict and type(delegation) is dict
    for index, pair in enumerate(_ordered_pairs(court["processed_nonces"], path="$.court.processed_nonces")):
        _require_string(pair[0], path=f"$.court.processed_nonces[{index}].nonce")
        record = _require_encoded_tag(
            pair[1], "mwe.court.CourtNonceRecord", path=f"$.court.processed_nonces[{index}]"
        )
        _require_string(record["fingerprint"], path=f"$.court.processed_nonces[{index}].fingerprint")
        _require_string(record["message"], path=f"$.court.processed_nonces[{index}].message", allow_empty=True)
    for label, document, tag, judgment_validator in (
        (
            "deliberation",
            deliberation,
            "mwe.player.DeliberationNonceRecord",
            _validate_deliberation_judgment,
        ),
        (
            "delegation",
            delegation,
            "mwe.player.DelegationNonceRecord",
            _validate_delegation_judgment,
        ),
    ):
        pairs = _ordered_pairs(document["processed_nonces"], path=f"$.{label}.processed_nonces")
        for index, pair in enumerate(pairs):
            _require_string(pair[0], path=f"$.{label}.processed_nonces[{index}].nonce")
            record = _require_encoded_tag(pair[1], tag, path=f"$.{label}.processed_nonces[{index}]")
            before = _require_nonnegative_int(
                record["revision_before"], path=f"$.{label}.processed_nonces[{index}].revision_before"
            )
            after = _require_nonnegative_int(
                record["revision_after"], path=f"$.{label}.processed_nonces[{index}].revision_after"
            )
            if after < before or (not record["applied"] and after != before):
                raise SaveCodecError(f"{label} nonce revision transition is invalid")
            judgment = record["judgment"]
            if judgment is not None:
                judgment_validator(
                    judgment,
                    path=f"$.{label}.processed_nonces[{index}].judgment",
                )
            _validate_typed_nonce_fallback(
                record,
                tag,
                path=f"$.{label}.processed_nonces[{index}]",
            )


def _validate_player_continuation(player: dict[str, Any]) -> None:
    for field in ("profile_id", "scenario_pack_id", "chapter_id", "view_mode"):
        _require_string(player[field], path=f"$.player.{field}")
    if player["view_mode"] not in PLAYER_VIEW_MODES:
        raise SaveCodecError("$.player.view_mode is not a supported Player view mode")
    if type(player["seed"]) is not int:
        raise SaveCodecError("$.player.seed must be an exact integer")
    for field in ("revision", "observed_month"):
        _require_nonnegative_int(player[field], path=f"$.player.{field}")
    _require_positive_limit(player, "next_queue_number", path="$.player")
    overrides = player["feature_overrides"]
    if type(overrides) is not dict or any(
        type(key) is not str or not key or type(item) is not bool
        for key, item in overrides.items()
    ):
        raise SaveCodecError("player feature_overrides must be a string-to-bool map")
    orders = player["pending_orders"]
    if type(orders) is not list:
        raise SaveCodecError("player pending_orders must be an array")
    queue_ids: set[str] = set()
    for index, order in enumerate(orders):
        _validate_action_row(order, path=f"$.player.pending_orders[{index}]", queued=True)
        queue_id = order["queue_id"]
        if queue_id in queue_ids:
            raise SaveCodecError("player pending queue IDs must be unique")
        queue_ids.add(queue_id)
    if type(player["observed"]) is not dict:
        raise SaveCodecError("player observed state must be an exact object")
    _validate_player_history(player["recent_history"], path="$.player.recent_history")
    _validate_feedback(player["feedback"], path="$.player.feedback", optional=False)
    nonce_pairs = _ordered_pairs(
        player["processed_nonces"], path="$.player.processed_nonces"
    )
    for index, pair in enumerate(nonce_pairs):
        _require_string(pair[0], path=f"$.player.processed_nonces[{index}].nonce")
        _require_string(
            pair[1], path=f"$.player.processed_nonces[{index}].fingerprint"
        )


def _validate_runtime_limits(documents: Mapping[str, Any]) -> None:
    player = documents["state/player_session.json"]
    assert type(player) is dict
    nonce_limit = _require_positive_limit(player, "processed_nonce_limit", path="$.player")
    history_limit = _require_positive_limit(player, "history_limit", path="$.player")
    player_nonce_pairs = _ordered_pairs(
        player["processed_nonces"], path="$.player.processed_nonces"
    )
    if len(player_nonce_pairs) > nonce_limit:
        raise SaveCodecError("player processed nonces exceed their limit")
    if any(type(pair[1]) is not str for pair in player_nonce_pairs):
        raise SaveCodecError("player processed nonce fingerprints must be strings")
    if type(player["recent_history"]) is not list or len(player["recent_history"]) > history_limit:
        raise SaveCodecError("player recent history exceeds its limit")

    court = documents["runtime/court.json"]
    assert type(court) is dict
    court_nonce_limit = _require_positive_limit(court, "nonce_limit", path="$.court")
    thread_turn_limit = _require_positive_limit(court, "thread_turn_limit", path="$.court")
    prompt_turn_limit = _require_positive_limit(court, "prompt_turn_limit", path="$.court")
    ticket_history_limit = _require_positive_limit(court, "ticket_history_limit", path="$.court")
    if prompt_turn_limit > thread_turn_limit or ticket_history_limit > 8:
        raise SaveCodecError("court runtime limits are inconsistent")
    court_nonce_pairs = _ordered_pairs(
        court["processed_nonces"], path="$.court.processed_nonces"
    )
    if len(court_nonce_pairs) > court_nonce_limit:
        raise SaveCodecError("court processed nonces exceed their limit")
    if any(
        type(pair[1]) is not dict
        or pair[1].get(_TYPE_FIELD) != "mwe.court.CourtNonceRecord"
        for pair in court_nonce_pairs
    ):
        raise SaveCodecError("court processed nonce record type is invalid")
    if type(court["ticket_history"]) is not list or len(court["ticket_history"]) > ticket_history_limit:
        raise SaveCodecError("court ticket history exceeds its limit")
    conversations = _require_encoded_tag(
        court["conversations"], "mwe.codec.ordered_dict", path="$.court.conversations"
    )["pairs"]
    if any(type(pair[1]) is not list or len(pair[1]) > thread_turn_limit for pair in conversations):
        raise SaveCodecError("court conversation exceeds thread_turn_limit")

    deliberation = documents["runtime/deliberation.json"]
    assert type(deliberation) is dict
    deliberation_nonce_limit = _require_positive_limit(deliberation, "nonce_limit", path="$.deliberation")
    deliberation_thread_limit = _require_positive_limit(deliberation, "thread_limit", path="$.deliberation")
    deliberation_turn_limit = _require_positive_limit(deliberation, "turn_limit", path="$.deliberation")
    if deliberation_turn_limit < 2:
        raise SaveCodecError("deliberation turn_limit must retain an exchange")
    deliberation_nonce_pairs = _ordered_pairs(
        deliberation["processed_nonces"], path="$.deliberation.processed_nonces"
    )
    if len(deliberation_nonce_pairs) > deliberation_nonce_limit:
        raise SaveCodecError("deliberation processed nonces exceed their limit")
    if any(
        type(pair[1]) is not dict
        or pair[1].get(_TYPE_FIELD) != "mwe.player.DeliberationNonceRecord"
        for pair in deliberation_nonce_pairs
    ):
        raise SaveCodecError("deliberation processed nonce record type is invalid")
    retained_turn_ids: set[str] = set()
    for field in ("central_conversations", "local_conversations"):
        pairs = _require_encoded_tag(
            deliberation[field], "mwe.codec.ordered_dict", path=f"$.deliberation.{field}"
        )["pairs"]
        if len(pairs) > deliberation_thread_limit:
            raise SaveCodecError(f"deliberation {field} exceeds thread_limit")
        for pair in pairs:
            if type(pair[1]) is not list or len(pair[1]) > deliberation_turn_limit:
                raise SaveCodecError(f"deliberation {field} exceeds turn_limit")
            for turn in pair[1]:
                if type(turn) is dict and type(turn.get("turn_id")) is str:
                    retained_turn_ids.add(turn["turn_id"])
    trace_pairs = _require_encoded_tag(
        deliberation["source_traces"],
        "mwe.codec.ordered_dict",
        path="$.deliberation.source_traces",
    )["pairs"]
    if any(pair[0] not in retained_turn_ids for pair in trace_pairs):
        raise SaveCodecError("source trace is not owned by a retained turn")
    if any(
        type(pair[1]) is not dict
        or pair[1].get(_TYPE_FIELD) != "mwe.agents.OfficialSourceTrace"
        for pair in trace_pairs
    ):
        raise SaveCodecError("deliberation source trace type is invalid")

    delegation = documents["runtime/delegation.json"]
    assert type(delegation) is dict
    delegation_nonce_limit = _require_positive_limit(delegation, "nonce_limit", path="$.delegation")
    delegation_thread_limit = _require_positive_limit(delegation, "thread_limit", path="$.delegation")
    delegation_turn_limit = _require_positive_limit(delegation, "turn_limit", path="$.delegation")
    _require_positive_limit(delegation, "talk_limit", path="$.delegation")
    if delegation_turn_limit < 2:
        raise SaveCodecError("delegation turn_limit must retain an exchange")
    delegation_nonce_pairs = _ordered_pairs(
        delegation["processed_nonces"], path="$.delegation.processed_nonces"
    )
    if len(delegation_nonce_pairs) > delegation_nonce_limit:
        raise SaveCodecError("delegation processed nonces exceed their limit")
    if any(
        type(pair[1]) is not dict
        or pair[1].get(_TYPE_FIELD) != "mwe.player.DelegationNonceRecord"
        for pair in delegation_nonce_pairs
    ):
        raise SaveCodecError("delegation processed nonce record type is invalid")
    conversation_pairs = _require_encoded_tag(
        delegation["conversations"], "mwe.codec.ordered_dict", path="$.delegation.conversations"
    )["pairs"]
    if len(conversation_pairs) > delegation_thread_limit or any(
        type(pair[1]) is not list or len(pair[1]) > delegation_turn_limit
        for pair in conversation_pairs
    ):
        raise SaveCodecError("delegation conversations exceed their limits")
    latest_count = _ordered_pair_count(
        delegation["latest_report_by_thread"], path="$.delegation.latest_report_by_thread"
    )
    if latest_count > delegation_thread_limit:
        raise SaveCodecError("delegation latest reports exceed thread_limit")
    doctrine = delegation["doctrine_by_thread"]
    if type(doctrine) is not dict or any(
        type(key) is not str or type(value) is not str
        for key, value in doctrine.items()
    ):
        raise SaveCodecError("delegation doctrine map is invalid")

    month = documents["runtime/delegation_month.json"]
    assert type(month) is dict
    memo_limit = _require_positive_limit(month, "memo_limit", path="$.delegation_month")
    summary_limit = _require_positive_limit(month, "summary_limit", path="$.delegation_month")
    memos = month["plan_memos"]
    summaries = month["public_summaries"]
    if type(memos) is not list or len(memos) > memo_limit:
        raise SaveCodecError("delegation month memos exceed their limit")
    if type(summaries) is not list or len(summaries) > summary_limit:
        raise SaveCodecError("delegation month summaries exceed their limit")
    for index, row in enumerate(memos):
        if type(row) is not dict or set(row) != {"scope_token", "memo"}:
            raise SaveCodecError(f"delegation month memo row {index} is invalid")
        token = row["scope_token"]
        memo = _require_encoded_tag(
            row["memo"],
            "mwe.player.DelegationMonthSafeMemo",
            path=f"$.delegation_month.plan_memos[{index}].memo",
        )
        raw = {key: item for key, item in memo.items() if key not in _RESERVED_FIELDS}
        # Reuse the capture-time semantic validator, then compare its canonical
        # output.  It neither reconstructs nor mutates a live runtime.
        expected = _safe_memo_record(
            token,
            raw,
            path=f"$.delegation_month.plan_memos[{index}].memo",
        )
        if expected != memo:
            raise SaveCodecError(f"delegation month memo row {index} is not canonical")
    for index, summary in enumerate(summaries):
        _require_encoded_tag(
            summary,
            "mwe.player.DelegationMonthPublicSummary",
            path=f"$.delegation_month.public_summaries[{index}]",
        )


def validate_save_documents(
    documents: Mapping[str, Any], *, plain_dict_ids: frozenset[int] = frozenset(),
) -> None:
    """Validate eight decoded H5-A documents without rebuilding live objects."""

    if not isinstance(documents, Mapping) or any(type(key) is not str for key in documents):
        raise SaveCodecError("save documents must be a string-keyed mapping")
    if tuple(documents) != SAVE_DOCUMENT_PATHS or set(documents) != set(SAVE_DOCUMENT_PATHS):
        raise SaveCodecError("save document inventory or order differs from H5-A V1")
    expected_shapes = {
        "state/world.json": frozenset({"schema", "world"}),
        "state/rng.json": frozenset(
            {"schema", "algorithm", "state_version", "state_vector", "gauss_next"}
        ),
        "state/player_session.json": frozenset({"schema", *PLAYER_SESSION_SAVED_FIELDS}),
        "runtime/court.json": frozenset({"schema", *COURT_RUNTIME_SAVED_FIELDS}),
        "runtime/deliberation.json": frozenset(
            {"schema", *DELIBERATION_RUNTIME_SAVED_FIELDS}
        ),
        "runtime/delegation.json": frozenset(
            {"schema", *DELEGATION_RUNTIME_SAVED_FIELDS}
        ),
        "runtime/delegation_month.json": frozenset(
            {"schema", *_DELEGATION_MONTH_DOCUMENT_FIELDS}
        ),
        "preview.json": frozenset(
            {
                "schema",
                "month",
                "chapter_id",
                "capital",
                "profile_id",
                "active_campaign",
                "active_order",
            }
        ),
    }
    schema_names = {
        "state/world.json": "mwe.save.world",
        "state/rng.json": "mwe.save.rng",
        "state/player_session.json": "mwe.save.player_session",
        "runtime/court.json": "mwe.save.court_runtime",
        "runtime/deliberation.json": "mwe.save.deliberation_runtime",
        "runtime/delegation.json": "mwe.save.delegation_runtime",
        "runtime/delegation_month.json": "mwe.save.delegation_month_runtime",
        "preview.json": "mwe.save.preview",
    }
    for path in SAVE_DOCUMENT_PATHS:
        document = documents[path]
        if type(document) is not dict or frozenset(document) != expected_shapes[path]:
            raise SaveCodecError(f"document fields differ at {path}")
        _validate_schema(document["schema"], schema_names[path], path=path)
        _validate_encoded_value(document, path=f"$.documents[{path!r}]", active={},
                                plain_dict_ids=plain_dict_ids)
        _scan_sensitive_material(document, document_path=path)

    world = documents["state/world.json"]
    rng = documents["state/rng.json"]
    player = documents["state/player_session.json"]
    preview = documents["preview.json"]
    assert type(world) is dict and type(rng) is dict and type(player) is dict
    assert type(preview) is dict
    if type(world["world"]) is not dict:
        raise SaveCodecError("state/world.json world must be an object")
    world_fields = frozenset(world["world"])
    missing_world_fields = frozenset(WORLD_V1_REQUIRED_FIELDS) - world_fields
    unknown_world_fields = world_fields - frozenset(WORLD_V1_FIELDS)
    if missing_world_fields:
        raise SaveCodecError(
            "state/world.json world is missing required V1 fields: "
            + ", ".join(sorted(missing_world_fields))
        )
    if unknown_world_fields:
        raise SaveCodecError(
            "state/world.json world contains fields outside the V1 contract: "
            + ", ".join(sorted(unknown_world_fields))
        )
    _require_nonnegative_int(world["world"].get("month"), path="$.world.month")
    if rng["algorithm"] != "python_random_mt19937" or rng["state_version"] != 3:
        raise SaveCodecError("unsupported RNG contract")
    vector = rng["state_vector"]
    if type(vector) is not list or len(vector) != _MT_VECTOR_LENGTH:
        raise SaveCodecError("RNG state vector has an invalid shape")
    if any(type(word) is not int or not 0 <= word <= 0xFFFFFFFF for word in vector[:-1]):
        raise SaveCodecError("RNG state vector has an invalid word")
    if type(vector[-1]) is not int or not 0 <= vector[-1] <= _MT_STATE_WORDS:
        raise SaveCodecError("RNG state position is invalid")
    if rng["gauss_next"] is not None and (
        type(rng["gauss_next"]) is not float or not math.isfinite(rng["gauss_next"])
    ):
        raise SaveCodecError("RNG Gaussian cache is invalid")
    for field in ("profile_id", "scenario_pack_id", "chapter_id", "view_mode"):
        if type(player[field]) is not str:
            raise SaveCodecError(f"player {field} must be a string")
    for field in ("seed", "revision", "observed_month", "next_queue_number"):
        if type(player[field]) is not int:
            raise SaveCodecError(f"player {field} must be an integer")
    for field in ("feature_overrides", "observed", "feedback"):
        if type(player[field]) is not dict:
            raise SaveCodecError(f"player {field} must be an object")
    for field in ("pending_orders", "recent_history"):
        if type(player[field]) is not list:
            raise SaveCodecError(f"player {field} must be an array")
    if player["last_month_receipt"] is not None:
        _require_encoded_tag(
            player["last_month_receipt"],
            "mwe.player.PlayerMonthResult",
            path="$.player.last_month_receipt",
        )
    if player["last_campaign_result"] is not None:
        _require_encoded_tag(
            player["last_campaign_result"],
            "mwe.player.PlayerCampaignResult",
            path="$.player.last_campaign_result",
        )
    if any(type(preview[field]) is not str for field in ("chapter_id", "capital", "profile_id")):
        raise SaveCodecError("preview string fields are invalid")
    if type(preview["month"]) is not int or any(
        type(preview[field]) is not bool for field in ("active_campaign", "active_order")
    ):
        raise SaveCodecError("preview scalar fields are invalid")
    if preview["month"] != world["world"].get("month"):
        raise SaveCodecError("preview month differs from world authority")
    if preview["chapter_id"] != player["chapter_id"] or preview["profile_id"] != player["profile_id"]:
        raise SaveCodecError("preview identity differs from player continuation state")
    world_authority = world["world"]
    capital_state = world_authority.get("capital")
    if (
        type(capital_state) is not dict
        or type(capital_state.get("ming")) is not str
        or not capital_state["ming"]
    ):
        raise SaveCodecError("world capital authority is invalid")
    if preview["capital"] != capital_state["ming"]:
        raise SaveCodecError("preview capital differs from world authority")
    active_campaign = world_authority.get("active_campaign")
    if active_campaign is not None and type(active_campaign) is not dict:
        raise SaveCodecError("world active campaign authority is invalid")
    if preview["active_campaign"] is not (type(active_campaign) is dict):
        raise SaveCodecError("preview campaign status differs from world authority")
    delegated = world_authority.get("delegated_command")
    active_order = False
    if delegated is not None:
        if type(delegated) is not dict:
            raise SaveCodecError("world delegated command authority is invalid")
        orders = delegated.get("operational_orders")
        if type(orders) is not dict:
            raise SaveCodecError("world delegated operational orders are invalid")
        if any(type(order) is not dict for order in orders.values()):
            raise SaveCodecError("world delegated operational order is invalid")
        active_order = any(
            order.get("status") in {"active", "returning"}
            for order in orders.values()
        )
    if preview["active_order"] is not active_order:
        raise SaveCodecError("preview order status differs from world authority")
    run_config = world_authority.get("run_config")
    if type(run_config) is not dict:
        raise SaveCodecError("world run_config authority is invalid")
    for field in ("profile_id", "scenario_pack_id"):
        if type(run_config.get(field)) is not str:
            raise SaveCodecError(f"world run_config {field} must be an exact string")
    if type(run_config.get("seed")) is not int:
        raise SaveCodecError("world run_config seed must be an exact integer")
    run_overrides = run_config.get("feature_overrides")
    if type(run_overrides) is not dict or any(
        type(key) is not str or not key or type(item) is not bool
        for key, item in run_overrides.items()
    ):
        raise SaveCodecError(
            "world run_config feature_overrides must be a string-to-bool map"
        )
    for player_field, config_field in (
        ("profile_id", "profile_id"),
        ("scenario_pack_id", "scenario_pack_id"),
        ("seed", "seed"),
        ("feature_overrides", "feature_overrides"),
    ):
        if player[player_field] != run_config.get(config_field):
            raise SaveCodecError(
                f"player {player_field} differs from world run_config authority"
            )
    _validate_runtime_limits(documents)
    _validate_player_continuation(player)
    if player["observed_month"] > world_authority["month"]:
        raise SaveCodecError("player observed_month cannot exceed world month")
    court = documents["runtime/court.json"]
    deliberation = documents["runtime/deliberation.json"]
    delegation = documents["runtime/delegation.json"]
    assert type(court) is dict and type(deliberation) is dict and type(delegation) is dict
    _validate_court_state(court, world=world_authority, player=player)
    _validate_deliberation_state(deliberation)
    _validate_delegation_state(delegation)
    _validate_nonce_semantics(documents)


def capture_save_documents(
    session: PlayerSession,
    court_runtime: PlayerCourtRuntimeSession,
    deliberation_runtime: PlayerDeliberationRuntimeSession,
    delegation_runtime: PlayerDelegationRuntimeSession,
    delegation_month_runtime: DelegationMonthRuntimeSession,
) -> dict[str, dict[str, Any]]:
    """Capture the exact eight non-manifest H5-A documents without mutation."""

    _require_exact_runtime(session, PlayerSession, "session")
    _require_exact_runtime(court_runtime, PlayerCourtRuntimeSession, "court_runtime")
    _require_exact_runtime(
        deliberation_runtime,
        PlayerDeliberationRuntimeSession,
        "deliberation_runtime",
    )
    _require_exact_runtime(
        delegation_runtime,
        PlayerDelegationRuntimeSession,
        "delegation_runtime",
    )
    _require_exact_runtime(
        delegation_month_runtime,
        DelegationMonthRuntimeSession,
        "delegation_month_runtime",
    )

    world = _encode_root(session.world, path="$.world")
    if type(world) is not dict:
        raise SaveCodecError("session.world must be an exact dict")
    documents: dict[str, dict[str, Any]] = {
        "state/world.json": {"schema": _schema("mwe.save.world"), "world": world},
        "state/rng.json": _rng_document(session.rng),
        "state/player_session.json": _player_session_document(session),
        "runtime/court.json": _court_document(court_runtime),
        "runtime/deliberation.json": _deliberation_document(deliberation_runtime),
        "runtime/delegation.json": _delegation_document(delegation_runtime),
        "runtime/delegation_month.json": _delegation_month_document(
            delegation_month_runtime
        ),
        "preview.json": _preview_document(session),
    }
    if tuple(documents) != SAVE_DOCUMENT_PATHS:  # pragma: no cover - local construction
        raise RuntimeError("save document inventory drifted")
    # The returned graph itself must remain within the same closed plain-data
    # contract.  This catches an accidental future codec that returns an object.
    for name, document in documents.items():
        json.dumps(
            document,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        if type(document) is not dict:  # pragma: no cover - local construction
            raise RuntimeError(f"save document {name} is not an object")
    validate_save_documents(documents)
    return documents


__all__ = [
    "CODEC_TAGS",
    "CODEC_TAG_VALIDATION_REGISTRY",
    "COURT_RUNTIME_SAVED_FIELDS",
    "DELEGATION_MONTH_RUNTIME_SAVED_FIELDS",
    "DELEGATION_RUNTIME_SAVED_FIELDS",
    "DELIBERATION_RUNTIME_SAVED_FIELDS",
    "PLAYER_SESSION_EXCLUDED_FIELDS",
    "PLAYER_SESSION_SAVED_FIELDS",
    "SAVE_DOCUMENT_PATHS",
    "WORLD_V1_FIELDS",
    "WORLD_V1_REQUIRED_FIELDS",
    "SaveCodecError",
    "capture_save_documents",
    "validate_codec_tag_registry",
    "validate_save_documents",
]
