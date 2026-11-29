"""Deterministic validation for advisor proposal drafts."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ming_world_engine.domain import are_hostile_camps
from ming_world_engine.domain.regions import canonical_region_id
from ming_world_engine.rules.army_actions import find_army_id
from ming_world_engine.rules.presence import camp_id_for_power
from ming_world_engine.rules.region_control import is_ming_action_allowed

from .proposal_prompts import ALLOWED_PROPOSAL_KINDS
from .proposals import EdictProposal, ProposalAction

MAX_PROPOSAL_AMOUNT = 200

PROVINCE_AMOUNT_KINDS = frozenset({"加税", "增饷", "赈济", "剿匪", "封锁", "整顿财税", "招抚", "清丈", "核优免"})
PROVINCE_NO_AMOUNT_KINDS = frozenset({"裁驿", "核账"})
RECRUIT_KINDS = frozenset({"募兵"})
ARMY_AMOUNT_KINDS = frozenset({"练兵", "配械", "补给"})
MOVE_KINDS = frozenset({"进军"})
ATTACK_KINDS = frozenset({"攻击"})
# National levers with an amount but no province/army target (拨饷 督师 = dushi budget).
NATIONAL_AMOUNT_KINDS = frozenset({"拨饷"})
# National lever with an amount but no target word at all (裁宗禄 <额>, unlike 拨饷 督师 <额>).
NATIONAL_NO_TARGET_AMOUNT_KINDS = frozenset({"裁宗禄"})
_DUSHI_TARGET = "督师"
ALLOWED_ACTION_KINDS = frozenset(ALLOWED_PROPOSAL_KINDS)


@dataclass(frozen=True)
class ProposalValidation:
    ok: bool
    errors: list[str]
    warnings: list[str]
    action_strings: list[str]


def _clean(value: str | None) -> str:
    return (value or "").strip()


def _valid_provinces() -> set[str]:
    from ming_sketch import VALID_PROVINCES

    return VALID_PROVINCES


def _canonical_ming_province(value: str | None) -> str:
    province = canonical_region_id(_clean(value))
    if not province:
        raise ValueError("缺少省份/地区")
    if province not in _valid_provinces():
        raise ValueError(f"未知或非大明行政区：{province}")
    return province


def _canonical_region(world: dict[str, Any], value: str | None) -> str:
    region_id = canonical_region_id(_clean(value))
    if not region_id:
        raise ValueError("缺少地区")
    if region_id not in world.get("regions", {}):
        raise ValueError(f"未知地区：{region_id}")
    return region_id


def _army(world: dict[str, Any], name_or_id: str | None) -> tuple[str, dict[str, Any]]:
    name = _clean(name_or_id)
    if not name:
        raise ValueError("缺少军队")
    army_id = find_army_id(world, name)
    army = world["armies"][army_id]
    if not isinstance(army, dict):
        raise ValueError(f"军队数据异常：{name}")
    return army_id, army


def _try_army(world: dict[str, Any], name_or_id: str | None) -> tuple[str, dict[str, Any]] | None:
    try:
        return _army(world, name_or_id)
    except ValueError:
        return None


def _army_camp(world: dict[str, Any], army: dict[str, Any]) -> str:
    return camp_id_for_power(world, army.get("power_id"))


def _require_ming_actor(world: dict[str, Any], army: dict[str, Any]) -> None:
    if _army_camp(world, army) != "ming_camp":
        raise ValueError(f"{army.get('name', army.get('id', 'unknown'))}不是大明阵营军队")


def _active_ming_armies_in_region(world: dict[str, Any], region_id: str) -> list[tuple[str, dict[str, Any]]]:
    rows: list[tuple[str, dict[str, Any]]] = []
    for army_id, army in world.get("armies", {}).items():
        if not isinstance(army, dict):
            continue
        if army.get("location") != region_id or army.get("status") != "active":
            continue
        if _army_camp(world, army) == "ming_camp":
            rows.append((army_id, army))
    return rows


def _resolve_army_amount_actor(world: dict[str, Any], action: ProposalAction) -> tuple[str, dict[str, Any]]:
    """Resolve train/equip/resupply targets without treating offices as armies."""

    actor = _clean(action.actor)
    if actor:
        resolved = _try_army(world, actor)
        if resolved is not None:
            return resolved

    target = _clean(action.target)
    if target:
        resolved = _try_army(world, target)
        if resolved is not None:
            return resolved

    province = _clean(action.province)
    if province:
        region_id = _canonical_region(world, province)
        candidates = _active_ming_armies_in_region(world, region_id)
        if len(candidates) == 1:
            return candidates[0]
        if len(candidates) > 1:
            names = "、".join(str(army.get("name", army_id)) for army_id, army in candidates)
            raise ValueError(f"{region_id}有多支明军，请明确 actor：{names}")

    if actor:
        raise ValueError(f"未知军队：{actor}")
    if target:
        raise ValueError(f"未知军队：{target}")
    raise ValueError(f"{action.kind} 缺少军队")


def _validate_amount(action: ProposalAction) -> list[str]:
    errors: list[str] = []
    if action.amount < 0:
        errors.append(f"{action.kind} 数额不能小于 0")
    if action.amount > MAX_PROPOSAL_AMOUNT:
        errors.append(f"{action.kind} 数额超过 proposal 上限 {MAX_PROPOSAL_AMOUNT}")
    return errors


def proposal_action_to_command(action: ProposalAction, world: dict[str, Any] | None = None) -> str:
    """Convert one proposal action to an existing player command string."""

    kind = action.kind.strip()
    if kind in PROVINCE_AMOUNT_KINDS:
        province = _canonical_ming_province(action.province)
        return f"{kind} {province} {action.amount}"
    if kind in PROVINCE_NO_AMOUNT_KINDS:
        province = _canonical_ming_province(action.province)
        return f"{kind} {province}"
    if kind in RECRUIT_KINDS:
        province = _canonical_ming_province(action.province)
        return f"{kind} {province} {action.amount}"
    if kind in ARMY_AMOUNT_KINDS:
        if world is None:
            actor = _clean(action.actor)
            if not actor:
                raise ValueError(f"{kind} 缺少军队")
        else:
            _, army = _resolve_army_amount_actor(world, action)
            actor = str(army.get("name") or army.get("id", "")).strip()
        return f"{kind} {actor} {action.amount}"
    if kind in MOVE_KINDS:
        if world is None:
            raise ValueError("进军需要 world 才能规范地区")
        actor = _clean(action.actor)
        if not actor:
            raise ValueError("进军缺少军队")
        province = _canonical_region(world, action.province)
        return f"{kind} {actor} {province}"
    if kind in ATTACK_KINDS:
        actor = _clean(action.actor)
        target = _clean(action.target)
        if not actor or not target:
            raise ValueError("攻击缺少我军或敌军")
        return f"{kind} {actor} {target}"
    if kind in NATIONAL_AMOUNT_KINDS:
        return f"{kind} {_DUSHI_TARGET} {action.amount}"
    if kind in NATIONAL_NO_TARGET_AMOUNT_KINDS:
        return f"{kind} {action.amount}"
    raise ValueError(f"不允许的 action kind：{kind}")


def _validate_civil_reach(world: dict[str, Any], action_kind: str, province: str) -> list[str]:
    allowed, reason = is_ming_action_allowed(world, province, action_kind)
    if allowed:
        return []
    return [f"{province}{action_kind}不可达：{reason}"]


def _validate_military_action(world: dict[str, Any], action: ProposalAction) -> list[str]:
    errors: list[str] = []
    kind = action.kind.strip()
    try:
        if kind == "募兵":
            province = _canonical_ming_province(action.province)
            allowed, reason = is_ming_action_allowed(world, province, "募兵")
            if not allowed:
                errors.append(f"{province}募兵不可达：{reason}")
            return errors

        if kind in ARMY_AMOUNT_KINDS:
            _, army = _resolve_army_amount_actor(world, action)
            _require_ming_actor(world, army)
            if army.get("status") != "active":
                errors.append(f"{army.get('name', action.actor)}当前为{army.get('status')}，不能{kind}")
            return errors

        if kind == "进军":
            _, army = _army(world, action.actor)
            _require_ming_actor(world, army)
            if army.get("status") != "active":
                errors.append(f"{army.get('name', action.actor)}当前为{army.get('status')}，不能进军")
                return errors
            dest = _canonical_region(world, action.province)
            current = army.get("location")
            if current not in world.get("regions", {}):
                errors.append(f"{army.get('name', action.actor)}当前位置未知：{current}")
            elif dest != current and dest not in world["regions"][current].get("neighbors", ()):
                errors.append(f"{dest}非{current}的邻接地区，不能进军")
            return errors

        if kind == "攻击":
            _, attacker = _army(world, action.actor)
            _, defender = _army(world, action.target)
            _require_ming_actor(world, attacker)
            if attacker.get("status") != "active":
                errors.append(f"{attacker.get('name', action.actor)}当前为{attacker.get('status')}，不能攻击")
            if defender.get("status") not in {"active", "routed"}:
                errors.append(f"{defender.get('name', action.target)}当前为{defender.get('status')}，不能被攻击")
            if attacker.get("location") != defender.get("location"):
                errors.append("两军不在同一地区，不能攻击")
            attacker_camp = _army_camp(world, attacker)
            defender_camp = _army_camp(world, defender)
            if not are_hostile_camps(attacker_camp, defender_camp):
                errors.append("同阵营或非敌对阵营，不能攻击")
            return errors
    except ValueError as exc:
        errors.append(str(exc))
    return errors


def _cost_for_parsed_action(action) -> float:
    if action.kind in {"募兵", "练兵", "配械", "补给", "拨饷"}:
        return float(action.amount)
    if action.kind in {"进军", "攻击"}:
        return 0.0
    from ming_sketch import order_cost

    return order_cost(action.kind, action.amount)


def validate_proposal(world: dict[str, Any], proposal: EdictProposal) -> ProposalValidation:
    """Validate an advisor proposal without mutating ``world``."""

    from ming_sketch import parse_action, plan_orders

    errors: list[str] = []
    warnings: list[str] = []
    action_strings: list[str] = []
    parsed_actions = []

    for index, action in enumerate(proposal.actions, 1):
        kind = action.kind.strip()
        action_errors: list[str] = []
        if kind not in ALLOWED_ACTION_KINDS:
            errors.append(f"action {index}: 不允许的 action kind：{kind}")
            continue

        action_errors.extend(_validate_amount(action))

        if kind in PROVINCE_AMOUNT_KINDS | PROVINCE_NO_AMOUNT_KINDS:
            try:
                province = _canonical_ming_province(action.province)
                parsed_kind_for_reach = "军事封锁" if kind == "封锁" else kind
                action_errors.extend(_validate_civil_reach(world, parsed_kind_for_reach, province))
            except ValueError as exc:
                action_errors.append(str(exc))

        if kind in RECRUIT_KINDS | ARMY_AMOUNT_KINDS | MOVE_KINDS | ATTACK_KINDS:
            action_errors.extend(_validate_military_action(world, action))

        if action_errors:
            errors.extend(f"action {index}: {message}" for message in dict.fromkeys(action_errors))
            continue

        try:
            command = proposal_action_to_command(action, world)
        except ValueError as exc:
            errors.append(f"action {index}: {exc}")
            continue

        try:
            parsed = parse_action(command)
        except ValueError as exc:
            errors.append(f"action {index}: generated command not parseable: {exc}")
            continue
        action_strings.append(command)
        parsed_actions.append(parsed)

    if parsed_actions:
        try:
            plan_orders(parsed_actions)
        except ValueError as exc:
            errors.append(f"proposal plan invalid: {exc}")

        total_cost = sum(_cost_for_parsed_action(action) for action in parsed_actions)
        treasury = float(world.get("treasury", 0.0))
        if total_cost > treasury + 1e-9:
            warnings.append(f"proposal cost {round(total_cost)} exceeds current treasury {round(treasury)}")

    return ProposalValidation(
        ok=not errors,
        errors=errors,
        warnings=warnings,
        action_strings=action_strings,
    )


__all__ = [
    "ALLOWED_ACTION_KINDS",
    "ARMY_AMOUNT_KINDS",
    "ATTACK_KINDS",
    "MAX_PROPOSAL_AMOUNT",
    "MOVE_KINDS",
    "NATIONAL_AMOUNT_KINDS",
    "NATIONAL_NO_TARGET_AMOUNT_KINDS",
    "PROVINCE_AMOUNT_KINDS",
    "PROVINCE_NO_AMOUNT_KINDS",
    "RECRUIT_KINDS",
    "ProposalValidation",
    "proposal_action_to_command",
    "validate_proposal",
]
