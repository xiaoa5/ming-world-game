"""Sparse relation edges for LLM context.

Relations are descriptive context. They do not change authority, execute
orders, or replace deterministic validators.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any


ALLOWED_RELATION_TYPES: set[str] = {
    "superior",
    "subordinate",
    "colleague",
    "patron",
    "client",
    "rival",
    "kin",
    "faction",
    "overlord",
    "vassal",
    "trusted",
    "distrusted",
}


@dataclass(frozen=True)
class RelationEdge:
    source: str
    target: str
    relation_type: str
    weight: float
    visibility: str
    reason: str
    last_updated_month: int
    tags: list[str]


def ensure_relation_state(world: dict[str, Any]) -> None:
    if not isinstance(world.get("relations"), list):
        world["relations"] = []


def relation_to_dict(edge: RelationEdge | dict[str, Any]) -> dict[str, Any]:
    if isinstance(edge, RelationEdge):
        data = asdict(edge)
    else:
        data = dict(edge)
    relation_type = str(data.get("relation_type", ""))
    if relation_type not in ALLOWED_RELATION_TYPES:
        relation_type = "colleague"
    data["relation_type"] = relation_type
    data["source"] = str(data.get("source", ""))
    data["target"] = str(data.get("target", ""))
    data["weight"] = round(float(data.get("weight", 0.0)), 3)
    data["visibility"] = str(data.get("visibility", "court"))
    data["reason"] = str(data.get("reason", ""))
    data["last_updated_month"] = int(data.get("last_updated_month", 0))
    data["tags"] = [str(item) for item in (data.get("tags") or [])]
    return data


def add_relation(
    world: dict[str, Any],
    source: str,
    target: str,
    relation_type: str,
    weight: float,
    visibility: str = "court",
    reason: str = "",
    tags: list[str] | tuple[str, ...] | None = None,
) -> dict[str, Any]:
    """Add or update one sparse relation edge."""

    ensure_relation_state(world)
    if relation_type not in ALLOWED_RELATION_TYPES:
        raise ValueError(f"unsupported relation_type: {relation_type}")
    month = int(world.get("month", 0))
    stored = relation_to_dict(
        RelationEdge(
            source=str(source),
            target=str(target),
            relation_type=relation_type,
            weight=float(weight),
            visibility=visibility,
            reason=reason,
            last_updated_month=month,
            tags=[str(item) for item in (tags or [])],
        )
    )
    for index, raw in enumerate(world["relations"]):
        existing = relation_to_dict(raw)
        if (
            existing.get("source") == stored["source"]
            and existing.get("target") == stored["target"]
            and existing.get("relation_type") == stored["relation_type"]
        ):
            world["relations"][index] = stored
            return stored
    world["relations"].append(stored)
    return stored


def relations_between(world: dict[str, Any], a: str, b: str) -> list[dict[str, Any]]:
    ensure_relation_state(world)
    rows = []
    for raw in world["relations"]:
        edge = relation_to_dict(raw)
        if {edge.get("source"), edge.get("target")} == {a, b}:
            rows.append(edge)
    return rows


def relation_summary(
    world: dict[str, Any],
    entity_id: str,
    limit: int = 12,
    visibility: str | None = None,
) -> list[dict[str, Any]]:
    ensure_relation_state(world)
    rows = []
    for raw in world["relations"]:
        edge = relation_to_dict(raw)
        if edge.get("source") != entity_id and edge.get("target") != entity_id:
            continue
        if visibility is not None and edge.get("visibility") != visibility:
            continue
        rows.append(edge)
    rows.sort(key=lambda item: (abs(float(item.get("weight", 0.0))), item.get("last_updated_month", 0)), reverse=True)
    return rows[:limit]


def seed_initial_relations(world: dict[str, Any]) -> None:
    """Seed a tiny court graph. This intentionally avoids N x N relations."""

    ensure_relation_state(world)
    seeds = [
        ("emperor", "advisor:neige", "superior", 1.0, "formal hierarchy"),
        ("advisor:neige", "emperor", "subordinate", 1.0, "formal hierarchy"),
        ("emperor", "advisor:hubu", "superior", 1.0, "formal hierarchy"),
        ("emperor", "advisor:bingbu", "superior", 1.0, "formal hierarchy"),
        ("emperor", "advisor:silijian", "superior", 0.9, "inner-court authority"),
        ("emperor", "sun_chuanting", "superior", 1.0, "provincial command chain"),
        ("sun_chuanting", "emperor", "subordinate", 1.0, "provincial command chain"),
        ("advisor:neige", "advisor:hubu", "colleague", 0.6, "court coordination"),
        ("advisor:neige", "advisor:bingbu", "colleague", 0.6, "court coordination"),
    ]
    for source, target, relation_type, weight, reason in seeds:
        add_relation(
            world,
            source,
            target,
            relation_type,
            weight,
            visibility="court",
            reason=reason,
            tags=["seed"],
        )


__all__ = [
    "ALLOWED_RELATION_TYPES",
    "RelationEdge",
    "add_relation",
    "ensure_relation_state",
    "relation_summary",
    "relation_to_dict",
    "relations_between",
    "seed_initial_relations",
]
