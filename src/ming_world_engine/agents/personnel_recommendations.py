"""Deterministic LiBu-style personnel recommendation dry-run.

This module is read-only. It scores existing DAO7 personnel truth for prompt
context, but it never appoints, dismisses, recalls, transfers, or mutates world
state. Output is provider-facing and therefore uses aliases only.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

from ming_world_engine.agents.blind_alias import alias_character, alias_office
from ming_world_engine.domain.offices import OFFICE_ORDER, OFFICE_SPECS
from ming_world_engine.rules.region_control import is_hostile_controlled_ming_region


COMPETENCE_KEYS: tuple[str, ...] = ("military", "administration", "fiscal", "logistics")
RECENT_LOG_LIMIT = 12


@dataclass(frozen=True)
class PersonnelRecommendation:
    recommendation_id: str
    month: int
    source_office_alias: str
    target_office_alias: str
    candidate_alias: str
    action_kind: str
    score: float
    score_band: str
    reason_tags: tuple[str, ...]
    benefit_tags: tuple[str, ...]
    risk_tags: tuple[str, ...]
    confidence: float
    evidence_refs: tuple[str, ...]
    trace_only: bool = True


_OFFICE_WEIGHTS: dict[str, dict[str, float]] = {
    "户部尚书": {"fiscal": 0.55, "administration": 0.25, "logistics": 0.15, "military": 0.05},
    "兵部尚书": {"military": 0.45, "logistics": 0.25, "administration": 0.20, "fiscal": 0.10},
    "吏部尚书": {"administration": 0.55, "fiscal": 0.15, "logistics": 0.15, "military": 0.15},
    "礼部尚书": {"administration": 0.45, "fiscal": 0.15, "logistics": 0.10, "military": 0.05},
    "左都御史": {"administration": 0.55, "fiscal": 0.15, "logistics": 0.10, "military": 0.20},
    "司礼监掌印": {"administration": 0.45, "fiscal": 0.20, "logistics": 0.20, "military": 0.15},
    "陕西巡抚": {"administration": 0.45, "military": 0.25, "logistics": 0.15, "fiscal": 0.15},
    "河南巡抚": {"administration": 0.45, "military": 0.25, "logistics": 0.15, "fiscal": 0.15},
    "山西巡抚": {"administration": 0.45, "military": 0.25, "logistics": 0.15, "fiscal": 0.15},
    "山东巡抚": {"administration": 0.45, "military": 0.25, "logistics": 0.15, "fiscal": 0.15},
    "江南布政使": {"fiscal": 0.55, "administration": 0.30, "logistics": 0.10, "military": 0.05},
    "蓟辽督师": {"military": 0.45, "logistics": 0.30, "administration": 0.20, "fiscal": 0.05},
    "关宁主将": {"military": 0.60, "logistics": 0.20, "administration": 0.10, "fiscal": 0.10},
    "东江主将": {"military": 0.60, "logistics": 0.20, "administration": 0.10, "fiscal": 0.10},
    "京营提督": {"military": 0.60, "logistics": 0.20, "administration": 0.10, "fiscal": 0.10},
    "山海关守将": {"military": 0.60, "logistics": 0.20, "administration": 0.10, "fiscal": 0.10},
    "宣大总兵": {"military": 0.60, "logistics": 0.20, "administration": 0.10, "fiscal": 0.10},
}
_FALLBACK_WEIGHTS: dict[str, float] = {
    "administration": 0.40,
    "logistics": 0.25,
    "fiscal": 0.20,
    "military": 0.15,
}


def _clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, value))


def _score_band(score: float) -> str:
    if score >= 0.70:
        return "high"
    if score >= 0.45:
        return "medium"
    return "low"


def office_competence_weights(office_id: str) -> dict[str, float]:
    """Return deterministic competence weights for an office."""

    return dict(_OFFICE_WEIGHTS.get(str(office_id), _FALLBACK_WEIGHTS))


def _competence_value(character: dict[str, Any], key: str) -> float:
    competence = character.get("competence")
    if isinstance(competence, dict):
        try:
            return _clamp(float(competence.get(key, 0.0)))
        except (TypeError, ValueError):
            return 0.0
    try:
        return _clamp(float(character.get("ability", 0.0)) / 100.0)
    except (TypeError, ValueError):
        return 0.0


def candidate_competence_score(character: dict[str, Any], weights: dict[str, float]) -> float:
    """Score a character against an office weight profile, in the range 0..1."""

    total_weight = sum(max(0.0, float(weight)) for weight in weights.values()) or 1.0
    score = 0.0
    for key, weight in weights.items():
        score += _competence_value(character, key) * max(0.0, float(weight))
    return round(_clamp(score / total_weight), 3)


def _seats(world: dict[str, Any]) -> dict[str, Any]:
    seats = world.get("seats")
    return seats if isinstance(seats, dict) else {}


def _seat_holder(world: dict[str, Any], office_id: str) -> str | None:
    seat = _seats(world).get(office_id)
    if isinstance(seat, dict):
        person_id = seat.get("person_id")
        return str(person_id) if person_id else None
    return None


def _seat_of_person(world: dict[str, Any], person_id: str) -> str | None:
    for office_id, seat in _seats(world).items():
        if isinstance(seat, dict) and seat.get("person_id") == person_id:
            return str(office_id)
    return None


def _eligible_candidate(world: dict[str, Any], person_id: str, character: dict[str, Any]) -> bool:
    if not isinstance(character, dict):
        return False
    if character.get("faction") != "ming":
        return False
    if character.get("status") != "active":
        return False
    location = str(character.get("location", ""))
    if location and is_hostile_controlled_ming_region(world, location):
        return False
    return bool(person_id)


def _dominant_dimension(weights: dict[str, float]) -> str:
    return max(COMPETENCE_KEYS, key=lambda key: float(weights.get(key, 0.0)))


def _recent_log_signals(world: dict[str, Any], office_id: str, person_id: str) -> tuple[tuple[str, ...], tuple[str, ...]]:
    risks: list[str] = []
    evidence: list[str] = []
    rows = world.get("personnel_log", [])
    if not isinstance(rows, list):
        return (), ()
    for row in rows[-RECENT_LOG_LIMIT:]:
        if not isinstance(row, dict):
            continue
        same_office = row.get("office_id") == office_id
        same_person = row.get("person_id") == person_id
        if row.get("ok") is False and (same_office or same_person):
            risks.append("recent_personnel_failure")
            evidence.append("personnel_log:recent_failure")
        if same_person and str(row.get("action", "")) in {"出缺", "罢免", "召回"}:
            risks.append("recent_unseated_candidate")
            evidence.append("personnel_log:recent_unseat")
    return tuple(dict.fromkeys(risks)), tuple(dict.fromkeys(evidence))


def _action_kind(world: dict[str, Any], office_id: str, person_id: str) -> str:
    current_holder = _seat_holder(world, office_id)
    current_seat = _seat_of_person(world, person_id)
    if current_holder == person_id:
        return "retain"
    if current_seat:
        return "transfer"
    return "appoint"


def _reason_tags(world: dict[str, Any], office_id: str, person_id: str, character: dict[str, Any]) -> tuple[str, ...]:
    tags = ["active_person"]
    current_holder = _seat_holder(world, office_id)
    if current_holder is None:
        tags.append("vacant_office")
    elif current_holder == person_id:
        tags.append("incumbent_candidate")
    else:
        tags.append("occupied_office")
    if _seat_of_person(world, person_id):
        tags.append("already_seated")
    location = str(character.get("location", ""))
    if not location or location in world.get("regions", {}):
        tags.append("reachable")
    return tuple(tags)


def _benefit_tags(weights: dict[str, float], character: dict[str, Any]) -> tuple[str, ...]:
    dominant = _dominant_dimension(weights)
    benefits = [f"{dominant}_fit"]
    if _competence_value(character, dominant) >= 0.65:
        benefits.append(f"high_{dominant}_fit")
    return tuple(benefits)


def _risk_tags(
    world: dict[str, Any],
    office_id: str,
    person_id: str,
    character: dict[str, Any],
    weights: dict[str, float],
    fit_score: float,
) -> tuple[str, ...]:
    risks: list[str] = []
    dominant = _dominant_dimension(weights)
    if fit_score < 0.45 or _competence_value(character, dominant) < 0.50:
        risks.append("bad_fit")
    if _seat_of_person(world, person_id):
        risks.append("already_holds_office")
    current_holder = _seat_holder(world, office_id)
    if current_holder and current_holder != person_id:
        risks.append("office_occupied")
    if character.get("office_type") == "ruler" or "ruler" in set(character.get("tags", ())):
        risks.append("ruler_candidate")
    recent_risks, _evidence = _recent_log_signals(world, office_id, person_id)
    risks.extend(recent_risks)
    return tuple(dict.fromkeys(risks))


def _score_adjustment(world: dict[str, Any], office_id: str, person_id: str, risk_tags: tuple[str, ...]) -> float:
    current_holder = _seat_holder(world, office_id)
    adjustment = 0.0
    if current_holder is None:
        adjustment += 0.08
    elif current_holder == person_id:
        adjustment += 0.03
    else:
        adjustment -= 0.08
    if _seat_of_person(world, person_id) and current_holder != person_id:
        adjustment -= 0.12
    if "recent_personnel_failure" in risk_tags:
        adjustment -= 0.12
    if "recent_unseated_candidate" in risk_tags:
        adjustment -= 0.08
    if "ruler_candidate" in risk_tags:
        adjustment -= 0.30
    return adjustment


def build_recommendation(
    world: dict[str, Any],
    alias_map: dict[str, Any],
    *,
    recommendation_id: str,
    source_office_alias: str,
    office_id: str,
    person_id: str,
    character: dict[str, Any],
) -> PersonnelRecommendation:
    """Build one alias-only personnel recommendation."""

    weights = office_competence_weights(office_id)
    fit_score = candidate_competence_score(character, weights)
    risks = _risk_tags(world, office_id, person_id, character, weights, fit_score)
    recent_risks, recent_evidence = _recent_log_signals(world, office_id, person_id)
    if recent_risks:
        risks = tuple(dict.fromkeys((*risks, *recent_risks)))
    final_score = round(_clamp(fit_score + _score_adjustment(world, office_id, person_id, risks)), 3)
    evidence_refs = tuple(
        dict.fromkeys((
            "world:seats",
            f"competence:{_dominant_dimension(weights)}",
            *recent_evidence,
        ))
    )
    confidence = round(_clamp(0.55 + final_score * 0.35 - 0.04 * len(risks)), 3)
    return PersonnelRecommendation(
        recommendation_id=recommendation_id,
        month=int(world.get("month", 0)),
        source_office_alias=source_office_alias,
        target_office_alias=alias_office(alias_map, office_id, fallback="OFF_UNKNOWN"),
        candidate_alias=alias_character(alias_map, person_id, fallback="O_UNKNOWN"),
        action_kind=_action_kind(world, office_id, person_id),
        score=final_score,
        score_band=_score_band(final_score),
        reason_tags=_reason_tags(world, office_id, person_id, character),
        benefit_tags=_benefit_tags(weights, character),
        risk_tags=risks,
        confidence=confidence,
        evidence_refs=evidence_refs,
        trace_only=True,
    )


def recommendation_to_dict(recommendation: PersonnelRecommendation) -> dict[str, Any]:
    """Convert a recommendation to a JSON-serializable provider-facing dict."""

    data = asdict(recommendation)
    for key in ("reason_tags", "benefit_tags", "risk_tags", "evidence_refs"):
        data[key] = list(data[key])
    return data


def build_libu_personnel_recommendations(
    world: dict[str, Any],
    alias_map: dict[str, Any],
    *,
    max_per_office: int = 3,
    source_office_id: str = "吏部尚书",
) -> dict[str, Any]:
    """Build alias-only personnel recommendation context for blind prompts.

    The returned payload is trace-only. It does not enable person actions or
    perform validation/execution.
    """

    characters = world.get("characters", {})
    if not isinstance(characters, dict):
        characters = {}
    source_office_alias = alias_office(alias_map, source_office_id, fallback="OFF_SOURCE")
    recommendations: list[dict[str, Any]] = []
    sequence = 1
    per_office = max(0, int(max_per_office))
    for office_id in OFFICE_ORDER:
        if office_id not in OFFICE_SPECS:
            continue
        office_items: list[PersonnelRecommendation] = []
        for person_id, character in sorted(characters.items()):
            person_id = str(person_id)
            if not _eligible_candidate(world, person_id, character):
                continue
            rec = build_recommendation(
                world,
                alias_map,
                recommendation_id=f"rec_{sequence:04d}",
                source_office_alias=source_office_alias,
                office_id=office_id,
                person_id=person_id,
                character=character,
            )
            sequence += 1
            office_items.append(rec)
        office_items.sort(key=lambda item: (-item.score, item.candidate_alias, item.action_kind))
        recommendations.extend(recommendation_to_dict(item) for item in office_items[:per_office])
    return {
        "source_office_alias": source_office_alias,
        "trace_only": True,
        "recommendations": recommendations,
        "rules": [
            "recommendations are read-only trace context",
            "do not output person actions",
            "ranking suggests fit; deterministic validators still decide legality",
            "poor fit is a risk tag, not a hard exclusion",
            "aliases only: use OFF/O/R/A surfaces",
        ],
    }


__all__ = [
    "PersonnelRecommendation",
    "build_libu_personnel_recommendations",
    "build_recommendation",
    "candidate_competence_score",
    "office_competence_weights",
    "recommendation_to_dict",
]
