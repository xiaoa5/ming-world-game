"""Blind, read-only context builders for bounded deliberation judgments.

The provider sees only session-scoped aliases, named observation bands and
structured memory metadata.  Canonical entity names, exact world values and
the alias reverse map remain on the trusted side of the boundary.
"""

from __future__ import annotations

from collections.abc import Mapping
from hashlib import sha256
import json
from math import isfinite
import re
from typing import Any

from ming_world_engine.agents.blind_alias import (
    alias_character,
    alias_office,
    alias_region,
    build_blind_alias_map,
)
from ming_world_engine.agents.blind_tokens import assert_no_forbidden_decision_tokens
from ming_world_engine.agents.dialogue_memory import own_memory_briefing
from ming_world_engine.agents.deliberation_text_safety import (
    DeliberationTextSafetyError,
    MAX_DELIBERATION_ARGUMENT_CHARS,
    canonicalize_deliberation_argument as _canonicalize_deliberation_argument,
    contains_endpoint_or_secret_shape,
    render_deliberation_argument_for_prompt,
)
from ming_world_engine.deliberation.central_authorization import (
    CENTRAL_SEAT_TO_OFFICE,
    POLICY_CENTRAL_COUNCIL_REGISTRY,
)
from ming_world_engine.deliberation.action_governance import (
    get_action_governance_spec,
    get_local_assistance_spec,
)
from ming_world_engine.deliberation.local_cooperation import (
    LOCAL_ASSISTANCE_SCHEMA_VERSION,
    LOCAL_COOPERATION_SPECS,
)
from ming_world_engine.deliberation.specs import (
    QINGZHANG_PROCEDURE,
    get_central_procedure,
)
from ming_world_engine.deliberation.policy_registry import (
    get_active_policy_authorization_spec,
)
from ming_world_engine.domain.regions import REGION_ALIASES, canonical_region_id
from ming_world_engine.domain.symbols import from_core_region_id


DELIBERATION_CONTEXT_SCHEMA_NAME = "mwe.deliberation_judgment_context"
DELIBERATION_CONTEXT_SCHEMA_VERSION = 1
POLICY_DELIBERATION_CONTEXT_SCHEMA_NAME = "mwe.policy_deliberation_judgment_context"
POLICY_DELIBERATION_CONTEXT_SCHEMA_VERSION = 1

POLICY_ALIAS = "POLICY01"
CUT_STIPENDS_POLICY_ALIAS = "POLICY02"
AUDIT_EXEMPTION_POLICY_ALIAS = "POLICY03"
ACTION_ALIAS = "ACTION01"
PRINCIPAL_ALIAS = "PRINCIPAL"
PROCEDURE_ALIAS = "PROCEDURE01"

_FORMAL_LOCAL_TALKS_PER_SESSION = 2

CENTRAL_INTERESTS_BY_SEAT: Mapping[str, tuple[str, ...]] = {
    "office:grand_secretary": (
        "administrative_feasibility",
        "procedural_legitimacy",
        "fiscal_capacity",
        "local_stability",
    ),
    "office:revenue_minister": (
        "fiscal_capacity",
        "administrative_feasibility",
        "implementation_cost",
        "anti_corruption",
    ),
    "office:censor_in_chief": (
        "anti_corruption",
        "procedural_legitimacy",
        "orthodoxy",
        "personal_offense",
    ),
}

CUT_STIPENDS_CENTRAL_INTERESTS_BY_SEAT: Mapping[str, tuple[str, ...]] = {
    "office:grand_secretary": (
        "administrative_feasibility",
        "procedural_legitimacy",
        "fiscal_capacity",
        "orthodoxy",
    ),
    "office:revenue_minister": (
        "fiscal_capacity",
        "administrative_feasibility",
        "implementation_cost",
        "anti_corruption",
    ),
    "office:rites_minister": (
        "orthodoxy",
        "procedural_legitimacy",
        "fiscal_capacity",
        "personal_offense",
    ),
    "office:censor_in_chief": (
        "anti_corruption",
        "procedural_legitimacy",
        "fiscal_capacity",
        "orthodoxy",
    ),
}

POLICY_ALIASES: Mapping[str, str] = {
    "land_survey": POLICY_ALIAS,
    "cut_stipends": CUT_STIPENDS_POLICY_ALIAS,
    "audit_exemption": AUDIT_EXEMPTION_POLICY_ALIAS,
}

POLICY_CENTRAL_INTERESTS: Mapping[
    str, Mapping[str, tuple[str, ...]]
] = {
    "land_survey": CENTRAL_INTERESTS_BY_SEAT,
    "cut_stipends": CUT_STIPENDS_CENTRAL_INTERESTS_BY_SEAT,
    "audit_exemption": CENTRAL_INTERESTS_BY_SEAT,
}

LOCAL_CIVIL_GOVERNOR_INTERESTS: tuple[str, ...] = (
    "staffing_capacity",
    "local_unrest",
    "elite_backlash",
    "local_credit",
    "implementation_cost",
)

# Named, locked thresholds.  The model receives only the resulting label.
TREASURY_LOW_BELOW = 100.0
TREASURY_HIGH_AT_LEAST = 250.0
HIDDEN_LAND_LOW_BELOW = 15.0
HIDDEN_LAND_HIGH_AT_LEAST = 40.0
UNREST_LOW_BELOW = 25.0
UNREST_HIGH_AT_LEAST = 60.0
BUREAUCRACY_LOW_BELOW = 0.35
BUREAUCRACY_HIGH_AT_LEAST = 0.70
REFORM_CLIMATE_LOW_BELOW = 35.0
REFORM_CLIMATE_HIGH_AT_LEAST = 65.0
ORTHODOXY_RESISTANCE_LOW_BELOW = 35.0
ORTHODOXY_RESISTANCE_HIGH_AT_LEAST = 65.0

_ACTIVE_CENTRAL_KEY = "active_central_deliberation"
_ACTIVE_LOCAL_KEY = "active_local_cooperation"

_POLICY_TERMS: tuple[str, ...] = (
    "land_survey",
    "qingzhang",
    "清丈",
)
_PRINCIPAL_TERMS: tuple[str, ...] = (
    "the emperor",
    "emperor",
    "皇帝",
    "天子",
    "圣上",
    "陛下",
)
_PROCEDURE_TERMS: tuple[str, ...] = (
    "ming.qingzhang",
    "central authorization",
    "local cooperation",
    "authorization grant",
    "开放游说",
    "地方协作",
    "中旨强推",
    "召开廷议",
    "内阁",
    "廷议",
    "票拟",
    "旨意",
    "表决",
    "投票",
    "授权",
    "请行",
    "游说",
    "grant",
)


class DeliberationContextError(ValueError):
    """A deterministic context-boundary failure with a stable code."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = str(code)


def canonicalize_deliberation_argument(value: object) -> str:
    """Expose argument canonicalization through the context error contract."""

    try:
        return _canonicalize_deliberation_argument(value)
    except DeliberationTextSafetyError as exc:
        raise DeliberationContextError(exc.code, str(exc)) from exc


def session_seed(session_id: str) -> int:
    """Return the stable SHA-256 seed for one deliberation session."""

    clean = str(session_id)
    if not clean:
        raise DeliberationContextError(
            "invalid_session_id", "session_id must not be empty"
        )
    return int.from_bytes(sha256(clean.encode("utf-8")).digest()[:8], "big")


def build_session_alias_map(
    world: Mapping[str, Any], *, session_id: str
) -> dict[str, Any]:
    """Build the trusted alias map for a session without mutating ``world``."""

    digest = sha256(str(session_id).encode("utf-8")).hexdigest()[:16]
    return build_blind_alias_map(
        world,  # type: ignore[arg-type] -- the builder only relies on Mapping.get
        seed=session_seed(session_id),
        run_id=f"deliberation:{digest}",
    )


def _finite_number(value: object) -> float | None:
    if type(value) not in (int, float):
        return None
    number = float(value)
    return number if isfinite(number) else None


def _numeric_band(value: object, *, low_below: float, high_at_least: float) -> str:
    number = _finite_number(value)
    if number is None:
        return "unknown"
    if number < low_below:
        return "low"
    if number >= high_at_least:
        return "high"
    return "medium"


def band_treasury(value: object) -> str:
    return _numeric_band(
        value,
        low_below=TREASURY_LOW_BELOW,
        high_at_least=TREASURY_HIGH_AT_LEAST,
    )


def band_hidden_land(value: object) -> str:
    return _numeric_band(
        value,
        low_below=HIDDEN_LAND_LOW_BELOW,
        high_at_least=HIDDEN_LAND_HIGH_AT_LEAST,
    )


def band_unrest(value: object) -> str:
    return _numeric_band(
        value,
        low_below=UNREST_LOW_BELOW,
        high_at_least=UNREST_HIGH_AT_LEAST,
    )


def band_bureaucracy(value: object) -> str:
    return _numeric_band(
        value,
        low_below=BUREAUCRACY_LOW_BELOW,
        high_at_least=BUREAUCRACY_HIGH_AT_LEAST,
    )


def band_reform_climate(value: object) -> str:
    return _numeric_band(
        value,
        low_below=REFORM_CLIMATE_LOW_BELOW,
        high_at_least=REFORM_CLIMATE_HIGH_AT_LEAST,
    )


def band_orthodoxy_resistance(value: object) -> str:
    return _numeric_band(
        value,
        low_below=ORTHODOXY_RESISTANCE_LOW_BELOW,
        high_at_least=ORTHODOXY_RESISTANCE_HIGH_AT_LEAST,
    )


def _mapping(value: object) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _entity_replacements(
    world: Mapping[str, Any], alias_map: Mapping[str, Any]
) -> dict[str, str]:
    replacements: dict[str, str] = {}

    def add(token: object, replacement: object) -> None:
        clean = str(token or "").strip()
        target = str(replacement or "").strip()
        if clean and target:
            replacements.setdefault(clean, target)

    region_aliases = _mapping(alias_map.get("region_to_alias"))
    for region_id, blind_alias in region_aliases.items():
        add(region_id, blind_alias)
    for entry in REGION_ALIASES:
        blind_alias = region_aliases.get(canonical_region_id(entry.canonical))
        if blind_alias:
            add(entry.alias, blind_alias)

    for category in ("character", "office", "power", "army", "weapon"):
        mapping = _mapping(alias_map.get(f"{category}_to_alias"))
        for canonical, blind_alias in mapping.items():
            add(canonical, blind_alias)

    for power_id, record in _mapping(world.get("powers")).items():
        blind_alias = _mapping(alias_map.get("power_to_alias")).get(power_id)
        if blind_alias and isinstance(record, Mapping):
            add(record.get("name"), blind_alias)
    for army_id, record in _mapping(world.get("armies")).items():
        blind_alias = _mapping(alias_map.get("army_to_alias")).get(army_id)
        if blind_alias and isinstance(record, Mapping):
            add(record.get("name"), blind_alias)
    for character_id, record in _mapping(world.get("characters")).items():
        blind_alias = _mapping(alias_map.get("character_to_alias")).get(character_id)
        if blind_alias and isinstance(record, Mapping):
            add(record.get("name"), blind_alias)

    # Common surface forms whose canonical entity is already registered.
    ming_alias = _mapping(alias_map.get("power_to_alias")).get("ming")
    if ming_alias:
        for token in ("大明", "Ming"):
            add(token, ming_alias)
    houjin_alias = _mapping(alias_map.get("power_to_alias")).get("houjin")
    if houjin_alias:
        for token in ("后金", "满洲", "Jurchen", "Manchu", "Qing"):
            add(token, houjin_alias)

    li_alias = _mapping(alias_map.get("character_to_alias")).get("li_zicheng")
    if li_alias:
        add("Li Zicheng", li_alias)

    cannon_alias = _mapping(alias_map.get("weapon_to_alias")).get("火炮")
    if cannon_alias:
        add("红衣大炮", cannon_alias)
        add("红夷大炮", cannon_alias)

    office_aliases = _mapping(alias_map.get("office_to_alias"))
    for short, office_id in (
        ("首辅", "内阁首辅"),
        ("户部", "户部尚书"),
        ("兵部", "兵部尚书"),
        ("司礼监", "司礼监掌印"),
    ):
        blind_alias = office_aliases.get(office_id)
        if blind_alias:
            add(short, blind_alias)

    for term in _POLICY_TERMS:
        add(term, POLICY_ALIAS)
    for term in _PRINCIPAL_TERMS:
        add(term, PRINCIPAL_ALIAS)
    for term in _PROCEDURE_TERMS:
        add(term, PROCEDURE_ALIAS)
    return replacements


def _longest_replacement(text: str, replacements: Mapping[str, str]) -> str:
    if not replacements:
        return text
    ordered = sorted(replacements, key=lambda item: (-len(item), item.casefold(), item))
    by_folded = {item.casefold(): replacements[item] for item in ordered}
    pattern = re.compile("|".join(re.escape(item) for item in ordered), re.IGNORECASE)
    return pattern.sub(lambda match: by_folded[match.group(0).casefold()], text)


def blind_player_argument(
    player_argument: object,
    *,
    alias_map: Mapping[str, Any],
    world: Mapping[str, Any] | None = None,
    extra_replacements: Mapping[str, str] | None = None,
) -> str:
    """Apply deterministic longest-match entity/procedure replacement."""

    canonical = canonicalize_deliberation_argument(player_argument)
    clean = render_deliberation_argument_for_prompt(canonical)
    replacements = _entity_replacements(world or {}, alias_map)
    for token, replacement in (extra_replacements or {}).items():
        clean_token = str(token).strip()
        clean_replacement = str(replacement).strip()
        if clean_token and clean_replacement:
            replacements.setdefault(clean_token, clean_replacement)
    blinded = _longest_replacement(clean, replacements)
    if contains_endpoint_or_secret_shape(blinded):
        raise DeliberationContextError(
            "blind_context_error",
            "player argument contains endpoint or secret metadata",
        )
    assert_no_forbidden_decision_tokens(blinded)
    return blinded


def _blind_memory(
    memory: Mapping[str, Any],
    *,
    world: Mapping[str, Any],
    alias_map: Mapping[str, Any],
    extra_replacements: Mapping[str, str] | None = None,
) -> dict[str, list[dict[str, Any]]]:
    result: dict[str, list[dict[str, Any]]] = {
        "person_notes": [],
        "office_notes": [],
    }
    for scope in result:
        rows = memory.get(scope, [])
        if not isinstance(rows, list):
            continue
        for raw in rows:
            if not isinstance(raw, Mapping):
                continue
            month = raw.get("month", 0)
            if type(month) is not int:
                month = 0
            result[scope].append(
                {
                    "month": month,
                    "kind": blind_player_argument(
                        raw.get("kind", ""),
                        alias_map=alias_map,
                        world=world,
                        extra_replacements=extra_replacements,
                    ),
                    "outcome": str(raw.get("outcome", "none")),
                }
            )
    return result


def _observed_bands(
    world: Mapping[str, Any], *, target_region_id: str
) -> dict[str, str]:
    province = _mapping(_mapping(world.get("provinces")).get(target_region_id))
    consensus = _mapping(world.get("consensus"))
    return {
        "treasury": band_treasury(world.get("treasury")),
        "hidden_land": band_hidden_land(province.get("hidden_base")),
        "unrest": band_unrest(province.get("unrest")),
        "bureaucracy": band_bureaucracy(province.get("bureaucracy")),
        "reform_climate": band_reform_climate(consensus.get("reform")),
        "orthodoxy_resistance": band_orthodoxy_resistance(consensus.get("orthodoxy")),
    }


def _national_metric(world: Mapping[str, Any], field: str) -> float | None:
    values: list[float] = []
    for value in _mapping(world.get("provinces")).values():
        if not isinstance(value, Mapping):
            continue
        raw = value.get(field)
        if type(raw) in (int, float) and isfinite(float(raw)):
            values.append(float(raw))
    if not values:
        return None
    return sum(values) / len(values)


def _policy_observed_bands(world: Mapping[str, Any]) -> dict[str, str]:
    """Return national-only bands; no operation target exists at this stage."""

    consensus = _mapping(world.get("consensus"))
    return {
        "treasury": band_treasury(world.get("treasury")),
        "national_hidden_land": band_hidden_land(
            _national_metric(world, "hidden_base")
        ),
        "national_unrest": band_unrest(_national_metric(world, "unrest")),
        "national_bureaucracy": band_bureaucracy(
            _national_metric(world, "bureaucracy")
        ),
        "reform_climate": band_reform_climate(consensus.get("reform")),
        "orthodoxy_resistance": band_orthodoxy_resistance(consensus.get("orthodoxy")),
    }


def _memory_for_official(
    world: Mapping[str, Any],
    *,
    holder_id: str,
    office_id: str,
    alias_map: Mapping[str, Any],
    extra_replacements: Mapping[str, str] | None = None,
) -> dict[str, list[dict[str, Any]]]:
    npc_memory = world.get("npc_memory")
    source = npc_memory if isinstance(npc_memory, dict) else {}
    briefing = own_memory_briefing(
        source,
        character_id=holder_id,
        office_id=office_id,
        include_text=False,
    )
    return _blind_memory(
        briefing,
        world=world,
        alias_map=alias_map,
        extra_replacements=extra_replacements,
    )


def _base_context(
    world: Mapping[str, Any],
    *,
    session_id: str,
    target_region_id: str,
    seat_id: str,
    office_id: str,
    holder_id: str,
    scope: str,
    stance: object,
    hardened: object,
    talks_remaining: int,
    interests: tuple[str, ...],
    player_argument: object,
    procedure_code_key: str = "policy_code",
    procedure_code: str = POLICY_ALIAS,
    extra_replacements: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    alias_map = build_session_alias_map(world, session_id=session_id)
    try:
        office_blind = alias_office(alias_map, office_id)
        holder_blind = alias_character(alias_map, holder_id)
        region_blind = alias_region(alias_map, target_region_id)
    except ValueError as exc:
        raise DeliberationContextError("blind_alias_error", str(exc)) from exc
    context = {
        "schema": {
            "name": DELIBERATION_CONTEXT_SCHEMA_NAME,
            "version": DELIBERATION_CONTEXT_SCHEMA_VERSION,
        },
        "procedure": {
            procedure_code_key: procedure_code,
            "target_region_alias": region_blind,
        },
        "official": {
            "seat_id": str(seat_id),
            "office_alias": office_blind,
            "holder_alias": holder_blind,
            "scope": scope,
        },
        "state": {
            "stance": int(stance),
            "hardened": bool(hardened),
            "talks_remaining": max(0, int(talks_remaining)),
        },
        "interests": list(interests),
        "observed_bands": _observed_bands(world, target_region_id=target_region_id),
        "memory": _memory_for_official(
            world,
            holder_id=holder_id,
            office_id=office_id,
            alias_map=alias_map,
            extra_replacements=extra_replacements,
        ),
        "player_argument": blind_player_argument(
            player_argument,
            alias_map=alias_map,
            world=world,
            extra_replacements=extra_replacements,
        ),
        "safety": {
            "may_only_judge_argument_effect": True,
            "may_not_vote": True,
            "may_not_authorize": True,
            "may_not_execute": True,
        },
    }
    assert_no_forbidden_decision_tokens(
        json.dumps(context, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    )
    return context


def build_central_deliberation_context(
    world: Mapping[str, Any],
    *,
    seat_id: str,
    player_argument: object,
) -> dict[str, Any]:
    """Build the exact central context from the active lobbying session."""

    active = world.get(_ACTIVE_CENTRAL_KEY)
    if not isinstance(active, Mapping):
        raise DeliberationContextError(
            "no_active_central_session", "no central session is active"
        )
    state = active.get("state")
    if not isinstance(state, Mapping):
        raise DeliberationContextError(
            "invalid_central_session", "central state is missing"
        )
    seats = state.get("seats")
    seat = (
        next(
            (
                row
                for row in seats
                if isinstance(row, Mapping) and row.get("seat_id") == seat_id
            ),
            None,
        )
        if isinstance(seats, list)
        else None
    )
    if not isinstance(seat, Mapping):
        raise DeliberationContextError(
            "unknown_central_seat", f"unknown central seat {seat_id!r}"
        )
    if seat.get("present") is not True:
        raise DeliberationContextError(
            "vacant_central_seat", "central seat is not occupied"
        )
    holder_id = str(seat.get("holder_id", ""))
    office_id = CENTRAL_SEAT_TO_OFFICE.get(seat_id)
    if not holder_id or office_id is None:
        raise DeliberationContextError(
            "invalid_central_seat", "central seat metadata is invalid"
        )
    grant_scope = state.get("grant_scope")
    targets = (
        grant_scope.get("target_ids") if isinstance(grant_scope, Mapping) else None
    )
    if (
        not isinstance(targets, list)
        or len(targets) != 1
        or type(targets[0]) is not str
    ):
        raise DeliberationContextError(
            "invalid_central_target", "central target scope is invalid"
        )
    try:
        target_region_id = from_core_region_id(targets[0])
    except ValueError as exc:
        raise DeliberationContextError("invalid_central_target", str(exc)) from exc
    talks_used = seat.get("talks_used", 0)
    if type(talks_used) is not int:
        raise DeliberationContextError("invalid_central_state", "talks_used is invalid")
    return _base_context(
        world,
        session_id=str(state.get("session_id", active.get("session_id", ""))),
        target_region_id=target_region_id,
        seat_id=seat_id,
        office_id=office_id,
        holder_id=holder_id,
        scope="central",
        stance=seat.get("stance", 0),
        hardened=seat.get("hardened", False),
        talks_remaining=QINGZHANG_PROCEDURE.talks_per_seat - talks_used,
        interests=CENTRAL_INTERESTS_BY_SEAT[seat_id],
        player_argument=player_argument,
    )


def build_policy_deliberation_context(
    world: Mapping[str, Any],
    *,
    seat_id: str,
    player_argument: object,
) -> dict[str, Any]:
    """Build an exact registered policy context without manufacturing a region."""

    active = world.get(_ACTIVE_CENTRAL_KEY)
    if not isinstance(active, Mapping):
        raise DeliberationContextError(
            "no_active_central_session", "no central session is active"
        )
    state = active.get("state")
    if not isinstance(state, Mapping):
        raise DeliberationContextError(
            "invalid_central_session", "central state is missing"
        )
    grant_scope = state.get("grant_scope")
    targets = (
        grant_scope.get("target_ids") if isinstance(grant_scope, Mapping) else None
    )
    if (
        not isinstance(grant_scope, Mapping)
        or grant_scope.get("kind") != "policy"
        or not isinstance(targets, list)
        or len(targets) != 1
        or type(targets[0]) is not str
    ):
        raise DeliberationContextError(
            "invalid_central_policy", "central policy scope is invalid"
        )
    policy_id = targets[0]
    try:
        policy = get_active_policy_authorization_spec(policy_id)
        council = POLICY_CENTRAL_COUNCIL_REGISTRY[policy_id]
        procedure = get_central_procedure(
            str(state.get("procedure_id", "")),
            state.get("procedure_version"),
        )
        policy_code = POLICY_ALIASES[policy_id]
        interests_by_seat = POLICY_CENTRAL_INTERESTS[policy_id]
    except (KeyError, TypeError, ValueError) as exc:
        raise DeliberationContextError(
            "invalid_central_policy", "central policy scope is invalid"
        ) from exc
    if (
        policy.procedure_id != procedure.procedure_id
        or policy.procedure_version != procedure.version
        or council.procedure_id != procedure.procedure_id
        or council.procedure_version != procedure.version
        or tuple(council.seat_to_office) != procedure.council_order
        or tuple(interests_by_seat) != procedure.council_order
    ):
        raise DeliberationContextError(
            "invalid_central_policy", "central policy scope is invalid"
        )
    seats = state.get("seats")
    seat = (
        next(
            (
                row
                for row in seats
                if isinstance(row, Mapping) and row.get("seat_id") == seat_id
            ),
            None,
        )
        if isinstance(seats, list)
        else None
    )
    if not isinstance(seat, Mapping):
        raise DeliberationContextError(
            "unknown_central_seat", f"unknown central seat {seat_id!r}"
        )
    if seat.get("present") is not True:
        raise DeliberationContextError(
            "vacant_central_seat", "central seat is not occupied"
        )
    holder_id = str(seat.get("holder_id", ""))
    office_id = council.seat_to_office.get(seat_id)
    if not holder_id or office_id is None:
        raise DeliberationContextError(
            "invalid_central_seat", "central seat metadata is invalid"
        )
    talks_used = seat.get("talks_used", 0)
    if type(talks_used) is not int:
        raise DeliberationContextError("invalid_central_state", "talks_used is invalid")
    session_id = str(state.get("session_id", active.get("session_id", "")))
    alias_map = build_session_alias_map(world, session_id=session_id)
    try:
        office_blind = alias_office(alias_map, office_id)
        holder_blind = alias_character(alias_map, holder_id)
    except ValueError as exc:
        raise DeliberationContextError("blind_alias_error", str(exc)) from exc
    policy_replacements = {
        procedure.procedure_id: PROCEDURE_ALIAS,
        procedure.grant.capability: policy_code,
        policy.policy_id: policy_code,
        policy.title: policy_code,
    }
    context = {
        "schema": {
            "name": POLICY_DELIBERATION_CONTEXT_SCHEMA_NAME,
            "version": POLICY_DELIBERATION_CONTEXT_SCHEMA_VERSION,
        },
        "procedure": {"policy_code": policy_code},
        "official": {
            "seat_id": str(seat_id),
            "office_alias": office_blind,
            "holder_alias": holder_blind,
            "scope": "central",
        },
        "state": {
            "stance": int(seat.get("stance", 0)),
            "hardened": bool(seat.get("hardened", False)),
            "talks_remaining": max(
                0, procedure.talks_per_seat - talks_used
            ),
        },
        "interests": list(interests_by_seat[seat_id]),
        "observed_bands": _policy_observed_bands(world),
        "memory": _memory_for_official(
            world,
            holder_id=holder_id,
            office_id=office_id,
            alias_map=alias_map,
            extra_replacements=policy_replacements,
        ),
        "player_argument": blind_player_argument(
            player_argument,
            alias_map=alias_map,
            world=world,
            extra_replacements=policy_replacements,
        ),
        "safety": {
            "may_only_judge_argument_effect": True,
            "may_not_vote": True,
            "may_not_authorize": True,
            "may_not_execute": True,
        },
    }
    assert_no_forbidden_decision_tokens(
        json.dumps(context, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    )
    return context


def build_local_deliberation_context(
    world: Mapping[str, Any],
    *,
    player_argument: object,
) -> dict[str, Any]:
    """Build the exact local context from the active cooperation session."""

    active = world.get(_ACTIVE_LOCAL_KEY)
    if not isinstance(active, Mapping):
        raise DeliberationContextError(
            "no_active_local_session", "no local session is active"
        )
    state = active.get("state")
    if not isinstance(state, Mapping):
        raise DeliberationContextError(
            "invalid_local_session", "local state is missing"
        )
    session_id = str(state.get("session_id", ""))
    target_region_id = str(state.get("target_region_id", ""))
    office_id = str(state.get("office_id", ""))
    holder_id = str(state.get("holder_id", ""))
    schema_version = state.get("schema_version")
    formal_v3 = schema_version == LOCAL_ASSISTANCE_SCHEMA_VERSION
    local_id_key = "action_id" if formal_v3 else "policy_kind"
    local_id = str(state.get(local_id_key, ""))
    if not all((session_id, target_region_id, office_id, holder_id, local_id)):
        raise DeliberationContextError(
            "invalid_local_session", "local session metadata is invalid"
        )
    if formal_v3:
        try:
            assistance = get_local_assistance_spec(local_id)
            action = get_action_governance_spec(assistance.action_id)
        except ValueError as exc:
            raise DeliberationContextError(
                "unsupported_local_action", "local action is not registered"
            ) from exc
        talks_limit = _FORMAL_LOCAL_TALKS_PER_SESSION
        procedure_code_key = "action_code"
        procedure_code = ACTION_ALIAS
        extra_replacements = {
            assistance.action_id: ACTION_ALIAS,
            action.action_kind: ACTION_ALIAS,
        }
    else:
        spec = LOCAL_COOPERATION_SPECS.get(local_id)
        if spec is None:
            raise DeliberationContextError(
                "unsupported_local_policy", "local policy is not registered"
            )
        talks_limit = spec.talks_per_session
        procedure_code_key = "policy_code"
        procedure_code = POLICY_ALIAS
        extra_replacements = None
    talks_used = state.get("talks_used", 0)
    if type(talks_used) is not int:
        raise DeliberationContextError("invalid_local_state", "talks_used is invalid")
    return _base_context(
        world,
        session_id=session_id,
        target_region_id=target_region_id,
        seat_id="local_civil_governor",
        office_id=office_id,
        holder_id=holder_id,
        scope="local",
        stance=state.get("stance", 0),
        hardened=state.get("hardened", False),
        talks_remaining=talks_limit - talks_used,
        interests=LOCAL_CIVIL_GOVERNOR_INTERESTS,
        player_argument=player_argument,
        procedure_code_key=procedure_code_key,
        procedure_code=procedure_code,
        extra_replacements=extra_replacements,
    )


# Short aliases for callers that name the provider operation rather than the
# institutional stream.
build_central_judgment_context = build_central_deliberation_context
build_policy_judgment_context = build_policy_deliberation_context
build_local_judgment_context = build_local_deliberation_context


__all__ = [
    "AUDIT_EXEMPTION_POLICY_ALIAS",
    "BUREAUCRACY_HIGH_AT_LEAST",
    "BUREAUCRACY_LOW_BELOW",
    "ACTION_ALIAS",
    "CENTRAL_INTERESTS_BY_SEAT",
    "CUT_STIPENDS_CENTRAL_INTERESTS_BY_SEAT",
    "CUT_STIPENDS_POLICY_ALIAS",
    "DELIBERATION_CONTEXT_SCHEMA_NAME",
    "DELIBERATION_CONTEXT_SCHEMA_VERSION",
    "DeliberationContextError",
    "HIDDEN_LAND_HIGH_AT_LEAST",
    "HIDDEN_LAND_LOW_BELOW",
    "LOCAL_CIVIL_GOVERNOR_INTERESTS",
    "MAX_DELIBERATION_ARGUMENT_CHARS",
    "ORTHODOXY_RESISTANCE_HIGH_AT_LEAST",
    "ORTHODOXY_RESISTANCE_LOW_BELOW",
    "POLICY_ALIAS",
    "POLICY_ALIASES",
    "POLICY_CENTRAL_INTERESTS",
    "POLICY_DELIBERATION_CONTEXT_SCHEMA_NAME",
    "POLICY_DELIBERATION_CONTEXT_SCHEMA_VERSION",
    "PRINCIPAL_ALIAS",
    "PROCEDURE_ALIAS",
    "REFORM_CLIMATE_HIGH_AT_LEAST",
    "REFORM_CLIMATE_LOW_BELOW",
    "TREASURY_HIGH_AT_LEAST",
    "TREASURY_LOW_BELOW",
    "UNREST_HIGH_AT_LEAST",
    "UNREST_LOW_BELOW",
    "band_bureaucracy",
    "band_hidden_land",
    "band_orthodoxy_resistance",
    "band_reform_climate",
    "band_treasury",
    "band_unrest",
    "blind_player_argument",
    "build_central_deliberation_context",
    "build_central_judgment_context",
    "build_local_deliberation_context",
    "build_local_judgment_context",
    "build_policy_deliberation_context",
    "build_policy_judgment_context",
    "build_session_alias_map",
    "canonicalize_deliberation_argument",
    "session_seed",
]
