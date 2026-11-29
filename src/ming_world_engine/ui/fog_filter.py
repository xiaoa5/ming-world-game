"""R7 O2：fog_level=1 轻雾——只雾敌军(含流寇)的数值字段，替换为 band 字符串。

用户已拍板"只雾敌军"：己方(明+关宁+东江)军队/明境区块全真值不动。规则刻意简单——
非明即雾(后金/流寇/荷兰一视同仁)，第一档就含流寇(比"只雾后金+台湾"多一点点，
但规则更简单；玩家试玩嫌难可退)。

band 阈值直接复用 `agents/blind_projection.band_value` 的同款低/高界（manpower
15/35、其余 35/65）——LLM 上下文和玩家轻雾对同一支军队给出相同 band，"人机同雾"，
不重定阈值。

只在快照 dict 上过滤（deepcopy 后原地改写），不碰 world、不另调 observed_snapshot——
轻雾第一档用不到 observer 记忆，敌我判定用快照里现成的 power_id/owner_id 字段即可。
"""

from __future__ import annotations

from copy import deepcopy
from typing import Any

from ming_world_engine.agents.blind_projection import band_value

# 与 rules/army_logistics.py、rules/command_group.py 的同名常量同值——小常量各文件
# 各放一份是既有风格（这几处都不足以为它单开一个共享模块）。
_MING_SIDE_IDS = frozenset({"ming", "guanning", "dongjiang_command"})

# (low, high) 阈值逐字段对齐 agents.blind_projection.build_blind_army_card。
_ARMY_BAND_FIELDS: dict[str, tuple[float, float]] = {
    "manpower": (15.0, 35.0),
    "supply": (35.0, 65.0),
    "morale": (35.0, 65.0),
    "training": (35.0, 65.0),
    "equipment": (35.0, 65.0),
}


def _is_enemy_power(power_id: Any) -> bool:
    return str(power_id or "") not in _MING_SIDE_IDS


def _fog_army(army: dict[str, Any]) -> None:
    for field, (low, high) in _ARMY_BAND_FIELDS.items():
        if field in army:
            army[field] = band_value(army.get(field), low=low, high=high)


def _fog_region_meta(region: dict[str, Any]) -> None:
    if "garrison_manpower" not in region:
        return
    try:
        has_garrison = float(region.get("garrison_manpower")) > 0.0
    except (TypeError, ValueError):
        has_garrison = False
    region["garrison_manpower"] = "有守军" if has_garrison else "无守军"


def apply_fog(debug: dict[str, Any]) -> dict[str, Any]:
    """fog_level>=1 的过滤器：deepcopy 快照后原地改写敌军/敌方本土区块的数值字段。

    只读快照 dict 本身就够（power_id/owner_id 都已在里面），故不需要 world 参数。
    """

    fogged = deepcopy(debug)
    for army in fogged.get("armies", {}).values():
        if isinstance(army, dict) and _is_enemy_power(army.get("power_id")):
            _fog_army(army)
    for region in fogged.get("regions_meta", {}).values():
        if isinstance(region, dict) and _is_enemy_power(region.get("owner_id")):
            _fog_region_meta(region)
    return fogged


__all__ = ["apply_fog"]
