"""R7 O1：玩家指挥台管道——build_player_view(debug, world) -> dict。

`ui/html_bridge.py` 的 `build_main_ui_state` 一直直接吃 `debug_snapshot`（模块 docstring
自称"真值玩法"）；本模块是它和指挥台之间新加的一层，按 `world["fog_level"]` 决定
指挥台看到的是真值还是轻雾后的投影：

- `fog_level=0`（默认，absent 视为 0）：保留玩家投影允许的数据；truth-only 控制面字段会先剥离。
- `fog_level>=1`：交给 `ui/fog_filter.py`（O2）。

只改指挥台这一条管道；总览/原始真值等 debug 仪器 tab 仍直接读 `st.session_state.debug`，
不受影响。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any


TRUTH_ONLY_PLAYER_VIEW_KEYS = frozenset(
    {
        "run_config",
        "features",
        "feature_overrides",
        "effective_features",
        "capacity",
        "obligation",
        "gentry_flight_log",
    }
)


def build_player_view(debug: Mapping[str, Any], world: Mapping[str, Any]) -> dict[str, Any]:
    player_safe = {
        key: value
        for key, value in debug.items()
        if key not in TRUTH_ONLY_PLAYER_VIEW_KEYS
    }
    fog_level = int(world.get("fog_level", 0) or 0)
    if fog_level <= 0:
        return player_safe
    from ming_world_engine.ui.fog_filter import apply_fog

    return apply_fog(player_safe)


__all__ = ["TRUTH_ONLY_PLAYER_VIEW_KEYS", "build_player_view"]
