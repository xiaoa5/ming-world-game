"""Deterministic grep-like retrieval for LLM-facing agents.

This module builds small structured summary rows from the current world and
snapshot state. It does not expose raw world dictionaries, use embeddings, call
external search tools, or mutate simulation state.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

from ming_world_engine.agents.blind_alias import (
    alias_army,
    alias_character,
    alias_power,
    alias_region,
    build_blind_alias_map,
)
from ming_world_engine.agents.blind_projection import (
    build_blind_army_card,
    build_blind_character_card,
    build_blind_power_card,
    build_blind_region_card,
)
from ming_world_engine.agents.blind_tokens import FORBIDDEN_HISTORICAL_TOKENS
from ming_world_engine.agents.dialogue_memory import memory_to_dict, symbolic_memory_payload
from ming_world_engine.agents.edict_delivery import edict_to_dict, symbolic_edict_payload
from ming_world_engine.agents.fact_triples import fact_to_dict, symbolic_fact_payload
from ming_world_engine.agents.messages import message_to_dict, symbolic_message_payload


ALLOWED_KINDS: set[str] = {
    "region",
    "city",
    "army",
    "power",
    "character",
    "office",
    "relation",
    "fact",
    "message",
    "edict",
    "memory",
    "fiscal",
    "military",
    "recruitment",
    "issue",
    "event",
}


@dataclass(frozen=True)
class KnowledgeRow:
    id: str
    kind: str
    entity_id: str
    title: str
    text: str
    tags: list[str]
    source: str
    month: int | None
    visibility: list[str]
    payload: dict[str, Any]
    alias_id: str | None = None
    canonical_title: str | None = None
    canonical_text: str | None = None
    blind_title: str | None = None
    blind_text: str | None = None
    blind_payload: dict[str, Any] | None = None


def _jsonable(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_jsonable(item) for item in value]
    if isinstance(value, float):
        return round(value, 3)
    if isinstance(value, (str, int, bool)) or value is None:
        return value
    return str(value)


def knowledge_row_to_dict(row: KnowledgeRow | dict[str, Any]) -> dict[str, Any]:
    data = asdict(row) if isinstance(row, KnowledgeRow) else dict(row)
    kind = str(data.get("kind", ""))
    if kind not in ALLOWED_KINDS:
        kind = "event"
    title = str(data.get("title", ""))
    text = str(data.get("text", ""))
    canonical_title = str(data.get("canonical_title") or title)
    canonical_text = str(data.get("canonical_text") or text)
    blind_payload = data.get("blind_payload")
    return {
        "id": str(data.get("id", "")),
        "kind": kind,
        "entity_id": str(data.get("entity_id", "")),
        "title": title,
        "text": text,
        "tags": [str(item) for item in data.get("tags", [])],
        "source": str(data.get("source", "debug_filtered")),
        "month": None if data.get("month") is None else int(data.get("month", 0)),
        "visibility": [str(item) for item in data.get("visibility", ["court"])],
        "payload": _jsonable(dict(data.get("payload") or {})),
        "alias_id": None if data.get("alias_id") is None else str(data.get("alias_id")),
        "canonical_title": canonical_title,
        "canonical_text": canonical_text,
        "blind_title": None if data.get("blind_title") is None else str(data.get("blind_title")),
        "blind_text": None if data.get("blind_text") is None else " ".join(str(data.get("blind_text")).split()),
        "blind_payload": None if blind_payload is None else _jsonable(dict(blind_payload or {})),
    }


def _row(
    *,
    kind: str,
    entity_id: str,
    title: str,
    text: str,
    tags: list[str] | tuple[str, ...],
    source: str,
    month: int | None,
    visibility: list[str] | tuple[str, ...] = ("court",),
    payload: dict[str, Any] | None = None,
    alias_id: str | None = None,
    blind_title: str | None = None,
    blind_text: str | None = None,
    blind_payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    clean_text = " ".join(str(text).split())
    return knowledge_row_to_dict(
        KnowledgeRow(
            id=f"{kind}:{entity_id}",
            kind=kind,
            entity_id=str(entity_id),
            title=str(title),
            text=clean_text,
            tags=[str(item) for item in tags if str(item)],
            source=source,
            month=month,
            visibility=[str(item) for item in visibility],
            payload=dict(payload or {}),
            alias_id=alias_id,
            canonical_title=str(title),
            canonical_text=clean_text,
            blind_title=blind_title,
            blind_text=blind_text,
            blind_payload=blind_payload,
        )
    )


def _month(world: dict, debug: dict, observed: dict) -> int | None:
    for source in (observed, debug, world):
        try:
            return int(source.get("month", 0))
        except (TypeError, ValueError, AttributeError):
            continue
    return None


def _tail(items: Any, limit: int = 20) -> list[Any]:
    if not isinstance(items, list):
        return []
    return items[-limit:]


def _visibility_for_region(region_id: str) -> list[str]:
    return ["court", "advisor:neige", "advisor:hubu", "advisor:bingbu", f"region:{region_id}"]


def _retrieval_mode(mode: str) -> str:
    clean = str(mode or "canonical_debug")
    if clean == "render":
        return "canonical_debug"
    if clean in {"canonical_debug", "decision_blind"}:
        return clean
    raise ValueError(f"unknown retrieval mode: {mode}")


def _contains_forbidden(value: object) -> bool:
    text = str(value)
    lower_text = text.lower()
    for token in FORBIDDEN_HISTORICAL_TOKENS:
        if token.isascii():
            if token.lower() in lower_text:
                return True
        elif token in text:
            return True
    return False


def _safe_list(values: list[Any]) -> list[str]:
    return [str(value) for value in values if str(value) and not _contains_forbidden(value)]


def _stable_alias(prefix: str, value: object) -> str:
    total = sum(ord(char) for char in str(value))
    return f"{prefix}{total % 10000:04d}"


def _alias_or_none(func, alias_map: dict, value: object) -> str | None:
    if value is None:
        return None
    try:
        return func(alias_map, str(value))
    except ValueError:
        return None


def _blind_entity_ref(alias_map: dict, value: object) -> str | None:
    if value is None:
        return None
    raw = str(value).strip()
    if not raw:
        return None
    if raw.startswith("region:"):
        alias = _alias_or_none(alias_region, alias_map, raw.split(":", 1)[1])
        return f"Region {alias}" if alias else None
    if raw.startswith("power:"):
        alias = _alias_or_none(alias_power, alias_map, raw.split(":", 1)[1])
        return f"Power {alias}" if alias else None
    if raw.startswith("official:"):
        raw = raw.split(":", 1)[1]
    if raw.startswith("advisor:"):
        return f"Office {_stable_alias('C', raw)}"
    for label, func in (("Region", alias_region), ("Power", alias_power), ("Army", alias_army), ("Officer", alias_character)):
        alias = _alias_or_none(func, alias_map, raw)
        if alias:
            return f"{label} {alias}"
    if _contains_forbidden(raw):
        return None
    return f"Entity {_stable_alias('S', raw)}"


def _blind_text_from_card(prefix: str, card: dict[str, Any], keys: tuple[str, ...]) -> str:
    parts = [prefix, str(card.get("id", ""))]
    for key in keys:
        value = card.get(key)
        if value in (None, "", [], {}):
            continue
        if isinstance(value, list):
            value = ",".join(str(item) for item in value)
        parts.extend([key, str(value)])
    return " ".join(parts)


def _blind_edict(row: dict[str, Any], world: dict, alias_map: dict) -> tuple[str | None, str | None, dict[str, Any] | None]:
    del world, alias_map
    payload = row.get("payload", {}) if isinstance(row.get("payload"), dict) else {}
    try:
        blind_payload = symbolic_edict_payload(payload)
    except (KeyError, TypeError, ValueError):
        return None, None, None
    alias_id = _stable_alias("E", row.get("entity_id", row.get("id", "")))
    action = blind_payload.get("action", {})
    target = blind_payload.get("core_target_id") or action.get("region") or action.get("army") or action.get("actor_army") or ""
    text = (
        f"Edict {alias_id} kind {blind_payload.get('core_action_kind', '')} "
        f"target {target} due_month {blind_payload.get('due_month')} status {blind_payload.get('status')}"
    )
    return alias_id, text, blind_payload


def _blind_log_metadata(row: dict[str, Any], alias_map: dict, *, prefix: str) -> tuple[str | None, str | None, dict[str, Any] | None]:
    payload = row.get("payload", {}) if isinstance(row.get("payload"), dict) else {}
    alias_id = _stable_alias(prefix, row.get("entity_id", row.get("id", "")))
    if row.get("kind") == "relation":
        source = _blind_entity_ref(alias_map, payload.get("source"))
        target = _blind_entity_ref(alias_map, payload.get("target"))
        relation_type = str(payload.get("relation_type", ""))
        if source is None or target is None or _contains_forbidden(relation_type):
            return None, None, None
        blind_payload = {"source": source, "target": target, "relation_type": relation_type}
        return alias_id, f"Relation {alias_id} source {source} type {relation_type} target {target}", blind_payload
    if row.get("kind") == "fact":
        blind_payload = symbolic_fact_payload(payload)
        subject = blind_payload.get("core_subject")
        obj = blind_payload.get("core_object")
        predicate = str(blind_payload.get("predicate", ""))
        if _contains_forbidden(predicate):
            return None, None, None
        text = f"Fact {alias_id} predicate {predicate}"
        if subject:
            text += f" subject {subject}"
        if obj is not None:
            text += f" object {obj}"
        return alias_id, text, blind_payload
    if row.get("kind") == "memory":
        blind_payload = symbolic_memory_payload(payload)
        subject = blind_payload.get("core_subject")
        speaker = blind_payload.get("core_speaker_id")
        kind = str(blind_payload.get("kind", ""))
        status = str(blind_payload.get("status", ""))
        if _contains_forbidden(kind) or _contains_forbidden(status):
            return None, None, None
        text = f"Memory {alias_id} kind {kind} status {status}"
        if subject is not None:
            text += f" subject {subject}"
        if speaker is not None:
            text += f" speaker {speaker}"
        tags = ",".join(str(item) for item in blind_payload.get("safe_summary_tags", []))
        if tags:
            text += f" tags {tags}"
        return alias_id, text, blind_payload
    if row.get("kind") == "message":
        blind_payload = symbolic_message_payload(payload)
        region = blind_payload.get("core_region_id")
        source = blind_payload.get("core_source_id")
        channel = str(blind_payload.get("channel", ""))
        due = blind_payload.get("due_month")
        if region is None or _contains_forbidden(channel):
            return None, None, None
        text = f"Message {alias_id} channel {channel} region {region} due_month {due}"
        if source:
            text += f" source {source}"
        return alias_id, text, blind_payload
    return None, None, None


def _with_blind_fields(
    row: dict[str, Any],
    world: dict,
    debug: dict,
    observed: dict,
    alias_map: dict,
) -> dict[str, Any]:
    item = knowledge_row_to_dict(row)
    kind = item["kind"]
    entity_id = item["entity_id"]
    try:
        if kind == "region":
            card = build_blind_region_card(alias_map, debug, observed, entity_id)
            item.update(
                {
                    "alias_id": card["id"],
                    "blind_title": f"Region {card['id']}",
                    "blind_text": _blind_text_from_card(
                        "Region",
                        card,
                        (
                            "role",
                            "control_status",
                            "owner",
                            "controller",
                            "unrest_band",
                            "misery_band",
                            "devastation_band",
                            "rebel_presence_band",
                            "distance_band",
                            "active_armies_count",
                        ),
                    ),
                    "blind_payload": card,
                }
            )
        elif kind == "army":
            card = build_blind_army_card(alias_map, world, entity_id)
            item.update(
                {
                    "alias_id": card["id"],
                    "blind_title": f"Army {card['id']}",
                    "blind_text": _blind_text_from_card(
                        "Army",
                        card,
                        (
                            "role",
                            "power",
                            "location",
                            "status",
                            "manpower_band",
                            "supply_band",
                            "morale_band",
                            "training_band",
                            "equipment_band",
                            "dominant_unit_role",
                            "recruitment_model",
                        ),
                    ),
                    "blind_payload": card,
                }
            )
        elif kind == "power":
            card = build_blind_power_card(alias_map, world, entity_id)
            item.update(
                {
                    "alias_id": card["id"],
                    "blind_title": f"Power {card['id']}",
                    "blind_text": _blind_text_from_card(
                        "Power",
                        card,
                        (
                            "kind",
                            "leader",
                            "overlord",
                            "treasury_band",
                            "cohesion_band",
                            "supply_band",
                            "military_strength_band",
                            "leverage_band",
                            "stance",
                        ),
                    ),
                    "blind_payload": card,
                }
            )
        elif kind == "character":
            card = build_blind_character_card(alias_map, debug, entity_id)
            item.update(
                {
                    "alias_id": card["id"],
                    "blind_title": f"Officer {card['id']}",
                    "blind_text": _blind_text_from_card(
                        "Officer",
                        card,
                        ("role", "location", "status", "loyalty_band", "ability_band"),
                    ),
                    "blind_payload": card,
                }
            )
        elif kind == "edict":
            alias_id, text, payload = _blind_edict(item, world, alias_map)
            if alias_id and text and payload:
                item.update({"alias_id": alias_id, "blind_title": f"Edict {alias_id}", "blind_text": text, "blind_payload": payload})
        elif kind in {"relation", "fact", "memory", "message"}:
            alias_id, text, payload = _blind_log_metadata(item, alias_map, prefix=kind[:1].upper())
            if alias_id and text and payload:
                item.update({"alias_id": alias_id, "blind_title": f"{kind.title()} {alias_id}", "blind_text": text, "blind_payload": payload})
        elif kind == "fiscal":
            alias_id = _stable_alias("L", entity_id)
            safe_payload = {
                key: value
                for key, value in item["payload"].items()
                if not _contains_forbidden(key) and not _contains_forbidden(value)
            }
            if safe_payload:
                item.update(
                    {
                        "alias_id": alias_id,
                        "blind_title": f"Ledger {alias_id}",
                        "blind_text": "Ledger " + alias_id + " kind fiscal " + " ".join(f"{key} {value}" for key, value in safe_payload.items()),
                        "blind_payload": safe_payload,
                    }
                )
    except (KeyError, TypeError, ValueError):
        pass
    return knowledge_row_to_dict(item)


def row_for_mode(row: dict[str, Any], mode: str = "canonical_debug") -> dict[str, Any]:
    """Return a canonical or decision-safe view of a knowledge row."""

    clean_mode = _retrieval_mode(mode)
    item = knowledge_row_to_dict(row)
    if clean_mode == "canonical_debug":
        item["title"] = item.get("canonical_title") or item.get("title", "")
        item["text"] = item.get("canonical_text") or item.get("text", "")
        return item

    blind_text = str(item.get("blind_text") or "").strip()
    if not blind_text:
        return {}
    blind_title = str(item.get("blind_title") or item.get("alias_id") or item.get("kind", "")).strip()
    alias_id = item.get("alias_id") or _stable_alias("K", item.get("id", ""))
    return {
        "id": f"{item['kind']}:{alias_id}",
        "kind": item["kind"],
        "alias_id": alias_id,
        "title": blind_title,
        "text": blind_text,
        "tags": _safe_list(item.get("tags", [])),
        "source": item["source"],
        "month": item["month"],
        "visibility": _safe_list(item.get("visibility", [])),
        "payload": _jsonable(dict(item.get("blind_payload") or {})),
    }


def default_blind_queries_for_profile(profile: dict) -> list[str]:
    """Return conservative blind retrieval queries for a profile."""

    del profile
    return ["frontier", "interior", "unrest", "treasury", "edict", "army", "supply"]


def _add_observed_region_rows(rows: list[dict[str, Any]], debug: dict, observed: dict, month: int | None) -> None:
    debug_regions = debug.get("regions", {}) if isinstance(debug.get("regions"), dict) else {}
    for region_id, observed_region in (observed.get("regions", {}) or {}).items():
        if not isinstance(observed_region, dict):
            continue
        debug_region = debug_regions.get(region_id, {}) if isinstance(debug_regions.get(region_id), dict) else {}
        text = (
            f"{region_id} observed unrest {observed_region.get('observed_unrest', '')} "
            f"unrest {observed_region.get('unrest_band', '')} rebel {observed_region.get('rebel_band', '')} "
            f"misery {observed_region.get('misery_band', '')} mode {observed_region.get('mode', '')} "
            f"controller {observed_region.get('controller_id', '')} reporter {observed_region.get('reporter', '')}"
        )
        rows.append(
            _row(
                kind="region",
                entity_id=str(region_id),
                title=str(region_id),
                text=text,
                tags=["region", str(region_id), str(observed_region.get("mode", "")), str(observed_region.get("controller_id", ""))],
                source="observed_filtered",
                month=month,
                visibility=_visibility_for_region(str(region_id)),
                payload={
                    "observed_unrest": observed_region.get("observed_unrest"),
                    "mode": observed_region.get("mode"),
                    "controller_id": observed_region.get("controller_id"),
                    "remit_factor": debug.get("regions_meta", {}).get(region_id, {}).get("remit_factor")
                    if isinstance(debug.get("regions_meta"), dict)
                    else None,
                    "specialty": debug_region.get("specialty"),
                    "facilities": debug_region.get("facilities", []),
                },
            )
        )


def _add_city_rows(rows: list[dict[str, Any]], world: dict, debug: dict, month: int | None) -> None:
    cities = world.get("cities") or debug.get("cities") or {}
    if not isinstance(cities, dict):
        return
    for city_id, city in cities.items():
        if not isinstance(city, dict):
            continue
        name = str(city.get("name", city_id))
        region_id = str(city.get("region_id", city.get("region", "")))
        text = (
            f"{name} city region {region_id} controller {city.get('controller_id', '')} "
            f"fortification {city.get('fortification', '')} population {city.get('population', '')}"
        )
        rows.append(
            _row(
                kind="city",
                entity_id=str(city_id),
                title=name,
                text=text,
                tags=["city", name, region_id, str(city.get("controller_id", ""))],
                source="debug_filtered",
                month=month,
                visibility=_visibility_for_region(region_id),
                payload={
                    "region_id": region_id,
                    "controller_id": city.get("controller_id"),
                    "fortification": city.get("fortification"),
                },
            )
        )


def _add_army_rows(rows: list[dict[str, Any]], world: dict, debug: dict, month: int | None) -> None:
    armies = debug.get("armies") if isinstance(debug.get("armies"), dict) else world.get("armies", {})
    if not isinstance(armies, dict):
        return
    for army_id, army in sorted(armies.items()):
        if not isinstance(army, dict):
            continue
        name = str(army.get("name", army_id))
        location = str(army.get("location", ""))
        unit_mix = army.get("unit_mix", {})
        recruitment_model = army.get("recruitment_model", "")
        ledger_id = army.get("ledger_id", "")
        text = (
            f"{name} army power {army.get('power_id', '')} camp {army.get('camp_id', '')} at {location} "
            f"status {army.get('status', '')} manpower {army.get('manpower', '')} supply {army.get('supply', '')} "
            f"morale {army.get('morale', '')} training {army.get('training', '')} equipment {army.get('equipment', '')} "
            f"unit_mix {_jsonable(unit_mix)} recruitment {recruitment_model} ledger {ledger_id}"
        )
        rows.append(
            _row(
                kind="army",
                entity_id=str(army_id),
                title=name,
                text=text,
                tags=[
                    "army",
                    name,
                    location,
                    str(army.get("power_id", "")),
                    str(army.get("camp_id", "")),
                    str(army.get("status", "")),
                    str(recruitment_model),
                    str(ledger_id),
                ],
                source="debug_filtered",
                month=month,
                visibility=["court", "advisor:neige", "advisor:bingbu", f"region:{location}"],
                payload={
                    "location": location,
                    "status": army.get("status"),
                    "power_id": army.get("power_id"),
                    "unit_mix": _jsonable(unit_mix),
                    "recruitment_model": recruitment_model,
                    "ledger_id": ledger_id,
                },
            )
        )


def _add_power_rows(rows: list[dict[str, Any]], world: dict, month: int | None) -> None:
    powers = world.get("powers", {})
    if not isinstance(powers, dict):
        return
    for power_id, power in sorted(powers.items()):
        if not isinstance(power, dict):
            continue
        name = str(power.get("name", power_id))
        text = (
            f"{name} power camp {power.get('camp_id', '')} capital {power.get('capital_region_id', '')} "
            f"treasury {power.get('treasury', '')} intent {power.get('intent', '')}"
        )
        rows.append(
            _row(
                kind="power",
                entity_id=str(power_id),
                title=name,
                text=text,
                tags=["power", str(power_id), name, str(power.get("camp_id", ""))],
                source="debug_filtered",
                month=month,
                visibility=["court", "advisor:neige", f"power:{power_id}"],
                payload={
                    "camp_id": power.get("camp_id"),
                    "capital_region_id": power.get("capital_region_id"),
                    "controller_regions": _jsonable(power.get("controller_regions", [])),
                },
            )
        )


def _add_character_rows(rows: list[dict[str, Any]], debug: dict, month: int | None) -> None:
    characters = debug.get("characters", {}) if isinstance(debug.get("characters"), dict) else {}
    officials = debug.get("officials", {}) if isinstance(debug.get("officials"), dict) else {}
    for character_id, character in sorted(characters.items()):
        if not isinstance(character, dict):
            continue
        name = str(character.get("name", character_id))
        office = str(character.get("office", ""))
        location = str(character.get("location", ""))
        text = (
            f"{name} character office {office} location {location} faction {character.get('faction', '')} "
            f"status {character.get('status', '')} loyalty {character.get('loyalty', '')} ability {character.get('ability', '')}"
        )
        rows.append(
            _row(
                kind="character",
                entity_id=str(character_id),
                title=name,
                text=text,
                tags=["character", name, str(character_id), office, location, str(character.get("faction", ""))],
                source="debug_filtered",
                month=month,
                visibility=["court", "advisor:neige", f"official:{name}", str(character_id)],
                payload={
                    "office": office,
                    "location": location,
                    "status": character.get("status"),
                    "loyalty": character.get("loyalty"),
                    "ability": character.get("ability"),
                },
            )
        )
    for official_name, official in sorted(officials.items()):
        if not isinstance(official, dict):
            continue
        rows.append(
            _row(
                kind="office",
                entity_id=str(official.get("character_id", official_name)),
                title=str(official_name),
                text=(
                    f"{official_name} official province {official.get('province', '')} "
                    f"role {official.get('role', '')} loyalty {official.get('loyalty', '')}"
                ),
                tags=["office", str(official_name), str(official.get("province", "")), str(official.get("role", ""))],
                source="debug_filtered",
                month=month,
                visibility=["court", "advisor:neige", f"official:{official_name}", str(official.get("character_id", ""))],
                payload={
                    "province": official.get("province"),
                    "role": official.get("role"),
                    "character_id": official.get("character_id"),
                },
            )
        )


def _add_log_rows(rows: list[dict[str, Any]], debug: dict, month: int | None) -> None:
    for relation in _tail(debug.get("relations", {}).get("log_tail", []), 30) if isinstance(debug.get("relations"), dict) else []:
        if not isinstance(relation, dict):
            continue
        source = str(relation.get("source", ""))
        target = str(relation.get("target", ""))
        rows.append(
            _row(
                kind="relation",
                entity_id=f"{source}->{target}",
                title=f"{source} {relation.get('relation_type', '')} {target}",
                text=f"{source} {relation.get('relation_type', '')} {target} weight {relation.get('weight', '')} reason {relation.get('reason', '')}",
                tags=["relation", source, target, str(relation.get("relation_type", "")), *relation.get("tags", [])],
                source="relation_log",
                month=relation.get("last_updated_month", month),
                visibility=[str(relation.get("visibility", "court"))],
                payload=relation,
            )
        )
    for fact in _tail(debug.get("facts", {}).get("log_tail", []), 40) if isinstance(debug.get("facts"), dict) else []:
        if not isinstance(fact, dict):
            continue
        fact_data = fact_to_dict(fact)
        title = f"{fact_data.get('subject', '')} {fact_data.get('predicate', '')} {fact_data.get('object', '')}"
        rows.append(
            _row(
                kind="fact",
                entity_id=str(fact_data.get("id", title)),
                title=title,
                text=f"{title} confidence {fact_data.get('confidence', '')} source {fact_data.get('source', '')}",
                tags=["fact", str(fact_data.get("subject", "")), str(fact_data.get("predicate", "")), str(fact_data.get("object", ""))],
                source="fact_log",
                month=fact_data.get("month", month),
                visibility=fact_data.get("visibility", ["court"]),
                payload=fact_data,
            )
        )
    if isinstance(debug.get("messages"), dict):
        for bucket, source in (("queue", "message_queue"), ("log", "message_log")):
            for message in _tail(debug["messages"].get(bucket, []), 20):
                if not isinstance(message, dict):
                    continue
                message_data = message_to_dict(message)
                rows.append(
                    _row(
                        kind="message",
                        entity_id=str(message_data.get("id", "")),
                        title=str(message_data.get("title", message_data.get("id", ""))),
                        text=(
                            f"{message_data.get('title', '')} source {message_data.get('source', '')} "
                            f"channel {message_data.get('channel', '')} region {message_data.get('region_id', '')} due {message_data.get('due_month', '')}"
                        ),
                        tags=["message", bucket, str(message_data.get("source", "")), str(message_data.get("region_id", "")), str(message_data.get("channel", ""))],
                        source=source,
                        month=message_data.get("created_month", month),
                        visibility=["court", str(message_data.get("source", "")), f"region:{message_data.get('region_id', '')}"],
                        payload=message_data,
                    )
                )
    if isinstance(debug.get("edicts"), dict):
        for bucket, source in (("queue", "edict_queue"), ("log", "edict_log")):
            for edict in _tail(debug["edicts"].get(bucket, []), 20):
                if not isinstance(edict, dict):
                    continue
                edict_data = edict_to_dict(edict)
                rows.append(
                    _row(
                        kind="edict",
                        entity_id=str(edict_data.get("id", "")),
                        title=str(edict_data.get("command", edict_data.get("id", ""))),
                        text=(
                            f"{edict_data.get('command', '')} target {edict_data.get('target_region', '')} "
                            f"status {edict_data.get('status', '')} due {edict_data.get('due_month', '')} title {edict_data.get('title', '')}"
                        ),
                        tags=["edict", bucket, str(edict_data.get("target_region", "")), str(edict_data.get("status", "")), str(edict_data.get("source", ""))],
                        source=source,
                        month=edict_data.get("issued_month", month),
                        visibility=["court", "advisor:neige", f"region:{edict_data.get('target_region', '')}"],
                        payload=edict_data,
                    )
                )
    if isinstance(debug.get("dialogue_memory"), dict):
        for memory in _tail(debug["dialogue_memory"].get("memory_log", []), 30):
            if not isinstance(memory, dict):
                continue
            memory_data = memory_to_dict(memory)
            rows.append(
                _row(
                    kind="memory",
                    entity_id=str(memory_data.get("id", "")),
                    title=str(memory_data.get("summary", memory_data.get("id", "")))[:80],
                    text=(
                        f"{memory_data.get('summary', '')} kind {memory_data.get('kind', '')} subject {memory_data.get('subject', '')} "
                        f"speaker {memory_data.get('speaker_id', '')} status {memory_data.get('status', '')}"
                    ),
                    tags=["memory", str(memory_data.get("kind", "")), str(memory_data.get("subject", "")), str(memory_data.get("speaker_id", "")), str(memory_data.get("status", ""))],
                    source="memory_log",
                    month=memory_data.get("month", month),
                    visibility=memory_data.get("visibility", ["court"]),
                    payload=memory_data,
                )
            )


def _add_fiscal_and_event_rows(rows: list[dict[str, Any]], debug: dict, month: int | None) -> None:
    fiscal = debug.get("last_fiscal", {}) if isinstance(debug.get("last_fiscal"), dict) else {}
    if fiscal:
        rows.append(
            _row(
                kind="fiscal",
                entity_id="last_fiscal",
                title="last fiscal ledger",
                text=" ".join(f"{key} {value}" for key, value in fiscal.items()),
                tags=["fiscal", "treasury", "ledger", "府库", "辽饷"],
                source="debug_filtered",
                month=month,
                visibility=["court", "advisor:neige", "advisor:hubu"],
                payload={key: fiscal.get(key) for key in sorted(fiscal) if key in fiscal},
            )
        )
    reserve = debug.get("last_reserve_ledger", {}) if isinstance(debug.get("last_reserve_ledger"), dict) else {}
    if reserve:
        rows.append(
            _row(
                kind="fiscal",
                entity_id="reserve_ledger",
                title="reserve ledger",
                text=" ".join(f"{key} {value}" for key, value in reserve.items()),
                tags=["fiscal", "reserve", "tax", "ledger"],
                source="debug_filtered",
                month=month,
                visibility=["court", "advisor:neige", "advisor:hubu"],
                payload=reserve,
            )
        )
    if isinstance(debug.get("issues"), dict):
        for issue_id, issue in debug["issues"].get("active", {}).items():
            if not isinstance(issue, dict):
                continue
            rows.append(
                _row(
                    kind="issue",
                    entity_id=str(issue_id),
                    title=str(issue.get("title", issue_id)),
                    text=f"{issue.get('title', issue_id)} kind {issue.get('kind', '')} status {issue.get('status', '')}",
                    tags=["issue", str(issue_id), str(issue.get("kind", "")), str(issue.get("status", ""))],
                    source="debug_filtered",
                    month=issue.get("started_month", month),
                    visibility=["court", "advisor:neige"],
                    payload={
                        "kind": issue.get("kind"),
                        "status": issue.get("status"),
                        "started_month": issue.get("started_month"),
                    },
                )
            )
    events = debug.get("events", {}) if isinstance(debug.get("events"), dict) else {}
    for event in _tail(events.get("log_tail", []), 20) + _tail(debug.get("battle_log", []), 20) + _tail(debug.get("control_log", []), 20):
        if not isinstance(event, dict):
            continue
        kind = "military" if event in debug.get("battle_log", []) or event in debug.get("control_log", []) else "event"
        title = str(event.get("title", event.get("event_id", event.get("kind", "event"))))
        rows.append(
            _row(
                kind=kind,
                entity_id=str(event.get("event_id", event.get("id", title))),
                title=title,
                text=" ".join(f"{key} {value}" for key, value in event.items() if key in {"title", "kind", "summary", "region_id", "winner", "loser"}),
                tags=[kind, str(event.get("region_id", "")), str(event.get("kind", "")), str(event.get("winner", "")), str(event.get("loser", ""))],
                source="debug_filtered",
                month=event.get("month", month),
                visibility=["court", "advisor:neige", "advisor:bingbu", f"region:{event.get('region_id', '')}"],
                payload={key: event.get(key) for key in ("region_id", "kind", "winner", "loser", "month") if key in event},
            )
        )


def build_agent_knowledge_index(
    world: dict,
    debug: dict,
    observed: dict,
    *,
    visibility: str = "filtered",
    alias_map: dict | None = None,
    include_blind: bool = True,
) -> list[dict]:
    """Build a small structured grep index for agent context assembly."""

    del visibility
    rows: list[dict[str, Any]] = []
    month = _month(world, debug, observed)
    _add_observed_region_rows(rows, debug, observed, month)
    _add_city_rows(rows, world, debug, month)
    _add_army_rows(rows, world, debug, month)
    _add_power_rows(rows, world, month)
    _add_character_rows(rows, debug, month)
    _add_log_rows(rows, debug, month)
    _add_fiscal_and_event_rows(rows, debug, month)
    clean_rows = [knowledge_row_to_dict(row) for row in rows]
    if not include_blind:
        return clean_rows
    if alias_map is None:
        try:
            seed = int(world.get("seed", 0) or 0)
        except (TypeError, ValueError):
            seed = 0
        alias_map = build_blind_alias_map(world, seed=seed, run_id="retrieval")
    return [_with_blind_fields(row, world, debug, observed, alias_map) for row in clean_rows]


def _visible(row: dict[str, Any], visible_to: str | None) -> bool:
    if visible_to is None:
        return True
    visibility = {str(item) for item in row.get("visibility", [])}
    return "*" in visibility or visible_to in visibility or "court" in visibility


def _matches_filters(row: dict[str, Any], kinds: list[str] | None, tags: list[str] | None, visible_to: str | None) -> bool:
    if kinds is not None and row.get("kind") not in {str(kind) for kind in kinds}:
        return False
    if tags is not None:
        row_tags = {str(tag) for tag in row.get("tags", [])}
        if not row_tags.intersection(str(tag) for tag in tags):
            return False
    return _visible(row, visible_to)


def _score(row: dict[str, Any], query: str) -> float:
    query_text = str(query).strip()
    if not query_text:
        return 0.0
    tokens = [token for token in query_text.lower().split() if token] or [query_text.lower()]
    title = str(row.get("title", "")).lower()
    text = str(row.get("text", "")).lower()
    tags = [str(tag).lower() for tag in row.get("tags", [])]
    score = 0.0
    for token in tokens:
        if token in title:
            score += 3.0
        if any(token in tag for tag in tags):
            score += 2.0
        if token in text:
            score += 1.0
    month = row.get("month")
    if score and month is not None:
        score += min(max(float(month), 0.0), 120.0) / 1000.0
    return score


def grep_knowledge_rows(
    rows: list[dict],
    query: str,
    *,
    kinds: list[str] | None = None,
    tags: list[str] | None = None,
    visible_to: str | None = None,
    limit: int = 12,
    mode: str = "canonical_debug",
) -> list[dict]:
    """Return deterministic substring/tag matches over knowledge rows."""

    clean_mode = _retrieval_mode(mode)
    scored: list[tuple[float, int, dict[str, Any]]] = []
    for index, raw in enumerate(rows):
        row = knowledge_row_to_dict(raw)
        if not _matches_filters(row, kinds, tags, visible_to):
            continue
        mode_row = row_for_mode(row, clean_mode)
        if not mode_row:
            continue
        score = _score(mode_row, query)
        if score <= 0:
            continue
        scored.append((score, index, mode_row))
    scored.sort(
        key=lambda item: (
            item[0],
            -item[1],
            item[2].get("month") if item[2].get("month") is not None else -1,
        ),
        reverse=True,
    )
    return [row for _, _, row in scored[: max(0, int(limit))]]


def build_retrieval_bundle(
    world: dict,
    debug: dict,
    observed: dict,
    *,
    queries: list[str],
    visible_to: str,
    kinds: list[str] | None = None,
    limit_per_query: int = 8,
    mode: str = "canonical_debug",
    alias_map: dict | None = None,
) -> dict:
    clean_mode = _retrieval_mode(mode)
    rows = build_agent_knowledge_index(
        world,
        debug,
        observed,
        visibility="filtered",
        alias_map=alias_map,
        include_blind=True,
    )
    clean_queries = [str(query).strip() for query in queries if str(query).strip()]
    return {
        "visibility": "filtered",
        "mode": clean_mode,
        "visible_to": str(visible_to),
        "queries": clean_queries,
        "results": {
            query: grep_knowledge_rows(
                rows,
                query,
                kinds=kinds,
                visible_to=visible_to,
                limit=limit_per_query,
                mode=clean_mode,
            )
            for query in clean_queries
        },
    }


__all__ = [
    "ALLOWED_KINDS",
    "KnowledgeRow",
    "build_agent_knowledge_index",
    "build_retrieval_bundle",
    "default_blind_queries_for_profile",
    "grep_knowledge_rows",
    "knowledge_row_to_dict",
    "row_for_mode",
]
