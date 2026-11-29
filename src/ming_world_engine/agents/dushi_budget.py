"""Trace-only frontier (dushi) budget feedback for blind decision contexts.

刀9 restored the frontier subsidy as the 蓟辽督师 budget
(``world["fixed_claims"]["dushi_liaodong"]``): the treasury auto-pays a monthly
``due``, shortfalls accrue as ``arrears``, and the player lever ``拨饷 督师`` tops
it up. The blind Grand Secretary could not see any of that — strategic feedback
and court issues read ``treasury``/``liao``, not the new budget.

This module surfaces the budget state as bands/tags only: trace-only, no raw
office/person/army/region names, no mutation, and no new action. It is folded
into ``strategic_feedback`` so the central coordinator sees the restored fiscal
tension and can bias toward funding the frontier.
"""

from __future__ import annotations

from typing import Any

from ming_world_engine.agents.court_issues import FRONTIER_ARMY_IDS
from ming_world_engine.rules.dushi import liaodong_debt_accounts

# Canonical seat id, used only to look up the seat holder; never emitted.
DUSHI_OFFICE_ID = "蓟辽督师"


def _number(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _band(value: float | None, *, low: float, high: float) -> str:
    if value is None:
        return "unknown"
    if value < low:
        return "low"
    if value >= high:
        return "high"
    return "medium"


def _arrears_band(arrears: float | None) -> str:
    if arrears is None:
        return "unknown"
    if arrears <= 0.0:
        return "none"
    if arrears < 20.0:
        return "low"
    if arrears >= 60.0:
        return "high"
    return "medium"


def _frontier_supply_band(world: dict[str, Any]) -> str:
    armies = world.get("armies", {})
    values: list[float] = []
    for army_id in FRONTIER_ARMY_IDS:
        army = armies.get(army_id) if isinstance(armies, dict) else None
        if isinstance(army, dict) and army.get("status") not in {"offstage", "destroyed"}:
            supply = _number(army.get("supply"))
            if supply is not None:
                values.append(supply)
    if not values:
        return "unknown"
    return _band(sum(values) / len(values), low=35, high=65)


def _dushi_seat_status(world: dict[str, Any]) -> str:
    seat = world.get("seats", {}).get(DUSHI_OFFICE_ID, {})
    if isinstance(seat, dict) and seat.get("person_id"):
        return "filled"
    return "vacant"


def _linked_arrears_band(central_band: str, operational_band: str) -> str:
    """Return a compatibility severity band without adding linked balances."""

    bands = (central_band, operational_band)
    if "unknown" in bands:
        return "unknown"
    order = {"none": 0, "low": 1, "medium": 2, "high": 3}
    return max(bands, key=order.__getitem__)


def _frontier_posture(
    central_band: str, operational_band: str, seat_status: str
) -> str:
    bands = (central_band, operational_band)
    if "high" in bands:
        return "in_arrears"
    if any(band in {"low", "medium"} for band in bands):
        return "strained"
    if "unknown" in bands:
        return "unknown"
    if seat_status == "vacant":
        return "strained"
    return "funded"


def build_frontier_budget_feedback(world: dict[str, Any]) -> dict[str, Any]:
    """Trace-only banded view of the 刀9 dushi frontier subsidy state."""

    accounts = liaodong_debt_accounts(world)
    central = accounts["central_dushi"]
    operational = accounts["frontier_army"]
    central_band = _arrears_band(central["arrears"])
    operational_band = _arrears_band(operational["arrears"])
    arrears_band = _linked_arrears_band(central_band, operational_band)
    seat_status = _dushi_seat_status(world)
    return {
        "accounting_relationship": "linked_non_additive_views",
        "due_band": _band(central["due"], low=40, high=80),
        "central_claim_arrears_band": central_band,
        "frontier_army_arrears_band": operational_band,
        # Compatibility severity for older prompt consumers.  It is the worse
        # of the two bands, never a sum of the linked balances.
        "arrears_band": arrears_band,
        "dushi_seat_status": seat_status,
        "frontier_supply_band": _frontier_supply_band(world),
        "frontier_posture": _frontier_posture(
            central_band, operational_band, seat_status
        ),
        "rules": [
            "central claim and frontier army arrears are linked non-additive views; never sum them",
            "account bands are aggregate trace-only signals, not an order or raw formation data",
            "a vacant dushi seat lowers subsidy efficiency",
        ],
    }


def frontier_funding_doctrine(feedback: dict[str, Any], *, budget_posture: str = "normal") -> str:
    """Couple frontier pressure with treasury tightness into a funding doctrine.

    R2A found the model funds the frontier heavily but still drowns in arrears
    because it bleeds the treasury to zero — funding alone cannot keep pace with
    the growing due. This doctrine upgrades "frontier strained -> fund" into
    "frontier strained + treasury strained -> fund WITH fiscal recovery":

    - ``stable``: no frontier pressure.
    - ``fund``: frontier pressured, treasury healthy -> just fund.
    - ``fund_with_fiscal_recovery``: frontier pressured + conserve treasury ->
      fund and restore revenue (audit/fiscal_reform), prefer low-cost.
    - ``restore_fiscal_capacity_first``: frontier pressured + empty/emergency
      treasury -> unfunded frontier pay cannot keep pace; restore fiscal capacity
      before more frontier pay.
    """

    if feedback.get("frontier_posture") == "unknown":
        return "unknown"
    if feedback.get("frontier_posture") not in {"strained", "in_arrears"}:
        return "stable"
    if budget_posture == "emergency":
        return "restore_fiscal_capacity_first"
    if budget_posture == "conserve":
        return "fund_with_fiscal_recovery"
    return "fund"


def frontier_budget_bias(feedback: dict[str, Any], *, budget_posture: str = "normal") -> list[str]:
    """Safe proposal-bias tags derived from the frontier budget + treasury posture.

    Under treasury strain (L052c) the tags couple frontier funding with fiscal
    recovery instead of recommending unfunded ``frontier_budget_extra`` alone.
    """

    posture = feedback.get("frontier_posture")
    seat_status = feedback.get("dushi_seat_status")
    doctrine = frontier_funding_doctrine(feedback, budget_posture=budget_posture)
    bias: list[str] = []
    if posture in {"strained", "in_arrears"}:
        bias.append("prefer_fund_frontier")
    if posture == "in_arrears":
        bias.append("prefer_frontier_resupply")
    if seat_status == "vacant":
        bias.append("appoint_capable_dushi")
    if doctrine in {"fund_with_fiscal_recovery", "restore_fiscal_capacity_first"}:
        bias.extend(
            [
                "couple_frontier_funding_with_fiscal_recovery",
                "prefer_audit",
                "prefer_fiscal_reform",
                "prefer_low_cost",
                "delay_high_cost",
            ]
        )
    if doctrine == "restore_fiscal_capacity_first":
        bias.append("restore_fiscal_capacity_before_unfunded_frontier_pay")
    return list(dict.fromkeys(bias))


__all__ = [
    "DUSHI_OFFICE_ID",
    "build_frontier_budget_feedback",
    "frontier_budget_bias",
    "frontier_funding_doctrine",
]
