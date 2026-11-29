from __future__ import annotations


# ── 刀2 科技数据层（所有科技 present + 默认全开；tech_gating 是事件层"打开科技"的缝）──────────
def initial_tech_registry() -> dict:
    """全部科技 present、默认 unlocked=True。效果落到刀3兵种/刀4地图；事件层回来再 gate（锁→按条件解锁）。"""
    return {
        "西洋火器": {"unlocked": True, "category": "军事"},   # 红夷大炮（刀3）；事件层后默认锁→徐光启+荷兰商路解锁
        "火器": {"unlocked": True, "category": "军事"},        # 三眼铳/鸟铳
        "骑兵": {"unlocked": True, "category": "军事"},        # 后金强项
        "棱堡筑城": {"unlocked": True, "category": "军事"},   # 城防
        "海贸": {"unlocked": True, "category": "经济"},        # 商道/市舶（刀4）
        "农政": {"unlocked": True, "category": "民政"},        # 徐光启农政（刀4 屯田）
    }


def tech_unlocked(world: dict, tech_id: str) -> bool:
    """科技是否可用。gating 关(默认)→全开；开了→读各 tech 的 unlocked。刀3/刀4 的兵种/设施用它判。"""
    if not world.get("tech_gating_enabled", False):
        return True
    return bool(world.get("tech", {}).get(tech_id, {}).get("unlocked", False))


def unlock_tech(world: dict, tech_id: str) -> None:
    """打开一项科技——这就是【事件层"打开科技"职责】的入口（现在没人调；徐光启/荷兰事件回来后调它）。"""
    world.setdefault("tech", {}).setdefault(tech_id, {})["unlocked"] = True


__all__ = [
    "initial_tech_registry",
    "tech_unlocked",
    "unlock_tech",
]
