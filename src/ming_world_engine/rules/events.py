"""Deterministic event-rule layer built on predicate gates."""

from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass, field
from typing import Any, Iterable

from ming_world_engine.domain.regions import canonical_region_id
from ming_world_engine.rules._shared import clamp
from ming_world_engine.rules.fiscal_accounting import _record_treasury_flow
from ming_world_engine.rules.predicates import evaluate_gate
from ming_world_engine.rules.time import is_time_window_open, month_index_to_year_month


@dataclass(frozen=True)
class TimeWindow:
    start_year: int | None = None
    start_month: int | None = None
    end_year: int | None = None
    end_month: int | None = None


@dataclass(frozen=True)
class PredicateRef:
    path: str
    expr: str


@dataclass(frozen=True)
class PredicateTree:
    all: tuple[PredicateRef, ...] = ()
    any: tuple[PredicateRef, ...] = ()
    none: tuple[PredicateRef, ...] = ()


@dataclass(frozen=True)
class SetFlagEffect:
    key: str
    value: bool = True


@dataclass(frozen=True)
class ModifyRegionEffect:
    region_id: str
    deltas: dict[str, float]
    # R7 E2：直接字段赋值(非数值增量,如 owner_id/controller_id 易手)——镜像
    # ModifyArmyEffect/ModifyCharacterEffect 已有的 fields+deltas 双轨模式。
    # 默认空 dict，既有调用点(只传 deltas)行为不变。
    fields: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ModifyCharacterEffect:
    character_id: str
    fields: dict[str, Any]


@dataclass(frozen=True)
class ModifyPowerEffect:
    power_id: str
    deltas: dict[str, float]


@dataclass(frozen=True)
class ModifyLiaoEffect:
    deltas: dict[str, float]


@dataclass(frozen=True)
class ModifyConsensusEffect:
    deltas: dict[str, float]


@dataclass(frozen=True)
class ModifyWorldEffect:
    deltas: dict[str, float]
    fiscal_channel: str | None = None
    fiscal_source_kind: str | None = None
    fiscal_source_id: str | None = None
    fiscal_ledger_key: str | None = None
    fiscal_campaign_id: str | None = None
    fiscal_day: int | None = None
    fiscal_choice: str | None = None


@dataclass(frozen=True)
class AssignOfficialEffect:
    character_id: str
    province_id: str
    role: str = "经办"


@dataclass(frozen=True)
class AppointTheaterCommanderEffect:
    character_id: str
    theater_id: str


@dataclass(frozen=True)
class RemoveOfficialEffect:
    character_id: str


@dataclass(frozen=True)
class ReleasePersonSeatEffect:
    """Vacate the registered office held by one character, if any."""

    character_id: str


@dataclass(frozen=True)
class ModifyArmyEffect:
    army_id: str
    fields: dict[str, Any] = field(default_factory=dict)
    deltas: dict[str, float] = field(default_factory=dict)


@dataclass(frozen=True)
class LaunchCampaignEffect:
    campaign_id: str
    provider: str = "auto"


@dataclass(frozen=True)
class AppendTradeRouteEffect:
    """R7 E2：战役奖励解锁新商路。幂等——同 id 的商道已存在则不重复 append。"""

    route: dict[str, Any]


@dataclass(frozen=True)
class UnlockTechEffect:
    """R7 E2：填 `rules/tech.py` unlock_tech() 早留好的调用缝（刀2 点名的"荷兰事件回来后调它"）。"""

    tech_id: str


@dataclass(frozen=True)
class GrantUnitUpgradeEffect:
    """R7 E2：战役奖励直接授予单位升级（等价免费执行一次`升级`指令）。与
    `action_execution.upgrade_unit` 共用 `domain.action_specs.UNIT_UPGRADES`，逐 boost 写 tier，
    保持两条路径(玩家研发/战役赠予)对同一升级项写出同一份 tier 状态。"""

    power_id: str
    upgrade_name: str


EventEffect = (
    SetFlagEffect
    | ModifyRegionEffect
    | ModifyCharacterEffect
    | ModifyPowerEffect
    | ModifyLiaoEffect
    | ModifyConsensusEffect
    | ModifyWorldEffect
    | AssignOfficialEffect
    | AppointTheaterCommanderEffect
    | RemoveOfficialEffect
    | ReleasePersonSeatEffect
    | ModifyArmyEffect
    | LaunchCampaignEffect
    | AppendTradeRouteEffect
    | UnlockTechEffect
    | GrantUnitUpgradeEffect
)


@dataclass(frozen=True)
class EventRule:
    id: str
    title: str
    kind: str
    event_type: str
    gate: PredicateTree
    time_window: TimeWindow | None = None
    once: bool = True
    cooldown_months: int | None = None
    effects: tuple[EventEffect, ...] = ()
    visible: bool = True
    summary: str = ""


@dataclass(frozen=True)
class EventLogEntry:
    event_id: str
    title: str
    kind: str
    month: int
    year: int | None = None
    period: int | None = None
    visible: bool = True
    summary: str = ""


def event_log_entry_to_dict(entry: EventLogEntry) -> dict[str, Any]:
    """Convert an event log entry to a plain dict for snapshots and persistence."""

    return {
        "event_id": entry.event_id,
        "title": entry.title,
        "kind": entry.kind,
        "month": entry.month,
        "year": entry.year,
        "period": entry.period,
        "visible": entry.visible,
        "summary": entry.summary,
    }


def evaluate_predicate_tree(world: Any, tree: PredicateTree) -> bool:
    """Evaluate ``all`` / ``any`` / ``none`` predicate groups."""

    if not all(_evaluate_predicate_ref(world, ref) for ref in tree.all):
        return False
    if tree.any and not any(_evaluate_predicate_ref(world, ref) for ref in tree.any):
        return False
    if any(_evaluate_predicate_ref(world, ref) for ref in tree.none):
        return False
    return True


def scan_event_rules(world: dict[str, Any], rules: Iterable[EventRule]) -> list[EventLogEntry]:
    """Fire every eligible event rule and return newly written log entries."""

    fired: list[EventLogEntry] = []
    for rule in rules:
        if not is_rule_available(world, rule):
            continue
        if not evaluate_event_rule(world, rule):
            continue
        fired.append(apply_event_rule(world, rule))
    return fired


def is_rule_available(world: dict[str, Any], rule: EventRule) -> bool:
    """Check once-only, cooldown, and time-window availability."""

    month = int(world.get("month", 0))
    raw_event_flags = world.get("event_flags")
    event_flags = raw_event_flags if isinstance(raw_event_flags, Mapping) else {}
    flag = event_flags.get(rule.id)

    if rule.once and flag:
        return False
    if rule.cooldown_months is not None and flag:
        last_month = int(flag.get("fired_month", -10**9))
        if month - last_month < rule.cooldown_months:
            return False

    return is_time_window_open(month, rule.time_window)


def sprint08d_event_diagnostic(
    world: Mapping[str, Any],
    rule: EventRule,
) -> dict[str, Any]:
    """Return a pure, fixed Sprint 08D why-not diagnostic for one event.

    This deliberately supports only the two Sprint 08D causality rules. It is
    a debug/playtest read model, not a generic callback or event DSL. Predicate
    rows publish pass/fail booleans, never raw hidden values.
    """

    if rule.id == "jisi_lubian":
        return _jisi_lubian_diagnostic(world, rule)
    if rule.id == "taiwan_expedition_offer":
        return _taiwan_expedition_diagnostic(world, rule)
    raise ValueError(f"unsupported Sprint 08D event diagnostic: {rule.id}")


def _availability_reason_codes(
    world: Mapping[str, Any],
    rule: EventRule,
) -> tuple[str, ...]:
    month = int(world.get("month", 0))
    raw_event_flags = world.get("event_flags")
    event_flags = raw_event_flags if isinstance(raw_event_flags, Mapping) else {}
    flag = event_flags.get(rule.id)
    reasons: list[str] = []
    if rule.once and flag:
        reasons.append("event_once_consumed")
    if rule.cooldown_months is not None and flag:
        last_month = int(flag.get("fired_month", -10**9))
        if month - last_month < rule.cooldown_months:
            reasons.append("event_cooldown_active")
    if not is_time_window_open(month, rule.time_window):
        reasons.append("event_time_window_closed")
    return tuple(reasons)


def _predicate_rows(world: Mapping[str, Any], rule: EventRule) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for group_name, refs in (
        ("all", rule.gate.all),
        ("any", rule.gate.any),
        ("none", rule.gate.none),
    ):
        for ref in refs:
            rows.append(
                {
                    "group": group_name,
                    "path": ref.path,
                    "expression": ref.expr,
                    "passed": bool(_evaluate_predicate_ref(world, ref)),
                }
            )
    return rows


def _jisi_lubian_diagnostic(
    world: Mapping[str, Any],
    rule: EventRule,
) -> dict[str, Any]:
    from ming_world_engine.rules.historical_events import JISI_LUBIAN_WHY_NOT_CODES

    rows = _predicate_rows(world, rule)
    passed_by_path = {str(row["path"]): bool(row["passed"]) for row in rows}
    availability_reasons = _availability_reason_codes(world, rule)
    reasons = list(availability_reasons)
    armies = world.get("armies")
    main = armies.get("houjin_main") if isinstance(armies, Mapping) else None
    status = main.get("status") if isinstance(main, Mapping) else None

    if not passed_by_path.get("power.houjin.military_strength", False):
        reasons.append(JISI_LUBIAN_WHY_NOT_CODES["military_strength"])
    if status in {"destroyed", "offstage"}:
        reasons.append(JISI_LUBIAN_WHY_NOT_CODES["main_destroyed"])
    elif status == "routed":
        reasons.append(JISI_LUBIAN_WHY_NOT_CODES["main_routed"])
    elif status != "active":
        reasons.append(JISI_LUBIAN_WHY_NOT_CODES["main_not_active"])
    if not passed_by_path.get("army.houjin_main.manpower", False):
        reasons.append(JISI_LUBIAN_WHY_NOT_CODES["manpower"])
    if not passed_by_path.get("army.houjin_main.supply", False):
        reasons.append(JISI_LUBIAN_WHY_NOT_CODES["supply"])
    if not passed_by_path.get("army.houjin_main.morale", False):
        reasons.append(JISI_LUBIAN_WHY_NOT_CODES["morale"])
    if not passed_by_path.get("army.houjin_main.mobility", False):
        reasons.append(JISI_LUBIAN_WHY_NOT_CODES["mobility"])
    if not passed_by_path.get("flag.jisi_lubian", False):
        reasons.append(JISI_LUBIAN_WHY_NOT_CODES["already_occurred"])

    available = not availability_reasons
    eligible = available and all(
        bool(row["passed"]) for row in rows if row["group"] == "all"
    )
    return {
        "rule_id": rule.id,
        "available": available,
        "eligible": eligible,
        "reason_codes": list(dict.fromkeys(reasons)),
        "predicate_results": rows,
    }


def _taiwan_expedition_diagnostic(
    world: Mapping[str, Any],
    rule: EventRule,
) -> dict[str, Any]:
    from ming_world_engine.rules.whatif_events import taiwan_expedition_readiness

    readiness = taiwan_expedition_readiness(world)
    availability_reasons = _availability_reason_codes(world, rule)
    reasons = [*readiness["reason_codes"], *availability_reasons]
    available = not availability_reasons
    return {
        "rule_id": rule.id,
        "available": available,
        "eligible": available and bool(readiness["ready"]),
        "reason_codes": list(dict.fromkeys(reasons)),
        "predicate_results": list(readiness["predicate_results"]),
    }


def evaluate_event_rule(world: Any, rule: EventRule) -> bool:
    """Return whether a rule's predicate tree passes."""

    return evaluate_predicate_tree(world, rule.gate)


def _apply_event_rule_mutating(
    world: dict[str, Any],
    rule: EventRule,
) -> EventLogEntry:
    """Apply one already-transaction-owned event rule."""

    month = int(world.get("month", 0))
    for effect in rule.effects:
        apply_event_effect(world, effect)

    event_flags = world.setdefault("event_flags", {})
    event_flags[rule.id] = {"fired_month": month}

    year, period = month_index_to_year_month(month)
    entry = EventLogEntry(
        event_id=rule.id,
        title=rule.title,
        kind=rule.kind,
        month=month,
        year=year,
        period=period,
        visible=rule.visible,
        summary=rule.summary,
    )
    world.setdefault("event_log", []).append(entry)
    return entry


def apply_event_rule(world: dict[str, Any], rule: EventRule) -> EventLogEntry:
    """Apply effects, history and logging atomically for relevant Jisi facts."""

    jisi_launch = rule.id == "jisi_lubian" and any(
        isinstance(effect, LaunchCampaignEffect)
        and effect.campaign_id == "jisi_lubian"
        for effect in rule.effects
    )
    if not jisi_launch:
        return _apply_event_rule_mutating(world, rule)

    from ming_world_engine.delegation.committed_contacts import (
        committed_contact_candidate,
        committed_contact_production_enabled,
        is_committed_contact_candidate,
    )
    from ming_world_engine.delegation.reducer import (
        capital_relief_lifecycle_pending,
    )

    transaction_required = (
        committed_contact_production_enabled(world)
        or capital_relief_lifecycle_pending(world)
    )
    if not transaction_required or is_committed_contact_candidate(world):
        return _apply_event_rule_mutating(world, rule)

    candidate = deepcopy(world)
    with committed_contact_candidate(candidate):
        entry = _apply_event_rule_mutating(candidate, rule)
    world.clear()
    world.update(candidate)
    return entry


def apply_event_effect(world: dict[str, Any], effect: EventEffect) -> None:
    """Apply one deterministic event effect to a world dict."""

    if isinstance(effect, LaunchCampaignEffect):
        from ming_world_engine.tactical.campaign import apply_launch_campaign_effect

        apply_launch_campaign_effect(world, effect)
        return
    if isinstance(effect, SetFlagEffect):
        world.setdefault("flags", {})[effect.key] = effect.value
        return
    if isinstance(effect, ModifyRegionEffect):
        region = _region(world, effect.region_id)
        region.update(effect.fields)
        _apply_deltas(region, effect.deltas)
        return
    if isinstance(effect, ModifyCharacterEffect):
        character = _item(world, "characters", effect.character_id)
        character.update(effect.fields)
        return
    if isinstance(effect, ModifyPowerEffect):
        power = _item(world, "powers", effect.power_id)
        _apply_deltas(power, effect.deltas)
        return
    if isinstance(effect, ModifyLiaoEffect):
        liao = _root_dict(world, "liao")
        _apply_deltas(liao, effect.deltas)
        for field in ("pressure", "morale", "loyalty"):
            if field in effect.deltas:
                liao[field] = clamp(liao[field])
        return
    if isinstance(effect, ModifyConsensusEffect):
        _apply_deltas(_root_dict(world, "consensus"), effect.deltas)
        return
    if isinstance(effect, ModifyWorldEffect):
        treasury_before = float(world.get("treasury", 0.0))
        _apply_deltas(world, effect.deltas)
        if "treasury" in effect.deltas:
            world["treasury"] = max(0.0, float(world.get("treasury", 0.0)))
            if effect.fiscal_channel:
                _record_treasury_flow(
                    world,
                    account="ming",
                    channel=effect.fiscal_channel,
                    delta=float(world["treasury"]) - treasury_before,
                    source_kind=effect.fiscal_source_kind or "event",
                    source_id=effect.fiscal_source_id or effect.fiscal_channel,
                    campaign_id=effect.fiscal_campaign_id,
                    day=effect.fiscal_day,
                    choice=effect.fiscal_choice,
                    ledger_key=effect.fiscal_ledger_key,
                )
        return
    if isinstance(effect, AssignOfficialEffect):
        _assign_official(world, effect)
        return
    if isinstance(effect, AppointTheaterCommanderEffect):
        from ming_world_engine.rules.personnel import appoint_theater_commander

        appoint_theater_commander(world, effect.character_id, effect.theater_id)
        return
    if isinstance(effect, RemoveOfficialEffect):
        _remove_official(world, effect.character_id)
        return
    if isinstance(effect, ReleasePersonSeatEffect):
        from ming_world_engine.rules.personnel import release_person_seat

        release_person_seat(world, effect.character_id)
        return
    if isinstance(effect, ModifyArmyEffect):
        army = _item(world, "armies", effect.army_id)
        army.update(effect.fields)
        _apply_deltas(army, effect.deltas)
        return
    if isinstance(effect, AppendTradeRouteEffect):
        routes = world.setdefault("trade_routes", [])
        if not any(isinstance(r, dict) and r.get("id") == effect.route.get("id") for r in routes):
            routes.append(dict(effect.route))
        return
    if isinstance(effect, UnlockTechEffect):
        from ming_world_engine.rules.tech import unlock_tech

        unlock_tech(world, effect.tech_id)
        return
    if isinstance(effect, GrantUnitUpgradeEffect):
        from ming_world_engine.domain.action_specs import UNIT_UPGRADES

        spec = UNIT_UPGRADES.get(effect.upgrade_name, {})
        tier = world.setdefault("unit_tier", {}).setdefault(effect.power_id, {})
        for boost in spec.get("boosts", ()):
            tier[boost] = 1
        return
    raise TypeError(f"Unsupported event effect: {effect!r}")


def _evaluate_predicate_ref(world: Any, ref: PredicateRef) -> bool:
    return evaluate_gate(world, {ref.path: ref.expr})


def _region(world: dict[str, Any], region_id: str) -> dict[str, Any]:
    region_key = canonical_region_id(region_id)
    bucket_name = "regions" if "regions" in world else "provinces"
    return _item(world, bucket_name, region_key)


def _item(world: dict[str, Any], bucket_name: str, item_id: str) -> dict[str, Any]:
    try:
        bucket = world[bucket_name]
    except KeyError as exc:
        raise KeyError(f"Missing world bucket: {bucket_name}") from exc
    try:
        item = bucket[item_id]
    except KeyError as exc:
        raise KeyError(f"Missing {bucket_name} item: {item_id}") from exc
    if not isinstance(item, dict):
        raise TypeError(f"{bucket_name}.{item_id} must be a dict for event effects")
    return item


def _root_dict(world: dict[str, Any], root_name: str) -> dict[str, Any]:
    try:
        root = world[root_name]
    except KeyError as exc:
        raise KeyError(f"Missing world root: {root_name}") from exc
    if not isinstance(root, dict):
        raise TypeError(f"{root_name} must be a dict for event effects")
    return root


def _assign_official(world: dict[str, Any], effect: AssignOfficialEffect) -> None:
    character = _item(world, "characters", effect.character_id)
    province = canonical_region_id(effect.province_id)
    officials = world.setdefault("officials", {})
    key = _official_key_for_character(officials, effect.character_id, character)
    officials[key] = {
        "character_id": effect.character_id,
        "province": province,
        "loyalty": float(character.get("loyalty", 50.0)),
        "role": effect.role,
    }


def _remove_official(world: dict[str, Any], character_id: str) -> None:
    officials = world.setdefault("officials", {})
    for name, official in list(officials.items()):
        if isinstance(official, dict) and official.get("character_id") == character_id:
            del officials[name]


def _official_key_for_character(
    officials: dict[str, Any],
    character_id: str,
    character: dict[str, Any],
) -> str:
    for name, official in officials.items():
        if isinstance(official, dict) and official.get("character_id") == character_id:
            return name
    return str(character.get("name", character_id))


def _apply_deltas(target: dict[str, Any], deltas: dict[str, float]) -> None:
    for field, delta in deltas.items():
        target[field] = float(target.get(field, 0.0)) + delta
