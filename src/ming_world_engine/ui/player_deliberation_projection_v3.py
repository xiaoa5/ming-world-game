"""PlayerDeliberation V3 projection for multiple formal policies.

V3 keeps the V2 public layers but resolves the central surface from the
authoritative policy, procedure and council registries.  Concrete operations
remain exact tagged variants: ``region_amount`` or ``amount_only``.
"""

from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
from typing import Any

from ming_world_engine.bureau.model import (
    DeliberationPhase,
    DeliberationState,
    JudgmentOutcome,
    SeatState,
    ThresholdMode,
)
from ming_world_engine.config import feature_enabled
from ming_world_engine.deliberation.action_governance import (
    get_action_governance_spec,
)
from ming_world_engine.deliberation.central_authorization import (
    ACTIVE_CENTRAL_KEY,
    CENTRAL_HISTORY_KEY,
    get_policy_central_council_profile,
    resolve_central_seats,
    validate_active_central_record,
    validate_central_history_record,
    validate_central_world_state,
)
from ming_world_engine.deliberation.governed_action_execution import (
    preview_governed_action_execution,
)
from ming_world_engine.deliberation.issue_context import get_policy_issue_context
from ming_world_engine.deliberation.operation_binding import (
    REGION_AMOUNT_ACTION_KINDS,
    bind_amount_only_operation,
)
from ming_world_engine.deliberation.policy_authorization import (
    get_policy_authorization,
    validate_policy_authorization_world,
)
from ming_world_engine.deliberation.policy_registry import (
    POLICY_AUTHORIZATION_REGISTRY,
)
from ming_world_engine.deliberation.runtime import (
    ACTIVE_LOCAL_KEY,
    apply_policy_judgment,
    convene_policy_council,
    open_policy_lobbying,
    resolve_policy_vote,
    shelve_policy_deliberation,
    start_policy_deliberation,
    validate_local_world_state,
    validate_shared_grant_consumption_ledger,
)
from ming_world_engine.deliberation.specs import get_central_procedure
from ming_world_engine.domain.action_parser import parse_action
from ming_world_engine.player.actions import (
    build_dynamic_actions_v1,
    validate_structured_player_action,
)
from ming_world_engine.player.deliberation_runtime import (
    DELIBERATION_EVENT_KINDS,
    PlayerDeliberationRuntimeSession,
)
from ming_world_engine.player.session import PlayerSession
from ming_world_engine.agents.source_aware_deliberation import (
    backend_citation_labels,
)

from .player_deliberation_projection import (
    _CENTRAL_CONCERNS,
    _CONCERN_LABELS,
    _PHASE_LABELS,
    _STANCE_LABELS,
    _character_name,
    _dry_run,
    _public_turns,
)
from .player_deliberation_projection_v2 import (
    AMOUNT_OPTIONS as REGION_AMOUNT_OPTIONS,
    _region_amount_quotes,
    _region_rows,
    build_player_deliberation_state_v2,
)


PLAYER_DELIBERATION_EVENT_SCHEMA_V3 = {
    "name": "mwe.player_deliberation_event",
    "version": 3,
}
PLAYER_DELIBERATION_EVENT_RESULT_SCHEMA_V3 = {
    "name": "mwe.player_deliberation_event_result",
    "version": 3,
}
PLAYER_DELIBERATION_STATE_SCHEMA_V3 = {
    "name": "mwe.player_deliberation_state",
    "version": 3,
}

REGION_AMOUNT_OPERATION_SHAPE = "region_amount"
AMOUNT_ONLY_OPERATION_SHAPE = "amount_only"
CUT_STIPENDS_ACTION_ID = "cut_stipends"
DEFAULT_CENTRAL_POLICY_ID = "land_survey"

_IMPLEMENTATION_LABELS = {"active": "已实现", "planned": "筹议中"}
_AUTHORIZATION_LABELS = {
    "locked": "尚未解锁",
    "council": "廷议解锁",
    "bypass": "中旨开行",
    "planned": "尚未开放",
}
_POLICY_GATE_LABELS = {
    "not_required": "无需中央授权",
    "locked": "国策尚未解锁",
    "authorized": "国策已解锁",
    "planned": "中央流程筹议中",
}
_LOCAL_MODE_LABELS = {
    "optional": "可选地方助力",
    "none": "无地方入口",
    "planned": "地方机制筹议中",
}
_CUT_STIPENDS_CONCERN_CODES: Mapping[str, tuple[str, ...]] = {
    "office:grand_secretary": (
        "administrative_feasibility",
        "procedural_legitimacy",
        "fiscal_capacity",
        "orthodoxy",
    ),
    "office:revenue_minister": (
        "fiscal_capacity",
        "administrative_feasibility",
        "implementation_cost",
        "anti_corruption",
    ),
    "office:rites_minister": (
        "orthodoxy",
        "procedural_legitimacy",
        "fiscal_capacity",
        "personal_offense",
    ),
    "office:censor_in_chief": (
        "anti_corruption",
        "procedural_legitimacy",
        "fiscal_capacity",
        "orthodoxy",
    ),
}
_SHORT_OFFICE_LABELS = {
    "office:grand_secretary": "内阁",
    "office:revenue_minister": "户部",
    "office:rites_minister": "礼部",
    "office:censor_in_chief": "都察院",
}


def _policy_id_from_state(state: DeliberationState) -> str | None:
    if state.grant_scope.kind != "policy" or len(state.grant_scope.target_ids) != 1:
        return None
    policy_id = state.grant_scope.target_ids[0]
    policy = POLICY_AUTHORIZATION_REGISTRY.get(policy_id)
    if (
        policy is None
        or policy.status != "active"
        or state.procedure_id != policy.procedure_id
        or state.procedure_version != policy.procedure_version
    ):
        return None
    profile = get_policy_central_council_profile(policy_id)
    if (
        profile.procedure_id != state.procedure_id
        or profile.procedure_version != state.procedure_version
    ):
        return None
    return policy_id


def _projected_central_context(
    world: Mapping[str, Any],
) -> tuple[str, DeliberationState | None]:
    """Resolve active policy truth, otherwise the latest formal history."""

    active = world.get(ACTIVE_CENTRAL_KEY)
    if isinstance(active, Mapping):
        state = validate_active_central_record(active)
        policy_id = _policy_id_from_state(state)
        if policy_id is not None:
            return policy_id, state
        # A non-policy historical central session blocks new policy work but
        # must never be relabelled as one of the formal policy sessions.
        return DEFAULT_CENTRAL_POLICY_ID, None
    history = world.get(CENTRAL_HISTORY_KEY, ())
    if type(history) is list:
        for row in reversed(history):
            if not isinstance(row, Mapping):
                continue
            state = validate_central_history_record(row)
            policy_id = _policy_id_from_state(state)
            if policy_id is not None:
                return policy_id, state
    return DEFAULT_CENTRAL_POLICY_ID, None


def _authorization_status(world: Mapping[str, Any], policy_id: str) -> str:
    policy = POLICY_AUTHORIZATION_REGISTRY[policy_id]
    if policy.status != "active":
        return "planned"
    record = get_policy_authorization(world, policy_id)
    if isinstance(record, Mapping) and record.get("mode") in {"council", "bypass"}:
        return str(record["mode"])
    return "locked"


def _direct_or_rejected_bypass(world: dict[str, Any], *, policy_id: str) -> None:
    from ming_world_engine.deliberation.central_authorization import (
        CentralAuthorizationError,
    )
    from ming_world_engine.deliberation.runtime import bypass_policy_authorization

    try:
        bypass_policy_authorization(world, policy_id=policy_id)
    except CentralAuthorizationError as first_error:
        try:
            start_policy_deliberation(world, policy_id=policy_id)
            bypass_policy_authorization(world, policy_id=policy_id)
        except Exception:
            raise first_error


def _can_start_policy(world: Mapping[str, Any], policy_id: str) -> bool:
    policy = POLICY_AUTHORIZATION_REGISTRY[policy_id]
    if (
        policy.status != "active"
        or policy.procedure_id is None
        or policy.procedure_version is None
        or get_policy_authorization(world, policy_id) is not None
        or isinstance(world.get(ACTIVE_CENTRAL_KEY), Mapping)
    ):
        return False
    return _dry_run(
        world,
        lambda candidate: (
            start_policy_deliberation(candidate, policy_id=policy_id),
            open_policy_lobbying(candidate),
        ),
    )


def _can_bypass_policy(world: Mapping[str, Any], policy_id: str) -> bool:
    policy = POLICY_AUTHORIZATION_REGISTRY[policy_id]
    return bool(
        policy.status == "active"
        and policy.procedure_id is not None
        and get_policy_authorization(world, policy_id) is None
        and _dry_run(
            world,
            lambda candidate: _direct_or_rejected_bypass(
                candidate, policy_id=policy_id
            ),
        )
    )


def _policy_summary(policy_id: str, *, source_demo_enabled: bool) -> str:
    policy = POLICY_AUTHORIZATION_REGISTRY[policy_id]
    if source_demo_enabled and policy.status == "active":
        try:
            return get_policy_issue_context(policy_id).player_explanation
        except (TypeError, ValueError):
            pass
    return policy.summary


def _policy_catalog(
    world: Mapping[str, Any],
    *,
    can_start: Mapping[str, bool],
    source_demo_enabled: bool,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for policy_id, spec in POLICY_AUTHORIZATION_REGISTRY.items():
        implementation = spec.status
        status = _authorization_status(world, policy_id)
        rows.append(
            {
                "policy_id": policy_id,
                "title": spec.title,
                "group_label": "中央国策",
                "summary": _policy_summary(
                    policy_id, source_demo_enabled=source_demo_enabled
                ),
                "implementation_status": implementation,
                "implementation_status_label": _IMPLEMENTATION_LABELS[
                    implementation
                ],
                "authorization_status": status,
                "authorization_status_label": _AUTHORIZATION_LABELS[status],
                "central_rule_label": (
                    "须经中央廷议，亦可由中旨开行"
                    if spec.central_required
                    else "无需中央授权"
                ),
                "lifecycle_label": {
                    "persistent": "持续有效",
                    "timed": "限期有效",
                    "one_shot": "一次有效",
                }[spec.authorization_lifecycle],
                "unlocked_action_ids": list(spec.unlocked_action_ids),
                "can_start_central": bool(can_start.get(policy_id, False)),
            }
        )
    return rows


def _display_central_seats(
    world: Mapping[str, Any],
    policy_id: str,
    state: DeliberationState | None,
) -> tuple[SeatState, ...]:
    profile = get_policy_central_council_profile(policy_id)
    if state is None:
        return resolve_central_seats(
            world,
            procedure_id=profile.procedure_id,
            procedure_version=profile.procedure_version,
        )
    if state.phase not in {DeliberationPhase.PROPOSED, DeliberationPhase.LOBBYING}:
        return state.seats
    live = {
        seat.seat_id: seat
        for seat in resolve_central_seats(
            world,
            procedure_id=state.procedure_id,
            procedure_version=state.procedure_version,
        )
    }
    return tuple(
        stored
        if (stored.holder_id, stored.present)
        == (live[stored.seat_id].holder_id, live[stored.seat_id].present)
        else live[stored.seat_id]
        for stored in state.seats
    )


def _central_capabilities(
    world: Mapping[str, Any],
    *,
    policy_id: str,
    state: DeliberationState | None,
    can_start: Mapping[str, bool],
    can_bypass: Mapping[str, bool],
) -> tuple[list[str], dict[str, bool], dict[str, bool]]:
    profile = get_policy_central_council_profile(policy_id)
    active_policy = None
    active = world.get(ACTIVE_CENTRAL_KEY)
    if isinstance(active, Mapping):
        active_policy = _policy_id_from_state(validate_active_central_record(active))
    seat_talk = {
        seat_id: bool(
            active_policy == policy_id
            and _dry_run(
                world,
                lambda candidate, selected=seat_id: apply_policy_judgment(
                    candidate,
                    seat_id=selected,
                    outcome=JudgmentOutcome.UNMOVED,
                    reason_code="projection_probe",
                    policy_id=policy_id,
                ),
            )
        )
        for seat_id in get_central_procedure(
            profile.procedure_id, profile.procedure_version
        ).council_order
    }
    actions = {
        "can_start": bool(can_start.get(policy_id, False)),
        "can_convene": bool(
            active_policy == policy_id
            and _dry_run(
                world,
                lambda candidate: convene_policy_council(
                    candidate, policy_id=policy_id
                ),
            )
        ),
        "can_resolve": bool(
            active_policy == policy_id
            and _dry_run(world, resolve_policy_vote)
        ),
        "can_shelve": bool(
            active_policy == policy_id
            and _dry_run(world, shelve_policy_deliberation)
        ),
        "can_bypass": bool(can_bypass.get(policy_id, False)),
    }
    kinds: list[str] = []
    if any(can_start.values()):
        kinds.append("deliberation_start_policy")
    if any(seat_talk.values()):
        kinds.append("deliberation_talk_central")
    for key, kind in (
        ("can_convene", "deliberation_convene_central"),
        ("can_resolve", "deliberation_resolve_vote"),
        ("can_shelve", "deliberation_shelve_central"),
    ):
        if actions[key]:
            kinds.append(kind)
    if any(can_bypass.values()):
        kinds.append("deliberation_bypass_policy")
    return kinds, seat_talk, actions


def _seat_concerns(policy_id: str, seat_id: str) -> list[str]:
    if policy_id == DEFAULT_CENTRAL_POLICY_ID:
        return list(_CENTRAL_CONCERNS[seat_id])
    codes = _CUT_STIPENDS_CONCERN_CODES[seat_id]
    return [_CONCERN_LABELS[code] for code in codes]


def _seat_row(
    world: Mapping[str, Any],
    *,
    policy_id: str,
    seat: SeatState,
    talks_limit: int,
    required_seats: frozenset[str],
    veto_seats: frozenset[str],
    veto_triggered_seats: frozenset[str],
    can_talk: bool,
) -> dict[str, Any]:
    profile = get_policy_central_council_profile(policy_id)
    holder_id = None if seat.holder_id.startswith("vacant:") else seat.holder_id
    return {
        "seat_id": seat.seat_id,
        "office_label": profile.seat_to_office[seat.seat_id],
        "holder_name": _character_name(world, holder_id),
        "present": bool(seat.present and holder_id),
        "required_for_vote": seat.seat_id in required_seats,
        "veto_power": seat.seat_id in veto_seats,
        "veto_triggered": seat.seat_id in veto_triggered_seats,
        "stance_label": _STANCE_LABELS.get(int(seat.stance), "状态未明"),
        "concerns": _seat_concerns(policy_id, seat.seat_id),
        "talks_used": seat.talks_used,
        "talks_limit": talks_limit,
        "talks_remaining": max(0, talks_limit - seat.talks_used),
        "hardened": bool(seat.hardened),
        "can_talk": bool(can_talk),
    }


def _vote_rows(
    world: Mapping[str, Any], policy_id: str, state: DeliberationState | None
) -> list[dict[str, Any]]:
    if state is None:
        return []
    profile = get_policy_central_council_profile(policy_id)
    labels = {
        "support": "臣附议",
        "oppose": "臣以为不可",
        "abstain": "臣请再议",
        "absent": "缺席",
    }
    return [
        {
            "ordinal": vote.ordinal,
            "seat_id": vote.seat_id,
            "office_label": profile.seat_to_office[vote.seat_id],
            "holder_name": _character_name(world, vote.holder_id),
            "vote": "absent" if vote.vote is None else vote.vote.value,
            "vote_label": labels[
                "absent" if vote.vote is None else vote.vote.value
            ],
        }
        for vote in state.votes
    ]


def _joined_seat_labels(seat_ids: tuple[str, ...]) -> str:
    return "、".join(_SHORT_OFFICE_LABELS[seat_id] for seat_id in seat_ids)


def _vote_summary_labels(
    policy_id: str,
    state: DeliberationState | None,
) -> list[str]:
    if state is None or state.vote_tally is None:
        return []
    procedure = get_central_procedure(state.procedure_id, state.procedure_version)
    tally = state.vote_tally
    required = _joined_seat_labels(procedure.vote_rule.required_present)
    veto = _joined_seat_labels(procedure.vote_rule.veto_if_opposed)
    return [
        f"出席{tally.present_count}席",
        f"支持{tally.support_count}票",
        f"反对{tally.oppose_count}票",
        "法定人数已足" if tally.quorum_met else "法定人数不足",
        f"{required}在席" if tally.required_present_met else f"{required}未齐",
        (
            f"{veto}否决已触发"
            if tally.veto_triggered
            else f"{veto}否决未触发"
        ),
        "表决门槛已达到" if tally.threshold_met else "表决门槛未达到",
    ]


def _support_required(present_count: int, threshold_mode: ThresholdMode, minimum: int | None) -> int:
    if threshold_mode is ThresholdMode.STRICT_MAJORITY:
        return max(1, present_count // 2 + 1)
    if threshold_mode is ThresholdMode.AT_LEAST:
        return int(minimum or 0)
    return max(0, present_count)


def _vote_rule_label(policy_id: str) -> str:
    profile = get_policy_central_council_profile(policy_id)
    procedure = get_central_procedure(
        profile.procedure_id, profile.procedure_version
    )
    numerals = {2: "二", 3: "三", 4: "四"}
    seats = numerals.get(len(procedure.council_order), str(len(procedure.council_order)))
    quorum = numerals.get(procedure.vote_rule.quorum, str(procedure.vote_rule.quorum))
    required = _joined_seat_labels(procedure.vote_rule.required_present)
    veto = _joined_seat_labels(procedure.vote_rule.veto_if_opposed)
    return f"{seats}席议决；法定{quorum}席，{required}须在席且{veto}反对可否决"


def _central_projection(
    world: Mapping[str, Any],
    *,
    policy_id: str,
    state: DeliberationState | None,
    seat_talk: Mapping[str, bool],
    actions: Mapping[str, bool],
) -> dict[str, Any]:
    policy = POLICY_AUTHORIZATION_REGISTRY[policy_id]
    profile = get_policy_central_council_profile(policy_id)
    procedure = get_central_procedure(
        profile.procedure_id, profile.procedure_version
    )
    displayed = _display_central_seats(world, policy_id, state)
    tally = state.vote_tally if state is not None else None
    present_count = (
        tally.present_count
        if tally is not None
        else sum(bool(seat.present and not seat.holder_id.startswith("vacant:")) for seat in displayed)
    )
    required_seats = frozenset(procedure.vote_rule.required_present)
    veto_seats = frozenset(procedure.vote_rule.veto_if_opposed)
    vote_by_seat = {
        vote.seat_id: vote.vote.value if vote.vote is not None else None
        for vote in state.votes
    } if state is not None else {}
    veto_triggered_seats = frozenset(
        seat_id
        for seat_id in veto_seats
        if vote_by_seat.get(seat_id) == "oppose"
    )
    required_present = (
        tally.required_present_met
        if tally is not None
        else required_seats.issubset(
            {
                seat.seat_id
                for seat in displayed
                if seat.present and not seat.holder_id.startswith("vacant:")
            }
        )
    )
    legitimacy = world.get("legitimacy", {})
    legitimacy_value = (
        float(legitimacy.get("procedural", 0.0))
        if isinstance(legitimacy, Mapping)
        else 0.0
    )
    status = _authorization_status(world, policy_id)
    phase = state.phase.value if state is not None else "idle"
    return {
        "policy_id": policy_id,
        "title": f"议行{policy.title}",
        "procedure_id": procedure.procedure_id,
        "procedure_version": procedure.version,
        "phase": phase,
        "phase_label": _PHASE_LABELS.get(phase, "尚未起议"),
        "authorization_status": status,
        "authorization_status_label": _AUTHORIZATION_LABELS[status],
        "vote_rule_label": _vote_rule_label(policy_id),
        "lifecycle_label": "一次解锁，持续有效",
        "quorum_required": procedure.vote_rule.quorum,
        "present_count": present_count,
        "support_required": _support_required(
            present_count,
            procedure.vote_rule.threshold_mode,
            procedure.vote_rule.minimum_support,
        ),
        "required_present": bool(required_present),
        "veto_triggered": bool(tally.veto_triggered if tally is not None else False),
        "seats": [
            _seat_row(
                world,
                policy_id=policy_id,
                seat=seat,
                talks_limit=procedure.talks_per_seat,
                required_seats=required_seats,
                veto_seats=veto_seats,
                veto_triggered_seats=veto_triggered_seats,
                can_talk=bool(seat_talk.get(seat.seat_id)),
            )
            for seat in displayed
        ],
        "votes": _vote_rows(world, policy_id, state),
        "vote_summary_labels": _vote_summary_labels(policy_id, state),
        "procedural_legitimacy": {
            "value": legitimacy_value,
            "label": f"程序正当 {legitimacy_value:+g}",
        },
        "can_convene": bool(actions.get("can_convene")),
        "can_resolve": bool(actions.get("can_resolve")),
        "can_shelve": bool(actions.get("can_shelve")),
        "can_bypass": bool(actions.get("can_bypass")),
    }


def _dynamic_actions_by_id(
    session: PlayerSession,
) -> Mapping[str, Mapping[str, Any]]:
    try:
        rows = build_dynamic_actions_v1(
            session.world,
            session.debug,
            session.observed,
        )
    except (TypeError, ValueError):
        return {}
    return {
        str(row["action_id"]): row
        for row in rows
        if isinstance(row, Mapping)
        and type(row.get("action_id")) is str
        and row["action_id"]
    }


def _cut_stipends_quotes(
    session: PlayerSession,
    *,
    available: bool,
    active: bool,
    dynamic: Mapping[str, Any] | None,
) -> tuple[list[int], list[dict[str, Any]]]:
    if not active or not available or not isinstance(dynamic, Mapping):
        return [], []
    amounts = sorted(
        {
            int(value)
            for value in dynamic.get("amount_options", ())
            if type(value) is int and 1 <= value <= 200
        }
    )
    quotes: list[dict[str, Any]] = []
    governance = get_action_governance_spec(CUT_STIPENDS_ACTION_ID)
    for amount in amounts:
        try:
            binding = bind_amount_only_operation(
                action_id=CUT_STIPENDS_ACTION_ID,
                amount=amount,
            )
            plan = preview_governed_action_execution(
                session.world,
                parse_action(f"{governance.action_kind} {binding.amount}"),
            )
        except (TypeError, ValueError):
            continue
        authorized = bool(plan["authorized"])
        base_cost = round(float(plan["base_implementation_cost"]), 6)
        effective_cost = round(float(plan["implementation_cost"]), 6)
        can_queue = False
        blocked = plan.get("blocked_message")
        blocked_message = None if blocked is None else str(blocked)[:320]
        if authorized:
            try:
                validated = validate_structured_player_action(
                    session.world,
                    session.debug,
                    session.observed,
                    {
                        "action_id": binding.action_id,
                        "amount": binding.amount,
                    },
                )
            except (TypeError, ValueError):
                pass
            else:
                effective_cost = round(float(validated.estimated_cost), 6)
                can_queue = True
        quotes.append(
            {
                "action_id": binding.action_id,
                "operation_shape": AMOUNT_ONLY_OPERATION_SHAPE,
                "amount": binding.amount,
                "legal": True,
                "authorized": authorized,
                "base_cost": base_cost,
                "effective_cost": effective_cost,
                "can_queue": can_queue,
                "blocked_message": blocked_message,
            }
        )
    return amounts, quotes


def _project_action_catalog(
    session: PlayerSession,
    state: dict[str, Any],
    *,
    available: bool,
) -> None:
    actions = state.get("action_catalog")
    if not isinstance(actions, list):
        return
    dynamic_by_id = _dynamic_actions_by_id(session)
    active_local = isinstance(session.world.get(ACTIVE_LOCAL_KEY), Mapping)
    for action in actions:
        if not isinstance(action, dict):
            continue
        action_id = action.get("action_id")
        if action_id != CUT_STIPENDS_ACTION_ID:
            governance = get_action_governance_spec(str(action_id))
            policy = (
                POLICY_AUTHORIZATION_REGISTRY[governance.required_policy_id]
                if governance.required_policy_id is not None
                else None
            )
            active = bool(
                action_id in REGION_AMOUNT_ACTION_KINDS
                and (policy is None or policy.status == "active")
            )
            if policy is None:
                gate = "not_required"
            elif not active:
                gate = "planned"
            else:
                gate = (
                    "authorized"
                    if get_policy_authorization(session.world, policy.policy_id)
                    is not None
                    else "locked"
                )
            modifier = governance.local_assistance if active else None
            local_mode = "optional" if modifier is not None else "none"
            dynamic = dynamic_by_id.get(str(action_id))
            regions = _region_rows(dynamic) if active and available else []
            amounts = list(REGION_AMOUNT_OPTIONS) if active and available else []
            # The V2 base already priced the same bindings for shared policies.
            if action["regions"] == regions and action["amount_options"] == amounts:
                quotes = action["quotes"]
            else:
                quotes = _region_amount_quotes(
                    session,
                    action_id=str(action_id),
                    regions=regions,
                    amounts=amounts,
                    active_local=active_local,
                )
            for quote in quotes:
                quote["operation_shape"] = REGION_AMOUNT_OPERATION_SHAPE
            implementation = "active" if active else "planned"
            action.update(
                {
                    "implementation_status": implementation,
                    "implementation_status_label": _IMPLEMENTATION_LABELS[
                        implementation
                    ],
                    "policy_gate_status": gate,
                    "policy_gate_status_label": _POLICY_GATE_LABELS[gate],
                    "local_assistance_mode": local_mode,
                    "local_assistance_mode_label": _LOCAL_MODE_LABELS[local_mode],
                    "modifier_channel": (
                        modifier.modifier_channel if modifier is not None else None
                    ),
                    "modifier_label": (
                        f"经办成本 ×{modifier.modifier_value:.2f}"
                        if modifier is not None
                        else None
                    ),
                    "operation_shape": REGION_AMOUNT_OPERATION_SHAPE,
                    "enabled": bool(active and quotes),
                    "regions": regions,
                    "amount_options": amounts,
                    "quotes": quotes,
                }
            )
            continue

        policy = POLICY_AUTHORIZATION_REGISTRY[CUT_STIPENDS_ACTION_ID]
        active = policy.status == "active"
        try:
            authorized = bool(
                active
                and get_policy_authorization(
                    session.world, CUT_STIPENDS_ACTION_ID
                )
                is not None
            )
        except (TypeError, ValueError):
            authorized = False
        amount_options, quotes = _cut_stipends_quotes(
            session,
            available=available,
            active=active,
            dynamic=dynamic_by_id.get(CUT_STIPENDS_ACTION_ID),
        )
        gate = "planned" if not active else "authorized" if authorized else "locked"
        action.update(
            {
                "implementation_status": "active" if active else "planned",
                "implementation_status_label": _IMPLEMENTATION_LABELS[
                    "active" if active else "planned"
                ],
                "policy_gate_status": gate,
                "policy_gate_status_label": _POLICY_GATE_LABELS[gate],
                "local_assistance_mode": "none",
                "local_assistance_mode_label": "无地方入口",
                "modifier_channel": None,
                "modifier_label": None,
                "operation_shape": AMOUNT_ONLY_OPERATION_SHAPE,
                "enabled": bool(active and quotes),
                "regions": [],
                "amount_options": amount_options,
                "quotes": quotes,
            }
        )


def _conversation_threads(
    base: Mapping[str, Any],
    world: Mapping[str, Any],
    runtime: PlayerDeliberationRuntimeSession,
    *,
    policy_id: str,
    central_state: DeliberationState | None,
) -> list[dict[str, Any]]:
    local_rows = [
        deepcopy(row)
        for row in base.get("conversation_threads", ())
        if isinstance(row, Mapping) and row.get("scope") == "local"
    ]
    if central_state is None:
        return local_rows
    profile = get_policy_central_council_profile(policy_id)
    policy = POLICY_AUTHORIZATION_REGISTRY[policy_id]
    central_rows: list[dict[str, Any]] = []
    for seat in central_state.seats:
        central_rows.append(
            {
                "scope": "central",
                "policy_id": policy_id,
                "policy_title": policy.title,
                "office_label": profile.seat_to_office[seat.seat_id],
                "holder_name": _character_name(world, seat.holder_id),
                "turns": _public_turns_v3(
                    runtime,
                    runtime.central_transcript(
                        session_id=central_state.session_id,
                        seat_id=seat.seat_id,
                    )
                ),
            }
        )
    return [*central_rows, *local_rows]


def _public_turns_v3(
    runtime: PlayerDeliberationRuntimeSession,
    rows: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Add only backend-derived citation labels to the V3 public turn."""

    projected: list[dict[str, Any]] = []
    for row in rows:
        base = _public_turns([row])
        if not base:
            continue
        labels: tuple[str, ...] = ()
        turn_id = row.get("turn_id")
        if row.get("speaker") == "official" and type(turn_id) is str:
            try:
                trace = runtime.source_trace(turn_id)
                if trace is not None:
                    labels = backend_citation_labels(trace)
            except (TypeError, ValueError):
                labels = ()
        turn = base[0]
        turn["citation_labels"] = list(labels[:2])
        projected.append(turn)
    return projected


def _add_unavailable_central_fields(state: dict[str, Any]) -> None:
    central = state.get("central_deliberation")
    if not isinstance(central, dict):
        return
    profile = get_policy_central_council_profile(DEFAULT_CENTRAL_POLICY_ID)
    procedure = get_central_procedure(
        profile.procedure_id, profile.procedure_version
    )
    central.update(
        {
            "procedure_id": procedure.procedure_id,
            "procedure_version": procedure.version,
            "quorum_required": procedure.vote_rule.quorum,
            "present_count": sum(
                row.get("present") is True
                for row in central.get("seats", ())
                if isinstance(row, Mapping)
            ),
            "support_required": 2,
            "required_present": False,
            "veto_triggered": False,
        }
    )
    required = frozenset(procedure.vote_rule.required_present)
    veto = frozenset(procedure.vote_rule.veto_if_opposed)
    for row in central.get("seats", ()):
        if not isinstance(row, dict):
            continue
        seat_id = row.get("seat_id")
        row.update(
            {
                "required_for_vote": seat_id in required,
                "veto_power": seat_id in veto,
                "veto_triggered": False,
            }
        )
    # A fail-closed V3 projection can still retain public V2 transcript rows.
    # Keep the V3 central-turn shape valid without attempting to reconstruct
    # provenance while the authoritative central state is unavailable.
    for thread in state.get("conversation_threads", ()):
        if not isinstance(thread, dict) or thread.get("scope") != "central":
            continue
        for turn in thread.get("turns", ()):
            if isinstance(turn, dict):
                turn["citation_labels"] = []


def build_player_deliberation_state_v3(
    session: PlayerSession,
    runtime: PlayerDeliberationRuntimeSession | None = None,
) -> dict[str, Any]:
    """Build one detached, presentation-safe multi-policy V3 state."""

    if type(session) is not PlayerSession:
        raise TypeError("session must be a PlayerSession")
    if runtime is None:
        runtime = PlayerDeliberationRuntimeSession()
    if type(runtime) is not PlayerDeliberationRuntimeSession:
        raise TypeError("runtime must be a PlayerDeliberationRuntimeSession")
    state = deepcopy(build_player_deliberation_state_v2(session, runtime))
    state["schema"] = dict(PLAYER_DELIBERATION_STATE_SCHEMA_V3)
    try:
        available = feature_enabled(session.world, "deliberation")
    except (TypeError, ValueError):
        available = False
    try:
        active_policy_ids = tuple(
            policy.policy_id
            for policy in POLICY_AUTHORIZATION_REGISTRY.values()
            if policy.status == "active"
            and policy.procedure_id is not None
            and policy.procedure_version is not None
        )
        if not available:
            can_start = {policy_id: False for policy_id in active_policy_ids}
            _project_action_catalog(session, state, available=False)
            state["policy_catalog"] = _policy_catalog(
                session.world,
                can_start=can_start,
                source_demo_enabled=(
                    runtime.historical_source_grep_in_deliberation
                ),
            )
            _add_unavailable_central_fields(state)
            return state
        validate_central_world_state(session.world)
        validate_policy_authorization_world(session.world)
        validate_local_world_state(session.world)
        validate_shared_grant_consumption_ledger(session.world)
        _project_action_catalog(session, state, available=available)
        policy_id, central_state = _projected_central_context(session.world)
        can_start = {
            candidate: _can_start_policy(session.world, candidate)
            for candidate in active_policy_ids
        }
        can_bypass = {
            candidate: _can_bypass_policy(session.world, candidate)
            for candidate in active_policy_ids
        }
        central_kinds, seat_talk, central_actions = _central_capabilities(
            session.world,
            policy_id=policy_id,
            state=central_state,
            can_start=can_start,
            can_bypass=can_bypass,
        )
        state["policy_catalog"] = _policy_catalog(
            session.world,
            can_start=can_start,
            source_demo_enabled=runtime.historical_source_grep_in_deliberation,
        )
        state["central_deliberation"] = _central_projection(
            session.world,
            policy_id=policy_id,
            state=central_state,
            seat_talk=seat_talk,
            actions=central_actions,
        )
        state["conversation_threads"] = _conversation_threads(
            state,
            session.world,
            runtime,
            policy_id=policy_id,
            central_state=central_state,
        )
    except Exception:
        _add_unavailable_central_fields(state)
        return state

    base_kinds = state.get("capabilities", {}).get("event_kinds", ())
    local_kinds = {
        kind
        for kind in base_kinds
        if kind
        in {
            "deliberation_start_local",
            "deliberation_talk_local",
            "deliberation_request_local",
            "deliberation_abandon_local",
        }
    }
    actions = state.get("action_catalog", ())
    if any(
        isinstance(quote, Mapping) and quote.get("can_start_local") is True
        for action in actions
        if isinstance(action, Mapping)
        for quote in action.get("quotes", ())
    ):
        local_kinds.add("deliberation_start_local")
    if any(
        isinstance(quote, Mapping) and quote.get("can_queue") is True
        for action in actions
        if isinstance(action, Mapping)
        for quote in action.get("quotes", ())
    ):
        local_kinds.add("deliberation_queue_operation")
    available_kinds = set((*central_kinds, *local_kinds))
    state["capabilities"] = {
        "event_kinds": [
            kind for kind in DELIBERATION_EVENT_KINDS if kind in available_kinds
        ]
    }
    return state


__all__ = [
    "AMOUNT_ONLY_OPERATION_SHAPE",
    "CUT_STIPENDS_ACTION_ID",
    "PLAYER_DELIBERATION_EVENT_RESULT_SCHEMA_V3",
    "PLAYER_DELIBERATION_EVENT_SCHEMA_V3",
    "PLAYER_DELIBERATION_STATE_SCHEMA_V3",
    "REGION_AMOUNT_OPERATION_SHAPE",
    "build_player_deliberation_state_v3",
]
