"""Office cards for LLM-facing context packets.

Office cards describe formal authority and information access. They are
context only; deterministic validators still decide what can execute.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

from .advisors import ADVISORS


@dataclass(frozen=True)
class OfficeCard:
    office_id: str
    title: str
    rank: int
    office_type: str
    authority_scope: list[str]
    can_draft_edicts: bool
    can_execute: bool
    information_access: list[str]
    efficiency_bonus: dict[str, float]
    political_risk: dict[str, float]


OFFICE_REGISTRY: dict[str, OfficeCard] = {
    "emperor": OfficeCard(
        office_id="emperor",
        title="Emperor",
        rank=0,
        office_type="court",
        authority_scope=["all_ming"],
        can_draft_edicts=True,
        can_execute=False,
        information_access=["court", "filtered_reports", "approved_debug_ui"],
        efficiency_bonus={"coordination": 0.0},
        political_risk={"court": 0.0},
    ),
    "grand_secretary": OfficeCard(
        office_id="grand_secretary",
        title="Grand Secretary",
        rank=1,
        office_type="civil",
        authority_scope=["court", "coordination"],
        can_draft_edicts=True,
        can_execute=False,
        information_access=["court", "policy", "consensus", "filtered_reports"],
        efficiency_bonus={"coordination": 0.1},
        political_risk={"court": 0.35},
    ),
    "hubu_shangshu": OfficeCard(
        office_id="hubu_shangshu",
        title="Minister of Revenue",
        rank=1,
        office_type="civil",
        authority_scope=["fiscal", "tax", "pay"],
        can_draft_edicts=True,
        can_execute=False,
        information_access=["fiscal_filtered", "liao_pay", "tax_pressure"],
        efficiency_bonus={"fiscal": 0.05},
        political_risk={"court": 0.3, "tax": 0.35},
    ),
    "bingbu_shangshu": OfficeCard(
        office_id="bingbu_shangshu",
        title="Minister of War",
        rank=1,
        office_type="military",
        authority_scope=["armies", "frontier", "logistics"],
        can_draft_edicts=True,
        can_execute=False,
        information_access=["army_filtered", "frontier_reports", "battle_log"],
        efficiency_bonus={"military": 0.05},
        political_risk={"court": 0.35, "frontier": 0.45},
    ),
    "silijian_bingbi": OfficeCard(
        office_id="silijian_bingbi",
        title="Director of Ceremonial",
        rank=2,
        office_type="eunuch",
        authority_scope=["inner_court", "urgent_execution"],
        can_draft_edicts=True,
        can_execute=False,
        information_access=["inner_court", "risk_bands", "hard_measure_reference"],
        efficiency_bonus={"urgent_execution": 0.15},
        political_risk={"court": 0.65, "inner_court": 0.5},
    ),
    "local_governor": OfficeCard(
        office_id="local_governor",
        title="Local Governor",
        rank=3,
        office_type="civil",
        authority_scope=["assigned_region"],
        can_draft_edicts=False,
        can_execute=False,
        information_access=["local_observed", "local_events", "court_public_bands"],
        efficiency_bonus={"local_administration": 0.05},
        political_risk={"local": 0.25},
    ),
    "military_governor": OfficeCard(
        office_id="military_governor",
        title="Military Governor",
        rank=3,
        office_type="military",
        authority_scope=["assigned_region", "field_armies"],
        can_draft_edicts=False,
        can_execute=False,
        information_access=["local_observed", "army_readiness", "battle_log"],
        efficiency_bonus={"military": 0.1},
        political_risk={"local": 0.45, "court": 0.35},
    ),
    "frontier_commander": OfficeCard(
        office_id="frontier_commander",
        title="Frontier Commander",
        rank=4,
        office_type="military",
        authority_scope=["frontier_zone", "assigned_army"],
        can_draft_edicts=False,
        can_execute=False,
        information_access=["frontier_observed", "army_readiness", "battle_log"],
        efficiency_bonus={"frontier": 0.1},
        political_risk={"frontier": 0.5, "court": 0.4},
    ),
    "fanzhen_leader": OfficeCard(
        office_id="fanzhen_leader",
        title="Semi-autonomous Regional Leader",
        rank=5,
        office_type="regional",
        authority_scope=["own_region", "own_forces"],
        can_draft_edicts=False,
        can_execute=False,
        information_access=["own_region", "own_forces", "limited_court_public"],
        efficiency_bonus={"own_forces": 0.2},
        political_risk={"autonomy": 0.8, "court": 0.6},
    ),
}

ADVISOR_OFFICES: dict[str, str] = {
    "advisor:neige": "grand_secretary",
    "advisor:hubu": "hubu_shangshu",
    "advisor:bingbu": "bingbu_shangshu",
    "advisor:silijian": "silijian_bingbi",
    "neige": "grand_secretary",
    "hubu": "hubu_shangshu",
    "bingbu": "bingbu_shangshu",
    "silijian": "silijian_bingbi",
}


def _jsonable_office(card: OfficeCard) -> dict[str, Any]:
    data = asdict(card)
    data["authority_scope"] = list(data["authority_scope"])
    data["information_access"] = list(data["information_access"])
    data["efficiency_bonus"] = {
        str(key): round(float(value), 3) for key, value in data["efficiency_bonus"].items()
    }
    data["political_risk"] = {
        str(key): round(float(value), 3) for key, value in data["political_risk"].items()
    }
    return data


def get_office_card(office_id: str) -> dict[str, Any]:
    """Return an office card by id, falling back to local governor."""

    card = OFFICE_REGISTRY.get(office_id) or OFFICE_REGISTRY["local_governor"]
    return _jsonable_office(card)


def office_card_for_advisor(advisor_id: str) -> dict[str, Any]:
    """Map a court advisor id to its formal office card."""

    normalized = advisor_id
    if advisor_id.startswith("advisor:"):
        normalized = advisor_id.split(":", 1)[1]
    if normalized in ADVISORS:
        return get_office_card(ADVISOR_OFFICES.get(normalized, "grand_secretary"))
    return get_office_card(ADVISOR_OFFICES.get(advisor_id, "grand_secretary"))


def _resolve_character(debug: dict[str, Any], character_id_or_name: str) -> tuple[str | None, dict[str, Any] | None]:
    characters = debug.get("characters", {})
    if character_id_or_name in characters and isinstance(characters[character_id_or_name], dict):
        return character_id_or_name, characters[character_id_or_name]
    for character_id, character in characters.items():
        if isinstance(character, dict) and character.get("name") == character_id_or_name:
            return str(character_id), character
    officials = debug.get("officials", {})
    official = officials.get(character_id_or_name)
    if isinstance(official, dict):
        character_id = official.get("character_id")
        character = characters.get(character_id)
        if isinstance(character, dict):
            return str(character_id), character
    return None, None


def office_card_for_character(debug: dict[str, Any], character_id_or_name: str) -> dict[str, Any]:
    """Infer a conservative office card for a character or official name."""

    if character_id_or_name == "emperor":
        return get_office_card("emperor")
    if character_id_or_name.startswith("advisor:"):
        return office_card_for_advisor(character_id_or_name)
    if character_id_or_name.startswith("power:"):
        return get_office_card("fanzhen_leader")

    character_id, character = _resolve_character(debug, character_id_or_name)
    if character is None:
        return get_office_card("local_governor")

    tags = set(character.get("tags", ()) or ())
    office_type = str(character.get("office_type", ""))
    office = str(character.get("office", ""))
    if "fanzhen" in tags:
        return get_office_card("fanzhen_leader")
    if "frontier" in tags or "frontier" in office.lower():
        return get_office_card("frontier_commander")
    if office_type == "military":
        return get_office_card("military_governor")
    if "local_official" in tags or character_id is not None:
        return get_office_card("local_governor")
    return get_office_card("local_governor")


__all__ = [
    "ADVISOR_OFFICES",
    "OFFICE_REGISTRY",
    "OfficeCard",
    "get_office_card",
    "office_card_for_advisor",
    "office_card_for_character",
]
