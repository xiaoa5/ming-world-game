"""Trace-only court issue detection for blind decision contexts."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

from ming_world_engine.agents.blind_alias import alias_army, alias_region
from ming_world_engine.rules.dushi import liaodong_debt_accounts


FRONTIER_REGION_IDS: tuple[str, ...] = ("辽东/关宁", "山海关", "蓟镇", "东江/皮岛")
FRONTIER_ARMY_IDS: tuple[str, ...] = ("guanning_army", "dongjiang_garrison")


@dataclass(frozen=True)
class CourtIssue:
    issue_id: str
    month: int
    issue_kind: str
    title_key: str
    domains: tuple[str, ...]
    affected_region_aliases: tuple[str, ...]
    affected_army_aliases: tuple[str, ...]
    urgency_band: str
    evidence_refs: tuple[str, ...]
    trace_only: bool = True


def _number(data: dict[str, Any], key: str, default: float = 0.0) -> float:
    try:
        return float(data.get(key, default))
    except (TypeError, ValueError):
        return default


def _issue_to_dict(issue: CourtIssue) -> dict[str, Any]:
    data = asdict(issue)
    for key in ("domains", "affected_region_aliases", "affected_army_aliases", "evidence_refs"):
        data[key] = list(data[key])
    return data


def _frontier_pressure_signals(world: dict[str, Any]) -> tuple[int, list[str], list[str], list[str]]:
    score = 0
    evidence: list[str] = []
    affected_regions: set[str] = set()
    affected_armies: set[str] = set()

    treasury = float(world.get("treasury", 0.0) or 0.0)
    if treasury < 120:
        score += 2
        evidence.append("treasury:low")
    elif treasury < 220:
        score += 1
        evidence.append("treasury:medium")

    liao = world.get("liao", {}) if isinstance(world.get("liao"), dict) else {}
    if _number(liao, "pressure") >= 45:
        score += 2
        evidence.append("frontier_pressure:high")
    operational_arrears = liaodong_debt_accounts(world)["frontier_army"]["arrears"]
    if isinstance(operational_arrears, (int, float)) and not isinstance(
        operational_arrears, bool
    ) and operational_arrears >= 20:
        score += 2
        evidence.append("frontier_arrears:high")
    if _number(liao, "morale", 70.0) < 45:
        score += 1
        evidence.append("frontier_morale:low")

    armies = world.get("armies", {}) if isinstance(world.get("armies"), dict) else {}
    for army_id in FRONTIER_ARMY_IDS:
        army = armies.get(army_id)
        if not isinstance(army, dict):
            continue
        affected_armies.add(army_id)
        location = str(army.get("location", ""))
        if location:
            affected_regions.add(location)
        if army.get("status") == "active":
            supply = _number(army, "supply", 50.0)
            morale = _number(army, "morale", 50.0)
            if supply <= 50:
                score += 1
                evidence.append("army:supply_band")
            if morale <= 55:
                score += 1
                evidence.append("army:morale_band")
            if supply <= 35 or morale <= 35:
                score += 1
                evidence.append("army:critical_readiness")

    for region_id in FRONTIER_REGION_IDS:
        if region_id in world.get("regions", {}):
            affected_regions.add(region_id)

    return score, sorted(evidence), sorted(affected_regions), sorted(affected_armies)


def _urgency_band(score: int) -> str:
    if score >= 4:
        return "high"
    if score >= 2:
        return "medium"
    return "low"


def _build_frontier_payroll_issue(world: dict[str, Any], alias_map: dict[str, Any]) -> CourtIssue | None:
    score, evidence, region_ids, army_ids = _frontier_pressure_signals(world)
    if score <= 0:
        return None
    return CourtIssue(
        issue_id="ISS001",
        month=int(world.get("month", 0)),
        issue_kind="frontier_payroll",
        title_key="frontier_payroll_pressure",
        domains=(
            "treasury",
            "army_logistics",
            "army_morale",
            "frontier_military",
            "personnel_quality",
            "office_vacancy",
            "corruption",
            "local_unrest",
            "ritual_legitimacy",
        ),
        affected_region_aliases=tuple(
            alias_region(alias_map, region_id, fallback="unknown")
            for region_id in region_ids
            if region_id in world.get("regions", {})
        ),
        affected_army_aliases=tuple(
            alias_army(alias_map, army_id, fallback="unknown")
            for army_id in army_ids
            if army_id in world.get("armies", {})
        ),
        urgency_band=_urgency_band(score),
        evidence_refs=tuple(dict.fromkeys(evidence or ("frontier:baseline_pressure",))),
        trace_only=True,
    )


def build_court_issues(world: dict[str, Any], alias_map: dict[str, Any], *, max_issues: int = 3) -> dict[str, Any]:
    """Build provider-facing court issue context with aliases and safe tags only."""

    issues: list[CourtIssue] = []
    frontier_issue = _build_frontier_payroll_issue(world, alias_map)
    if frontier_issue is not None:
        issues.append(frontier_issue)
    return {
        "trace_only": True,
        "issues": [_issue_to_dict(issue) for issue in issues[: max(0, int(max_issues))]],
        "rules": [
            "court issues are read-only trace context",
            "issue evidence uses bands and safe tags only",
            "issue detection does not mutate world",
        ],
    }


__all__ = [
    "CourtIssue",
    "FRONTIER_ARMY_IDS",
    "FRONTIER_REGION_IDS",
    "build_court_issues",
]
