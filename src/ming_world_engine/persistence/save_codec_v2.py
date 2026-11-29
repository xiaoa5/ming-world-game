"""Explicit live-graph V2 capture and decoding with plain-dict order authority.

No files, clients, global encoder switches, reflection imports or heap dump.
The V1 semantic view below is validation-only; it never supplies V2 capture or
restoration values. All envelope overhead counts toward the existing bounds.
"""
from __future__ import annotations

from collections import OrderedDict
from types import MappingProxyType
from typing import Any

from ming_world_engine.agents.proposals import EdictProposal, ProposalAction
from ming_world_engine.agents.source_aware_deliberation import OfficialSourceTrace
from ming_world_engine.agents.ticketing import TicketDraft
from ming_world_engine.court.runtime import CourtNonceRecord, PlayerCourtRuntimeSession
from ming_world_engine.court.ticketing import CourtTicketSession
from ming_world_engine.player.application import PlayerApplicationError, PlayerCampaignResult, PlayerMonthResult
from ming_world_engine.player.delegation_runtime import DelegationNonceRecord, PlayerDelegationRuntimeSession
from ming_world_engine.player.deliberation_runtime import DeliberationNonceRecord, PlayerDeliberationRuntimeSession
from ming_world_engine.player.delegation_month_runtime import DelegationMonthRuntimeSession
from ming_world_engine.player.session import PlayerSession
from ming_world_engine.rules.events import EventLogEntry

from . import save_codec as v1
from .mwesave import canonical_json_bytes, MAX_JSON_DEPTH, MAX_JSON_NODES

DICT_TAG = "mwe.codec.dict"
CODEC_TAGS_V2 = (*v1.CODEC_TAGS, DICT_TAG)
ORDER_SEMANTICS = "preserve-plain-dict-insertion-order"
TYPE, VERSION = "$mwe_type", "$mwe_version"
MEMO, SUMMARY = v1.CODEC_TAGS[-2:]

CONSTRUCTORS = MappingProxyType({
    "mwe.rules.EventLogEntry": EventLogEntry,
    "mwe.player.PlayerApplicationError": PlayerApplicationError,
    "mwe.player.PlayerMonthResult": PlayerMonthResult,
    "mwe.player.PlayerCampaignResult": PlayerCampaignResult,
    "mwe.agents.ProposalAction": ProposalAction,
    "mwe.agents.EdictProposal": EdictProposal,
    "mwe.agents.TicketDraft": TicketDraft,
    "mwe.court.CourtTicketSession": CourtTicketSession,
    "mwe.court.CourtNonceRecord": CourtNonceRecord,
    "mwe.player.DeliberationNonceRecord": DeliberationNonceRecord,
    "mwe.agents.OfficialSourceTrace": OfficialSourceTrace,
    "mwe.player.DelegationNonceRecord": DelegationNonceRecord,
})
# Exact named-field inventory, not dataclass/__dict__ reflection.
TYPE_FIELDS = MappingProxyType({
    EventLogEntry: ("event_id", "title", "kind", "month", "year", "period", "visible", "summary"),
    PlayerApplicationError: ("code", "message"),
    PlayerMonthResult: ("execution_month", "commands_submitted", "confirmations", "fired_cards", "fired_events", "spent", "executed_edicts", "delivered_messages", "month_after", "active_campaign", "transport_cut_receipts", "error"),
    PlayerCampaignResult: ("choice_id", "execution_month", "month_after", "step_result", "active_campaign", "error"),
    ProposalAction: ("kind", "province", "amount", "actor", "target"),
    EdictProposal: ("title", "rationale", "actions", "expected_benefit", "known_risk", "confidence"),
    TicketDraft: ("title", "strategic_summary", "priorities", "proposals", "recommended_index", "approval_note", "known_tradeoffs", "confidence"),
    CourtTicketSession: ("ticket_id", "draft", "public", "created_month", "created_player_revision", "status", "selected_proposal_index"),
    CourtNonceRecord: ("fingerprint", "accepted", "error_code", "message"),
    DeliberationNonceRecord: ("fingerprint", "accepted", "applied", "revision_before", "revision_after", "error_code", "message", "judgment", "fallback", "fallback_reason"),
    OfficialSourceTrace: ("issue_id", "office_id", "queries", "hit_passage_ids", "read_passage_ids", "search_status", "source_pack_id", "source_pack_sha256", "plan_fallback"),
    DelegationNonceRecord: ("fingerprint", "accepted", "applied", "revision_before", "revision_after", "error_code", "message", "judgment", "fallback", "fallback_reason"),
})
TYPE_TAGS = {kind: tag for tag, kind in CONSTRUCTORS.items()}


def _envelope(tag: str, **fields: Any) -> dict[str, Any]:
    return {TYPE: tag, VERSION: 2, **fields}


def encode_value_v2(value: Any) -> Any:
    """Capture exact live types; plain map keys (including markers) are data."""
    active: set[int] = set()
    nodes = 0

    def encode(item: Any, depth: int) -> Any:
        nonlocal nodes
        nodes += 1
        if depth > MAX_JSON_DEPTH or nodes > MAX_JSON_NODES:
            raise v1.SaveCodecError("V2 live graph exceeds structure limits")
        kind = type(item)
        if item is None or kind in (str, bool, int, float):
            return item
        if id(item) in active:
            raise v1.SaveCodecError("V2 live graph contains a cycle")
        active.add(id(item))
        try:
            if kind in (dict, OrderedDict):
                if any(type(key) is not str for key in item):
                    raise v1.SaveCodecError("V2 map keys must be exact strings")
                pairs = [[key, encode(val, depth + 1)] for key, val in item.items()]
                return _envelope(DICT_TAG, entries=pairs) if kind is dict else _envelope("mwe.codec.ordered_dict", pairs=pairs)
            if kind is list:
                return [encode(val, depth + 1) for val in item]
            if kind is tuple:
                return _envelope("mwe.codec.tuple", items=[encode(val, depth + 1) for val in item])
            fields = TYPE_FIELDS.get(kind)
            if fields is None:
                raise v1.SaveCodecError("V2 unsupported exact live type")
            return _envelope(TYPE_TAGS[kind], **{key: encode(getattr(item, key), depth + 1) for key in fields})
        finally:
            active.remove(id(item))

    result = encode(value, 0)
    # Includes envelope/pair expansion, depth, node and finite scalar checks.
    canonical_json_bytes(result)
    return result


def _legacy_value(value: Any, plain_ids: set[int]) -> Any:
    """Validate shape while producing only a detached semantic-check view."""
    if type(value) is list:
        return [_legacy_value(item, plain_ids) for item in value]
    if type(value) is not dict:
        return value
    tag = value.get(TYPE)
    if type(tag) is not str or tag not in CODEC_TAGS_V2 or type(value.get(VERSION)) is not int or value[VERSION] != 2:
        raise v1.SaveCodecError("unknown or untagged V2 data object")
    if tag in (DICT_TAG, "mwe.codec.ordered_dict"):
        field = "entries" if tag == DICT_TAG else "pairs"
        if set(value) != {TYPE, VERSION, field} or type(value[field]) is not list:
            raise v1.SaveCodecError("V2 map envelope is invalid")
        seen: set[str] = set()
        pairs = []
        for pair in value[field]:
            if type(pair) is not list or len(pair) != 2 or type(pair[0]) is not str or pair[0] in seen:
                raise v1.SaveCodecError("V2 pair/key is invalid or duplicated")
            seen.add(pair[0])
            pairs.append([pair[0], _legacy_value(pair[1], plain_ids)])
        if tag == DICT_TAG:
            result = dict(pairs)
            # A literal game key cannot acquire typed provenance in the legacy
            # semantic checker. Retain its value under an inert check-only key
            # (so security scanning still sees it), and neutralize the marker.
            # Neither this view nor its keys are ever captured or decoded.
            if TYPE in result:
                marker_value_key = "__v2_plain_marker_value__"
                while marker_value_key in result:
                    marker_value_key += "_"
                result[marker_value_key] = result[TYPE]
                result[TYPE] = None
            plain_ids.add(id(result))
            return result
        return {TYPE: tag, VERSION: 1, "pairs": pairs}
    if tag in (MEMO, SUMMARY):
        if set(value) != {TYPE, VERSION, "record"} or type(value["record"]) is not dict or value["record"].get(TYPE) != DICT_TAG:
            raise v1.SaveCodecError("V2 safe record envelope is invalid")
        record = _legacy_value(value["record"], plain_ids)
        plain_ids.discard(id(record))
        return {TYPE: tag, VERSION: 1, **record}
    if set(value) != v1._TAG_FIELD_SETS[tag]:
        raise v1.SaveCodecError("V2 typed fields differ from explicit inventory")
    return {TYPE: tag, VERSION: 1, **{key: _legacy_value(val, plain_ids) for key, val in value.items() if key not in (TYPE, VERSION)}}


def _decode(value: Any) -> Any:
    if type(value) is list:
        return [_decode(item) for item in value]
    if type(value) is not dict:
        return value
    tag = value[TYPE]
    if tag == DICT_TAG:
        return {key: _decode(item) for key, item in value["entries"]}
    if tag == "mwe.codec.ordered_dict":
        return OrderedDict((key, _decode(item)) for key, item in value["pairs"])
    if tag == "mwe.codec.tuple":
        return tuple(_decode(item) for item in value["items"])
    if tag in (MEMO, SUMMARY):
        return _decode(value["record"])
    return CONSTRUCTORS[tag](**{key: _decode(item) for key, item in value.items() if key not in (TYPE, VERSION)})


def decode_value_v2(value: Any) -> Any:
    canonical_json_bytes(value)
    plain_ids: set[int] = set()
    legacy = _legacy_value(value, plain_ids)
    v1._validate_encoded_value(legacy, path="$.v2", active={}, plain_dict_ids=frozenset(plain_ids))
    return _decode(value)


def _record(name: str, **fields: Any) -> dict[str, Any]:
    return {"schema": {"name": name, "version": 2}, **fields}


def _owner(owner: Any, kind: type, fields: tuple[str, ...], name: str) -> dict[str, Any]:
    v1._require_exact_runtime(owner, kind, name)
    return _record(name, **{field: encode_value_v2(getattr(owner, field)) for field in fields})


def capture_save_documents_v2(session: PlayerSession, court: PlayerCourtRuntimeSession,
    deliberation: PlayerDeliberationRuntimeSession, delegation: PlayerDelegationRuntimeSession,
    month: DelegationMonthRuntimeSession) -> dict[str, dict[str, Any]]:
    v1._require_exact_runtime(session, PlayerSession, "player")
    v1._require_exact_runtime(month, DelegationMonthRuntimeSession, "delegation_month")
    rng = v1._rng_document(session.rng)
    rng["schema"]["version"] = 2
    preview = v1._preview_document(session)
    preview["schema"]["version"] = 2
    if type(month._plan_memos) is not OrderedDict or type(month._public_summaries) is not list:
        raise v1.SaveCodecError("V2 delegation month owner types differ")
    documents = {
        "state/world.json": _record("mwe.save.world", world=encode_value_v2(session.world)),
        "state/rng.json": rng,
        "state/player_session.json": _owner(session, PlayerSession, v1.PLAYER_SESSION_SAVED_FIELDS, "mwe.save.player_session"),
        "runtime/court.json": _owner(court, PlayerCourtRuntimeSession, v1.COURT_RUNTIME_SAVED_FIELDS, "mwe.save.court_runtime"),
        "runtime/deliberation.json": _owner(deliberation, PlayerDeliberationRuntimeSession, v1.DELIBERATION_RUNTIME_SAVED_FIELDS, "mwe.save.deliberation_runtime"),
        "runtime/delegation.json": _owner(delegation, PlayerDelegationRuntimeSession, v1.DELEGATION_RUNTIME_SAVED_FIELDS, "mwe.save.delegation_runtime"),
        "runtime/delegation_month.json": _record("mwe.save.delegation_month_runtime",
            memo_limit=month.memo_limit, summary_limit=month.summary_limit,
            plan_memos=[{"scope_token": key, "memo": _envelope(MEMO, record=encode_value_v2(value))} for key, value in month._plan_memos.items()],
            public_summaries=[_envelope(SUMMARY, record=encode_value_v2(value)) for value in month._public_summaries]),
        "preview.json": preview,
    }
    validate_save_documents_v2(documents)
    return documents


def validate_save_documents_v2(documents: dict[str, Any]) -> dict[str, Any]:
    """Validate V2 then reuse frozen semantic checks on an order-retaining view.

    Court public status is a cached projection in V1. Only this validation view
    normalizes it for the existing cross-check; V2 saves/restores live fields.
    """
    if type(documents) is not dict or tuple(documents) != v1.SAVE_DOCUMENT_PATHS:
        raise v1.SaveCodecError("V2 document inventory/order differs")
    plain_ids: set[int] = set()
    legacy = {}
    for path, document in documents.items():
        canonical_json_bytes(document)
        if type(document) is not dict or type(document.get("schema")) is not dict or document["schema"].get("version") != 2 or type(document["schema"].get("version")) is not int:
            raise v1.SaveCodecError("V2 document schema is invalid")
        row = {"schema": {**document["schema"], "version": 1}}
        for key, value in document.items():
            if key == "schema":
                continue
            if path == "runtime/delegation_month.json" and key == "plan_memos":
                if type(value) is not list or any(type(item) is not dict or set(item) != {"scope_token", "memo"} for item in value):
                    raise v1.SaveCodecError("V2 memo rows are invalid")
                row[key] = [{"scope_token": item["scope_token"], "memo": _legacy_value(item["memo"], plain_ids)} for item in value]
            else:
                row[key] = _legacy_value(value, plain_ids)
        legacy[path] = row
    court = legacy["runtime/court.json"]
    ticket = court.get("ticket_private")
    # Never sanitize away malformed/private content before validating it.
    # Even a stale cache is persisted data and must have closed safe shape.
    for path, document in legacy.items():
        v1._scan_sensitive_material(document, document_path=path)
    if type(ticket) is dict and ticket.get(TYPE) == "mwe.court.CourtTicketSession":
        v1._validate_court_public_ticket(court.get("ticket_public"), path="$.court.ticket_public")
        v1._validate_court_public_ticket(ticket.get("public"), path="$.court.ticket_private.public")
        mutable_cache_fields = {"status", "selected_proposal_index"}
        if {key: val for key, val in court["ticket_public"].items() if key not in mutable_cache_fields} != {key: val for key, val in ticket["public"].items() if key not in mutable_cache_fields}:
            raise v1.SaveCodecError("Court cache differs outside its lazy lifecycle fields")
        plain_ids.discard(id(ticket["public"]))
        plain_ids.discard(id(court["ticket_public"]))
        ticket["public"] = {**ticket["public"], "status": ticket["status"], "selected_proposal_index": ticket["selected_proposal_index"]}
        court["ticket_public"] = dict(ticket["public"])
    v1.validate_save_documents(legacy, plain_dict_ids=frozenset(plain_ids))
    return legacy


def decode_documents_v2(documents: dict[str, Any]) -> dict[str, Any]:
    validate_save_documents_v2(documents)
    result = {}
    for path, document in documents.items():
        row = {"schema": dict(document["schema"])}
        for key, value in document.items():
            if key == "schema":
                continue
            if path == "runtime/delegation_month.json" and key == "plan_memos":
                row[key] = [{"scope_token": item["scope_token"], "memo": _decode(item["memo"])} for item in value]
            else:
                row[key] = _decode(value)
        result[path] = row
    return result
