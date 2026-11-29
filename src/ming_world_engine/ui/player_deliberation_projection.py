"""Pure PlayerDeliberation V1 projection for policy-level authorization.

The projection is deliberately presentation-safe.  It exposes the policy,
operation and local-cooperation layers separately, derives every quote from
the authoritative Player/domain validators, and never publishes persisted
session, grant, digest or operation-fingerprint identifiers.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from copy import deepcopy
from typing import Any

from ming_world_engine.bureau.model import (
    DeliberationPhase,
    DeliberationState,
    JudgmentOutcome,
    SeatState,
    Stance,
)
from ming_world_engine.config import feature_enabled
from ming_world_engine.deliberation.central_authorization import (
    ACTIVE_CENTRAL_KEY,
    CENTRAL_HISTORY_KEY,
    CENTRAL_SEAT_TO_OFFICE,
    resolve_central_seats,
    validate_active_central_record,
    validate_central_history_record,
    validate_central_world_state,
)
from ming_world_engine.deliberation.local_cooperation import (
    LAND_SURVEY_LOCAL_COOPERATION,
    LocalCooperationSession,
    load_local_cooperation,
    resolve_local_official,
    select_valid_local_grant,
)
from ming_world_engine.deliberation.operation_binding import bind_operation
from ming_world_engine.deliberation.policy_authorization import (
    get_policy_authorization,
    validate_policy_authorization_world,
)
from ming_world_engine.deliberation.policy_registry import (
    POLICY_AUTHORIZATION_REGISTRY,
)
from ming_world_engine.deliberation.qingzhang_execution import (
    CENTRAL_AUTHORIZATION_REQUIRED_MESSAGE,
    preview_qingzhang_execution,
)
from ming_world_engine.deliberation.runtime import (
    ACTIVE_LOCAL_KEY,
    LOCAL_HISTORY_KEY,
    abandon_local_cooperation,
    apply_local_judgment,
    apply_policy_judgment,
    bypass_policy_authorization,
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
from ming_world_engine.domain.symbols import to_core_region_id
from ming_world_engine.player.actions import (
    build_dynamic_actions_v1,
)
from ming_world_engine.player.deliberation_runtime import (
    DELIBERATION_EVENT_KINDS,
    PLAYER_DELIBERATION_STATE_SCHEMA,
    PlayerDeliberationRuntimeSession,
)
from ming_world_engine.player.session import PlayerSession


POLICY_ID = "land_survey"
POLICY_TITLE = "清丈"
POLICY_CENTRAL_TITLE = "议行清丈"
OPERATION_ACTION_ID = "land_survey"
OPERATION_AMOUNT_OPTIONS = (10, 20, 30, 40)
DEFAULT_OPERATION_REGION = "山东"
DEFAULT_OPERATION_AMOUNT = 20

_CENTRAL_CONCERNS: Mapping[str, tuple[str, ...]] = {
    "office:grand_secretary": ("施行章程", "程序正当", "地方安定"),
    "office:revenue_minister": ("朝廷财力", "经办成本", "田赋回收"),
    "office:censor_in_chief": ("法度名分", "吏治反腐", "扰民风险"),
}
_LOCAL_CONCERNS = ("地方人手", "士绅反弹", "地方政绩")
_STANCE_LABELS = {
    -2: "坚决反对",
    -1: "反对",
    0: "未决",
    1: "支持",
    2: "坚决支持",
}
_PHASE_LABELS = {
    "unavailable": "暂不可用",
    "idle": "尚未起议",
    "proposed": "议题已立",
    "lobbying": "廷前游说",
    "convened": "廷议进行中",
    "passed": "廷议通过",
    "rejected": "廷议否决",
    "shelved": "暂行搁置",
    "bypassed": "中旨开行",
}
_LOCAL_PHASE_LABELS = {
    "unavailable": "暂不可用",
    "locked": "须先解锁国策",
    "available": "可选地方协作",
    "pending": "已召见地方官",
    "consulting": "地方商议中",
    "endorsed": "地方同意协作",
    "refused": "地方未予协作",
}
_OUTCOME_LABELS = {
    "swayed": "有所转圜",
    "unmoved": "立场未变",
    "offended": "言辞触怒",
}
_CONCERN_LABELS = {
    "fiscal_capacity": "朝廷财力",
    "administrative_feasibility": "施行可行性",
    "procedural_legitimacy": "程序正当",
    "anti_corruption": "吏治反腐",
    "orthodoxy": "法度名分",
    "local_stability": "地方安定",
    "staffing_capacity": "地方人手",
    "local_unrest": "地方不安",
    "elite_backlash": "士绅反弹",
    "local_credit": "地方政绩",
    "implementation_cost": "经办成本",
    "insufficient_evidence": "论据不足",
    "personal_offense": "言辞失当",
}


def _month(world: Mapping[str, Any]) -> int:
    value = world.get("month", 0)
    return value if type(value) is int and value >= 0 else 0


def _character_name(world: Mapping[str, Any], holder_id: str | None) -> str | None:
    if not holder_id or holder_id.startswith("vacant:"):
        return None
    characters = world.get("characters")
    row = characters.get(holder_id) if isinstance(characters, Mapping) else None
    name = row.get("name") if isinstance(row, Mapping) else None
    if type(name) is str and name.strip():
        return " ".join(name.split())[:120]
    return "在任官员"


def _dry_run(world: Mapping[str, Any], operation: Callable[[dict[str, Any]], object]) -> bool:
    try:
        operation(deepcopy(dict(world)))
    except Exception:
        return False
    return True


def _direct_or_rejected_bypass(world: dict[str, Any]) -> None:
    try:
        bypass_policy_authorization(world, policy_id=POLICY_ID)
    except Exception as first_error:
        try:
            start_policy_deliberation(world, policy_id=POLICY_ID)
            bypass_policy_authorization(world, policy_id=POLICY_ID)
        except Exception:
            raise first_error


def _is_policy_state(state: DeliberationState) -> bool:
    return (
        state.procedure_id == LAND_SURVEY_POLICY_PROCEDURE.procedure_id
        and state.procedure_version == LAND_SURVEY_POLICY_PROCEDURE.version
        and state.grant_scope.kind == "policy"
        and state.grant_scope.target_ids == (POLICY_ID,)
    )


def _central_state(world: Mapping[str, Any]) -> DeliberationState | None:
    active = world.get(ACTIVE_CENTRAL_KEY)
    if isinstance(active, Mapping):
        state = validate_active_central_record(active)
        return state if _is_policy_state(state) else None
    history = world.get(CENTRAL_HISTORY_KEY, [])
    if type(history) is list:
        for row in reversed(history):
            if not isinstance(row, Mapping):
                continue
            state = validate_central_history_record(row)
            if _is_policy_state(state):
                return state
    return None


def _local_state(world: Mapping[str, Any]) -> LocalCooperationSession | None:
    active = world.get(ACTIVE_LOCAL_KEY)
    if isinstance(active, Mapping):
        state = load_local_cooperation(world, active)
        return state if state.operation_fingerprint is not None else None
    history = world.get(LOCAL_HISTORY_KEY, [])
    if type(history) is list:
        for row in reversed(history):
            if not isinstance(row, Mapping):
                continue
            state = load_local_cooperation(world, row)
            if state.operation_fingerprint is not None:
                return state
    return None


def _display_central_seats(
    world: Mapping[str, Any], state: DeliberationState | None
) -> tuple[SeatState, ...]:
    if state is None:
        return resolve_central_seats(world)
    if state.phase not in {DeliberationPhase.PROPOSED, DeliberationPhase.LOBBYING}:
        return state.seats
    live = {seat.seat_id: seat for seat in resolve_central_seats(world)}
    return tuple(
        stored
        if (stored.holder_id, stored.present)
        == (live[stored.seat_id].holder_id, live[stored.seat_id].present)
        else live[stored.seat_id]
        for stored in state.seats
    )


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
    can_start = (
        not authorized
        and not active
        and world.get(ACTIVE_LOCAL_KEY) is None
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
            world, lambda candidate: convene_policy_council(candidate, policy_id=POLICY_ID)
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


def _seat_row(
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
        None: "缺席",
    }
    return [
        {
            "seat_id": vote.seat_id,
            "office_label": CENTRAL_SEAT_TO_OFFICE[vote.seat_id],
            "holder_name": _character_name(world, vote.holder_id),
            "vote_label": labels[None if vote.vote is None else vote.vote.value],
        }
        for vote in state.votes
    ]


def _vote_summary_labels(state: DeliberationState | None) -> list[str]:
    if state is None or state.vote_tally is None:
        return []
    tally = state.vote_tally
    numerals = ("零", "一", "二", "三")
    return [
        f"出席{numerals[tally.present_count]}席",
        f"支持{numerals[tally.support_count]}票",
        f"反对{numerals[tally.oppose_count]}票",
        "法定人数已足" if tally.quorum_met else "法定人数不足",
        "户部在席" if tally.required_present_met else "户部缺席",
        "户部否决已触发" if tally.veto_triggered else "户部否决未触发",
        "表决门槛已达到" if tally.threshold_met else "表决门槛未达到",
    ]


def _policy_catalog(
    *, authorized_record: Mapping[str, Any] | None, can_start: bool
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for policy_id, spec in POLICY_AUTHORIZATION_REGISTRY.items():
        # PlayerDeliberation V1 is byte-frozen at the pre-Sprint-06 catalog.
        # Policies activated by later V3 sprints remain planned here.
        implementation_status = (
            "planned"
            if policy_id in {"cut_stipends", "audit_exemption"}
            else spec.status
        )
        if implementation_status != "active":
            status = "planned"
            status_label = "筹议中"
        elif authorized_record is not None:
            status = str(authorized_record.get("mode"))
            status = status if status in {"council", "bypass"} else "locked"
            status_label = "廷议解锁" if status == "council" else "中旨开行"
        else:
            status = "locked"
            status_label = "尚未解锁"
        local_mode = (
            "none"
            if spec.local_cooperation is None
            else "optional" if implementation_status == "active" else "planned"
        )
        local_label = {
            "none": "无地方阶段",
            "optional": "可选地方协作",
            "planned": "地方机制筹议中",
        }[local_mode]
        rows.append(
            {
                "policy_id": policy_id,
                "title": spec.title,
                "summary": spec.summary,
                "status": status,
                "status_label": status_label,
                "central_rule_label": "须经中央廷议，亦可由中旨开行",
                "local_mode": local_mode,
                "local_mode_label": local_label,
                "can_start_central": policy_id == POLICY_ID and can_start,
            }
        )
    return rows


def _dynamic_land_survey(session: PlayerSession) -> Mapping[str, Any] | None:
    for action in build_dynamic_actions_v1(
        session.world, session.debug, session.observed
    ):
        if action.get("action_id") == OPERATION_ACTION_ID:
            return action
    return None


def _operation_projection(
    session: PlayerSession,
    *,
    authorized: bool,
) -> dict[str, Any]:
    action = _dynamic_land_survey(session)
    region_rows = action.get("regions", ()) if isinstance(action, Mapping) else ()
    regions = [
        {
            "region": str(row["region_id"]),
            "region_label": str(row.get("label") or row["region_id"]),
        }
        for row in region_rows
        if isinstance(row, Mapping)
        and type(row.get("region_id")) is str
        and str(row["region_id"]).strip()
    ]
    regions.sort(key=lambda row: row["region"])
    default_region = (
        DEFAULT_OPERATION_REGION
        if any(row["region"] == DEFAULT_OPERATION_REGION for row in regions)
        else regions[0]["region"] if regions else None
    )
    quotes: list[dict[str, Any]] = []
    for region_row in regions:
        region = region_row["region"]
        try:
            resolve_local_official(session.world, region)
            local_office_ready = True
        except Exception:
            local_office_ready = False
        suggested_max = next(
            (
                int(row.get("suggested_max_amount", 0) or 0)
                for row in region_rows
                if isinstance(row, Mapping) and row.get("region_id") == region
            ),
            0,
        )
        for amount in OPERATION_AMOUNT_OPTIONS:
            try:
                binding = bind_operation(
                    action_id=OPERATION_ACTION_ID,
                    region=region,
                    amount=amount,
                )
                legal = suggested_max >= amount
            except Exception:
                binding = None
                legal = False
            local_grant: Mapping[str, Any] | None = None
            try:
                if binding is not None:
                    local_grant = select_valid_local_grant(
                        session.world,
                        policy_kind=POLICY_ID,
                        target_region_core_id=to_core_region_id(binding.region),
                        current_month=_month(session.world),
                        operation_fingerprint=binding.fingerprint,
                    )
            except Exception:
                local_grant = None
            base_cost = round(float(amount) * 0.30, 6)
            discounted_cost = round(float(amount) * 0.15, 6)
            matches = local_grant is not None
            central_idle = session.world.get(ACTIVE_CENTRAL_KEY) is None
            local_idle = session.world.get(ACTIVE_LOCAL_KEY) is None
            can_start_local = bool(
                authorized
                and legal
                and local_office_ready
                and central_idle
                and local_idle
                and not matches
            )
            can_queue = bool(authorized and legal and central_idle and local_idle)
            if not authorized:
                blocked = CENTRAL_AUTHORIZATION_REQUIRED_MESSAGE
            elif not legal:
                blocked = "当前事务不符合御案规则。"
            elif not central_idle:
                blocked = "中央廷议尚未终结。"
            elif not local_idle:
                blocked = "地方协作尚未终结。"
            else:
                blocked = None
            effective = discounted_cost if matches else base_cost
            quotes.append(
                {
                    "region": region,
                    "region_label": region_row["region_label"],
                    "amount": amount,
                    "base_cost": base_cost,
                    "discounted_cost": discounted_cost,
                    "effective_cost": round(effective, 6),
                    "local_cooperation_available": bool(
                        authorized and legal and local_office_ready
                    ),
                    "local_cooperation_matches": matches,
                    "can_start_local": can_start_local,
                    "can_queue": can_queue,
                    "blocked_message": blocked,
                }
            )
    return {
        "policy_id": POLICY_ID,
        "policy_title": POLICY_TITLE,
        "action_id": OPERATION_ACTION_ID,
        "enabled": bool(authorized and regions),
        "regions": regions,
        "amount_options": list(OPERATION_AMOUNT_OPTIONS),
        "default_region": default_region,
        "default_amount": DEFAULT_OPERATION_AMOUNT if default_region is not None else None,
        "quotes": quotes,
    }


def _local_projection(
    world: Mapping[str, Any],
    state: LocalCooperationSession | None,
    *,
    authorized: bool,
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
    kinds = []
    if can_talk:
        kinds.append("deliberation_talk_local")
    if can_request:
        kinds.append("deliberation_request_local")
    if can_abandon:
        kinds.append("deliberation_abandon_local")

    if state is None:
        phase = "available" if authorized else "locked"
        return (
            {
                "phase": phase,
                "phase_label": _LOCAL_PHASE_LABELS[phase],
                "policy_id": POLICY_ID if authorized else None,
                "policy_title": POLICY_TITLE if authorized else None,
                "target_region": None,
                "target_region_label": None,
                "amount": None,
                "office_label": None,
                "holder_name": None,
                "present": False,
                "stance_label": "未决",
                "concerns": list(_LOCAL_CONCERNS),
                "talks_used": 0,
                "talks_limit": LAND_SURVEY_LOCAL_COOPERATION.talks_per_session,
                "talks_remaining": LAND_SURVEY_LOCAL_COOPERATION.talks_per_session,
                "hardened": False,
                "cooperation_matches": False,
                "can_talk": False,
                "can_request": False,
                "can_abandon": False,
            },
            kinds,
        )

    present = False
    try:
        current = resolve_local_official(world, state.target_region_id)
        present = current.office_id == state.office_id and current.holder_id == state.holder_id
    except Exception:
        pass
    matches = False
    if state.operation_amount is not None:
        try:
            plan = preview_qingzhang_execution(
                world,
                parse_action(
                    f"清丈 {state.target_region_id} {state.operation_amount}"
                ),
            )
            matches = plan.get("implementation_cost_multiplier") == 0.5
        except Exception:
            matches = False
    phase = state.phase.value
    return (
        {
            "phase": phase,
            "phase_label": _LOCAL_PHASE_LABELS.get(phase, "状态未明"),
            "policy_id": POLICY_ID,
            "policy_title": POLICY_TITLE,
            "target_region": state.target_region_id,
            "target_region_label": state.target_region_id,
            "amount": state.operation_amount,
            "office_label": state.office_id,
            "holder_name": _character_name(world, state.holder_id),
            "present": present,
            "stance_label": _STANCE_LABELS.get(int(state.stance), "状态未明"),
            "concerns": list(_LOCAL_CONCERNS),
            "talks_used": state.talks_used,
            "talks_limit": LAND_SURVEY_LOCAL_COOPERATION.talks_per_session,
            "talks_remaining": max(
                0, LAND_SURVEY_LOCAL_COOPERATION.talks_per_session - state.talks_used
            ),
            "hardened": bool(state.hardened),
            "cooperation_matches": matches,
            "can_talk": can_talk,
            "can_request": can_request,
            "can_abandon": can_abandon,
        },
        kinds,
    )


def _public_turns(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for row in rows:
        speaker = row.get("speaker")
        if speaker not in {"player", "official"}:
            continue
        outcome = row.get("outcome")
        concern = row.get("concern_code")
        result.append(
            {
                "speaker": speaker,
                "speaker_label": "御前陈词" if speaker == "player" else str(row.get("office_label") or "官员答复")[:120],
                "text": str(row.get("text") or "")[:600],
                "outcome_label": _OUTCOME_LABELS.get(str(outcome)) if outcome is not None else None,
                "concern_label": _CONCERN_LABELS.get(str(concern)) if concern is not None else None,
                "fallback": bool(row.get("fallback")),
            }
        )
    return result


def _feedback(
    runtime: PlayerDeliberationRuntimeSession,
    *,
    available: bool,
    invalid: bool,
) -> dict[str, str]:
    if invalid:
        return {"kind": "error", "code": "invalid_deliberation_state", "message": "国策廷议状态暂不可用。"}
    if not available:
        return {"kind": "notice", "code": "deliberation_disabled", "message": "本局未启用廷议机制。"}
    if isinstance(runtime.feedback, Mapping) and set(runtime.feedback) == {"kind", "code", "message"}:
        return {key: str(runtime.feedback[key]) for key in ("kind", "code", "message")}
    return {
        "kind": "notice",
        "code": "deliberation_ready",
        "message": "中央解锁国策，御案决定地区与规模，地方协作仅影响本次成本。",
    }


def _unavailable_state(
    session: PlayerSession,
    runtime: PlayerDeliberationRuntimeSession,
    *,
    invalid: bool,
) -> dict[str, Any]:
    world = session.world
    seats = [
        _seat_row(world, seat, can_talk=False)
        for seat in resolve_central_seats(world)
    ]
    return {
        "schema": dict(PLAYER_DELIBERATION_STATE_SCHEMA),
        "player_revision": max(0, int(session.revision)),
        "month": _month(world),
        "policy_catalog": _policy_catalog(authorized_record=None, can_start=False),
        "policy_authorization": {
            "status": "unavailable",
            "status_label": "暂不可用",
            "policy_id": None,
            "title": None,
            "mode": None,
            "mode_label": None,
            "activated_month": None,
            "lifecycle_label": "一次解锁，可多地执行",
        },
        "central_deliberation": {
            "policy_id": POLICY_ID,
            "title": POLICY_CENTRAL_TITLE,
            "phase": "unavailable",
            "phase_label": "暂不可用",
            "vote_rule_label": "三席议决；法定二席，户部须在席且可否决",
            "lifecycle_label": "一次解锁，可多地执行",
            "seats": seats,
            "votes": [],
            "vote_summary_labels": [],
            "can_convene": False,
            "can_resolve": False,
            "can_shelve": False,
            "can_bypass": False,
        },
        "operation": {
            "policy_id": POLICY_ID,
            "policy_title": POLICY_TITLE,
            "action_id": OPERATION_ACTION_ID,
            "enabled": False,
            "regions": [],
            "amount_options": [],
            "default_region": None,
            "default_amount": None,
            "quotes": [],
        },
        "local_cooperation": {
            "phase": "unavailable",
            "phase_label": "暂不可用",
            "policy_id": None,
            "policy_title": None,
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
            "cooperation_matches": False,
            "can_talk": False,
            "can_request": False,
            "can_abandon": False,
        },
        "conversation_threads": {
            "central": {seat_id: [] for seat_id in LAND_SURVEY_POLICY_PROCEDURE.council_order},
            "local": [],
        },
        "capabilities": {"event_kinds": []},
        "feedback": _feedback(runtime, available=False, invalid=invalid),
    }


def build_player_deliberation_state_v1(
    session: PlayerSession,
    runtime: PlayerDeliberationRuntimeSession | None = None,
) -> dict[str, Any]:
    """Build one detached, exact and presentation-safe V1 read model."""

    if type(session) is not PlayerSession:
        raise TypeError("session must be a PlayerSession")
    if runtime is None:
        runtime = PlayerDeliberationRuntimeSession()
    if type(runtime) is not PlayerDeliberationRuntimeSession:
        raise TypeError("runtime must be a PlayerDeliberationRuntimeSession")
    world = session.world
    try:
        available = feature_enabled(world, "deliberation")
    except (TypeError, ValueError):
        return _unavailable_state(session, runtime, invalid=True)
    if not available:
        return _unavailable_state(session, runtime, invalid=False)

    try:
        validate_central_world_state(world)
        validate_policy_authorization_world(world)
        validate_local_world_state(world)
        validate_shared_grant_consumption_ledger(world)
        authorization = get_policy_authorization(world, POLICY_ID)
        authorized = authorization is not None
        central_state = _central_state(world)
        local_state = _local_state(world)
        central_kinds, seat_talk, central_actions = _central_capabilities(
            world, authorized=authorized
        )
        operation = _operation_projection(session, authorized=authorized)
        local, local_kinds = _local_projection(
            world, local_state, authorized=authorized
        )
    except Exception:
        return _unavailable_state(session, runtime, invalid=True)

    if any(quote["can_start_local"] for quote in operation["quotes"]):
        local_kinds.append("deliberation_start_local")
    if any(quote["can_queue"] for quote in operation["quotes"]):
        local_kinds.append("deliberation_queue_operation")
    available_set = set((*central_kinds, *local_kinds))
    event_kinds = [kind for kind in DELIBERATION_EVENT_KINDS if kind in available_set]

    displayed_seats = _display_central_seats(world, central_state)
    central_session_id = central_state.session_id if central_state is not None else None
    local_session_id = local_state.session_id if local_state is not None else None
    central_threads = {
        seat_id: _public_turns(
            runtime.central_transcript(
                session_id=central_session_id,
                seat_id=seat_id,
            )
        )
        for seat_id in LAND_SURVEY_POLICY_PROCEDURE.council_order
    }
    mode = (
        str(authorization.get("mode"))
        if isinstance(authorization, Mapping)
        and authorization.get("mode") in {"council", "bypass"}
        else None
    )
    central_phase = central_state.phase.value if central_state is not None else "idle"
    return {
        "schema": dict(PLAYER_DELIBERATION_STATE_SCHEMA),
        "player_revision": max(0, int(session.revision)),
        "month": _month(world),
        "policy_catalog": _policy_catalog(
            authorized_record=authorization,
            can_start=bool(central_actions["can_start"]),
        ),
        "policy_authorization": {
            "status": "active" if authorized else "inactive",
            "status_label": (
                "廷议解锁" if mode == "council" else "中旨开行" if mode == "bypass" else "尚未解锁"
            ),
            "policy_id": POLICY_ID if authorized else None,
            "title": POLICY_TITLE if authorized else None,
            "mode": mode,
            "mode_label": (
                "廷议通过" if mode == "council" else "中旨开行" if mode == "bypass" else None
            ),
            "activated_month": (
                int(authorization["activated_month"])
                if isinstance(authorization, Mapping)
                else None
            ),
            "lifecycle_label": "持续有效；一次解锁，可多地执行",
        },
        "central_deliberation": {
            "policy_id": POLICY_ID,
            "title": POLICY_CENTRAL_TITLE,
            "phase": central_phase,
            "phase_label": _PHASE_LABELS.get(central_phase, "状态未明"),
            "vote_rule_label": "三席议决；法定二席，户部须在席且可否决",
            "lifecycle_label": "一次解锁，可多地执行",
            "seats": [
                _seat_row(world, seat, can_talk=seat_talk.get(seat.seat_id, False))
                for seat in displayed_seats
            ],
            "votes": _vote_rows(world, central_state),
            "vote_summary_labels": _vote_summary_labels(central_state),
            "can_convene": bool(central_actions["can_convene"]),
            "can_resolve": bool(central_actions["can_resolve"]),
            "can_shelve": bool(central_actions["can_shelve"]),
            "can_bypass": bool(central_actions["can_bypass"]),
        },
        "operation": operation,
        "local_cooperation": local,
        "conversation_threads": {
            "central": central_threads,
            "local": _public_turns(
                runtime.local_transcript(session_id=local_session_id)
            ),
        },
        "capabilities": {"event_kinds": event_kinds},
        "feedback": _feedback(runtime, available=True, invalid=False),
    }


build_player_deliberation_state = build_player_deliberation_state_v1


__all__ = [
    "DEFAULT_OPERATION_AMOUNT",
    "DEFAULT_OPERATION_REGION",
    "OPERATION_ACTION_ID",
    "OPERATION_AMOUNT_OPTIONS",
    "POLICY_ID",
    "POLICY_TITLE",
    "build_player_deliberation_state",
    "build_player_deliberation_state_v1",
]
