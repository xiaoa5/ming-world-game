"""Trace-only cabinet deliberation for blind decision contexts (PR-L048).

This layer turns the L047 court issue observations into compact, office-specific
``CabinetSpeech`` cards and exposes them to Grand Secretary blind ticketing as
advisory debate context.

Core principle::

    CabinetSpeech is not action.
    CabinetSpeech is not truth.
    CabinetSpeech is trace-only reasoning context.
    Grand Secretary still drafts the ticket.
    Validator still owns legality.
    Engine still owns truth.

The speeches are generated deterministically (no LLM) from each office's lens
tags, the strategic feedback proposal contract, and the presence of LiBu
personnel recommendations. The provider-facing output uses aliases and safe tags
only: no raw office/person/region/army names, no canonical ids, no raw command
or validator text. The trace never mutates world and enables no new actions.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

from ming_world_engine.agents.issue_observations import build_court_issue_context
from ming_world_engine.agents.personnel_recommendations import build_libu_personnel_recommendations
from ming_world_engine.agents.audience_signal import ImperialAudienceSignal, projected_audience_signals


@dataclass(frozen=True)
class CabinetSpeech:
    """One office's trace-only, alias-safe stance on one detected court issue."""

    speech_id: str
    month: int
    issue_id: str
    office_alias: str
    holder_alias: str | None
    stance_tags: tuple[str, ...]
    concern_tags: tuple[str, ...]
    proposal_bias_tags: tuple[str, ...]
    risk_tags: tuple[str, ...]
    evidence_refs: tuple[str, ...]
    confidence_band: str
    trace_only: bool = True


# Keep cards compact (spec section 10): a small fixed cap per tag list.
_MAX_TAGS_PER_LIST = 4
_MAX_EVIDENCE_REFS = 6

_CONFIDENCE_RANK = {"high": 3, "medium": 2, "low": 1, "none": 0}


def _strings(values: Any) -> list[str]:
    if not isinstance(values, (list, tuple)):
        return []
    return [str(value) for value in values if str(value)]


def _dedupe_cap(values: list[str], cap: int) -> tuple[str, ...]:
    return tuple(dict.fromkeys(values))[:cap]


def _office_speech_tags(
    observation: dict[str, Any],
    *,
    budget_posture: str,
    duplicate_posture: str,
    capital_posture: str,
    has_personnel_recs: bool,
) -> tuple[list[str], list[str], list[str], list[str], list[str]]:
    """Map an office lens (+ contract signals) to deterministic speech tags.

    Returns ``(stance, concern, proposal_bias, risk, evidence_extra)``. Bundles
    follow spec section 7; an office matching several lenses accumulates the
    matching bundles.
    """

    lens = set(_strings(observation.get("lens_tags")))
    domains = set(_strings(observation.get("visible_domains")))
    stance: list[str] = []
    concern: list[str] = []
    bias: list[str] = []
    risk: list[str] = []
    evidence_extra: list[str] = []

    # Fiscal lens, or a tight budget posture from the strategic feedback contract.
    if "fiscal_lens" in lens or "treasury" in domains or budget_posture in {"conserve", "emergency"}:
        stance.append("budget_caution")
        concern.append("treasury_strain")
        bias.extend(["prefer_low_cost", "prefer_fiscal_recovery"])
        risk.append("overspend_risk")
        evidence_extra.append("strategic_feedback:budget_posture")

    # Frontier / logistics / military lens.
    if lens & {"military_lens", "logistics_lens"} or domains & {"frontier_military", "army_logistics", "army_morale"}:
        stance.append("support_frontier_stabilization")
        concern.append("army_supply_pressure")
        bias.append("prefer_frontier_resupply")
        risk.append("frontier_readiness_risk")

    # Personnel lens (the personnel office); L046 recommendations, when present,
    # reinforce this office's speech but do not make other offices speak to it.
    if lens & {"personnel_lens", "office_lens"}:
        stance.append("personnel_review")
        concern.append("office_vacancy_or_fit")
        bias.append("consider_personnel_review")
        risk.append("bad_fit_risk")
        if has_personnel_recs:
            evidence_extra.append("personnel_recommendations:present")

    # Censorial / oversight lens.
    if lens & {"oversight_lens", "corruption_lens"}:
        stance.append("oversight_review")
        concern.append("corruption_or_redundancy")
        bias.append("consider_audit_or_censure")
        risk.append("repeated_order_risk")
        if duplicate_posture in {"avoid_redundancy", "wait_for_delivery"}:
            evidence_extra.append("strategic_feedback:duplicate_posture")

    # Ritual / legitimacy / local-order lens.
    if lens & {"legitimacy_lens", "local_unrest_lens"}:
        stance.append("legitimacy_review")
        concern.append("local_unrest_or_capital_legitimacy")
        bias.append("consider_legitimacy_cost")
        risk.append("legitimacy_risk")
        if capital_posture in {"threatened", "lost_or_relocated"}:
            evidence_extra.append("strategic_feedback:capital_posture")

    return stance, concern, bias, risk, evidence_extra


def _evidence_refs(observation: dict[str, Any], extra: list[str]) -> tuple[str, ...]:
    issue_id = str(observation.get("issue_id", ""))
    refs: list[str] = [f"issue:{issue_id}"] if issue_id else []
    # extra (strategic_feedback / audience refs) before generic visibility refs so
    # the meaningful provenance survives the cap.
    refs.extend(extra)
    for domain in _strings(observation.get("visible_domains"))[:2]:
        refs.append(f"office_visibility:{domain}")
    return _dedupe_cap(refs, _MAX_EVIDENCE_REFS)


def _audience_matches(
    signal: ImperialAudienceSignal, *, office_alias: str, issue_id: str, holder_alias: str | None
) -> bool:
    if signal.office_alias and signal.office_alias == office_alias:
        return True
    if signal.issue_id and signal.issue_id == issue_id:
        return True
    if signal.person_alias and holder_alias and signal.person_alias == holder_alias:
        return True
    return False


def _salience_key(speech: CabinetSpeech) -> tuple[int, int, int]:
    return (
        _CONFIDENCE_RANK.get(speech.confidence_band, 0),
        len(speech.risk_tags),
        len(speech.proposal_bias_tags),
    )


def _speech_to_dict(speech: CabinetSpeech) -> dict[str, Any]:
    data = asdict(speech)
    for key in ("stance_tags", "concern_tags", "proposal_bias_tags", "risk_tags", "evidence_refs"):
        data[key] = list(data[key])
    return data


def build_cabinet_deliberation_trace(
    world: dict[str, Any],
    alias_map: dict[str, Any],
    *,
    court_issue_context: dict | None = None,
    max_speeches: int = 8,
) -> dict[str, Any]:
    """Build a trace-only cabinet deliberation trace for blind ticketing.

    Deterministic (no LLM). Reads the alias-safe court issue observations plus
    the strategic feedback proposal contract and LiBu recommendation presence,
    and emits one compact ``CabinetSpeech`` per office that has a relevant lens.
    It never mutates world and enables no new actions.
    """

    # Lazy import avoids a module import cycle with ``blind_projection``.
    from ming_world_engine.agents.blind_projection import build_ming_strategic_feedback

    if court_issue_context is None:
        court_issue_context = build_court_issue_context(world, alias_map)
    observations = [
        obs
        for obs in (court_issue_context.get("issue_observations", []) if isinstance(court_issue_context, dict) else [])
        if isinstance(obs, dict)
    ]

    month = int(world.get("month", 0) or 0)
    contract = build_ming_strategic_feedback(world, alias_map).get("proposal_contract", {})
    budget_posture = str(contract.get("budget_posture", "normal"))
    duplicate_posture = str(contract.get("duplicate_posture", "normal"))
    capital_posture = str(contract.get("capital_posture", "normal"))
    has_personnel_recs = bool(build_libu_personnel_recommendations(world, alias_map).get("recommendations"))
    audience = projected_audience_signals(world, alias_map)

    speeches: list[CabinetSpeech] = []
    sequence = 1
    for observation in observations:
        stance, concern, bias, risk, evidence_extra = _office_speech_tags(
            observation,
            budget_posture=budget_posture,
            duplicate_posture=duplicate_posture,
            capital_posture=capital_posture,
            has_personnel_recs=has_personnel_recs,
        )
        if not (stance or concern or bias or risk):
            # Office has no relevant lens on this issue; it does not speak.
            continue
        holder = observation.get("holder_alias")
        office_alias = str(observation.get("office_alias", "OFF_UNKNOWN"))
        issue_id = str(observation.get("issue_id", ""))
        holder_alias = str(holder) if holder else None
        # Light audience-signal salience: augment a matching speech, never create
        # one; tags stay capped below so the ruler/player hint does not overpower
        # the office's own observation.
        for signal in audience:
            if not _audience_matches(
                signal, office_alias=office_alias, issue_id=issue_id, holder_alias=holder_alias
            ):
                continue
            if signal.signal_id:
                evidence_extra = [*evidence_extra, f"audience_signal:{signal.signal_id}"]
            for tag in signal.emphasis_tags:
                if tag.startswith(("prefer_", "consider_")):
                    bias = [*bias, tag]
                else:
                    concern = [*concern, tag]
        speeches.append(
            CabinetSpeech(
                speech_id=f"SP{sequence:03d}",
                month=month,
                issue_id=issue_id,
                office_alias=office_alias,
                holder_alias=holder_alias,
                stance_tags=_dedupe_cap(stance, _MAX_TAGS_PER_LIST),
                concern_tags=_dedupe_cap(concern, _MAX_TAGS_PER_LIST),
                proposal_bias_tags=_dedupe_cap(bias, _MAX_TAGS_PER_LIST),
                risk_tags=_dedupe_cap(risk, _MAX_TAGS_PER_LIST),
                evidence_refs=_evidence_refs(observation, evidence_extra),
                confidence_band=str(observation.get("confidence_band", "low")),
                trace_only=True,
            )
        )
        sequence += 1

    limit = max(0, int(max_speeches))
    indexed = list(enumerate(speeches))
    top = sorted(indexed, key=lambda item: _salience_key(item[1]), reverse=True)[:limit]
    displayed = [speech for _, speech in sorted(top, key=lambda item: item[0])]

    return {
        "trace_only": True,
        "speeches": [_speech_to_dict(speech) for speech in displayed],
        "rules": [
            "cabinet speeches are trace-only",
            "speeches do not enable actions",
            "validator still owns legality",
        ],
    }


__all__ = [
    "CabinetSpeech",
    "build_cabinet_deliberation_trace",
]
