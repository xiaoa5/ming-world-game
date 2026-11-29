"""设计债 B2（Wave 3，原 PR-025）：缙绅逃亡 + 隐流跨省传染 + 藩镇厘金。

三件事，分开记账、各自独立可读：

1. **缙绅逃亡**：省份 misery/rebel_power 过阈值（"高压/高危"）→ 该省 `hidden_base`
   （脱册储备，PR-022 地基）按小比例外流；隐流不是凭空消失——它去了某个更安全的省份。
2. **跨省传染**：外流的隐流按 `REGION_GRAPH` 最短跳数打 `CONTAGION_DISTANCE_DECAY**distance`
   折扣，落进目的省的 `dark_flow`（隐流=经手/征收摩擦率，跟 `hidden_base` 是两个不同的
   簿记面——逃亡的缙绅在新省份不会自动变成"新省份的脱册田产"，而是助长当地的经手腐败/
   瞒报，折算成 dark_flow 涨幅）。
3. **藩镇厘金**：关宁/东江对"经过自己驻地的商道"收厘金，进各自（设计债 B1）金库，
   税率封顶（"占贸易额比例封顶"= 用固定税率而非累加值，天然不会失控增长）。

刹车（设计稿点名）：
- 逃亡存量守恒——迁出(`hidden_base` 减)与迁入(`dark_flow` 升，含距离衰减)两头都记账，
  途中折损的部分也记进 `world["gentry_flight_log"]`（不与 PR-022 的 `last_reserve_delta`
  混用——那个字段是单省清丈/核优免的储备内部搬移诊断，缙绅逃亡是跨省新增的另一套流动，
  混进同一个字段会污染既有的"改革活跃度"读数）。
- 厘金按固定税率抽成，不自动增长、不设累加状态。
"""

from __future__ import annotations

from typing import Any

from ming_world_engine.config import feature_enabled
from ming_world_engine.rules.fiscal_accounting import _record_treasury_flow
from ming_world_engine.rules.frontier_fiscal import FRONTIER_COMMAND_HOME_REGION
from ming_world_engine.scenarios.default import REGION_GRAPH

# ── 缙绅逃亡触发阈值 + 传染折扣(糙值待 sweep) ───────────────────
GENTRY_FLIGHT_MISERY_THRESHOLD = 100.0   # 民困超此视为"高压"（满值 160）
GENTRY_FLIGHT_REBEL_THRESHOLD = 30.0     # 流寇火势超此视为"高危"
GENTRY_FLIGHT_RATE = 0.02                # 触发后每月外流的 hidden_base 比例
GENTRY_FLIGHT_SAFE_MISERY = 40.0         # 目的省须"够安全"(民困低于此)才收容
CONTAGION_DISTANCE_DECAY = 0.9           # 每多一跳再打的折扣
DARK_FLOW_CAP = 0.60                     # 与 rules/economy.py 既有 dark_flow 硬顶一致
DARK_FLOW_BUMP_SCALE = 0.05              # 落地隐流额(相对目的省 tax_base)换算 dark_flow 涨幅的系数
DARK_FLOW_BUMP_STEP_CAP = 0.03           # 单次落地最多涨这么多 dark_flow(即便落地额很大)

# ── 藩镇厘金(糙值待 sweep) ───────────────────────────────────────
FRONTIER_LIKIN_RATE = 0.10               # 厘金税率：占该商道月度商值的比例(封顶=固定税率本身)

_DISTANCE_CACHE: dict[str, dict[str, int]] = {}


def _region_distances_from(source: str) -> dict[str, int]:
    """BFS：source 到 `REGION_GRAPH` 里所有可达省份的最短跳数。图是模块级静态常量、
    不随对局变化，按 source 缓存跨 world 实例安全复用。"""

    if source in _DISTANCE_CACHE:
        return _DISTANCE_CACHE[source]
    distances = {source: 0}
    frontier = [source]
    while frontier:
        next_frontier = []
        for node in frontier:
            for neighbor in REGION_GRAPH.get(node, ()):
                if neighbor not in distances:
                    distances[neighbor] = distances[node] + 1
                    next_frontier.append(neighbor)
        frontier = next_frontier
    _DISTANCE_CACHE[source] = distances
    return distances


def _flight_destination(world: dict[str, Any], source: str) -> str | None:
    """挑一个"够安全"的目的省：按跳数最近，同跳数按民困最低，再按省名兜底(确定性排序)。
    遍地烽火(无省够安全)时返回 None——原地锁死，不外流(逃无可逃)。"""

    provinces = world.get("provinces", {})
    distances = _region_distances_from(source)
    candidates = [
        (distances[name], float(province.get("misery", 0.0)), name)
        for name, province in provinces.items()
        if name != source
        and name in distances
        and float(province.get("misery", 0.0)) < GENTRY_FLIGHT_SAFE_MISERY
    ]
    if not candidates:
        return None
    candidates.sort()
    return candidates[0][2]


def run_gentry_flight(world: dict[str, Any]) -> list[dict[str, Any]]:
    """月度缙绅逃亡 tick：高压/高危省的 hidden_base 外流，跨省传染到最近的安全省
    （距离衰减，途中折损记账）。接在 run_rebellion 之后跑(需要当月 misery/rebel_power 定稿)。
    返回本月触发的逃亡事件列表(同时追加进 world["gentry_flight_log"])。
    """

    if not feature_enabled(world, "gentry_flight"):
        return []

    month = int(world.get("month", 0))
    log = world.setdefault("gentry_flight_log", [])
    events: list[dict[str, Any]] = []
    provinces = world.get("provinces", {})

    for name, province in list(provinces.items()):
        misery = float(province.get("misery", 0.0))
        rebel_power = float(province.get("rebel_power", 0.0))
        if misery < GENTRY_FLIGHT_MISERY_THRESHOLD and rebel_power < GENTRY_FLIGHT_REBEL_THRESHOLD:
            continue
        hidden = float(province.get("hidden_base", 0.0))
        if hidden <= 0.0:
            continue
        destination_name = _flight_destination(world, name)
        if destination_name is None:
            continue

        flight_amount = hidden * GENTRY_FLIGHT_RATE
        province["hidden_base"] = hidden - flight_amount

        distance = _region_distances_from(name).get(destination_name, 0)
        arrived = flight_amount * (CONTAGION_DISTANCE_DECAY**distance)
        lost_in_transit = flight_amount - arrived

        destination = provinces[destination_name]
        dest_tax_base = max(1.0, float(destination.get("tax_base", 0.0)))
        bump = min(DARK_FLOW_BUMP_STEP_CAP, (arrived / dest_tax_base) * DARK_FLOW_BUMP_SCALE)
        destination["dark_flow"] = min(DARK_FLOW_CAP, float(destination.get("dark_flow", 0.0)) + bump)

        entry = {
            "month": month,
            "source": name,
            "destination": destination_name,
            "distance": distance,
            "flight_amount": round(flight_amount, 4),
            "arrived": round(arrived, 4),
            "lost_in_transit": round(lost_in_transit, 4),
            "dark_flow_bump": round(bump, 5),
        }
        log.append(entry)
        events.append(entry)

    return events


def run_frontier_likin(world: dict[str, Any]) -> None:
    """月度藩镇厘金：商道任一端点是该藩镇驻地 → 抽成一小笔进藩镇自己的金库(设计债 B1)。
    这是"过境费"，独立于该商道给明中央的商业税(两本账不冲突，历史上厘金本就是地方/
    军镇额外加征，不是从中央商业税里扣)。税率固定封顶，不设累加状态、不自动增长。
    """

    if not feature_enabled(world, "frontier_likin"):
        return

    powers = world.get("powers", {})
    for power_id, home_region_id in FRONTIER_COMMAND_HOME_REGION.items():
        power = powers.get(power_id)
        if not isinstance(power, dict):
            continue
        for route in world.get("trade_routes", ()):
            if not isinstance(route, dict) or not route.get("enabled", True):
                continue
            if home_region_id not in route.get("endpoints", ()):
                continue
            likin = float(route.get("value", 0.0)) * FRONTIER_LIKIN_RATE
            if likin <= 0.0:
                continue
            power["treasury"] = float(power.get("treasury", 0.0)) + likin
            _record_treasury_flow(
                world,
                account=f"power:{power_id}",
                channel="frontier_likin",
                delta=likin,
                source_kind="rule",
                source_id="frontier_likin",
                region_id=home_region_id,
                route_id=str(route.get("id", "")) or None,
            )


__all__ = [
    "CONTAGION_DISTANCE_DECAY",
    "DARK_FLOW_CAP",
    "FRONTIER_LIKIN_RATE",
    "GENTRY_FLIGHT_MISERY_THRESHOLD",
    "GENTRY_FLIGHT_REBEL_THRESHOLD",
    "GENTRY_FLIGHT_SAFE_MISERY",
    "GENTRY_FLIGHT_RATE",
    "run_frontier_likin",
    "run_gentry_flight",
]
