"""Long-running deterministic issue and crisis rules."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable

from ming_world_engine.rules.events import (
    EventEffect,
    EventLogEntry,
    PredicateTree,
    apply_event_effect,
    evaluate_predicate_tree,
)
from ming_world_engine.rules.time import month_index_to_year_month


@dataclass(frozen=True)
class IssueRule:
    id: str
    title: str
    kind: str
    start_gate: PredicateTree
    resolve_gate: PredicateTree = PredicateTree()
    fail_gate: PredicateTree = PredicateTree()
    ongoing_effects: tuple[EventEffect, ...] = ()
    effect_on_resolve: tuple[EventEffect, ...] = ()
    effect_on_fail: tuple[EventEffect, ...] = ()
    failed_effects: tuple[EventEffect, ...] = ()
    visible: bool = True
    summary: str = ""
    resolved_summary: str | None = None


@dataclass(frozen=True)
class ActiveIssue:
    issue_id: str
    title: str
    kind: str
    started_month: int
    last_month: int
    status: str = "active"
    visible: bool = True
    summary: str = ""


def active_issue_to_dict(issue: ActiveIssue) -> dict[str, Any]:
    """Convert an active issue to a plain world-state dict."""

    return {
        "issue_id": issue.issue_id,
        "title": issue.title,
        "kind": issue.kind,
        "started_month": issue.started_month,
        "last_month": issue.last_month,
        "status": issue.status,
        "visible": issue.visible,
        "summary": issue.summary,
    }


def scan_issue_rules(
    world: dict[str, Any], rules: Iterable[IssueRule]
) -> list[EventLogEntry]:
    """Advance issue lifecycles and return visible log entries for this scan."""

    world.setdefault("active_issues", {})
    world.setdefault("issue_log", [])

    fired: list[EventLogEntry] = []
    for rule in rules:
        if rule.id in world["active_issues"]:
            entry = _advance_active_issue(world, rule)
            if entry:
                fired.append(entry)
            continue
        if evaluate_predicate_tree(world, rule.start_gate):
            fired.append(_activate_issue(world, rule))
    return fired


def _activate_issue(world: dict[str, Any], rule: IssueRule) -> EventLogEntry:
    month = int(world.get("month", 0))
    issue = ActiveIssue(
        issue_id=rule.id,
        title=rule.title,
        kind=rule.kind,
        started_month=month,
        last_month=month,
        visible=rule.visible,
        summary=rule.summary,
    )
    world.setdefault("active_issues", {})[rule.id] = active_issue_to_dict(issue)
    return _log_issue(world, rule, "start")


def _advance_active_issue(
    world: dict[str, Any], rule: IssueRule
) -> EventLogEntry | None:
    active_issues = world.setdefault("active_issues", {})
    issue = active_issues.get(rule.id)
    if _has_predicates(rule.resolve_gate) and evaluate_predicate_tree(
        world, rule.resolve_gate
    ):
        _apply_effects(world, rule.effect_on_resolve)
        active_issues.pop(rule.id, None)
        return _log_issue(world, rule, "resolve", summary=rule.resolved_summary)

    if _issue_status(issue) == "failed":
        if rule.failed_effects:
            _apply_effects(world, rule.failed_effects)
            if isinstance(issue, dict):
                issue["last_month"] = int(world.get("month", 0))
            return _log_issue(world, rule, "failed_ongoing")
        return None

    if _has_predicates(rule.fail_gate) and evaluate_predicate_tree(world, rule.fail_gate):
        _apply_effects(world, rule.effect_on_fail)
        if isinstance(issue, dict):
            issue["status"] = "failed"
            issue["last_month"] = int(world.get("month", 0))
        return _log_issue(world, rule, "fail")

    _apply_effects(world, rule.ongoing_effects)
    if isinstance(issue, dict):
        issue["last_month"] = int(world.get("month", 0))
    return _log_issue(world, rule, "ongoing")


def _apply_effects(world: dict[str, Any], effects: tuple[EventEffect, ...]) -> None:
    for effect in effects:
        apply_event_effect(world, effect)


def _log_issue(
    world: dict[str, Any], rule: IssueRule, phase: str, *, summary: str | None = None
) -> EventLogEntry:
    month = int(world.get("month", 0))
    year, period = month_index_to_year_month(month)
    entry = EventLogEntry(
        event_id=f"{rule.id}:{phase}",
        title=f"{rule.title}{_phase_label(phase)}",
        kind=f"{rule.kind}:{phase}",
        month=month,
        year=year,
        period=period,
        visible=rule.visible,
        summary=rule.summary if summary is None else summary,
    )
    world.setdefault("issue_log", []).append(entry)
    return entry


def _has_predicates(tree: PredicateTree) -> bool:
    return bool(tree.all or tree.any or tree.none)


def _issue_status(issue: Any) -> str:
    if isinstance(issue, dict):
        return str(issue.get("status", "active"))
    return "active"


def _phase_label(phase: str) -> str:
    return {
        "start": "启动",
        "ongoing": "持续",
        "resolve": "结案",
        "fail": "失控",
        "failed_ongoing": "失控持续",
    }.get(phase, phase)
