"""刀9 督师预算:辽饷还魂(辽东督师 = 代理/藩镇预算)。

背景:旧辽饷被 `liao_cost_enabled=False` 归零,因为它和军队层双重计费、且随
HOUJIN_IMPULSES 计时器无限涨、与玩家支出脱钩。后果:空过 baseline 从"治24月见底"
翻成 solvent/偏易——辽饷本是核心财政张力,一拔掉确定性游戏就偏易。

刀9 把它重建为**督师预算管道**,一条线、单次扣费:

    国库 → 督师预算(due,随边军规模)→ 边军(supply 顶 + arrears 升降)→ liao bridge → standoff/哗变

- **due** 随边军兵力动态算(养的兵越多饷越贵)。
- 国库**自动付** due(行政+宗禄之后),付不起 → 国库见底 + 欠饷累积(= 崇祯欠饷,
  恢复"空过缓慢拖垮"的张力)。**钱只从国库扣这一次**(进边军 supply 是非 treasury 效果,
  不二次扣),根治旧辽饷双重计费。
- **督师 competence 定效率**:能臣同样的钱办更多补给;空缺 = 无人代花 → 效率惩罚
  (= "派谁督师"有确定性后果,吃刀7 seats)。
- 足饷 → 边军 supply 顶上、arrears 偿还 → bridge 派生军心回升;欠饷 → 边军 arrears 累积
  → bridge 派生压力/哗变(复用既有 standoff 饿溃机制,不另造)。
- 玩家 `拨饷 督师 <额>`:额外投入,先偿欠饷再加补给(单次扣费)。

预埋据点缝(刀14):due 与补给现按"边军整体"算;刀14 把边军补给落到据点存粮时,
这里的"喂边军 supply"换成"喂据点囤粮",管道语义不变。
"""

from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Any

from ming_world_engine.rules.liao_bridge import FRONTIER_ARMY_IDS, LIAO_REGION_ID
from ming_world_engine.rules.personnel import capable_agent, governance_multiplier, seat_holder

DUSHI_OFFICE_ID = "蓟辽督师"
LIAO_PAYROLL_RECOVERY_ARREARS = 5.0

# ── 糙值(待 sweep 校准) ──────────────────────────────────────
DUSHI_BASE_DUE = 25.0          # 督师预算基数(边军再小也要的底饷)
DUSHI_DUE_PER_MANPOWER = 0.9   # 每点边军兵力的月饷 → due 随养兵规模涨
DUSHI_EFF_BASE = 0.70          # 在任督师效率基线
DUSHI_EFF_COMPETENCE = 0.30    # ×军务 competence 的效率加成
DUSHI_VACANT_EFFICIENCY = 0.55 # 空缺:无人代花,钱办的事少
DUSHI_SUPPLY_TOPUP = 9.0       # 足饷时每边军 supply 顶上限(×funding×efficiency)
DUSHI_ARREARS_REPAY = 6.0      # 足饷时每边军 arrears 偿还(×funding×efficiency)

_EPSILON = 1e-9
_MILLS = 1000


@dataclass(frozen=True, slots=True)
class ArmySettlementProjection:
    """One deterministic receiver projection carried by a pure settlement plan."""

    army_id: str
    supply_before: float
    supply_after: float
    arrears_before: float
    arrears_after: float


@dataclass(frozen=True, slots=True)
class FrontierSettlementOutcome:
    """Typed, pure result for one central/frontier debt settlement.

    ``army_projections`` is deliberately internal to the rules layer.  Public callers
    consume :meth:`public`, which exposes only aggregate accounts and no army ids.
    """

    applicable: bool
    reason: str
    requested: float
    actual_debit: float
    refund: float
    efficiency: float
    claim_before: float | None
    claim_after: float | None
    army_arrears_before: float | None
    army_arrears_after: float | None
    claim_repaid: float
    army_arrears_relieved: float
    supply_added: float
    non_claim_spend: float
    efficiency_loss: float
    shortfall_added: float = 0.0
    army_projections: tuple[ArmySettlementProjection, ...] = ()

    def public(self) -> dict[str, bool | str | float | None]:
        """Sanitized forecast mapping: aggregate accounts only, never raw army ids."""

        return {
            "applicable": self.applicable,
            "reason": self.reason,
            "requested": self.requested,
            "actual_debit": self.actual_debit,
            "refund": self.refund,
            "efficiency": self.efficiency,
            "claim_before": self.claim_before,
            "claim_after": self.claim_after,
            "army_arrears_before": self.army_arrears_before,
            "army_arrears_after": self.army_arrears_after,
            "claim_repaid": self.claim_repaid,
            "army_arrears_relieved": self.army_arrears_relieved,
            "supply_added": self.supply_added,
            "non_claim_spend": self.non_claim_spend,
            "efficiency_loss": self.efficiency_loss,
        }


def _finite_nonnegative(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    if not math.isfinite(number) or number < 0.0:
        return None
    return number


def _round3(value: float) -> float:
    return round(max(0.0, float(value)), 3)


def _round6(value: float) -> float:
    return round(max(0.0, float(value)), 6)


def _active_frontier_army_items(world: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    armies = world.get("armies", {})
    if not isinstance(armies, dict):
        return []
    out: list[tuple[str, dict[str, Any]]] = []
    for army_id in FRONTIER_ARMY_IDS:
        army = armies.get(army_id)
        if isinstance(army, dict) and army.get("status") not in {"offstage", "destroyed"}:
            out.append((army_id, army))
    return out


def liaodong_debt_accounts(world: dict[str, Any]) -> dict[str, dict[str, float | int | None]]:
    """Return the two sanctioned Liao debt views without false-zero coercion.

    Central claim fields are validated independently.  Frontier arrears is ``None``
    when the armies container or any active recipient's arrears is missing, malformed,
    or non-finite.  The projection intentionally exposes no raw army identifier.
    """

    fixed_claims = world.get("fixed_claims")
    claim = fixed_claims.get("dushi_liaodong") if isinstance(fixed_claims, dict) else None
    if isinstance(claim, dict):
        due = _finite_nonnegative(claim["due"]) if "due" in claim else None
        paid = _finite_nonnegative(claim["paid"]) if "paid" in claim else None
        arrears = _finite_nonnegative(claim["arrears"]) if "arrears" in claim else None
    else:
        due = paid = arrears = None

    armies_container = world.get("armies")
    items = _active_frontier_army_items(world)
    frontier_arrears: float | None = 0.0 if isinstance(armies_container, dict) else None
    if frontier_arrears is not None:
        # The two canonical anchors are part of the account definition.  A missing
        # or malformed anchor is unknown world truth, not evidence of zero debt.
        for army_id in FRONTIER_ARMY_IDS:
            army = armies_container.get(army_id)
            if not isinstance(army, dict) or not isinstance(army.get("status"), str):
                frontier_arrears = None
                break
            if army.get("status") in {"offstage", "destroyed"}:
                continue
            value = _finite_nonnegative(army["arrears"]) if "arrears" in army else None
            if value is None:
                frontier_arrears = None
                break
            frontier_arrears += value
        if frontier_arrears is not None:
            frontier_arrears = _round3(frontier_arrears)

    return {
        "central_dushi": {"due": due, "paid": paid, "arrears": arrears},
        "frontier_army": {"arrears": frontier_arrears, "active_recipients": len(items)},
    }


def _active_account_state(
    world: dict[str, Any],
) -> tuple[float, list[dict[str, float | str]]] | None:
    accounts = liaodong_debt_accounts(world)
    claim_arrears = accounts["central_dushi"]["arrears"]
    frontier_arrears = accounts["frontier_army"]["arrears"]
    if not isinstance(claim_arrears, float) or not isinstance(frontier_arrears, float):
        return None
    states: list[dict[str, float | str]] = []
    for army_id, army in _active_frontier_army_items(world):
        supply = _finite_nonnegative(army["supply"]) if "supply" in army else None
        arrears = _finite_nonnegative(army["arrears"]) if "arrears" in army else None
        if supply is None or supply > 100.0 or arrears is None:
            return None
        states.append(
            {
                "army_id": army_id,
                "supply_before": supply,
                "supply": supply,
                "arrears_before": arrears,
                "arrears": arrears,
            }
        )
    return claim_arrears, states


def _account_totals(states: list[dict[str, float | str]]) -> tuple[float, float]:
    return (
        _round3(sum(float(state["arrears_before"]) for state in states)),
        _round3(sum(float(state["arrears"]) for state in states)),
    )


def _mill_capacity(value: float) -> int:
    return max(0, int(math.floor(max(0.0, value) * _MILLS + 1e-7)))


def _allocate_mills(capacities: list[float], target: float) -> list[int]:
    """Even deterministic allocation in persisted (0.001) units, never over target."""

    caps = [_mill_capacity(value) for value in capacities]
    allocations = [0 for _ in caps]
    remaining = min(_mill_capacity(target), sum(caps))
    while remaining > 0:
        active = [index for index, cap in enumerate(caps) if allocations[index] < cap]
        if not active:
            break
        base, extra = divmod(remaining, len(active))
        progressed = 0
        for position, index in enumerate(active):
            wanted = base + (1 if position < extra else 0)
            if wanted <= 0:
                continue
            given = min(caps[index] - allocations[index], wanted)
            allocations[index] += given
            remaining -= given
            progressed += given
        if progressed <= 0:
            break
    return allocations


def _reduce_arrears(
    states: list[dict[str, float | str]], target: float, *, army_ids: frozenset[str] | None = None
) -> float:
    selected = [
        state for state in states if army_ids is None or str(state["army_id"]) in army_ids
    ]
    allocations = _allocate_mills([float(state["arrears"]) for state in selected], target)
    for state, mills in zip(selected, allocations, strict=True):
        state["arrears"] = _round3(float(state["arrears"]) - mills / _MILLS)
    return _round3(sum(allocations) / _MILLS)


def _apply_supply_and_arrears_effect(
    states: list[dict[str, float | str]], target: float
) -> float:
    capacities = [
        max(float(state["arrears"]), 100.0 - float(state["supply"])) for state in states
    ]
    allocations = _allocate_mills(capacities, target)
    for state, mills in zip(states, allocations, strict=True):
        effect = mills / _MILLS
        state["supply"] = _round3(min(100.0, float(state["supply"]) + effect))
        state["arrears"] = _round3(max(0.0, float(state["arrears"]) - effect))
    return _round3(sum(allocations) / _MILLS)


def _add_supply(states: list[dict[str, float | str]], target: float) -> float:
    """Deliver claim money to real supply capacity without touching arrears twice."""

    allocations = _allocate_mills(
        [max(0.0, 100.0 - float(state["supply"])) for state in states], target
    )
    for state, mills in zip(states, allocations, strict=True):
        state["supply"] = _round3(min(100.0, float(state["supply"]) + mills / _MILLS))
    return _round3(sum(allocations) / _MILLS)


def _projections(states: list[dict[str, float | str]]) -> tuple[ArmySettlementProjection, ...]:
    return tuple(
        ArmySettlementProjection(
            army_id=str(state["army_id"]),
            supply_before=_round3(float(state["supply_before"])),
            supply_after=_round3(float(state["supply"])),
            arrears_before=_round3(float(state["arrears_before"])),
            arrears_after=_round3(float(state["arrears"])),
        )
        for state in states
    )


def _invalid_outcome(
    world: dict[str, Any], requested: float, efficiency: float, reason: str
) -> FrontierSettlementOutcome:
    accounts = liaodong_debt_accounts(world)
    claim = accounts["central_dushi"]["arrears"]
    army = accounts["frontier_army"]["arrears"]
    requested = _round6(requested)
    return FrontierSettlementOutcome(
        applicable=False,
        reason=reason,
        requested=requested,
        actual_debit=0.0,
        refund=requested,
        efficiency=_round6(efficiency),
        claim_before=claim if isinstance(claim, float) else None,
        claim_after=claim if isinstance(claim, float) else None,
        army_arrears_before=army if isinstance(army, float) else None,
        army_arrears_after=army if isinstance(army, float) else None,
        claim_repaid=0.0,
        army_arrears_relieved=0.0,
        supply_added=0.0,
        non_claim_spend=0.0,
        efficiency_loss=0.0,
    )


def _finish_outcome(
    *,
    requested: float,
    actual_debit: float,
    efficiency: float,
    claim_before: float,
    claim_after: float,
    states: list[dict[str, float | str]],
    shortfall_added: float = 0.0,
    central_shortfall_added: float | None = None,
    efficiency_loss: float = 0.0,
    force_applicable: bool = False,
) -> FrontierSettlementOutcome:
    army_before, army_after = _account_totals(states)
    actual_debit = min(_round6(requested), _round6(actual_debit))
    refund = _round6(_round6(requested) - actual_debit)
    applicable = force_applicable or actual_debit > _EPSILON
    if not applicable:
        reason = "no_receivable_capacity"
    elif refund > _EPSILON:
        reason = "partial_refund"
    else:
        reason = "ok"
    claim_shortfall = (
        shortfall_added if central_shortfall_added is None else central_shortfall_added
    )
    claim_repaid = _round6(max(0.0, claim_before - claim_after + claim_shortfall))
    return FrontierSettlementOutcome(
        applicable=applicable,
        reason=reason,
        requested=_round6(requested),
        actual_debit=actual_debit,
        refund=refund,
        efficiency=_round6(efficiency),
        claim_before=_round6(claim_before),
        claim_after=_round6(claim_after),
        army_arrears_before=army_before,
        army_arrears_after=army_after,
        claim_repaid=claim_repaid,
        army_arrears_relieved=_round3(max(0.0, army_before - army_after + shortfall_added)),
        supply_added=_round3(
            sum(max(0.0, float(state["supply"]) - float(state["supply_before"])) for state in states)
        ),
        non_claim_spend=_round6(max(0.0, actual_debit - claim_repaid)),
        efficiency_loss=_round6(efficiency_loss),
        shortfall_added=_round3(shortfall_added),
        army_projections=_projections(states),
    )


def _active_frontier_armies(world: dict[str, Any]) -> list[dict[str, Any]]:
    armies = world.get("armies", {})
    out: list[dict[str, Any]] = []
    for army_id in FRONTIER_ARMY_IDS:
        army = armies.get(army_id)
        if isinstance(army, dict) and army.get("status") not in {"offstage", "destroyed"}:
            out.append(army)
    return out


def dushi_efficiency(world: dict[str, Any]) -> float:
    """督师 competence/空缺 → 预算效率。空缺最差,能臣最高。"""
    holder = seat_holder(world, DUSHI_OFFICE_ID)
    if not holder:
        return DUSHI_VACANT_EFFICIENCY
    character = world.get("characters", {}).get(holder, {})
    competence = character.get("competence", {}) if isinstance(character, dict) else {}
    military = float(competence.get("military", 0.0)) if isinstance(competence, dict) else 0.0
    return DUSHI_EFF_BASE + DUSHI_EFF_COMPETENCE * max(0.0, min(1.0, military))


def dushi_due(world: dict[str, Any]) -> float:
    """月度督师饷需 = 基数 + 边军兵力分量(养兵越多越贵)。"""
    manpower = sum(max(0.0, float(a.get("manpower", 0.0))) for a in _active_frontier_armies(world))
    return DUSHI_BASE_DUE + DUSHI_DUE_PER_MANPOWER * manpower


def plan_dushi_extra(world: dict[str, Any], amount: float) -> FrontierSettlementOutcome:
    """Pure plan for ``拨饷 督师`` with one reconciled liability line.

    Claim repayment first relieves every overlapping operational arrear one-for-one.
    A claim-only remainder can then be received only to the extent that the
    unchanged Dushi efficiency produces real receiver supply.  Once the central
    claim is clear, the remaining request follows that same historical efficiency
    into army arrears and supply.  Any amount without a receiver is refunded instead
    of disappearing.
    """

    if isinstance(amount, bool) or not isinstance(amount, (int, float)) or not math.isfinite(float(amount)):
        return _invalid_outcome(world, 0.0, dushi_efficiency(world), "invalid_amount")
    requested = float(amount)
    efficiency = dushi_efficiency(world)
    if not math.isfinite(efficiency) or not 0.0 < efficiency <= 1.0:
        return _invalid_outcome(world, max(0.0, requested), 0.0, "invalid_efficiency")
    if requested <= 0.0:
        return _invalid_outcome(world, max(0.0, requested), efficiency, "invalid_amount")
    treasury = _finite_nonnegative(world.get("treasury"))
    if treasury is None:
        return _invalid_outcome(world, requested, efficiency, "invalid_treasury")
    if requested > treasury + _EPSILON:
        return _invalid_outcome(world, requested, efficiency, "insufficient_treasury")

    account_state = _active_account_state(world)
    if account_state is None:
        return _invalid_outcome(world, requested, efficiency, "invalid_account_state")
    claim_before, states = account_state
    if not states:
        return _invalid_outcome(world, requested, efficiency, "no_active_recipient")

    army_before, _ = _account_totals(states)
    linked_target = min(requested, claim_before, army_before)
    linked_relief = _reduce_arrears(states, linked_target)
    claim_after = _round3(claim_before - linked_relief)
    actual_debit = linked_relief
    efficiency_loss = 0.0

    # Claim-only cash clears the central claim one-for-one, as on the historical
    # path, but only when the unchanged Dushi efficiency produces a real receiver
    # delivery.  Capacity that cannot receive supply leaves both cash and claim in
    # place; it is a refund, not a paper-only settlement.
    remaining = max(0.0, requested - actual_debit)
    if claim_after > _EPSILON and remaining > _EPSILON:
        claim_payment_limit = min(remaining, claim_after)
        realized_supply = _add_supply(states, claim_payment_limit * efficiency)
        receivable_claim_cash = min(
            claim_payment_limit,
            _round6(realized_supply / efficiency),
        )
        claim_after = _round6(claim_after - receivable_claim_cash)
        actual_debit += receivable_claim_cash
        efficiency_loss += max(0.0, receivable_claim_cash - realized_supply)

    # A surplus is real only after the accounting claim has been settled.  Its
    # useful effect can hit supply and arrears together, exactly as the old path did.
    remaining = max(0.0, requested - actual_debit)
    if claim_after <= _EPSILON and remaining > _EPSILON and efficiency > _EPSILON:
        effect_used = _apply_supply_and_arrears_effect(states, remaining * efficiency)
        surplus_debit = effect_used / efficiency
        actual_debit += surplus_debit
        efficiency_loss += max(0.0, surplus_debit - effect_used)

    return _finish_outcome(
        requested=requested,
        actual_debit=actual_debit,
        efficiency=efficiency,
        claim_before=claim_before,
        claim_after=claim_after,
        states=states,
        efficiency_loss=efficiency_loss,
    )


def preview_dushi_extra(world: dict[str, Any], amount: float) -> dict[str, bool | str | float | None]:
    """Sanctioned, aggregate-only forecast for ``拨饷 督师``."""

    return plan_dushi_extra(world, amount).public()


def _frontier_pay_efficiency(
    world: dict[str, Any], region: str, factor: float
) -> float | None:
    if isinstance(factor, bool) or not isinstance(factor, (int, float)):
        return None
    factor = float(factor)
    if not math.isfinite(factor) or factor <= 0.0:
        return None
    provinces = world.get("provinces")
    if not isinstance(provinces, dict) or region not in provinces:
        return None
    agent = capable_agent(world, region)
    gov = {"官": 1.15, "太监": 1.05, "吏": 0.90, "无": 0.70}[agent]
    seat_gov = governance_multiplier(world, region, "administration")
    if seat_gov is not None:
        gov = seat_gov
    efficiency = factor * gov
    return efficiency if math.isfinite(efficiency) and efficiency > 0.0 else None


def plan_frontier_pay(
    world: dict[str, Any], region: str, amount: float, factor: float
) -> FrontierSettlementOutcome:
    """Pure plan for province pay; Liao's 0.6 component reaches real army arrears."""

    efficiency = _frontier_pay_efficiency(world, region, factor)
    if efficiency is None:
        return _invalid_outcome(world, max(0.0, float(amount or 0.0)), 0.0, "invalid_region_or_factor")
    if isinstance(amount, bool) or not isinstance(amount, (int, float)) or not math.isfinite(float(amount)):
        return _invalid_outcome(world, 0.0, efficiency, "invalid_amount")
    requested = float(amount)
    if requested <= 0.0:
        return _invalid_outcome(world, max(0.0, requested), efficiency, "invalid_amount")
    treasury = _finite_nonnegative(world.get("treasury"))
    if treasury is None:
        return _invalid_outcome(world, requested, efficiency, "invalid_treasury")
    if requested > treasury + _EPSILON:
        return _invalid_outcome(world, requested, efficiency, "insufficient_treasury")
    account_state = _active_account_state(world)
    if account_state is None:
        return _invalid_outcome(world, requested, efficiency, "invalid_account_state")
    claim_before, states = account_state
    claim_after = claim_before
    if region == LIAO_REGION_ID:
        relief = _reduce_arrears(states, requested * efficiency * 0.6)
        claim_after = _round3(max(0.0, claim_before - relief))
    return _finish_outcome(
        requested=requested,
        actual_debit=requested,
        efficiency=efficiency,
        claim_before=claim_before,
        claim_after=claim_after,
        states=states,
        force_applicable=True,
    )


def preview_frontier_pay(
    world: dict[str, Any], region: str, amount: float, factor: float
) -> dict[str, bool | str | float | None]:
    """Sanctioned, aggregate-only forecast for the public province-pay action."""

    return plan_frontier_pay(world, region, amount, factor).public()


def plan_frontier_resupply(
    world: dict[str, Any], army_id: str, amount: float
) -> FrontierSettlementOutcome:
    """Pure frontier ``补给`` projection; only actual arrears relief clears overlap."""

    if isinstance(amount, bool) or not isinstance(amount, (int, float)) or not math.isfinite(float(amount)):
        return _invalid_outcome(world, 0.0, 1.0, "invalid_amount")
    requested = float(amount)
    if requested <= 0.0:
        return _invalid_outcome(world, max(0.0, requested), 1.0, "invalid_amount")
    account_state = _active_account_state(world)
    if account_state is None:
        return _invalid_outcome(world, requested, 1.0, "invalid_account_state")
    claim_before, states = account_state
    target = next((state for state in states if state["army_id"] == army_id), None)
    if target is None:
        return _invalid_outcome(world, requested, 1.0, "no_active_recipient")
    target["supply"] = _round3(min(100.0, float(target["supply"]) + requested * 0.35))
    relief = _reduce_arrears(states, requested * 0.1, army_ids=frozenset((army_id,)))
    claim_after = _round3(max(0.0, claim_before - relief))
    return _finish_outcome(
        requested=requested,
        actual_debit=requested,
        efficiency=1.0,
        claim_before=claim_before,
        claim_after=claim_after,
        states=states,
        force_applicable=True,
    )


def _plan_monthly_frontier(
    world: dict[str, Any], *, pay: float, funding_ratio: float, efficiency: float, shortfall: float
) -> FrontierSettlementOutcome:
    account_state = _active_account_state(world)
    if account_state is None:
        return _invalid_outcome(world, pay, efficiency, "invalid_account_state")
    claim_before, states = account_state
    for state in states:
        state["supply"] = _round3(
            min(
                100.0,
                float(state["supply"]) + DUSHI_SUPPLY_TOPUP * funding_ratio * efficiency,
            )
        )
        _reduce_arrears(
            states,
            DUSHI_ARREARS_REPAY * funding_ratio * efficiency,
            army_ids=frozenset((str(state["army_id"]),)),
        )

    shortfall = _round3(shortfall)
    shortfall_applied = 0.0
    if states and shortfall > 0.0:
        additions = _allocate_mills([shortfall for _ in states], shortfall)
        for state, mills in zip(states, additions, strict=True):
            state["arrears"] = _round3(float(state["arrears"]) + mills / _MILLS)
        shortfall_applied = _round3(sum(additions) / _MILLS)
    army_before, army_after = _account_totals(states)
    actual_relief = _round3(max(0.0, army_before - army_after + shortfall_applied))
    claim_after = _round3(max(0.0, claim_before - actual_relief) + shortfall)
    return _finish_outcome(
        requested=pay,
        actual_debit=pay,
        efficiency=efficiency,
        claim_before=claim_before,
        claim_after=claim_after,
        states=states,
        shortfall_added=shortfall_applied,
        central_shortfall_added=shortfall,
        force_applicable=True,
    )


def apply_frontier_settlement(
    world: dict[str, Any], outcome: FrontierSettlementOutcome
) -> None:
    """Apply an already planned settlement; treasury debit remains at its caller."""

    if outcome.claim_after is None:
        raise ValueError("invalid Liao debt settlement")
    claim = world.get("fixed_claims", {}).get("dushi_liaodong")
    armies = world.get("armies")
    if not isinstance(claim, dict) or not isinstance(armies, dict):
        raise ValueError("invalid Liao debt account")
    claim["arrears"] = outcome.claim_after
    for projection in outcome.army_projections:
        army = armies.get(projection.army_id)
        if not isinstance(army, dict):
            raise ValueError("frontier settlement recipient disappeared")
        army["supply"] = projection.supply_after
        army["arrears"] = projection.arrears_after


def _number(value: float | None) -> str:
    if value is None:
        return "unknown"
    return f"{value:.6f}".rstrip("0").rstrip(".") or "0"


def format_frontier_settlement(
    outcome: FrontierSettlementOutcome, *, purpose: str = "边军收款"
) -> str:
    """Stable authoritative receipt shared by both player payment paths."""

    use = (
        f"同步核销中央欠项{_number(outcome.claim_repaid)}、"
        f"实减边军积欠{_number(outcome.army_arrears_relieved)}、"
        f"增加边军补给{_number(outcome.supply_added)}"
    )
    return (
        f"申请金额={_number(outcome.requested)}；国库实际支出={_number(outcome.actual_debit)}；"
        f"中央督师预算欠项={_number(outcome.claim_before)}→{_number(outcome.claim_after)}；"
        f"边军实际积欠={_number(outcome.army_arrears_before)}→{_number(outcome.army_arrears_after)}；"
        f"执行效率={_number(outcome.efficiency * 100.0)}%；"
        f"效率损耗={_number(outcome.efficiency_loss)}；"
        f"非中央欠项用途={_number(outcome.non_claim_spend)}；"
        f"未支用返还={_number(outcome.refund)}；用途={purpose}；{use}"
    )


def run_dushi_budget(world: dict[str, Any]) -> dict[str, float]:
    """月度督师预算:国库自动付 due(单次扣费)→ 喂边军 → 欠饷累积。在 run_economy 内调,接 zonglu 之后。"""
    due = dushi_due(world)
    efficiency = dushi_efficiency(world)
    treasury = _finite_nonnegative(world.get("treasury"))
    if not math.isfinite(due) or due < 0.0:
        raise ValueError("invalid Dushi budget due")
    if not math.isfinite(efficiency) or not 0.0 < efficiency <= 1.0:
        raise ValueError("invalid Dushi budget efficiency")
    if treasury is None:
        raise ValueError("invalid Dushi budget treasury")

    claim = world.setdefault("fixed_claims", {}).setdefault(
        "dushi_liaodong", {"due": 0.0, "arrears": 0.0, "paid": 0.0, "political_sensitivity": 0.40}
    )
    pay = min(treasury, due)
    shortfall = max(0.0, due - pay)
    funding_ratio = (pay / due) if due > 1e-9 else 1.0

    outcome = _plan_monthly_frontier(
        world,
        pay=pay,
        funding_ratio=funding_ratio,
        efficiency=efficiency,
        shortfall=shortfall,
    )
    if not outcome.applicable:
        raise ValueError(f"invalid monthly Liao settlement: {outcome.reason}")
    if outcome.claim_after is None:
        raise AssertionError("applicable monthly Liao settlement has no central claim")
    apply_frontier_settlement(world, outcome)
    world["treasury"] = treasury - pay
    claim["due"] = round(due, 3)
    claim["paid"] = round(pay, 3)

    return {
        "due": round(due, 3),
        "paid": round(pay, 3),
        "shortfall": round(shortfall, 3),
        "arrears": outcome.claim_after,
        "efficiency": round(efficiency, 3),
        "funding_ratio": round(funding_ratio, 3),
    }


def allocate_dushi_extra(world: dict[str, Any], amount: float) -> str:
    """Apply one pure dushi plan and debit only its useful, receivable amount."""

    outcome = plan_dushi_extra(world, amount)
    receipt = format_frontier_settlement(outcome, purpose="督师预算与边军补给")
    if not outcome.applicable:
        if outcome.reason == "insufficient_treasury":
            return f"库银不足，拨饷未能办；{receipt}。"
        return f"督师拨饷未支用（{outcome.reason}）；{receipt}。"
    treasury = float(world["treasury"])
    apply_frontier_settlement(world, outcome)
    world["treasury"] = treasury - outcome.actual_debit
    # Preserve the established machine-readable prefix used by the frozen
    # causal-measurement policy while appending the authoritative 09D receipt.
    legacy_prefix = (
        f"已拨督师饷 {round(outcome.requested)}"
        f"(效率 {round(outcome.efficiency * 100.0)}%)"
    )
    return f"{legacy_prefix}；{receipt}。"
