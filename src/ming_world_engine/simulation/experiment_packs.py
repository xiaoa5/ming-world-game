"""Deterministic experiment parameter packs for Auto Observer Mode."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ming_world_engine.rules.liao_bridge import FRONTIER_ARMY_IDS


@dataclass(frozen=True)
class ExperimentPack:
    id: str
    label: str
    description: str
    notes: tuple[str, ...] = ()


EXPERIMENT_PACKS: dict[str, ExperimentPack] = {
    "balanced_base": ExperimentPack(
        id="balanced_base",
        label="Balanced Base",
        description="Baseline late Ming observer simulation.",
        notes=("Baseline world; no material parameter changes.",),
    ),
    "ming_strong_frontier": ExperimentPack(
        id="ming_strong_frontier",
        label="Ming Strong Frontier",
        description="Stronger Ming frontier defense without scripting outcomes.",
        notes=(
            "+100 treasury",
            "Frontier fortification and garrison manpower boosted.",
            "Guanning, Dongjiang, and capital armies receive better training, equipment, supply, and morale.",
        ),
    ),
    "houjin_rising": ExperimentPack(
        id="houjin_rising",
        label="Houjin Rising",
        description="Stronger Houjin military pressure against the frontier.",
        notes=(
            "Houjin armies receive more manpower, training, equipment, supply, morale, and mobility.",
            "Houjin homeland forage base increased.",
            "Selected Ming frontier defenses are slightly softened.",
        ),
    ),
    "ming_fiscal_collapse": ExperimentPack(
        id="ming_fiscal_collapse",
        label="Ming Fiscal Collapse",
        description="Weaker Ming fiscal capacity and higher leakage pressure.",
        notes=(
            "Treasury reduced.",
            "Liao arrears and fixed zonglu claims increased.",
            "Rich/interior provinces receive higher leakage pressure and weaker bureaucracy.",
        ),
    ),
    "rebel_pressure": ExperimentPack(
        id="rebel_pressure",
        label="Rebel Pressure",
        description="Higher internal unrest and recruitment pressure.",
        notes=(
            "Shaanxi, Henan, Shanxi, and Sichuan unrest/misery increased.",
            "Rebel recruit pools and support increased.",
        ),
    ),
}


def list_experiment_packs() -> list[ExperimentPack]:
    """Return packs in stable UI order."""

    return [EXPERIMENT_PACKS[key] for key in EXPERIMENT_PACKS]


def get_experiment_pack(pack_id: str) -> ExperimentPack:
    """Return an experiment pack or raise a clear error."""

    try:
        return EXPERIMENT_PACKS[pack_id]
    except KeyError as exc:
        raise ValueError(f"unknown experiment pack: {pack_id}") from exc


def _clamp(value: float, lo: float = 0.0, hi: float = 100.0) -> float:
    return max(lo, min(hi, float(value)))


def _region(world: dict[str, Any], region_id: str) -> dict[str, Any] | None:
    region = world.get("regions", {}).get(region_id)
    return region if isinstance(region, dict) else None


def _army(world: dict[str, Any], army_id: str) -> dict[str, Any] | None:
    army = world.get("armies", {}).get(army_id)
    return army if isinstance(army, dict) else None


def _add(
    item: dict[str, Any],
    key: str,
    amount: float,
    *,
    lo: float = 0.0,
    hi: float = 100.0,
) -> None:
    item[key] = _clamp(float(item.get(key, 0.0) or 0.0) + float(amount), lo, hi)


def _mul(
    item: dict[str, Any],
    key: str,
    factor: float,
    *,
    lo: float = 0.0,
    hi: float | None = None,
) -> None:
    value = float(item.get(key, 0.0) or 0.0) * float(factor)
    item[key] = max(lo, value) if hi is None else _clamp(value, lo, hi)


def _record_pack_metadata(world: dict[str, Any], pack: ExperimentPack) -> None:
    world["experiment"] = {
        "pack_id": pack.id,
        "label": pack.label,
        "description": pack.description,
        "notes": list(pack.notes),
    }
    world.setdefault("experiment_log", []).append(
        {
            "month": int(world.get("month", 0) or 0),
            "pack_id": pack.id,
            "label": pack.label,
        }
    )


def _apply_ming_strong_frontier(world: dict[str, Any]) -> None:
    world["treasury"] = float(world.get("treasury", 0.0) or 0.0) + 100.0

    for region_id in ("辽东/关宁", "山海关", "东江/皮岛", "蓟镇"):
        region = _region(world, region_id)
        if not region:
            continue
        _add(region, "fortification", 15.0)
        _add(region, "garrison_manpower", 3.0)

    for army_id in ("guanning_army", "dongjiang_garrison", "jingying"):
        army = _army(world, army_id)
        if not army:
            continue
        _add(army, "training", 12.0)
        _add(army, "equipment", 12.0)
        _add(army, "supply", 10.0)
        _add(army, "morale", 5.0)


def _apply_houjin_rising(world: dict[str, Any]) -> None:
    for army in world.get("armies", {}).values():
        if not isinstance(army, dict) or army.get("power_id") != "houjin":
            continue
        _mul(army, "manpower", 1.25)
        if "base_manpower" in army:
            _mul(army, "base_manpower", 1.25)
        _add(army, "training", 10.0)
        _add(army, "equipment", 8.0)
        _add(army, "supply", 15.0)
        _add(army, "morale", 10.0)
        _add(army, "mobility", 5.0)

    for region_id in ("沈阳/盛京", "赫图阿拉/建州"):
        region = _region(world, region_id)
        if region:
            _mul(region, "forage_base", 1.20)

    liao = _region(world, "辽东/关宁")
    if liao:
        _add(liao, "fortification", -5.0)
    dongjiang = _region(world, "东江/皮岛")
    if dongjiang:
        _add(dongjiang, "garrison_manpower", -1.0)


def _apply_ming_fiscal_collapse(world: dict[str, Any]) -> None:
    world["treasury"] = max(50.0, float(world.get("treasury", 0.0) or 0.0) - 150.0)

    initial_shortfall = 30.0
    claims = world.get("fixed_claims", {})
    dushi = claims.get("dushi_liaodong")
    uses_dushi = world.get("dushi_budget_enabled", True) and isinstance(dushi, dict)
    liao = world.get("liao", {})
    if isinstance(liao, dict):
        if not uses_dushi:
            liao["arrears"] = float(liao.get("arrears", 0.0) or 0.0) + initial_shortfall
        liao["morale"] = _clamp(float(liao.get("morale", 0.0) or 0.0) - 10.0)
        liao["loyalty"] = _clamp(float(liao.get("loyalty", 0.0) or 0.0) - 10.0)

    if uses_dushi:
        dushi["arrears"] = float(dushi.get("arrears", 0.0) or 0.0) + initial_shortfall
        frontier = [
            army for army_id in FRONTIER_ARMY_IDS
            if (army := _army(world, army_id)) is not None
            and army.get("status") not in {"offstage", "destroyed"}
        ]
        for army in frontier:
            army["arrears"] = float(army.get("arrears", 0.0) or 0.0) + initial_shortfall / len(frontier)

    for region_id in ("江南/南直隶", "江淮/淮扬", "湖广", "山东", "山西", "河南"):
        region = _region(world, region_id)
        if not region:
            continue
        _add(region, "leakage_pressure", 15.0)
        _mul(region, "hidden_base", 1.15)
        _add(region, "bureaucracy", -7.0)

    zonglu = world.get("fixed_claims", {}).get("zonglu", {})
    if isinstance(zonglu, dict):
        zonglu["due"] = float(zonglu.get("due", 0.0) or 0.0) + 30.0


def _apply_rebel_pressure(world: dict[str, Any]) -> None:
    for region_id in ("陕西", "河南", "山西", "四川"):
        region = _region(world, region_id)
        if not region:
            continue
        _add(region, "unrest", 20.0, hi=160.0)
        _add(region, "misery", 15.0, hi=160.0)
        _add(region, "recruit_pool", 10.0, hi=160.0)
        _add(region, "rebel_support", 0.15, hi=1.0)


def apply_experiment_pack(world: dict[str, Any], pack_id: str) -> dict[str, Any]:
    """Mutate ``world`` with a deterministic experiment pack and return it."""

    pack = get_experiment_pack(pack_id)
    if pack.id == "ming_strong_frontier":
        _apply_ming_strong_frontier(world)
    elif pack.id == "houjin_rising":
        _apply_houjin_rising(world)
    elif pack.id == "ming_fiscal_collapse":
        _apply_ming_fiscal_collapse(world)
    elif pack.id == "rebel_pressure":
        _apply_rebel_pressure(world)
    elif pack.id != "balanced_base":
        raise ValueError(f"unknown experiment pack: {pack_id}")

    _record_pack_metadata(world, pack)
    return world


__all__ = [
    "EXPERIMENT_PACKS",
    "ExperimentPack",
    "apply_experiment_pack",
    "get_experiment_pack",
    "list_experiment_packs",
]
