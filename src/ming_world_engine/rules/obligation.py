"""义务兵 / population-capped low-cost mobilization.

Design source: `ignorance/ming_military_development_plan.md` §4 (gitignored local
vault, never implemented until now). Applies to any army whose `manpower_model`
(`domain/armies.py` ArmyState) is `"obligation"` and whose `ledger_id` (falling
back to `power_id`) has owned homeland regions declaring `core_population` —
currently only 后金 (沈阳/盛京, 赫图阿拉/建州, ledger_id="houjin"). Absent/mismatched
data means uncapped (additive + gated: Ming's cash recruitment is untouched).

`ledger_id` is deliberately its own concept, not reused from `power_id` directly:
a population pool belongs to a ledger, and today every ledger happens to be
power-scoped (one power = one ledger), but the field exists so a future power
with mixed manpower_models (e.g. a frontier command with both obligation and
cash troops) doesn't have to fake it through power_id.
"""

from __future__ import annotations

from typing import Any

from ming_world_engine.config import feature_enabled


OBLIGATION_MAX_MOBILIZATION_RATIO = 0.20  # 义务兵硬顶 = 本部人口 × 此比例
# 年度战损在此额度内免费恢复；超出才真正伤及人口存量（=永久缩小 max_mobilization）。
# 原设计按年结算，这里按月匀速折算（annual_ratio/12）以贴合本游戏的月度 tick 节奏。
OBLIGATION_ANNUAL_REPLACEMENT_RATIO = 0.05


def core_population(world: dict[str, Any], ledger_id: str) -> float | None:
    """Total mobilizable population across ledger_id's owned homeland regions, net
    of permanent war losses. None when no owned region declares core_population
    (== uncapped for this ledger)."""

    total = 0.0
    found = False
    for region in world.get("regions", {}).values():
        if not isinstance(region, dict):
            continue
        if region.get("owner_id") != ledger_id or "core_population" not in region:
            continue
        total += float(region.get("core_population", 0.0) or 0.0)
        found = True
    if not found:
        return None
    ledger = world.get("powers", {}).get(ledger_id, {})
    lost = float(ledger.get("obligation_population_lost", 0.0) or 0.0) if isinstance(ledger, dict) else 0.0
    return max(0.0, total - lost)


def max_mobilization(world: dict[str, Any], ledger_id: str) -> float | None:
    """Hard manpower ceiling derived from population; None means uncapped."""

    if not feature_enabled(world, "obligation_caps"):
        return None
    population = core_population(world, ledger_id)
    if population is None:
        return None
    return population * OBLIGATION_MAX_MOBILIZATION_RATIO


def record_combat_losses(world: dict[str, Any], ledger_id: str, losses: float) -> None:
    """Absorb this month's combat losses against the free-replacement budget;
    only the excess permanently shrinks core_population (and therefore future
    max_mobilization). No-op for ledgers without population data."""

    if not feature_enabled(world, "obligation_caps") or losses <= 0.0:
        return
    population = core_population(world, ledger_id)
    if population is None:
        return
    powers = world.setdefault("powers", {})
    ledger = powers.setdefault(ledger_id, {})
    current_month = int(world.get("month", 0))
    if int(ledger.get("obligation_budget_month", -1)) != current_month:
        ledger["obligation_budget_month"] = current_month
        ledger["obligation_free_budget_remaining"] = population * OBLIGATION_ANNUAL_REPLACEMENT_RATIO / 12.0
    remaining = float(ledger.get("obligation_free_budget_remaining", 0.0))
    absorbed = min(remaining, losses)
    ledger["obligation_free_budget_remaining"] = remaining - absorbed
    excess = losses - absorbed
    if excess > 0.0:
        ledger["obligation_population_lost"] = float(ledger.get("obligation_population_lost", 0.0)) + excess


__all__ = [
    "OBLIGATION_ANNUAL_REPLACEMENT_RATIO",
    "OBLIGATION_MAX_MOBILIZATION_RATIO",
    "core_population",
    "max_mobilization",
    "record_combat_losses",
]
