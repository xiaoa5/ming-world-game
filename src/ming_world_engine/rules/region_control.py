"""Region mode, control, and fiscal-control helpers for the deterministic map layer."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from ming_world_engine.domain import are_hostile_camps
from ming_world_engine.rules.presence import (
    MIN_CONTEST_MANPOWER,
    active_armies_in_region,
    army_presence_strength,
    camp_id_for_power,
    compute_region_presence,
    contested_camps,
)
from ming_world_engine.rules.transport import (
    TRANSPORT_SOURCE_EXHAUSTED_STATUS,
    transport_cut_source_view,
)

CONTESTED_REMIT_FACTOR = 0.25
HOSTILE_CONTROLLED_REMIT_FACTOR = 0.0
ADMINISTERED_REMIT_FACTOR = 1.0
DOMINANCE_RATIO = 1.25
DOMINANCE_MONTHS_TO_CAPTURE = 2
MIN_OCCUPATION_GARRISON = 2.0
MAX_OCCUPATION_GARRISON = 8.0


def owner_camp(world: dict[str, Any], region_id: str) -> str:
    """Return the legal owner's camp for a region."""

    region = world.get("regions", {}).get(region_id, {})
    if not isinstance(region, dict):
        return ""
    return camp_id_for_power(world, region.get("owner_id"))


def controller_camp(world: dict[str, Any], region_id: str) -> str:
    """Return the practical controller's camp for a region."""

    region = world.get("regions", {}).get(region_id, {})
    if not isinstance(region, dict):
        return ""
    return camp_id_for_power(world, region.get("controller_id"))


def is_hostile_controlled_ming_region(world: dict[str, Any], region_id: str) -> bool:
    """True when a legally Ming region is practically held by a hostile camp."""

    region = world.get("regions", {}).get(region_id)
    if not isinstance(region, dict):
        return False
    legal_camp = owner_camp(world, region_id)
    practical_camp = controller_camp(world, region_id)
    return legal_camp == "ming_camp" and are_hostile_camps(legal_camp, practical_camp)


def is_ming_camp_controlled(world: dict[str, Any], region_id: str) -> bool:
    """True when the region's practical controller belongs to the Ming camp."""

    return controller_camp(world, region_id) == "ming_camp"


def is_ming_administerable(world: dict[str, Any], region_id: str) -> bool:
    """True when Ming civil administration can still reach a legal Ming region."""

    region = world.get("regions", {}).get(region_id)
    if not isinstance(region, dict):
        return False
    if region.get("owner_id") != "ming":
        return False
    if region.get("mode") == "wasteland":
        return False
    return is_ming_camp_controlled(world, region_id)


def is_ming_action_allowed(world: dict[str, Any], region_id: str, kind: str) -> tuple[bool, str]:
    """Return whether a Ming order can be applied to a region and why not."""

    region = world.get("regions", {}).get(region_id)
    if not isinstance(region, dict):
        return False, "未知地区"
    if kind in {"进军", "攻击", "练兵", "配械", "补给"}:
        return True, ""
    if region.get("owner_id") != "ming":
        return False, "非大明辖区，政令不达"
    if region.get("mode") == "wasteland":
        return False, "此地荒废，政令不达"
    if is_hostile_controlled_ming_region(world, region_id):
        return False, "此地已失控，政令不达"
    if kind == "募兵" and not is_ming_camp_controlled(world, region_id):
        return False, "此地已失控，不能募兵"
    if kind == "裁驿":
        provinces = world.get("provinces")
        if isinstance(provinces, Mapping) and region_id not in provinces:
            return False, "此地区非省级辖区，裁驿不适用"
        source = transport_cut_source_view(world, region_id)
        if source["status"] == TRANSPORT_SOURCE_EXHAUSTED_STATUS:
            return False, "驿传已裁尽，本局不可再次裁撤"
    return True, ""


def _round_presence(value: float) -> float:
    return round(max(0.0, value), 3)


def _non_contested_mode(region: dict[str, Any]) -> str:
    controller_id = region.get("controller_id")
    if not controller_id:
        return "wasteland"
    if controller_id != region.get("owner_id"):
        return "controlled"
    return "administered"


def _mode_for_region(world: dict[str, Any], region_id: str) -> tuple[str, list[str]]:
    hostile = contested_camps(world, region_id)
    if hostile:
        return "contested", hostile
    region = world["regions"][region_id]
    return _non_contested_mode(region), []


def _dominant_camp(presence: dict[str, float]) -> str | None:
    ranked = sorted(
        ((camp, float(strength)) for camp, strength in presence.items() if strength > 0.0),
        key=lambda item: item[1],
        reverse=True,
    )
    if not ranked:
        return None
    camp, strength = ranked[0]
    second = ranked[1][1] if len(ranked) > 1 else 0.0
    if strength < MIN_CONTEST_MANPOWER:
        return None
    if second > 0.0 and strength < second * DOMINANCE_RATIO:
        return None
    return camp


def _power_ids_for_camp(world: dict[str, Any], camp_id: str) -> list[str]:
    return [
        power_id
        for power_id, power in world.get("powers", {}).items()
        if isinstance(power, dict) and power.get("camp_id") == camp_id
    ]


def _dominant_power_id(world: dict[str, Any], region_id: str, camp_id: str) -> str | None:
    ranked: list[tuple[float, str]] = []
    for army in active_armies_in_region(world, region_id):
        power_id = army.get("power_id")
        if camp_id_for_power(world, power_id) != camp_id:
            continue
        ranked.append((army_presence_strength(world, army), str(power_id)))
    if ranked:
        return max(ranked, key=lambda item: item[0])[1]

    region = world.get("regions", {}).get(region_id, {})
    garrison_power = region.get("garrison_power_id")
    if camp_id_for_power(world, garrison_power) == camp_id:
        return str(garrison_power)

    controller_id = region.get("controller_id")
    if camp_id_for_power(world, controller_id) == camp_id:
        return str(controller_id)

    power_ids = _power_ids_for_camp(world, camp_id)
    return power_ids[0] if power_ids else None


def preferred_controller_for_camp(
    world: dict[str, Any],
    region_id: str,
    camp_id: str,
) -> str | None:
    """Choose the practical controller that should represent a dominant camp."""

    if camp_id == "ming_camp":
        powers = world.get("powers", {})
        for power_id in ("dongjiang_command", "guanning", "ming"):
            power = powers.get(power_id, {})
            if not isinstance(power, dict):
                continue
            if power_id == "ming" or region_id in tuple(power.get("defense_regions", ())):
                return power_id
        return _dominant_power_id(world, region_id, camp_id)

    ranked: list[tuple[float, str]] = []
    for army in active_armies_in_region(world, region_id):
        power_id = army.get("power_id")
        if camp_id_for_power(world, power_id) != camp_id:
            continue
        ranked.append((army_presence_strength(world, army), str(power_id)))
    if ranked:
        return max(ranked, key=lambda item: item[0])[1]

    if camp_id == "houjin_camp" and "houjin" in world.get("powers", {}):
        return "houjin"

    return _dominant_power_id(world, region_id, camp_id)


def _active_controller_armies(world: dict[str, Any], region_id: str, controller_camp: str) -> list[dict]:
    return [
        army
        for army in active_armies_in_region(world, region_id)
        if camp_id_for_power(world, army.get("power_id")) == controller_camp
    ]


def _dominance_ratio(candidate_strength: float, controller_strength: float) -> float:
    return round(candidate_strength / max(controller_strength, 1e-6), 3)


def defensive_presence_multiplier(world: dict[str, Any], region_id: str, controller_camp: str) -> float:
    """守方【有效军力】倍率：城防(fortification) + 守军火力(红夷大炮城墙) → 抗易主。
    让宁远这种红夷大炮要塞凭头数挡不住、得真打下来（接刀3 火炮守城强 + cannon_lag 攻城弱）。封顶 2.5。"""
    region = world.get("regions", {}).get(region_id, {})
    fort = float(region.get("fortification", 0.0)) / 100.0          # 0..~1（城防设施再抬）
    fp_num = fp_den = 0.0
    for army in active_armies_in_region(world, region_id):
        if camp_id_for_power(world, army.get("power_id")) != controller_camp:
            continue
        mp = float(army.get("manpower", 0.0))
        mix = army.get("unit_mix") or {}
        fp_num += mp * (float(mix.get("火炮", 0.0)) + float(mix.get("火器", 0.0)))
        fp_den += mp
    firepower = (fp_num / fp_den) if fp_den > 0.0 else 0.0          # 守军火炮+火器占比
    return min(2.5, 1.0 + fort + firepower)                          # 宁远 ≈ 1 + 0.3 + 0.45 = 1.75


def _capture_reason(no_active_controller_army: bool, dominance_months: int) -> str | None:
    if no_active_controller_army:
        return "defender_no_active_army_and_presence_dominant"
    if dominance_months >= DOMINANCE_MONTHS_TO_CAPTURE:
        return "sustained_presence_dominance"
    return None


def _occupation_garrison_manpower(
    world: dict[str, Any],
    region_id: str,
    controller_id: str,
    previous_garrison: float,
) -> float:
    strongest = 0.0
    for army in active_armies_in_region(world, region_id):
        if army.get("power_id") == controller_id:
            strongest = max(strongest, float(army.get("manpower", 0.0)))
    generated = strongest * 0.15 if strongest > 0.0 else previous_garrison * 0.75
    return round(max(MIN_OCCUPATION_GARRISON, min(MAX_OCCUPATION_GARRISON, generated)), 3)


def _fiscal_owner_after_control(region_id: str, region: dict[str, Any], controller_id: str) -> str | None:
    if region.get("owner_id") == controller_id:
        return controller_id
    if region_id == "东江/皮岛":
        return None
    return controller_id


def _sync_power_controlled_regions(world: dict[str, Any], region_id: str, controller_id: str) -> None:
    for power_id, power in world.get("powers", {}).items():
        if not isinstance(power, dict):
            continue
        regions = tuple(power.get("controlled_regions", ()))
        if power_id == controller_id:
            if region_id not in regions:
                power["controlled_regions"] = regions + (region_id,)
            continue
        if region_id in regions:
            power["controlled_regions"] = tuple(r for r in regions if r != region_id)


def _control_direction(
    world: dict[str, Any],
    region_id: str,
    old_controller_id: str | None,
    new_controller_id: str,
) -> str:
    legal_camp = owner_camp(world, region_id)
    old_camp = camp_id_for_power(world, old_controller_id)
    new_camp = camp_id_for_power(world, new_controller_id)
    if legal_camp == new_camp and are_hostile_camps(legal_camp, old_camp):
        return "recapture"
    if legal_camp != new_camp and are_hostile_camps(legal_camp, new_camp):
        return "capture"
    return "control_shift"


def update_region_presence_memory(world: dict[str, Any]) -> None:
    """Store per-camp presence and conservative dominance counters on regions."""

    month = int(world.get("month", 0))
    for region_id, region in world.get("regions", {}).items():
        try:
            presence = compute_region_presence(world, region_id)
        except (KeyError, TypeError, ValueError):
            presence = {}
        memory = region.setdefault("presence_memory", {})
        if not isinstance(memory, dict):
            memory = {}
            region["presence_memory"] = memory
        dominant = _dominant_camp(presence)

        for camp, strength in presence.items():
            previous = memory.get(camp, {})
            previous_months = int(previous.get("dominance_months", 0)) if isinstance(previous, dict) else 0
            memory[camp] = {
                "last_strength": _round_presence(float(strength)),
                "dominance_months": previous_months + 1 if camp == dominant else 0,
                "last_seen_month": month,
            }

        for camp, record in list(memory.items()):
            if camp in presence:
                continue
            if isinstance(record, dict):
                record["last_strength"] = 0.0
                record["dominance_months"] = 0


def update_region_modes(world: dict[str, Any]) -> list[dict[str, Any]]:
    """Apply administered/contested mode changes."""

    month = int(world.get("month", 0))
    log = world.setdefault("control_log", [])
    changes: list[dict[str, Any]] = []
    for region_id, region in world.get("regions", {}).items():
        old_mode = str(region.get("mode", "administered"))
        try:
            new_mode, hostile = _mode_for_region(world, region_id)
        except (KeyError, TypeError, ValueError):
            new_mode, hostile = _non_contested_mode(region), []
        if new_mode == old_mode:
            continue
        region["mode"] = new_mode
        entry = {
            "month": month,
            "type": "mode_change",
            "region_id": region_id,
            "old_mode": old_mode,
            "new_mode": new_mode,
            "controller_id": region.get("controller_id"),
            "contested_camps": list(hostile),
            "reason": "contested_threshold" if new_mode == "contested" else "contested_cleared",
        }
        log.append(entry)
        changes.append(entry)
    return changes


def apply_region_controller_transfers(world: dict[str, Any]) -> list[dict[str, Any]]:
    """Transfer practical controller after hostile dominance overcomes local defense."""

    month = int(world.get("month", 0))
    log = world.setdefault("control_log", [])
    changes: list[dict[str, Any]] = []
    for region_id, region in world.get("regions", {}).items():
        controller_id = region.get("controller_id")
        controller_camp = camp_id_for_power(world, controller_id)
        if not controller_id or not controller_camp:
            continue
        try:
            presence = compute_region_presence(world, region_id)
        except (KeyError, TypeError, ValueError):
            continue
        candidate_camp = _dominant_camp(presence)
        if not candidate_camp or candidate_camp == controller_camp:
            region.pop("controller_candidate", None)
            continue
        if not are_hostile_camps(candidate_camp, controller_camp):
            region.pop("controller_candidate", None)
            continue

        candidate_strength = float(presence.get(candidate_camp, 0.0))
        # 守方有效军力 = 头数 × 城防/火力倍率（红夷大炮要塞凭头数挡不住、得真打）。
        controller_strength = float(presence.get(controller_camp, 0.0)) * defensive_presence_multiplier(
            world, region_id, controller_camp
        )
        if candidate_strength < max(MIN_CONTEST_MANPOWER, controller_strength * DOMINANCE_RATIO):
            region.pop("controller_candidate", None)
            continue

        candidate_power_id = preferred_controller_for_camp(world, region_id, candidate_camp)
        if not candidate_power_id:
            region.pop("controller_candidate", None)
            continue

        memory = region.get("presence_memory", {})
        candidate_memory = memory.get(candidate_camp, {}) if isinstance(memory, dict) else {}
        dominance_months = (
            int(candidate_memory.get("dominance_months", 0))
            if isinstance(candidate_memory, dict)
            else 0
        )
        no_active_controller_army = not _active_controller_armies(world, region_id, controller_camp)
        reason = _capture_reason(no_active_controller_army, dominance_months)
        region["controller_candidate"] = candidate_power_id
        if reason is None:
            continue

        old_mode = str(region.get("mode", _non_contested_mode(region)))
        old_controller = region.get("controller_id")
        old_fiscal_owner = region.get("fiscal_owner_id")
        old_garrison_power = region.get("garrison_power_id")
        old_garrison_manpower = float(region.get("garrison_manpower", 0.0))
        new_mode = "administered" if region.get("owner_id") == candidate_power_id else "controlled"
        new_fiscal_owner = _fiscal_owner_after_control(region_id, region, candidate_power_id)
        direction = _control_direction(world, region_id, old_controller, candidate_power_id)
        new_garrison = _occupation_garrison_manpower(
            world,
            region_id,
            candidate_power_id,
            old_garrison_manpower,
        )

        region["controller_id"] = candidate_power_id
        region["mode"] = new_mode
        region["fiscal_owner_id"] = new_fiscal_owner
        region["garrison_power_id"] = candidate_power_id
        region["garrison_manpower"] = new_garrison
        region.pop("controller_candidate", None)
        _sync_power_controlled_regions(world, region_id, candidate_power_id)

        entry = {
            "month": month,
            "type": "controller_change",
            "region_id": region_id,
            "old_mode": old_mode,
            "new_mode": new_mode,
            "from_controller": old_controller,
            "to_controller": candidate_power_id,
            "from_fiscal_owner": old_fiscal_owner,
            "to_fiscal_owner": new_fiscal_owner,
            "from_garrison_power": old_garrison_power,
            "to_garrison_power": candidate_power_id,
            "garrison_manpower": new_garrison,
            "direction": direction,
            "dominant_camp": candidate_camp,
            "dominance_months": dominance_months,
            "presence_ratio": _dominance_ratio(candidate_strength, controller_strength),
            "reason": reason,
        }
        log.append(entry)
        changes.append(entry)
    return changes


def run_region_control_tick(world: dict[str, Any]) -> list[dict[str, Any]]:
    """End-of-month mode and practical-control update."""

    world.setdefault("control_log", [])
    update_region_presence_memory(world)
    changes = update_region_modes(world)
    changes.extend(apply_region_controller_transfers(world))
    return changes


def fiscal_remit_factor(world: dict[str, Any], region_id: str) -> float:
    """Scale Ming provincial remittance by current region mode/controller state."""

    region = world.get("regions", {}).get(region_id)
    if not isinstance(region, dict):
        return ADMINISTERED_REMIT_FACTOR
    mode = region.get("mode", "administered")
    if mode == "wasteland":
        return 0.0
    if mode == "contested":
        return CONTESTED_REMIT_FACTOR
    if mode == "controlled":
        owner_camp = camp_id_for_power(world, region.get("owner_id"))
        controller_camp = camp_id_for_power(world, region.get("controller_id"))
        if are_hostile_camps(owner_camp, controller_camp):
            return HOSTILE_CONTROLLED_REMIT_FACTOR
    return ADMINISTERED_REMIT_FACTOR
