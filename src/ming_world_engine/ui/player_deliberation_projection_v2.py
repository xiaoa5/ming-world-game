"""PlayerDeliberation V2 projection for orthogonal policy and assistance axes.

The read model is assembled only from authoritative registries and domain
previews.  Central rows never expose an operation, local rows never expose a
policy authorization, and action quotes are the sole public composition
surface.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from ming_world_engine.bureau.model import (
    DeliberationState,
    JudgmentOutcome,
    SeatState,
)
from ming_world_engine.config import feature_enabled
from ming_world_engine.deliberation.action_governance import (
    ACTION_GOVERNANCE_REGISTRY,
    get_optional_local_assistance_spec,
)
from ming_world_engine.deliberation.central_authorization import (
    ACTIVE_CENTRAL_KEY,
    CENTRAL_SEAT_TO_OFFICE,
    resolve_central_seats,
    validate_central_world_state,
)
from ming_world_engine.deliberation.governed_action_execution import (
    preview_governed_action_execution,
    preview_governed_action_executions,
)
from ming_world_engine.deliberation.issue_context import get_policy_issue_context
from ming_world_engine.deliberation.local_cooperation import (
    LocalCooperationSession,
    resolve_local_official,
)
from ming_world_engine.deliberation.operation_binding import (
    REGION_AMOUNT_ACTION_KINDS,
    OperationBinding,
    bind_operation,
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
    abandon_local_cooperation,
    apply_local_judgment,
    apply_policy_judgment,
    convene_policy_council,
    open_policy_lobbying,
    request_local_cooperation,
    resolve_policy_vote,
    shelve_policy_deliberation,
    start_policy_deliberation,
    validate_local_world_state,
    validate_shared_grant_consumption_ledger,
)
from ming_world_engine.deliberation.specs import LAND_SURVEY_POLICY_PROCEDURE
from ming_world_engine.domain.action_parser import parse_action
from ming_world_engine.player.actions import (
    build_dynamic_actions_v1,
)
from ming_world_engine.player.deliberation_runtime import (
    DELIBERATION_EVENT_KINDS,
    PLAYER_DELIBERATION_STATE_SCHEMA_V2,
    PlayerDeliberationRuntimeSession,
)
from ming_world_engine.player.session import PlayerSession

from .player_deliberation_projection import (
    _CENTRAL_CONCERNS,
    _LOCAL_CONCERNS,
    _PHASE_LABELS,
    _STANCE_LABELS,
    _character_name,
    _central_state,
    _direct_or_rejected_bypass,
    _display_central_seats,
    _dry_run,
    _feedback,
    _local_state,
    _month,
    _public_turns,
)


POLICY_ID = "land_survey"
POLICY_CENTRAL_TITLE = "议行清丈"
AMOUNT_OPTIONS = (10, 20, 30, 40)
ACTION_DISPLAY_ORDER = (
    "land_survey",
    "fiscal_reform",
    "cut_stipends",
    "audit_exemption",
)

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
_ASSISTANCE_STATUS_LABELS = {
    "none": "无地方助力",
    "available": "可发起地方助力",
    "pending": "地方商议进行中",
    "matched": "地方助力已匹配",
    "unavailable": "地方助力暂不可用",
}
_LOCAL_PHASE_LABELS = {
    "unavailable": "暂不可用",
    "idle": "尚无地方协作",
    "pending": "已召见地方官",
    "consulting": "地方商议中",
    "endorsed": "地方同意协作",
    "refused": "地方未予协作",
}


def _legacy_policy_implementation_status(policy_id: str) -> str:
    """Return the byte-frozen V2 catalog status for one policy."""

    if policy_id in {"cut_stipends", "audit_exemption"}:
        return "planned"
    return POLICY_AUTHORIZATION_REGISTRY[policy_id].status


def _authorization_status(world: Mapping[str, Any], policy_id: str) -> str:
    if _legacy_policy_implementation_status(policy_id) != "active":
        return "planned"
    record = get_policy_authorization(world, policy_id)
    if isinstance(record, Mapping) and record.get("mode") in {"council", "bypass"}:
        return str(record["mode"])
    return "locked"


def _policy_catalog(
    world: Mapping[str, Any],
    *,
    can_start_land_survey: bool,
    source_demo_enabled: bool = False,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for policy_id, spec in POLICY_AUTHORIZATION_REGISTRY.items():
        implementation_status = _legacy_policy_implementation_status(policy_id)
        status = _authorization_status(world, policy_id)
        rows.append(
            {
                "policy_id": policy_id,
                "title": spec.title,
                "group_label": "中央国策",
                "summary": (
                    get_policy_issue_context(policy_id).player_explanation
                    if source_demo_enabled and policy_id == POLICY_ID
                    else spec.summary
                ),
                "implementation_status": implementation_status,
                "implementation_status_label": _IMPLEMENTATION_LABELS[
                    implementation_status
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
                "can_start_central": bool(
                    policy_id == POLICY_ID
                    and implementation_status == "active"
                    and spec.procedure_id is not None
                    and can_start_land_survey
                ),
            }
        )
    return rows


def _central_capabilities(
    world: Mapping[str, Any], *, authorized: bool
) -> tuple[list[str], dict[str, bool], dict[str, bool]]:
    active = isinstance(world.get(ACTIVE_CENTRAL_KEY), Mapping)
    seat_talk = {
        seat_id: active
        and _dry_run(
            world,
            lambda candidate, selected=seat_id: apply_policy_judgment(
                candidate,
                seat_id=selected,
                outcome=JudgmentOutcome.UNMOVED,
                reason_code="projection_probe",
                policy_id=POLICY_ID,
            ),
        )
        for seat_id in LAND_SURVEY_POLICY_PROCEDURE.council_order
    }
    can_start = bool(
        not authorized
        and not active
        and _dry_run(
            world,
            lambda candidate: (
                start_policy_deliberation(candidate, policy_id=POLICY_ID),
                open_policy_lobbying(candidate),
            ),
        )
    )
    actions = {
        "can_start": can_start,
        "can_convene": _dry_run(
            world,
            lambda candidate: convene_policy_council(
                candidate, policy_id=POLICY_ID
            ),
        ),
        "can_resolve": _dry_run(world, resolve_policy_vote),
        "can_shelve": _dry_run(world, shelve_policy_deliberation),
        "can_bypass": not authorized and _dry_run(world, _direct_or_rejected_bypass),
    }
    kinds: list[str] = []
    if actions["can_start"]:
        kinds.append("deliberation_start_policy")
    if any(seat_talk.values()):
        kinds.append("deliberation_talk_central")
    for key, kind in (
        ("can_convene", "deliberation_convene_central"),
        ("can_resolve", "deliberation_resolve_vote"),
        ("can_shelve", "deliberation_shelve_central"),
        ("can_bypass", "deliberation_bypass_policy"),
    ):
        if actions[key]:
            kinds.append(kind)
    return kinds, seat_talk, actions


def _seat_row_v2(
    world: Mapping[str, Any], seat: SeatState, *, can_talk: bool
) -> dict[str, Any]:
    holder_id = None if seat.holder_id.startswith("vacant:") else seat.holder_id
    talks_limit = LAND_SURVEY_POLICY_PROCEDURE.talks_per_seat
    return {
        "seat_id": seat.seat_id,
        "office_label": CENTRAL_SEAT_TO_OFFICE[seat.seat_id],
        "holder_name": _character_name(world, holder_id),
        "present": bool(seat.present and holder_id),
        "stance_label": _STANCE_LABELS.get(int(seat.stance), "状态未明"),
        "concerns": list(_CENTRAL_CONCERNS[seat.seat_id]),
        "talks_used": seat.talks_used,
        "talks_limit": talks_limit,
        "talks_remaining": max(0, talks_limit - seat.talks_used),
        "hardened": bool(seat.hardened),
        "can_talk": can_talk,
    }


def _vote_rows(
    world: Mapping[str, Any], state: DeliberationState | None
) -> list[dict[str, Any]]:
    if state is None:
        return []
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
            "office_label": CENTRAL_SEAT_TO_OFFICE[vote.seat_id],
            "holder_name": _character_name(world, vote.holder_id),
            "vote": "absent" if vote.vote is None else vote.vote.value,
            "vote_label": labels["absent" if vote.vote is None else vote.vote.value],
        }
        for vote in state.votes
    ]


def _vote_summary_labels(state: DeliberationState | None) -> list[str]:
    if state is None or state.vote_tally is None:
        return []
    tally = state.vote_tally
    return [
        f"出席{tally.present_count}席",
        f"支持{tally.support_count}票",
        f"反对{tally.oppose_count}票",
        "法定人数已足" if tally.quorum_met else "法定人数不足",
        "户部在席" if tally.required_present_met else "户部缺席",
        "户部否决已触发" if tally.veto_triggered else "户部否决未触发",
        "表决门槛已达到" if tally.threshold_met else "表决门槛未达到",
    ]


def _central_projection(
    world: Mapping[str, Any],
    state: DeliberationState | None,
    *,
    seat_talk: Mapping[str, bool],
    actions: Mapping[str, bool],
) -> dict[str, Any]:
    status = _authorization_status(world, POLICY_ID)
    phase = state.phase.value if state is not None else "idle"
    seats = _display_central_seats(world, state)
    legitimacy = world.get("legitimacy", {})
    value = (
        float(legitimacy.get("procedural", 0.0))
        if isinstance(legitimacy, Mapping)
        else 0.0
    )
    return {
        "policy_id": POLICY_ID,
        "title": POLICY_CENTRAL_TITLE,
        "phase": phase,
        "phase_label": _PHASE_LABELS.get(phase, "尚未起议"),
        "authorization_status": status,
        "authorization_status_label": _AUTHORIZATION_LABELS[status],
        "vote_rule_label": "三席议决；法定二席，户部须在席且可否决",
        "lifecycle_label": "一次解锁，持续有效",
        "seats": [
            _seat_row_v2(
                world, seat, can_talk=bool(seat_talk.get(seat.seat_id))
            )
            for seat in seats
        ],
        "votes": _vote_rows(world, state),
        "vote_summary_labels": _vote_summary_labels(state),
        "procedural_legitimacy": {
            "value": value,
            "label": f"程序正当 {value:+g}",
        },
        "can_convene": bool(actions.get("can_convene")),
        "can_resolve": bool(actions.get("can_resolve")),
        "can_shelve": bool(actions.get("can_shelve")),
        "can_bypass": bool(actions.get("can_bypass")),
    }


def _dynamic_governed_actions(session: PlayerSession) -> dict[str, Mapping[str, Any]]:
    return {
        str(row["action_id"]): row
        for row in build_dynamic_actions_v1(
            session.world, session.debug, session.observed
        )
        if isinstance(row, Mapping)
        and row.get("action_id") in ACTION_GOVERNANCE_REGISTRY
    }


def _region_rows(action: Mapping[str, Any] | None) -> list[dict[str, str]]:
    rows = action.get("regions", ()) if isinstance(action, Mapping) else ()
    result = [
        {
            "region": str(row["region_id"]),
            "region_label": str(row.get("label") or row["region_id"]),
        }
        for row in rows
        if isinstance(row, Mapping)
        and type(row.get("region_id")) is str
        and str(row["region_id"]).strip()
    ]
    result.sort(key=lambda row: row["region"])
    return result


def _quote(
    session: PlayerSession,
    *,
    binding: OperationBinding,
    region_label: str,
    plan: Mapping[str, Any],
    active_local: bool,
) -> dict[str, Any]:
    action_id = binding.action_id
    try:
        resolve_local_official(session.world, binding.region)
        holder_ready = True
    except Exception:
        holder_ready = False
    assistance = get_optional_local_assistance_spec(action_id)
    matched = bool(
        assistance is not None
        and float(plan["implementation_cost_multiplier"])
        == assistance.modifier_value
    )
    pending = bool(plan["pending_local_assistance"])
    can_start = bool(
        assistance is not None
        and holder_ready
        and not matched
        and not pending
        and not active_local
    )
    # The quote itself is built only from a current dynamic affordance and an
    # exact canonical binding, so legality is already established here.  R3
    # queue availability adds only the independent policy gate; central/local
    # session idleness is deliberately irrelevant.
    can_queue = bool(plan["authorized"])
    if assistance is None:
        assistance_status = "none"
    elif matched:
        assistance_status = "matched"
    elif pending:
        assistance_status = "pending"
    elif can_start:
        assistance_status = "available"
    elif active_local or not holder_ready:
        assistance_status = "unavailable"
    else:
        assistance_status = "available"
    base = round(float(plan["base_implementation_cost"]), 6)
    assisted = round(
        base * (assistance.modifier_value if assistance is not None else 1.0),
        6,
    )
    effective = round(float(plan["implementation_cost"]), 6)
    blocked = plan.get("blocked_message")
    return {
        "action_id": action_id,
        "region": binding.region,
        "region_label": region_label,
        "amount": binding.amount,
        "legal": True,
        "authorized": bool(plan["authorized"]),
        "base_cost": base,
        "assisted_cost": assisted,
        "effective_cost": effective,
        "assistance_status": assistance_status,
        "assistance_status_label": _ASSISTANCE_STATUS_LABELS[assistance_status],
        "can_start_local": can_start,
        "can_queue": can_queue,
        "blocked_message": None if blocked is None else str(blocked)[:320],
    }


def _region_amount_quotes(
    session: PlayerSession,
    *,
    action_id: str,
    regions: list[dict[str, str]],
    amounts: list[int],
    active_local: bool,
) -> list[dict[str, Any]]:
    if not regions or not amounts:
        return []
    action_kind = REGION_AMOUNT_ACTION_KINDS[action_id]
    operations = []
    for row in regions:
        for amount in amounts:
            try:
                binding = bind_operation(action_id=action_id, region=row["region"], amount=amount)
                action = parse_action(f"{action_kind} {binding.region} {binding.amount}")
            except (TypeError, ValueError):
                continue
            operations.append((binding, row["region_label"], action))
    plans = preview_governed_action_executions(
        session.world, (action for _, _, action in operations)
    )
    return [
        _quote(session, binding=binding, region_label=label, plan=plan, active_local=active_local)
        for (binding, label, _), plan in zip(operations, plans, strict=True)
        if plan is not None
    ]


def _action_catalog(session: PlayerSession) -> list[dict[str, Any]]:
    dynamic = _dynamic_governed_actions(session)
    active_local = isinstance(session.world.get(ACTIVE_LOCAL_KEY), Mapping)
    rows: list[dict[str, Any]] = []
    for action_id in ACTION_DISPLAY_ORDER:
        governance = ACTION_GOVERNANCE_REGISTRY[action_id]
        policy = (
            POLICY_AUTHORIZATION_REGISTRY[governance.required_policy_id]
            if governance.required_policy_id is not None
            else None
        )
        policy_implementation = (
            _legacy_policy_implementation_status(policy.policy_id)
            if policy is not None
            else None
        )
        implementation = (
            "active"
            if action_id in REGION_AMOUNT_ACTION_KINDS
            and (policy is None or policy_implementation == "active")
            else "planned"
        )
        if policy is None:
            gate = "not_required"
        elif policy_implementation != "active":
            gate = "planned"
        else:
            gate = (
                "authorized"
                if get_policy_authorization(session.world, policy.policy_id) is not None
                else "locked"
            )
        if governance.local_assistance is not None:
            local_mode = "optional" if implementation == "active" else "planned"
        else:
            local_mode = "planned" if action_id == "audit_exemption" else "none"
        action = dynamic.get(action_id)
        regions = _region_rows(action) if implementation == "active" else []
        if implementation == "active":
            amount_options = list(AMOUNT_OPTIONS)
        elif isinstance(action, Mapping):
            amount_options = [
                int(value)
                for value in action.get("amount_options", ())
                if type(value) is int and value > 0
            ]
        else:
            amount_options = []
        quotes = _region_amount_quotes(
            session,
            action_id=action_id,
            regions=regions,
            amounts=amount_options,
            active_local=active_local,
        )
        # Later V3 policies may own a real assistance declaration while their
        # frozen V2 catalog row must retain the historical planned surface.
        modifier = (
            governance.local_assistance if implementation == "active" else None
        )
        rows.append(
            {
                "action_id": action_id,
                "title": governance.action_kind,
                "group_label": (
                    "中央国策执行" if governance.required_policy_id else "常务整饬"
                ),
                "implementation_status": implementation,
                "implementation_status_label": _IMPLEMENTATION_LABELS[implementation],
                "required_policy_id": governance.required_policy_id,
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
                "enabled": bool(implementation == "active" and quotes),
                "regions": regions,
                "amount_options": amount_options,
                "quotes": quotes,
            }
        )
    return rows


def _action_for_local(state: LocalCooperationSession) -> str:
    return str(state.operation_action_id or state.policy_kind)


def _local_projection(
    world: Mapping[str, Any], state: LocalCooperationSession | None
) -> tuple[dict[str, Any], list[str]]:
    can_talk = state is not None and _dry_run(
        world,
        lambda candidate: apply_local_judgment(
            candidate,
            outcome=JudgmentOutcome.UNMOVED,
            concern_code="insufficient_evidence",
        ),
    )
    can_request = state is not None and _dry_run(world, request_local_cooperation)
    can_abandon = state is not None and _dry_run(world, abandon_local_cooperation)
    kinds: list[str] = []
    if can_talk:
        kinds.append("deliberation_talk_local")
    if can_request:
        kinds.append("deliberation_request_local")
    if can_abandon:
        kinds.append("deliberation_abandon_local")
    if state is None:
        return (
            {
                "phase": "idle",
                "phase_label": _LOCAL_PHASE_LABELS["idle"],
                "action_id": None,
                "action_title": None,
                "target_region": None,
                "target_region_label": None,
                "amount": None,
                "office_label": None,
                "holder_name": None,
                "present": False,
                "stance_label": "未决",
                "concerns": [],
                "talks_used": 0,
                "talks_limit": 2,
                "talks_remaining": 2,
                "hardened": False,
                "modifier_channel": None,
                "modifier_label": None,
                "base_cost": None,
                "assisted_cost": None,
                "cooperation_matches": False,
                "can_talk": False,
                "can_request": False,
                "can_abandon": False,
            },
            kinds,
        )
    action_id = _action_for_local(state)
    governance = ACTION_GOVERNANCE_REGISTRY.get(action_id)
    assistance = get_optional_local_assistance_spec(action_id)
    present = False
    try:
        current = resolve_local_official(world, state.target_region_id)
        present = (
            current.office_id == state.office_id
            and current.holder_id == state.holder_id
        )
    except Exception:
        pass
    base_cost: float | None = None
    assisted_cost: float | None = None
    matches = False
    if state.operation_amount is not None and action_id in REGION_AMOUNT_ACTION_KINDS:
        try:
            action = parse_action(
                f"{REGION_AMOUNT_ACTION_KINDS[action_id]} "
                f"{state.target_region_id} {state.operation_amount}"
            )
            plan = preview_governed_action_execution(world, action)
            base_cost = round(float(plan["base_implementation_cost"]), 6)
            assisted_cost = round(
                base_cost
                * (assistance.modifier_value if assistance is not None else 1.0),
                6,
            )
            matches = bool(
                assistance is not None
                and float(plan["implementation_cost_multiplier"])
                == assistance.modifier_value
            )
        except Exception:
            pass
    phase = state.phase.value
    return (
        {
            "phase": phase,
            "phase_label": _LOCAL_PHASE_LABELS.get(phase, "状态未明"),
            "action_id": action_id,
            "action_title": governance.action_kind if governance is not None else action_id,
            "target_region": state.target_region_id,
            "target_region_label": state.target_region_id,
            "amount": state.operation_amount,
            "office_label": state.office_id,
            "holder_name": _character_name(world, state.holder_id),
            "present": present,
            "stance_label": _STANCE_LABELS.get(int(state.stance), "状态未明"),
            "concerns": list(_LOCAL_CONCERNS),
            "talks_used": state.talks_used,
            "talks_limit": 2,
            "talks_remaining": max(0, 2 - state.talks_used),
            "hardened": bool(state.hardened),
            "modifier_channel": (
                assistance.modifier_channel if assistance is not None else None
            ),
            "modifier_label": (
                f"经办成本 ×{assistance.modifier_value:.2f}"
                if assistance is not None
                else None
            ),
            "base_cost": base_cost,
            "assisted_cost": assisted_cost,
            "cooperation_matches": matches,
            "can_talk": can_talk,
            "can_request": can_request,
            "can_abandon": can_abandon,
        },
        kinds,
    )


def _conversation_threads(
    world: Mapping[str, Any],
    runtime: PlayerDeliberationRuntimeSession,
    central_state: DeliberationState | None,
    local_state: LocalCooperationSession | None,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    if central_state is not None:
        for seat in central_state.seats:
            rows.append(
                {
                    "scope": "central",
                    "policy_id": POLICY_ID,
                    "policy_title": POLICY_AUTHORIZATION_REGISTRY[POLICY_ID].title,
                    "office_label": CENTRAL_SEAT_TO_OFFICE[seat.seat_id],
                    "holder_name": _character_name(world, seat.holder_id),
                    "turns": _public_turns(
                        runtime.central_transcript(
                            session_id=central_state.session_id,
                            seat_id=seat.seat_id,
                        )
                    ),
                }
            )
    if local_state is not None:
        action_id = _action_for_local(local_state)
        governance = ACTION_GOVERNANCE_REGISTRY.get(action_id)
        title = governance.action_kind if governance is not None else action_id
        rows.append(
            {
                "scope": "local",
                "action_id": action_id,
                "action_title": title,
                "operation_label": (
                    f"{title}·{local_state.target_region_id}·{local_state.operation_amount}"
                ),
                "office_label": local_state.office_id,
                "holder_name": _character_name(world, local_state.holder_id),
                "turns": _public_turns(
                    runtime.local_transcript(session_id=local_state.session_id)
                ),
            }
        )
    return rows


def _unavailable_state(
    session: PlayerSession,
    runtime: PlayerDeliberationRuntimeSession,
    *,
    invalid: bool,
) -> dict[str, Any]:
    world = session.world
    seats = [
        _seat_row_v2(world, seat, can_talk=False)
        for seat in resolve_central_seats(world)
    ]
    empty_actions = []
    for action_id in ACTION_DISPLAY_ORDER:
        governance = ACTION_GOVERNANCE_REGISTRY[action_id]
        policy = (
            POLICY_AUTHORIZATION_REGISTRY[governance.required_policy_id]
            if governance.required_policy_id is not None
            else None
        )
        policy_implementation = (
            _legacy_policy_implementation_status(policy.policy_id)
            if policy is not None
            else None
        )
        implementation = (
            "active"
            if action_id in REGION_AMOUNT_ACTION_KINDS
            and (policy is None or policy_implementation == "active")
            else "planned"
        )
        local_mode = (
            "optional"
            if governance.local_assistance is not None and implementation == "active"
            else "planned"
            if governance.local_assistance is not None or action_id == "audit_exemption"
            else "none"
        )
        gate = (
            "not_required"
            if policy is None
            else "planned"
            if policy_implementation != "active"
            else "locked"
        )
        modifier = (
            governance.local_assistance if implementation == "active" else None
        )
        empty_actions.append(
            {
                "action_id": action_id,
                "title": governance.action_kind,
                "group_label": "中央国策执行" if policy is not None else "常务整饬",
                "implementation_status": implementation,
                "implementation_status_label": _IMPLEMENTATION_LABELS[implementation],
                "required_policy_id": governance.required_policy_id,
                "policy_gate_status": gate,
                "policy_gate_status_label": _POLICY_GATE_LABELS[gate],
                "local_assistance_mode": local_mode,
                "local_assistance_mode_label": _LOCAL_MODE_LABELS[local_mode],
                "modifier_channel": (
                    modifier.modifier_channel
                    if modifier is not None
                    else None
                ),
                "modifier_label": (
                    f"经办成本 ×{modifier.modifier_value:.2f}"
                    if modifier is not None
                    else None
                ),
                "enabled": False,
                "regions": [],
                "amount_options": [],
                "quotes": [],
            }
        )
    return {
        "schema": dict(PLAYER_DELIBERATION_STATE_SCHEMA_V2),
        "player_revision": max(0, int(session.revision)),
        "month": _month(world),
        "policy_catalog": _policy_catalog(
            world,
            can_start_land_survey=False,
            source_demo_enabled=runtime.historical_source_grep_in_deliberation,
        ),
        "central_deliberation": {
            "policy_id": POLICY_ID,
            "title": POLICY_CENTRAL_TITLE,
            "phase": "unavailable",
            "phase_label": "暂不可用",
            "authorization_status": "locked",
            "authorization_status_label": _AUTHORIZATION_LABELS["locked"],
            "vote_rule_label": "三席议决；法定二席，户部须在席且可否决",
            "lifecycle_label": "一次解锁，持续有效",
            "seats": seats,
            "votes": [],
            "vote_summary_labels": [],
            "procedural_legitimacy": {"value": 0.0, "label": "程序正当 +0"},
            "can_convene": False,
            "can_resolve": False,
            "can_shelve": False,
            "can_bypass": False,
        },
        "action_catalog": empty_actions,
        "local_assistance": {
            "phase": "unavailable",
            "phase_label": _LOCAL_PHASE_LABELS["unavailable"],
            "action_id": None,
            "action_title": None,
            "target_region": None,
            "target_region_label": None,
            "amount": None,
            "office_label": None,
            "holder_name": None,
            "present": False,
            "stance_label": "未决",
            "concerns": [],
            "talks_used": 0,
            "talks_limit": 2,
            "talks_remaining": 2,
            "hardened": False,
            "modifier_channel": None,
            "modifier_label": None,
            "base_cost": None,
            "assisted_cost": None,
            "cooperation_matches": False,
            "can_talk": False,
            "can_request": False,
            "can_abandon": False,
        },
        "conversation_threads": [],
        "capabilities": {"event_kinds": []},
        "feedback": _feedback(runtime, available=False, invalid=invalid),
    }


def build_player_deliberation_state_v2(
    session: PlayerSession,
    runtime: PlayerDeliberationRuntimeSession | None = None,
) -> dict[str, Any]:
    """Build one detached and presentation-safe V2 state object."""

    if type(session) is not PlayerSession:
        raise TypeError("session must be a PlayerSession")
    if runtime is None:
        runtime = PlayerDeliberationRuntimeSession()
    if type(runtime) is not PlayerDeliberationRuntimeSession:
        raise TypeError("runtime must be a PlayerDeliberationRuntimeSession")
    try:
        available = feature_enabled(session.world, "deliberation")
    except (TypeError, ValueError):
        return _unavailable_state(session, runtime, invalid=True)
    if not available:
        return _unavailable_state(session, runtime, invalid=False)
    world = session.world
    try:
        validate_central_world_state(world)
        validate_policy_authorization_world(world)
        validate_local_world_state(world)
        validate_shared_grant_consumption_ledger(world)
        central_state = _central_state(world)
        local_state = _local_state(world)
        authorized = get_policy_authorization(world, POLICY_ID) is not None
        central_kinds, seat_talk, central_actions = _central_capabilities(
            world, authorized=authorized
        )
        action_catalog = _action_catalog(session)
        local, local_kinds = _local_projection(world, local_state)
    except Exception:
        return _unavailable_state(session, runtime, invalid=True)
    if any(
        quote["can_start_local"]
        for action in action_catalog
        for quote in action["quotes"]
    ):
        local_kinds.append("deliberation_start_local")
    if any(
        quote["can_queue"]
        for action in action_catalog
        for quote in action["quotes"]
    ):
        local_kinds.append("deliberation_queue_operation")
    available_set = set((*central_kinds, *local_kinds))
    event_kinds = [
        kind for kind in DELIBERATION_EVENT_KINDS if kind in available_set
    ]
    return {
        "schema": dict(PLAYER_DELIBERATION_STATE_SCHEMA_V2),
        "player_revision": max(0, int(session.revision)),
        "month": _month(world),
        "policy_catalog": _policy_catalog(
            world,
            can_start_land_survey=bool(central_actions["can_start"]),
            source_demo_enabled=runtime.historical_source_grep_in_deliberation,
        ),
        "central_deliberation": _central_projection(
            world,
            central_state,
            seat_talk=seat_talk,
            actions=central_actions,
        ),
        "action_catalog": action_catalog,
        "local_assistance": local,
        "conversation_threads": _conversation_threads(
            world, runtime, central_state, local_state
        ),
        "capabilities": {"event_kinds": event_kinds},
        "feedback": _feedback(runtime, available=True, invalid=False),
    }


__all__ = [
    "ACTION_DISPLAY_ORDER",
    "AMOUNT_OPTIONS",
    "POLICY_ID",
    "build_player_deliberation_state_v2",
]
