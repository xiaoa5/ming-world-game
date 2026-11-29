"""Private blind-ticket drafting and public Court ticket projection.

The decision model only sees the existing blind context.  Its response is
immediately de-anonymized, deterministically revalidated, and copied into an
explicit public allowlist; the raw provider response and blind draft are never
retained by this module.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from copy import deepcopy
import re
from typing import Any

from ming_world_engine.agents.blind_alias import build_blind_alias_map
from ming_world_engine.agents.blind_projection import build_blind_decision_context
from ming_world_engine.agents.blind_ticketing import ALLOWED_BLIND_ACTION_KINDS
from ming_world_engine.agents.context_packets import build_context_packet
from ming_world_engine.agents.grand_secretary_blind_runner import (
    ask_grand_secretary_for_blind_ticket,
)
from ming_world_engine.agents.instructions import get_instruction_profile
from ming_world_engine.agents.proposal_validator import proposal_action_to_command
from ming_world_engine.agents.proposals import EdictProposal, ProposalAction
from ming_world_engine.agents.retrieval import (
    build_retrieval_bundle,
    default_blind_queries_for_profile,
)
from ming_world_engine.agents.ticket_validator import validate_ticket
from ming_world_engine.agents.ticketing import TicketDraft
from ming_world_engine.domain.regions import canonical_region_id
from ming_world_engine.domain.symbols import ACTION_CORE_IDS, CORE_ACTION_IDS
from ming_world_engine.player.actions import (
    build_action_registry_v1,
    required_action_fields,
    validate_structured_player_action,
)
from ming_world_engine.player.llm_runtime import (
    PlayerLLMRuntimeSession,
    sanitize_public_text,
)
from ming_world_engine.player.session import PlayerSession
from ming_world_engine.rules.army_actions import find_army_id

from ._session_snapshot import PlayerSessionSnapshot
from .runtime import sanitize_court_text


DEFAULT_COURT_TICKET_QUESTION = "请据本月局势拟具可供朱批的数案。"
MAX_COURT_TICKET_QUESTION_CHARS = 600
MAX_COURT_TICKET_TOKENS = 1_600
_GRAND_SECRETARY_OFFICE_ID = "内阁首辅"
_BLIND_SCENE_KIND = "grand_secretary_blind_ticketing"
_PLAYER_ACTION_IDS = frozenset(row["action_id"] for row in build_action_registry_v1())
_UNKNOWN_ALIAS_RE = re.compile(r"(?:OFF|[RPAOW])\d{2,}")
_URL_RE = re.compile(r"(?i)https?://[^\s<>\"']+")


@dataclass(slots=True)
class CourtTicketSession:
    """One session-only real ticket plus its safe public projection."""

    ticket_id: str
    draft: TicketDraft = field(repr=False)
    public: dict[str, Any] = field(repr=False)
    created_month: int
    created_player_revision: int
    status: str = "drafted"
    selected_proposal_index: int | None = None


@dataclass(frozen=True, slots=True)
class CourtProposalValidation:
    """Fresh approval-time validation for one independently selected plan."""

    ok: bool
    structured_payloads: tuple[dict[str, Any], ...]
    errors: tuple[str, ...]
    warnings: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class _PreparedAction:
    payload: dict[str, Any] | None
    public: dict[str, Any]
    error: str | None


def _unique_text(values: list[str]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(value for value in values if value))


def _validation_text(value: Any, *, limit: int = 600) -> str:
    text = sanitize_public_text(value, limit=limit)
    text = _URL_RE.sub("[地址已隐藏]", text)
    return _UNKNOWN_ALIAS_RE.sub("[代称已隐藏]", text)


def _entity_name(world: Mapping[str, Any], bucket: str, entity_id: str) -> str:
    container = world.get(bucket, {})
    row = container.get(entity_id) if isinstance(container, Mapping) else None
    if isinstance(row, Mapping):
        return str(row.get("name") or row.get("label") or entity_id)
    return entity_id


def _known_alias_replacements(
    alias_map: Mapping[str, Any],
    world: Mapping[str, Any],
) -> dict[str, str]:
    replacements: dict[str, str] = {}
    specs = (
        ("alias_to_region", None),
        ("alias_to_army", "armies"),
        ("alias_to_power", "powers"),
        ("alias_to_character", "characters"),
        ("alias_to_weapon", None),
        ("alias_to_office", None),
    )
    for map_name, bucket in specs:
        reverse = alias_map.get(map_name, {})
        if not isinstance(reverse, Mapping):
            continue
        for raw_alias, raw_entity_id in reverse.items():
            alias = str(raw_alias)
            entity_id = str(raw_entity_id)
            if not alias:
                continue
            replacements[alias] = (
                _entity_name(world, bucket, entity_id) if bucket else entity_id
            )
    return replacements


def _replace_known_aliases(value: Any, replacements: Mapping[str, str]) -> str:
    text = str(value or "")
    if not replacements:
        return text
    pattern = re.compile(
        r"(?<![A-Za-z0-9_])(?:"
        + "|".join(
            re.escape(alias)
            for alias in sorted(replacements, key=lambda item: (-len(item), item))
        )
        + r")(?![A-Za-z0-9_])"
    )
    return pattern.sub(lambda match: replacements[match.group(0)], text)


def _safe_ticket_text(
    value: Any,
    *,
    replacements: Mapping[str, str],
    llm_runtime: PlayerLLMRuntimeSession,
    limit: int,
    fallback: str = "",
) -> str:
    mapped = _replace_known_aliases(value, replacements)
    clean = sanitize_court_text(mapped, llm_runtime=llm_runtime, limit=limit)
    clean = _UNKNOWN_ALIAS_RE.sub("[代称已隐藏]", clean)
    return clean or fallback


def _sanitize_real_ticket(
    ticket: TicketDraft,
    *,
    alias_map: Mapping[str, Any],
    world: Mapping[str, Any],
    llm_runtime: PlayerLLMRuntimeSession,
) -> TicketDraft:
    replacements = _known_alias_replacements(alias_map, world)
    proposals: list[EdictProposal] = []
    for index, proposal in enumerate(ticket.proposals, start=1):
        proposals.append(
            EdictProposal(
                title=_safe_ticket_text(
                    proposal.title,
                    replacements=replacements,
                    llm_runtime=llm_runtime,
                    limit=240,
                    fallback=f"方案 {index}",
                ),
                rationale=_safe_ticket_text(
                    proposal.rationale,
                    replacements=replacements,
                    llm_runtime=llm_runtime,
                    limit=1_200,
                    fallback="本案须经确定性校验后方可朱批。",
                ),
                actions=list(proposal.actions),
                expected_benefit=_safe_ticket_text(
                    proposal.expected_benefit,
                    replacements=replacements,
                    llm_runtime=llm_runtime,
                    limit=800,
                    fallback="以本月确定性结算结果为准。",
                ),
                known_risk=_safe_ticket_text(
                    proposal.known_risk,
                    replacements=replacements,
                    llm_runtime=llm_runtime,
                    limit=800,
                    fallback="行动仍可能受预算与执行条件限制。",
                ),
                confidence=_safe_ticket_text(
                    proposal.confidence,
                    replacements=replacements,
                    llm_runtime=llm_runtime,
                    limit=40,
                    fallback="medium",
                ),
            )
        )
    return TicketDraft(
        title=_safe_ticket_text(
            ticket.title,
            replacements=replacements,
            llm_runtime=llm_runtime,
            limit=240,
            fallback="本月票拟",
        ),
        strategic_summary=_safe_ticket_text(
            ticket.strategic_summary,
            replacements=replacements,
            llm_runtime=llm_runtime,
            limit=1_200,
            fallback="据本月局势形成数案，候玩家朱批。",
        ),
        priorities=[
            clean
            for item in ticket.priorities
            if (
                clean := _safe_ticket_text(
                    item,
                    replacements=replacements,
                    llm_runtime=llm_runtime,
                    limit=400,
                )
            )
        ],
        proposals=proposals,
        recommended_index=ticket.recommended_index,
        approval_note=_safe_ticket_text(
            ticket.approval_note,
            replacements=replacements,
            llm_runtime=llm_runtime,
            limit=800,
        ),
        known_tradeoffs=_safe_ticket_text(
            ticket.known_tradeoffs,
            replacements=replacements,
            llm_runtime=llm_runtime,
            limit=1_200,
        ),
        confidence=_safe_ticket_text(
            ticket.confidence,
            replacements=replacements,
            llm_runtime=llm_runtime,
            limit=40,
            fallback="medium",
        ),
    )


def _selected_ticket(ticket: TicketDraft, index: int) -> TicketDraft:
    return TicketDraft(
        title=ticket.title,
        strategic_summary=ticket.strategic_summary,
        priorities=list(ticket.priorities),
        proposals=[ticket.proposals[index]],
        recommended_index=0,
        approval_note=ticket.approval_note,
        known_tradeoffs=ticket.known_tradeoffs,
        confidence=ticket.confidence,
    )


def _proposal_action_payload(
    session: PlayerSession,
    action: ProposalAction,
) -> dict[str, Any]:
    action_id = ACTION_CORE_IDS.get(str(action.kind).strip(), "")
    if action_id not in _PLAYER_ACTION_IDS or action_id not in CORE_ACTION_IDS:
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
        payload["army"] = find_army_id(session.world, str(action.actor or ""))
    if "target" in fields:
        payload["target"] = find_army_id(session.world, str(action.target or ""))
    if "amount" in fields:
        if isinstance(action.amount, bool) or not isinstance(action.amount, int):
            raise ValueError("amount must be an integer")
        payload["amount"] = int(action.amount)
    return payload


def _prepare_action(
    session: PlayerSession,
    action: ProposalAction,
    *,
    ordinal: int,
) -> _PreparedAction:
    action_id = ACTION_CORE_IDS.get(str(action.kind).strip(), "")
    label = CORE_ACTION_IDS.get(action_id, str(action.kind).strip())
    try:
        command = proposal_action_to_command(action, session.world)
    except ValueError:
        command = ""
    try:
        payload = _proposal_action_payload(session, action)
        validated = validate_structured_player_action(
            session.world,
            session.debug,
            session.observed,
            payload,
        )
    except ValueError as exc:
        error = _validation_text(
            f"action {ordinal}: structured player validation failed: {exc}"
        )
        return _PreparedAction(
            payload=None,
            public={
                "action_id": action_id,
                "label": label,
                "canonical_command": command,
                "structured_payload": {},
                "estimated_cost": 0.0,
                "validation_status": "invalid",
                "validation_message": error,
            },
            error=error,
        )
    return _PreparedAction(
        payload=dict(validated.structured_payload),
        public={
            "action_id": validated.action_id,
            "label": validated.label,
            "canonical_command": validated.canonical_command,
            "structured_payload": {
                key: value
                for key, value in validated.structured_payload.items()
                if key != "action_id"
            },
            "estimated_cost": float(validated.estimated_cost),
            "validation_status": "valid",
            "validation_message": "",
        },
        error=None,
    )


def _proposal_validation_details(
    session: PlayerSession,
    ticket: CourtTicketSession,
    index: int,
) -> tuple[CourtProposalValidation, list[dict[str, Any]]]:
    if isinstance(index, bool) or not isinstance(index, int):
        result = CourtProposalValidation(
            False, (), ("proposal_index must be an integer",), ()
        )
        return result, []
    if index < 0 or index >= len(ticket.draft.proposals):
        result = CourtProposalValidation(False, (), ("proposal_index out of range",), ())
        return result, []

    validation = validate_ticket(session.world, _selected_ticket(ticket.draft, index))
    errors = [_validation_text(value) for value in validation.recommended_errors]
    warnings = [_validation_text(value) for value in validation.recommended_warnings]
    prepared = [
        _prepare_action(session, action, ordinal=ordinal)
        for ordinal, action in enumerate(ticket.draft.proposals[index].actions, start=1)
    ]
    errors.extend(item.error for item in prepared if item.error)
    payloads = tuple(
        deepcopy(item.payload) for item in prepared if item.payload is not None
    )
    if not validation.recommended_action_strings:
        errors.append("selected proposal contains no approvable commands")
    unique_errors = _unique_text(errors)
    unique_warnings = _unique_text(warnings)
    result = CourtProposalValidation(
        ok=(
            validation.recommended_ok
            and not unique_errors
            and len(payloads) == len(ticket.draft.proposals[index].actions)
            and bool(payloads)
        ),
        structured_payloads=payloads,
        errors=unique_errors,
        warnings=unique_warnings,
    )
    return result, [deepcopy(item.public) for item in prepared]


def validate_court_ticket_proposal(
    session: PlayerSession,
    ticket: CourtTicketSession,
    index: int,
) -> CourtProposalValidation:
    """Revalidate one selected proposal against the current Player snapshots."""

    result, _public_actions = _proposal_validation_details(session, ticket, index)
    return result


def _build_public_ticket(
    session: PlayerSession,
    *,
    ticket_id: str,
    draft: TicketDraft,
    created_month: int,
    created_player_revision: int,
) -> tuple[dict[str, Any], CourtTicketSession]:
    shell = CourtTicketSession(
        ticket_id=ticket_id,
        draft=draft,
        public={},
        created_month=created_month,
        created_player_revision=created_player_revision,
    )
    proposals: list[dict[str, Any]] = []
    for index, proposal in enumerate(draft.proposals):
        validation, actions = _proposal_validation_details(session, shell, index)
        proposals.append(
            {
                "proposal_index": index,
                "title": proposal.title,
                "rationale": proposal.rationale,
                "expected_benefit": proposal.expected_benefit,
                "known_risk": proposal.known_risk,
                "confidence": proposal.confidence,
                "recommended": index == draft.recommended_index,
                "actions": actions,
                "estimated_total_cost": float(
                    sum(float(item["estimated_cost"]) for item in actions)
                ),
                "validator_ok": validation.ok,
                "validator_errors": list(validation.errors),
                "validator_warnings": list(validation.warnings),
            }
        )
    public = {
        "ticket_id": ticket_id,
        "status": "drafted",
        "created_month": created_month,
        "created_player_revision": created_player_revision,
        "title": draft.title,
        "strategic_summary": draft.strategic_summary,
        "priorities": list(draft.priorities),
        "recommended_index": draft.recommended_index,
        "approval_note": draft.approval_note,
        "known_tradeoffs": draft.known_tradeoffs,
        "confidence": draft.confidence,
        "selected_proposal_index": None,
        "proposals": proposals,
    }
    shell.public = deepcopy(public)
    return public, shell


def public_court_ticket(
    session: PlayerSession,
    ticket: CourtTicketSession | None,
) -> dict[str, Any] | None:
    """Return a detached ticket projection with current stale/terminal status."""

    if ticket is None:
        return None
    public = deepcopy(ticket.public)
    status = ticket.status
    if status == "drafted" and (
        ticket.created_month != int(session.world.get("month", 0) or 0)
        or ticket.created_player_revision != session.revision
    ):
        status = "stale"
    public["status"] = status
    public["selected_proposal_index"] = ticket.selected_proposal_index
    return public


def _grand_secretary_available(session: PlayerSession) -> bool:
    from .projection import project_court_offices

    row = next(
        (
            office
            for office in project_court_offices(session)
            if office.get("office_id") == _GRAND_SECRETARY_OFFICE_ID
        ),
        None,
    )
    return bool(row and row.get("can_request_ticket"))


def _blind_inputs(
    session: PlayerSession,
    *,
    question: str,
) -> tuple[dict[str, Any], dict[str, Any]]:
    try:
        seed = int(session.world.get("seed", session.seed) or 0)
    except (TypeError, ValueError):
        seed = int(session.seed)
    alias_map = build_blind_alias_map(
        session.world,
        seed=seed,
        run_id="player_court_ticket",
    )
    profile = get_instruction_profile(_BLIND_SCENE_KIND)
    retrieval_bundle = build_retrieval_bundle(
        session.world,
        session.debug,
        session.observed,
        queries=default_blind_queries_for_profile(profile),
        visible_to="advisor:neige",
        limit_per_query=6,
        mode="decision_blind",
        alias_map=alias_map,
    )
    blind_snapshot = build_blind_decision_context(
        session.world,
        session.debug,
        session.observed,
        alias_map=alias_map,
        speaker_id="advisor:neige",
        scene_kind=_BLIND_SCENE_KIND,
        allowed_actions=list(ALLOWED_BLIND_ACTION_KINDS),
    )
    context_packet = build_context_packet(
        session.world,
        session.debug,
        session.observed,
        speaker_id="advisor:neige",
        scene_kind=_BLIND_SCENE_KIND,
        question=question,
        current_snapshot=blind_snapshot,
        retrieval_bundle=retrieval_bundle,
        instruction_profile=profile,
        allowed_outputs={
            "text": False,
            "blind_ticket_json": True,
            "direct_player_action": False,
            "world_mutation": False,
        },
    )
    return alias_map, context_packet


def request_court_ticket(
    session: PlayerSession,
    llm_runtime: PlayerLLMRuntimeSession,
    *,
    ticket_id: str,
    question: str,
) -> tuple[CourtTicketSession | None, str | None, str]:
    """Draft and project one blind ticket without changing PlayerSession."""

    clean_ticket_id = str(ticket_id or "").strip()
    if (
        not clean_ticket_id
        or len(clean_ticket_id) > 160
        or any(ord(char) < 32 for char in clean_ticket_id)
    ):
        return None, "invalid_ticket_id", "票拟编号无效。"
    if (
        not llm_runtime.connected
        or llm_runtime.client is None
        or llm_runtime.config is None
    ):
        return None, "llm_not_connected", "请先完成 AI 连接测试。"
    if not _grand_secretary_available(session):
        return None, "grand_secretary_unavailable", "当前没有可拟票的在任内阁首辅。"

    raw_question = str(question or "")
    clean_question = (
        DEFAULT_COURT_TICKET_QUESTION
        if not raw_question.strip()
        else sanitize_court_text(
            raw_question,
            llm_runtime=llm_runtime,
            limit=MAX_COURT_TICKET_QUESTION_CHARS,
        )
    )
    if not clean_question:
        return None, "invalid_ticket_question", "拟票问题无效。"

    snapshot = PlayerSessionSnapshot.capture(session)
    try:
        alias_map, context_packet = _blind_inputs(session, question=clean_question)
        response = ask_grand_secretary_for_blind_ticket(
            llm_runtime.client,
            world=session.world,
            alias_map=alias_map,
            blind_context_packet=context_packet,
            question=clean_question,
            temperature=min(float(llm_runtime.config.temperature), 0.2),
            max_tokens=min(
                int(llm_runtime.config.max_output_tokens),
                MAX_COURT_TICKET_TOKENS,
            ),
        )
        if response.error is not None or response.ticket is None:
            if snapshot.changed(session):
                snapshot.restore(session)
                return None, "read_only_violation", "票拟未通过只读检查，游戏状态已恢复。"
            return None, "ticket_draft_failed", "首辅本次未形成可校验的票拟。"
        real_ticket = _sanitize_real_ticket(
            response.ticket,
            alias_map=alias_map,
            world=session.world,
            llm_runtime=llm_runtime,
        )
        created_month = int(session.world.get("month", 0) or 0)
        public, ticket = _build_public_ticket(
            session,
            ticket_id=clean_ticket_id,
            draft=real_ticket,
            created_month=created_month,
            created_player_revision=session.revision,
        )
        ticket.public = public
    except Exception:
        if snapshot.changed(session):
            snapshot.restore(session)
            return None, "read_only_violation", "票拟未通过只读检查，游戏状态已恢复。"
        return None, "ticket_draft_failed", "首辅本次未形成可校验的票拟。"

    if snapshot.changed(session):
        snapshot.restore(session)
        return None, "read_only_violation", "票拟未通过只读检查，游戏状态已恢复。"
    return ticket, None, "首辅票拟已形成，候玩家逐案审阅。"


__all__ = [
    "CourtProposalValidation",
    "CourtTicketSession",
    "DEFAULT_COURT_TICKET_QUESTION",
    "MAX_COURT_TICKET_QUESTION_CHARS",
    "public_court_ticket",
    "request_court_ticket",
    "validate_court_ticket_proposal",
]
