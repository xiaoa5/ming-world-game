"""Observed-only deterministic surrogate policy for future decision-layer tests."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from ming_world_engine.contracts.visibility_bands import SERIOUS_REBEL_BANDS

NOOP_ACTION = "空过"
FISCAL_LOW_TREASURY_THRESHOLD = 80
SMALL_ACTION_AMOUNT = 20
HIGH_UNREST_THRESHOLD = 60
UNSTABLE_LIAO_BANDS = frozenset({"军心不稳", "军心将变", "哗变"})


def _number(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _regions(observed: Mapping[str, Any]) -> Mapping[str, Any]:
    return _mapping(observed.get("regions"))


def _is_usable_region(region: Mapping[str, Any]) -> bool:
    return str(region.get("control_note", "")).strip() != "occupied"


def _usable_region_rows(observed: Mapping[str, Any]) -> list[tuple[str, Mapping[str, Any]]]:
    rows: list[tuple[str, Mapping[str, Any]]] = []
    for name, raw_region in _regions(observed).items():
        region = _mapping(raw_region)
        if name and _is_usable_region(region):
            rows.append((str(name), region))
    return rows


def _fiscal_target(observed: Mapping[str, Any]) -> str | None:
    rows = _usable_region_rows(observed)
    if not rows:
        return None
    return min(
        rows,
        key=lambda item: (_number(item[1].get("observed_unrest")), item[0]),
    )[0]


def _relief_target(observed: Mapping[str, Any]) -> str | None:
    candidates: list[tuple[float, str]] = []
    for name, region in _usable_region_rows(observed):
        unrest = _number(region.get("observed_unrest"))
        unrest_band = str(region.get("unrest_band", "")).strip()
        if unrest >= HIGH_UNREST_THRESHOLD or unrest_band in {"大乱", "鼎沸"}:
            candidates.append((unrest, name))
    if not candidates:
        return None
    return min(candidates, key=lambda item: (-item[0], item[1]))[1]


def _rebel_target(observed: Mapping[str, Any]) -> str | None:
    candidates: list[str] = []
    for name, region in _usable_region_rows(observed):
        if str(region.get("rebel_band", "")).strip() in SERIOUS_REBEL_BANDS:
            candidates.append(name)
    return min(candidates) if candidates else None


def _liao_unstable(observed: Mapping[str, Any]) -> bool:
    liao = _mapping(observed.get("liao"))
    warning_band = str(liao.get("warning_band", "")).strip()
    return bool(liao.get("mutiny")) or warning_band in UNSTABLE_LIAO_BANDS


def choose_observed_greedy_actions(observed: Mapping[str, Any]) -> tuple[str, ...]:
    """Choose one conservative command from an observed snapshot-like mapping."""

    treasury = _number(observed.get("treasury"))
    if treasury < FISCAL_LOW_TREASURY_THRESHOLD:
        province = _fiscal_target(observed)
        if province is None:
            return (NOOP_ACTION,)
        return (f"核账 {province}",)

    if treasury >= SMALL_ACTION_AMOUNT and _liao_unstable(observed):
        return (f"拨饷 督师 {SMALL_ACTION_AMOUNT}",)

    if treasury >= SMALL_ACTION_AMOUNT:
        province = _relief_target(observed)
        if province is not None:
            return (f"赈济 {province} {SMALL_ACTION_AMOUNT}",)

    if treasury >= SMALL_ACTION_AMOUNT:
        province = _rebel_target(observed)
        if province is not None:
            return (f"剿匪 {province} {SMALL_ACTION_AMOUNT}",)

    return (NOOP_ACTION,)


__all__ = ["choose_observed_greedy_actions"]
