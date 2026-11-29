"""R7 E2：反事实(what-if)战役的发起事件——与 `historical_events.py` 分开放，因为
那边的锚点默认=史实发生过的事，这里的锚点默认=**没发生**（台湾远征从未成行）。

`EventRule.gate` 的 PredicateTree 只走 dotted state path，表达不了"明方存在一支
满足条件的军"这种存在性判断（army 路径要求预先点名具体 army_id）。参照
`docs/r7_depth_plan_2026-07-06.md` E2 条目的降级方案：用一个每月刷新的自定义 flag
(`ming_seaborne_expedition_ready`)承载 exact derived readiness，由 `ming_sketch.step()`
仅在 event-scan 作用域内临时安装；扫描结束即恢复，避免把纯派生 cache 写入持久 world。

一朝征服(`flag.taiwan_conquered`)就永久不再弹；未征服则用 `EventRule` 原生的
`cooldown_months` 机制自动限速重弹——不必再手搓倒计时 flag。
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from typing import Any

from ming_world_engine.rules.events import (
    EventRule,
    LaunchCampaignEffect,
    PredicateRef,
    PredicateTree,
    TimeWindow,
)

_MING_SIDE_POWER_IDS = ("ming", "guanning", "dongjiang_command")
TAIWAN_EXPEDITION_LAUNCH_REGION = "福建"
TAIWAN_EXPEDITION_MANPOWER_MIN = 12.0
TAIWAN_EXPEDITION_SUPPLY_MIN = 60.0
TAIWAN_EXPEDITION_NAVAL_SHARE_MIN = 0.25
TAIWAN_EXPEDITION_TREASURY_MIN = 100.0
TAIWAN_EXPEDITION_READY_FLAG = "ming_seaborne_expedition_ready"


def _active_ming_formations_in_fujian(world: Mapping[str, Any]) -> tuple[str, ...]:
    armies = world.get("armies")
    if not isinstance(armies, Mapping):
        return ()
    return tuple(
        sorted(
            str(army_id)
            for army_id, army in armies.items()
            if isinstance(army, Mapping)
            and army.get("power_id") in _MING_SIDE_POWER_IDS
            and army.get("location") == TAIWAN_EXPEDITION_LAUNCH_REGION
            and army.get("status") == "active"
        )
    )


def _army(world: Mapping[str, Any], army_id: str) -> Mapping[str, Any]:
    armies = world.get("armies")
    if not isinstance(armies, Mapping):
        return {}
    army = armies.get(army_id)
    return army if isinstance(army, Mapping) else {}


def _naval_share(army: Mapping[str, Any]) -> float:
    unit_mix = army.get("unit_mix")
    if not isinstance(unit_mix, Mapping):
        return 0.0
    return float(unit_mix.get("水师", 0.0) or 0.0)


def taiwan_expedition_ready_army_ids(world: Mapping[str, Any]) -> tuple[str, ...]:
    """Return formations satisfying every fixed Sprint 08D formation gate."""

    return tuple(
        army_id
        for army_id in _active_ming_formations_in_fujian(world)
        if (
            float(_army(world, army_id).get("manpower", 0.0) or 0.0)
            >= TAIWAN_EXPEDITION_MANPOWER_MIN
            and float(_army(world, army_id).get("supply", 0.0) or 0.0)
            >= TAIWAN_EXPEDITION_SUPPLY_MIN
            and _naval_share(_army(world, army_id)) >= TAIWAN_EXPEDITION_NAVAL_SHARE_MIN
        )
    )


def taiwan_expedition_readiness(world: Mapping[str, Any]) -> dict[str, Any]:
    """Return pure derived readiness and stable why-not diagnostics.

    Candidate narrowing prevents several individually unready formations from
    combining their attributes into one fictional expedition. Raw values stay
    in the candidate world; this helper returns booleans and stable codes only.
    """

    candidates = _active_ming_formations_in_fujian(world)
    manpower_ready = tuple(
        army_id
        for army_id in candidates
        if float(_army(world, army_id).get("manpower", 0.0) or 0.0)
        >= TAIWAN_EXPEDITION_MANPOWER_MIN
    )
    supply_ready = tuple(
        army_id
        for army_id in manpower_ready
        if float(_army(world, army_id).get("supply", 0.0) or 0.0)
        >= TAIWAN_EXPEDITION_SUPPLY_MIN
    )
    formation_ready = tuple(
        army_id
        for army_id in supply_ready
        if _naval_share(_army(world, army_id)) >= TAIWAN_EXPEDITION_NAVAL_SHARE_MIN
    )

    treasury_ready = (
        float(world.get("treasury", 0.0) or 0.0) >= TAIWAN_EXPEDITION_TREASURY_MIN
    )
    armies = world.get("armies")
    dutch = armies.get("dutch_garrison") if isinstance(armies, Mapping) else None
    dutch_ready = isinstance(dutch, Mapping) and dutch.get("status") == "active"
    raw_flags = world.get("flags")
    flags = raw_flags if isinstance(raw_flags, Mapping) else {}
    taiwan_available = not bool(flags.get("taiwan_conquered", False))

    reasons: list[str] = []
    if not candidates:
        reasons.append("no_active_ming_formation_in_fujian")
    elif not manpower_ready:
        reasons.append("expedition_manpower_insufficient")
    elif not supply_ready:
        reasons.append("expedition_supply_insufficient")
    elif not formation_ready:
        reasons.append("expedition_naval_component_insufficient")
    if not treasury_ready:
        reasons.append("expedition_treasury_insufficient")
    if not dutch_ready:
        reasons.append("dutch_garrison_inactive")
    if not taiwan_available:
        reasons.append("taiwan_already_conquered")

    predicate_results = [
        {"predicate": "active_ming_formation_in_fujian", "passed": bool(candidates)},
        {"predicate": "expedition_manpower_minimum", "passed": bool(manpower_ready)},
        {"predicate": "expedition_supply_minimum", "passed": bool(supply_ready)},
        {
            "predicate": "expedition_naval_component_minimum",
            "passed": bool(formation_ready),
        },
        {"predicate": "expedition_treasury_minimum", "passed": treasury_ready},
        {"predicate": "dutch_garrison_active", "passed": dutch_ready},
        {"predicate": "taiwan_not_conquered", "passed": taiwan_available},
    ]
    return {
        "ready": bool(formation_ready)
        and treasury_ready
        and dutch_ready
        and taiwan_available,
        "reason_codes": reasons,
        "predicate_results": predicate_results,
    }


def refresh_taiwan_expedition_flags(world: dict[str, Any]) -> None:
    """Refresh the legacy persistent presence flag without caching readiness."""

    flags = world.setdefault("flags", {})
    flags["ming_army_in_fujian"] = 1 if _active_ming_formations_in_fujian(world) else 0


@contextmanager
def taiwan_expedition_event_scan_flags(
    world: dict[str, Any],
) -> Iterator[None]:
    """Expose exact readiness only while the event rules consume it.

    The legacy presence flag remains persistent for backward-compatible world
    state. The stricter Sprint 08D fact is a derived cache: preserve a
    caller-supplied value, or remove the temporary key after the scan.
    """

    refresh_taiwan_expedition_flags(world)
    flags = world.setdefault("flags", {})
    missing = object()
    previous = flags.get(TAIWAN_EXPEDITION_READY_FLAG, missing)
    readiness = taiwan_expedition_readiness(world)
    flags[TAIWAN_EXPEDITION_READY_FLAG] = 1 if readiness["ready"] else 0
    try:
        yield
    finally:
        # A transactional event may commit by replacing the entire world (and
        # therefore its ``flags`` mapping).  Always clean the currently
        # committed mapping rather than the pre-scan object reference.
        current_flags = world.get("flags")
        if not isinstance(current_flags, dict):
            current_flags = {}
            world["flags"] = current_flags
        if previous is missing:
            current_flags.pop(TAIWAN_EXPEDITION_READY_FLAG, None)
        else:
            current_flags[TAIWAN_EXPEDITION_READY_FLAG] = previous


# 史实=没打：这里没有对应的"史实结算包"——default_history 分支就是纯粹的"作罢"
# （`tactical/campaign.py` 的 default_history_effects() 对未登记的 campaign_id 回退到
# 空 tuple，不需要在这里额外声明一份）。
TAIWAN_EXPEDITION_EVENT = EventRule(
    id="taiwan_expedition_offer",
    title="跨海远征台湾之议",
    kind="what-if",
    event_type="expedition_offer",
    once=False,
    cooldown_months=12,  # 作罢/兵败后 12 个月再议；征服后 flag.taiwan_conquered 永久闸死
    time_window=TimeWindow(1628, 1, None, None),
    gate=PredicateTree(
        all=(
            PredicateRef("flag.taiwan_conquered", "==0"),
            PredicateRef(f"flag.{TAIWAN_EXPEDITION_READY_FLAG}", ">=1"),
        ),
    ),
    effects=(LaunchCampaignEffect("taiwan_expedition"),),
    summary="福建已有兵马可渡，荷兰人仍据台湾大员——是否跨海远征？",
)


__all__ = [
    "TAIWAN_EXPEDITION_EVENT",
    "TAIWAN_EXPEDITION_LAUNCH_REGION",
    "TAIWAN_EXPEDITION_MANPOWER_MIN",
    "TAIWAN_EXPEDITION_NAVAL_SHARE_MIN",
    "TAIWAN_EXPEDITION_READY_FLAG",
    "TAIWAN_EXPEDITION_SUPPLY_MIN",
    "TAIWAN_EXPEDITION_TREASURY_MIN",
    "refresh_taiwan_expedition_flags",
    "taiwan_expedition_event_scan_flags",
    "taiwan_expedition_readiness",
    "taiwan_expedition_ready_army_ids",
]
