"""Office-specific trace-only observations for detected court issues."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

from ming_world_engine.agents.blind_alias import alias_character, alias_office
from ming_world_engine.agents.court_issues import build_court_issues
from ming_world_engine.agents.office_visibility import dominant_visibility_band, visibility_for_office
from ming_world_engine.domain.offices import OFFICE_ORDER, OFFICE_SPECS


@dataclass(frozen=True)
class IssueObservation:
    observation_id: str
    issue_id: str
    office_alias: str
    holder_alias: str | None
    visible_domains: tuple[str, ...]
    confidence_band: str
    lens_tags: tuple[str, ...]
    blind_spots: tuple[str, ...]
    recommendation_tags: tuple[str, ...]
    evidence_refs: tuple[str, ...]
    trace_only: bool = True


_BAND_RANK = {"none": 0, "low": 1, "medium": 2, "high": 3}

_DOMAIN_COMPETENCE = {
    "treasury": "fiscal",
    "tax_base": "fiscal",
    "corruption": "administration",
    "personnel_quality": "administration",
    "office_vacancy": "administration",
    "ritual_legitimacy": "administration",
    "local_unrest": "administration",
    "rebel_activity": "military",
    "occupation_pressure": "military",
    "frontier_military": "military",
    "army_morale": "military",
    "army_logistics": "logistics",
    "eunuch_network": "administration",
}


def _observation_to_dict(observation: IssueObservation) -> dict[str, Any]:
    data = asdict(observation)
    for key in ("visible_domains", "lens_tags", "blind_spots", "recommendation_tags", "evidence_refs"):
        data[key] = list(data[key])
    return data


def _seat_holder(world: dict[str, Any], office_id: str) -> str | None:
    seat = world.get("seats", {}).get(office_id)
    if isinstance(seat, dict):
        person_id = seat.get("person_id")
        return str(person_id) if person_id else None
    return None


def _competence_for_domains(world: dict[str, Any], person_id: str | None, domains: list[str]) -> float:
    if not person_id:
        return 0.0
    character = world.get("characters", {}).get(person_id)
    if not isinstance(character, dict):
        return 0.0
    competence = character.get("competence")
    if not isinstance(competence, dict):
        try:
            return max(0.0, min(1.0, float(character.get("ability", 0.0)) / 100.0))
        except (TypeError, ValueError):
            return 0.0
    values: list[float] = []
    for domain in domains:
        key = _DOMAIN_COMPETENCE.get(domain)
        if not key:
            continue
        try:
            values.append(max(0.0, min(1.0, float(competence.get(key, 0.0)))))
        except (TypeError, ValueError):
            values.append(0.0)
    if not values:
        return 0.0
    return sum(values) / len(values)


def _confidence_band(world: dict[str, Any], office_id: str, visible_domains: list[str], issue_domains: list[str]) -> str:
    holder = _seat_holder(world, office_id)
    if holder is None:
        return "low"
    visibility = visibility_for_office(office_id)
    band = dominant_visibility_band(visibility, issue_domains)
    competence = _competence_for_domains(world, holder, visible_domains)
    if band == "high" and competence >= 0.65:
        return "high"
    if band in {"high", "medium"} and competence >= 0.40:
        return "medium"
    return "low"


def _lens_tags(office_id: str, visible_domains: list[str]) -> tuple[str, ...]:
    tags: list[str] = []
    visible = set(visible_domains)
    if "treasury" in visible or "tax_base" in visible:
        tags.append("fiscal_lens")
    if "treasury" in visible:
        tags.append(f"treasury_visibility_{visibility_for_office(office_id).get('treasury', 'none')}")
    if "frontier_military" in visible or "army_morale" in visible:
        tags.append("military_lens")
    if "army_logistics" in visible:
        tags.append("logistics_lens")
    if "personnel_quality" in visible or "office_vacancy" in visible:
        tags.append("personnel_lens")
        tags.append("office_lens")
    if "corruption" in visible:
        tags.append("oversight_lens")
        tags.append("corruption_lens")
    if "ritual_legitimacy" in visible:
        tags.append("legitimacy_lens")
    if "local_unrest" in visible:
        tags.append("local_unrest_lens")
    if "eunuch_network" in visible:
        tags.append("inner_court_lens")
    spec = OFFICE_SPECS.get(office_id)
    if spec and spec.kind == "local":
        tags.append("local_office_lens")
    if spec and spec.kind == "military":
        tags.append("field_command_lens")
    if office_id == "内阁首辅":
        tags.append("cabinet_coordination_lens")
    return tuple(dict.fromkeys(tags or ("limited_lens",)))


def _blind_spots(visibility: dict[str, str], issue_domains: list[str]) -> tuple[str, ...]:
    spots: list[str] = []
    for domain in issue_domains:
        band = visibility.get(domain, "none")
        if band not in {"none", "low"}:
            continue
        if domain in {"frontier_military", "army_morale"}:
            spots.append("frontier_tactics")
        elif domain == "army_logistics":
            spots.append("logistics_detail")
        elif domain in {"treasury", "tax_base"}:
            spots.append("treasury_detail")
        elif domain in {"personnel_quality", "office_vacancy"}:
            spots.append("personnel_detail")
        elif domain == "ritual_legitimacy":
            spots.append("legitimacy_detail")
        elif domain == "corruption":
            spots.append("corruption_detail")
        elif domain == "local_unrest":
            spots.append("local_unrest_detail")
    return tuple(dict.fromkeys(spots))


def _recommendation_tags(visible_domains: list[str]) -> tuple[str, ...]:
    visible = set(visible_domains)
    tags: list[str] = []
    if {"treasury", "tax_base"} & visible:
        tags.append("consider_budget_reallocation")
    if {"frontier_military", "army_logistics", "army_morale"} & visible:
        tags.append("consider_frontier_resupply")
    if {"personnel_quality", "office_vacancy"} & visible:
        tags.append("consider_personnel_review")
    if "corruption" in visible:
        tags.append("consider_audit_or_censure")
    if {"ritual_legitimacy", "local_unrest"} & visible:
        tags.append("consider_legitimacy_cost")
    return tuple(dict.fromkeys(tags or ("observe_only",)))


def _build_observation(
    world: dict[str, Any],
    alias_map: dict[str, Any],
    *,
    observation_id: str,
    issue: dict[str, Any],
    office_id: str,
) -> IssueObservation:
    visibility = visibility_for_office(office_id)
    issue_domains = [str(domain) for domain in issue.get("domains", [])]
    visible_domains = [
        domain
        for domain in issue_domains
        if _BAND_RANK.get(visibility.get(domain, "none"), 0) > 0
    ]
    holder = _seat_holder(world, office_id)
    evidence_refs = tuple(
        dict.fromkeys(
            (
                f"issue:{issue.get('issue_id', '')}",
                *(f"office_visibility:{domain}" for domain in visible_domains),
                "holder_competence:banded" if holder else "seat:vacant",
            )
        )
    )
    return IssueObservation(
        observation_id=observation_id,
        issue_id=str(issue.get("issue_id", "")),
        office_alias=alias_office(alias_map, office_id, fallback="OFF_UNKNOWN"),
        holder_alias=alias_character(alias_map, holder, fallback="O_UNKNOWN") if holder else None,
        visible_domains=tuple(visible_domains),
        confidence_band=_confidence_band(world, office_id, visible_domains, issue_domains),
        lens_tags=_lens_tags(office_id, visible_domains),
        blind_spots=_blind_spots(visibility, issue_domains),
        recommendation_tags=_recommendation_tags(visible_domains),
        evidence_refs=evidence_refs,
        trace_only=True,
    )


def build_issue_observations(
    world: dict[str, Any],
    alias_map: dict[str, Any],
    issues_payload: dict | None = None,
    *,
    office_ids: tuple[str, ...] | None = None,
) -> dict[str, Any]:
    """Build alias-only office observations for court issues."""

    if issues_payload is None:
        issues_payload = build_court_issues(world, alias_map)
    issues = issues_payload.get("issues", []) if isinstance(issues_payload, dict) else []
    offices = tuple(office_ids) if office_ids is not None else OFFICE_ORDER
    observations: list[IssueObservation] = []
    sequence = 1
    for issue in issues:
        if not isinstance(issue, dict):
            continue
        for office_id in offices:
            if office_id not in OFFICE_SPECS:
                continue
            observations.append(
                _build_observation(
                    world,
                    alias_map,
                    observation_id=f"OBS{sequence:03d}",
                    issue=issue,
                    office_id=office_id,
                )
            )
            sequence += 1
    return {
        "trace_only": True,
        "issue_observations": [_observation_to_dict(item) for item in observations],
        "rules": [
            "issue observations are trace-only",
            "visibility controls lens, not truth mutation",
            "competence affects confidence, not access",
        ],
    }


def build_court_issue_context(world: dict[str, Any], alias_map: dict[str, Any]) -> dict[str, Any]:
    """Build combined trace-only issue and observation context for affordances."""

    issues = build_court_issues(world, alias_map)
    observations = build_issue_observations(world, alias_map, issues)
    return {
        "trace_only": True,
        "issues": issues["issues"],
        "issue_observations": observations["issue_observations"],
        "rules": [
            "court issue context is trace-only",
            "does not enable new actions",
            "does not mutate world",
            *observations["rules"],
        ],
    }


__all__ = [
    "IssueObservation",
    "build_court_issue_context",
    "build_issue_observations",
]
