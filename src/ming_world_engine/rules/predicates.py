"""Predicate parsing and evaluation for deterministic event gates."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
import operator
from typing import Any, Literal

from ming_world_engine.domain.regions import canonical_region_id


Aggregate = Literal["min", "max", "sum", "avg"]
Root = Literal[
    "metric",
    "region",
    "army",
    "power",
    "faction",
    "class",
    "character",
    "flag",
    "liao",
    "liaodong_debt",
    "consensus",
]


class PredicateError(ValueError):
    """Raised when a gate expression cannot be parsed or evaluated."""


class CompareOp(StrEnum):
    GE = ">="
    LE = "<="
    GT = ">"
    LT = "<"
    EQ = "=="
    NE = "!="


@dataclass(frozen=True)
class StatePath:
    root: Root
    ids: tuple[str, ...]
    field: str
    aggregate: Aggregate | None = None
    class_type: str | None = None


@dataclass(frozen=True)
class Predicate:
    path: StatePath
    op: CompareOp
    value: int | float | str


_METRIC_ALIASES = {
    "国库": "treasury",
    "内库": "inner_treasury",
    "民心": "public_support",
    "皇威": "imperial_authority",
}

_COMPARATORS = {
    CompareOp.GE: operator.ge,
    CompareOp.LE: operator.le,
    CompareOp.GT: operator.gt,
    CompareOp.LT: operator.lt,
    CompareOp.EQ: operator.eq,
    CompareOp.NE: operator.ne,
}


def parse_gate_expr(path: str, expr: str) -> Predicate:
    """Parse a single ``trigger_gate`` entry into a typed predicate."""

    text = expr.strip()
    for op in (CompareOp.GE, CompareOp.LE, CompareOp.EQ, CompareOp.NE, CompareOp.GT, CompareOp.LT):
        if text.startswith(op.value):
            raw_value = text[len(op.value) :].strip()
            if not raw_value:
                raise PredicateError(f"Missing comparison value for {path!r}.")
            return Predicate(parse_state_path(path), op, _parse_value(raw_value))
    raise PredicateError(f"Unsupported comparison expression: {expr!r}.")


def parse_state_path(path: str) -> StatePath:
    """Parse a state path used by migrated Ming event gates."""

    text = path.strip()
    if not text:
        raise PredicateError("Empty state path.")
    if text in _METRIC_ALIASES or "." not in text:
        return StatePath(root="metric", ids=(), field=_METRIC_ALIASES.get(text, text))

    parts = text.split(".")
    root = parts[0]
    if root == "region":
        ids, field, aggregate = _parse_object_path(parts, text)
        return StatePath(root="region", ids=tuple(canonical_region_id(item) for item in ids), field=field, aggregate=aggregate)
    if root in {"army", "power", "faction", "character"}:
        ids, field, aggregate = _parse_object_path(parts, text)
        return StatePath(root=root, ids=tuple(ids), field=field, aggregate=aggregate)  # type: ignore[arg-type]
    if root in {"liao", "liaodong_debt", "consensus"}:
        if len(parts) != 2:
            raise PredicateError(f"Invalid {root} path: {text!r}.")
        return StatePath(root=root, ids=(), field=parts[1])  # type: ignore[arg-type]
    if root == "flag":
        if len(parts) != 2:
            raise PredicateError(f"Invalid flag path: {text!r}.")
        return StatePath(root="flag", ids=(), field=parts[1])
    if root == "class":
        return _parse_class_path(parts, text)

    raise PredicateError(f"Unsupported state path root: {root!r}.")


def evaluate_gate(world: Any, gate: dict[str, str]) -> bool:
    """Evaluate all predicates in a gate mapping."""

    return all(evaluate_predicate(world, parse_gate_expr(path, expr)) for path, expr in gate.items())


def evaluate_predicate(world: Any, predicate: Predicate) -> bool:
    """Evaluate one compiled predicate against a world snapshot."""

    actual = _resolve_path(world, predicate.path)
    return bool(_COMPARATORS[predicate.op](actual, predicate.value))


def _parse_object_path(parts: list[str], original: str) -> tuple[list[str], str, Aggregate | None]:
    if len(parts) not in {3, 4}:
        raise PredicateError(f"Invalid state path: {original!r}.")
    aggregate: Aggregate | None = None
    if len(parts) == 4:
        aggregate = _parse_aggregate(parts[3])
    return parts[1].split("|"), parts[2], aggregate


def _parse_class_path(parts: list[str], original: str) -> StatePath:
    if len(parts) not in {3, 4}:
        raise PredicateError(f"Invalid class path: {original!r}.")
    if "@" not in parts[1]:
        aggregate = _parse_aggregate(parts[3]) if len(parts) == 4 else None
        return StatePath(
            root="class",
            ids=("",),
            field=parts[2],
            aggregate=aggregate,
            class_type=parts[1],
        )
    class_type, raw_regions = parts[1].split("@", 1)
    aggregate = _parse_aggregate(parts[3]) if len(parts) == 4 else None
    ids = tuple(canonical_region_id(item) for item in raw_regions.split("|"))
    return StatePath(root="class", ids=ids, field=parts[2], aggregate=aggregate, class_type=class_type)


def _parse_aggregate(raw: str) -> Aggregate:
    if raw not in {"min", "max", "sum", "avg"}:
        raise PredicateError(f"Unsupported aggregate: {raw!r}.")
    return raw  # type: ignore[return-value]


def _parse_value(raw: str) -> int | float | str:
    try:
        if "." in raw:
            return float(raw)
        return int(raw)
    except ValueError:
        return raw


def _resolve_path(world: Any, path: StatePath) -> Any:
    if path.root == "metric":
        return _field_value(world, path.field)
    if path.root == "flag":
        flags = world.get("flags", {}) if isinstance(world, dict) else _field_value(world, "flags")
        return 1 if _has_item(flags, path.field) and bool(_item_value(flags, path.field)) else 0
    if path.root == "liao":
        return _field_value(_field_value(world, "liao"), path.field)
    if path.root == "liaodong_debt":
        return _resolve_liaodong_debt_value(world, path.field)
    if path.root == "consensus":
        return _field_value(_field_value(world, "consensus"), path.field)

    values = [_resolve_object_value(world, path, object_id) for object_id in path.ids]
    if path.aggregate:
        return _aggregate_values(values, path.aggregate)
    if len(values) != 1:
        raise PredicateError(f"Path with multiple ids needs an aggregate: {path!r}.")
    return values[0]


def _resolve_object_value(world: Any, path: StatePath, object_id: str) -> Any:
    if path.root == "region":
        bucket = _first_existing_bucket(world, ("regions", "provinces"))
        return _field_value(_item_value(bucket, object_id), path.field)
    if path.root == "power":
        return _field_value(_item_value(_field_value(world, "powers"), object_id), path.field)
    if path.root == "army":
        return _field_value(_item_value(_field_value(world, "armies"), object_id), path.field)
    if path.root == "faction":
        return _field_value(_item_value(_field_value(world, "factions"), object_id), path.field)
    if path.root == "character":
        return _field_value(_item_value(_field_value(world, "characters"), object_id), path.field)
    if path.root == "class":
        return _field_value(_resolve_social_group(world, path.class_type or "", object_id), path.field)
    raise PredicateError(f"Unsupported path root: {path.root!r}.")


def _resolve_liaodong_debt_value(world: Any, field: str) -> float:
    """Resolve one sanctioned Liaodong debt account for deterministic gates.

    This root intentionally does not alias ``world.liao.arrears``.  That legacy
    value belongs to the disabled pre-Dushi accounting path and can remain zero
    while frontier armies carry operational arrears.
    """

    if not isinstance(world, dict):
        raise PredicateError("liaodong_debt predicates require a world mapping.")

    # Import locally so the generic predicate parser stays independent from the
    # fiscal rules module during package initialization.
    from ming_world_engine.rules.dushi import liaodong_debt_accounts

    accounts = liaodong_debt_accounts(world)
    values = {
        "central_dushi_arrears": accounts["central_dushi"]["arrears"],
        "frontier_army_arrears": accounts["frontier_army"]["arrears"],
    }
    if field not in values:
        raise PredicateError(f"Unknown liaodong_debt field: {field!r}.")
    value = values[field]
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        raise PredicateError(f"Unknown Liaodong debt value: {field!r}.")
    return float(value)


def _resolve_social_group(world: Any, class_type: str, region_id: str) -> Any:
    groups = _field_value(world, "social_groups")
    key = class_type if not region_id else f"{class_type}@{region_id}"
    if _has_item(groups, key):
        return _item_value(groups, key)
    for group in _iter_values(groups):
        if (
            _field_value(group, "class_type") == class_type
            and _field_value(group, "region_id") == region_id
        ):
            return group
    raise PredicateError(f"Unknown social group: {key}.")


def _aggregate_values(values: list[Any], aggregate: Aggregate) -> Any:
    if not values:
        raise PredicateError("Cannot aggregate an empty value list.")
    if aggregate == "min":
        return min(values)
    if aggregate == "max":
        return max(values)
    if aggregate == "sum":
        return sum(values)
    if aggregate == "avg":
        return sum(values) / len(values)
    raise PredicateError(f"Unsupported aggregate: {aggregate!r}.")


def _first_existing_bucket(world: Any, names: tuple[str, ...]) -> Any:
    for name in names:
        try:
            return _field_value(world, name)
        except PredicateError:
            continue
    raise PredicateError(f"None of these buckets exist: {', '.join(names)}.")


def _field_value(obj: Any, field: str) -> Any:
    if isinstance(obj, dict):
        if field in obj:
            return obj[field]
        raise PredicateError(f"Unknown field: {field!r}.")
    if hasattr(obj, field):
        return getattr(obj, field)
    raise PredicateError(f"Unknown field: {field!r}.")


def _item_value(obj: Any, key: str) -> Any:
    if isinstance(obj, dict):
        if key in obj:
            return obj[key]
        raise PredicateError(f"Unknown id: {key!r}.")
    try:
        return obj[key]
    except (KeyError, TypeError, IndexError) as exc:
        raise PredicateError(f"Unknown id: {key!r}.") from exc


def _has_item(obj: Any, key: str) -> bool:
    if isinstance(obj, dict):
        return key in obj
    try:
        obj[key]
    except (KeyError, TypeError, IndexError):
        return False
    return True


def _iter_values(obj: Any) -> list[Any]:
    if isinstance(obj, dict):
        return list(obj.values())
    return list(obj)
