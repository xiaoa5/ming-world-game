from __future__ import annotations

from ming_world_engine.rules._shared import _power_side


# ── 继位链（人物·继位）：以势力为中心、预定单链。
# 混战模式不因首都失守终局：当前都城被占则自动迁到本方控制的最高税基地区。
SUCCESSION_CHAINS: dict[str, tuple[str, ...]] = {
    "ming": ("chongzhen", "hongguang", "yongli"),          # 崇祯→弘光(福王,南渡)→永历
    "houjin": ("huangtaiji", "dorgon", "shunzhi"),         # 皇太极→多尔衮(摄政)→顺治
    "rebels_li_zicheng": ("gao_yingxiang", "li_zicheng"),  # 高迎祥→李自成(闯王/大顺)
}
LEADER_SEATS: dict[str, str] = {"ming": "北直隶/京师", "houjin": "沈阳/盛京"}  # 都城：失守则首领殒
REMOVED_LEADER_STATUSES = ("dead", "fallen", "captured", "imprisoned")  # offstage 不算被除（尚未即位）


def _capital_fallback_score(region: dict) -> tuple[float, float, float, float]:
    return (
        float(region.get("tax_base", 0.0) or 0.0),
        float(region.get("registered_base", 0.0) or 0.0),
        float(region.get("forage_base", 0.0) or 0.0),
        float(region.get("garrison_manpower", 0.0) or 0.0),
    )


def _auto_relocate_capital_after_loss(
    world: dict,
    power_id: str,
    *,
    lost_capital: str,
    controller: str,
) -> str | None:
    side = _power_side(power_id)
    candidates: list[tuple[tuple[float, float, float, float], str]] = []
    for region_id, region in world.get("regions", {}).items():
        if region_id == lost_capital or not isinstance(region, dict):
            continue
        current_controller = region.get("controller_id")
        if current_controller and _power_side(str(current_controller)) == side:
            candidates.append((_capital_fallback_score(region), str(region_id)))
    if not candidates:
        return None
    _, destination = max(candidates, key=lambda item: (item[0], item[1]))
    world.setdefault("capital", {})[power_id] = destination
    leader_id = world.get("powers", {}).get(power_id, {}).get("leader_id")
    leader = world.get("characters", {}).get(leader_id)
    if isinstance(leader, dict):
        leader["location"] = destination
    world.setdefault("capital_history", []).append(
        {
            "month": int(world.get("month", 0) or 0),
            "power_id": power_id,
            "from": lost_capital,
            "to": destination,
            "reason": "capital_lost_auto_relocation",
            "lost_to": controller,
        }
    )
    return destination


def run_succession(world: dict) -> None:
    """Resolve leader removal and capital loss.

    Capital loss triggers automatic relocation in the current mixed-war loop.
    Non-capital leader removal can still advance the predefined succession chain.
    """
    regions = world.get("regions", {})
    characters = world.get("characters", {})
    powers = world.get("powers", {})
    for power_id, chain in SUCCESSION_CHAINS.items():
        power = powers.get(power_id)
        if not isinstance(power, dict):
            continue
        current = power.get("leader_id")
        cur_char = characters.get(current)
        if not isinstance(cur_char, dict):
            continue
        # 触发：当前都城被敌侧控制 → 自动迁到本方仍控制的最高税基地区。
        seat = world.get("capital", {}).get(power_id) or LEADER_SEATS.get(power_id)
        if seat and cur_char.get("status") == "active":
            controller = regions.get(seat, {}).get("controller_id")
            if controller and _power_side(str(controller)) != _power_side(power_id):
                relocated = _auto_relocate_capital_after_loss(
                    world,
                    str(power_id),
                    lost_capital=str(seat),
                    controller=str(controller),
                )
                if relocated:
                    continue
                cur_char["status"] = "fallen"
                power["status"] = "collapsed"
        # 继位：当前首领【被除】(dead/fallen/captured/…) → 链中下一位继位。offstage 不触发（尚未即位）。
        if cur_char.get("status") in REMOVED_LEADER_STATUSES and current in chain:
            idx = chain.index(current)
            for nxt in chain[idx + 1:]:
                nxt_char = characters.get(nxt)
                if isinstance(nxt_char, dict) and nxt_char.get("status") not in REMOVED_LEADER_STATUSES:
                    nxt_char["status"] = "active"
                    power["leader_id"] = nxt
                    break


__all__ = [
    "SUCCESSION_CHAINS",
    "LEADER_SEATS",
    "REMOVED_LEADER_STATUSES",
    "_capital_fallback_score",
    "_auto_relocate_capital_after_loss",
    "run_succession",
]
