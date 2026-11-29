"""Default long-running issue rules for live sketch integration."""

from __future__ import annotations

from ming_world_engine.rules.dushi import LIAO_PAYROLL_RECOVERY_ARREARS
from ming_world_engine.rules.events import (
    ModifyConsensusEffect,
    ModifyLiaoEffect,
    ModifyRegionEffect,
    ModifyWorldEffect,
    PredicateRef,
    PredicateTree,
    SetFlagEffect,
)
from ming_world_engine.rules.issues import IssueRule


DEFICIT_ISSUE = IssueRule(
    id="deficit_crisis",
    title="户部亏空",
    kind="财政危机",
    start_gate=PredicateTree(
        any=(
            PredicateRef("treasury", "<=120"),
            PredicateRef("bankruptcy_streak", ">=1"),
        ),
    ),
    resolve_gate=PredicateTree(
        all=(
            PredicateRef("treasury", ">=250"),
            PredicateRef("bankruptcy_streak", "==0"),
        ),
    ),
    fail_gate=PredicateTree(all=(PredicateRef("bankruptcy_streak", ">=6"),)),
    ongoing_effects=(
        ModifyConsensusEffect({"orthodoxy": -0.3}),
        ModifyWorldEffect({"treasury": -2.0}),
    ),
    effect_on_resolve=(SetFlagEffect("deficit_crisis_resolved"),),
    effect_on_fail=(SetFlagEffect("deficit_crisis_failed"),),
    failed_effects=(ModifyConsensusEffect({"orthodoxy": -1.0, "reform": -0.2}),),
    summary="户部亏空成为持续政务压力，朝议正当性与可支配库银被月月侵蚀。",
)


_LIAO_PAYROLL_OVERDUE = (
    PredicateRef("liaodong_debt.frontier_army_arrears", ">=30"),
    PredicateRef("liaodong_debt.central_dushi_arrears", ">=30"),
)

LIAODONG_PAYROLL_ISSUE = IssueRule(
    id="liaodong_payroll_crisis",
    title="辽东欠饷",
    kind="边饷危机",
    start_gate=PredicateTree(any=_LIAO_PAYROLL_OVERDUE),
    resolve_gate=PredicateTree(
        all=(
            PredicateRef("liaodong_debt.frontier_army_arrears", f"<={LIAO_PAYROLL_RECOVERY_ARREARS}"),
            PredicateRef("liaodong_debt.central_dushi_arrears", f"<={LIAO_PAYROLL_RECOVERY_ARREARS}"),
        ),
    ),
    fail_gate=PredicateTree(
        all=(PredicateRef("liao.pressure", ">=95"),),
        any=_LIAO_PAYROLL_OVERDUE,
    ),
    ongoing_effects=(
        ModifyLiaoEffect({"pressure": 1.0, "morale": -0.5, "loyalty": -0.3}),
    ),
    effect_on_resolve=(SetFlagEffect("liaodong_payroll_resolved"),),
    effect_on_fail=(
        SetFlagEffect("liaodong_payroll_failed"),
        ModifyLiaoEffect({"surge": 5.0}),
    ),
    failed_effects=(
        ModifyLiaoEffect({"pressure": 4.0, "surge": 2.0}),
        ModifyRegionEffect("辽东/关宁", {"unrest": 2.0, "devastation": 1.0}),
        ModifyRegionEffect("山海关", {"unrest": 1.0}),
    ),
    summary="督师预算欠项或边军积欠达到 30 两后形成饷务危机。两项余额均降至 5 两以内即可结案。",
    resolved_summary="督师预算欠项和边军积欠均已降至 5 两以内，饷务危机结案。",
)


SHAANXI_BANDITRY_ISSUE = IssueRule(
    id="shaanxi_banditry",
    title="陕西流寇",
    kind="流寇危机",
    start_gate=PredicateTree(
        all=(
            PredicateRef("region.shaanxi.unrest", ">=65"),
            PredicateRef("region.shaanxi.misery", ">=45"),
        ),
    ),
    resolve_gate=PredicateTree(
        all=(
            PredicateRef("region.shaanxi.unrest", "<=35"),
            PredicateRef("region.shaanxi.rebel_power", "<=5"),
            PredicateRef("region.shaanxi.misery", "<=35"),
        ),
    ),
    fail_gate=PredicateTree(all=(PredicateRef("region.shaanxi.rebel_power", ">=80"),)),
    ongoing_effects=(ModifyRegionEffect("陕西", {"unrest": 1.0, "recruit_pool": 2.0}),),
    effect_on_resolve=(SetFlagEffect("shaanxi_banditry_resolved"),),
    effect_on_fail=(SetFlagEffect("shaanxi_banditry_failed"),),
    failed_effects=(
        ModifyRegionEffect("陕西", {"unrest": 2.0, "devastation": 1.0, "recruit_pool": 3.0}),
    ),
    summary="陕西民困与流亡结成长期匪患，地方民变和募众池持续上升。",
)


DEFAULT_ISSUE_RULES = (DEFICIT_ISSUE, LIAODONG_PAYROLL_ISSUE, SHAANXI_BANDITRY_ISSUE)
