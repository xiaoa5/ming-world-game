"""Interactive Ming sketch: observed play loop over a hidden truth state."""

from __future__ import annotations

import argparse
from pathlib import Path
import random
import sys
from collections.abc import Collection
from typing import Callable

_SRC = Path(__file__).resolve().parent / "src"
if _SRC.exists() and str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from ming_world_engine.config import apply_run_config, build_run_config
from ming_world_engine.rules import (
    EventLogEntry,
    ensure_minimal_event_anchors,
    event_log_entry_to_dict,
)
from ming_world_engine.rules._shared import (
    _MING_SIDE_POWER_IDS,
    _power_side,
    clamp,
    consensus_band,
    devastation_band,
    misery_band,
    parse_amount,
    rebel_band,
    split_orders,
    unrest_band,
)
from ming_world_engine.domain.actions import (
    MAX_SLOTS,
    MILITARY_ACTIONS,
    NON_SLOT_ACTIONS,
    PlayerAction,
    SLOT_FACTORS,
)
from ming_world_engine.domain.action_parser import parse_action
from ming_world_engine.domain.action_specs import FACILITY_SPECS, UNIT_UPGRADES
from ming_world_engine.domain.order_planning import plan_orders
from ming_world_engine.domain.regions import VALID_PROVINCES, canonical_region_id
from ming_world_engine.scenarios.default import (
    ALL_REGION_ORDER,
    FRONTIER_REGION_IDS,
    HIDDEN_RATIO,
    HOUJIN_ADJACENCY,
    HOUJIN_REGION_IDS,
    MING_ADMIN_REGION_IDS,
    MING_FRONTIER_EXTRA_NEIGHBORS,
    PROVINCE_ORDER,
    REGION_ECONOMY,
    REGION_GRAPH,
    REGION_INIT,
    _FORTIFICATION,
    _FRONTIER_GARRISON_POWER,
    _GARRISON_MANPOWER,
    default_bureaucracy,
    default_trade_routes,
)
from ming_world_engine.rules.army_logistics import run_army_logistics
from ming_world_engine.rules.battles import effective_combat_power, run_contested_attrition
from ming_world_engine.rules.economy import (
    CENTRAL_ADMIN_UPKEEP,
    COMMERCIAL_RATE,
    HOUJIN_IMPULSES,
    LEAKAGE_PROJECT_COEF,
    LIAO_BASE,
    LIAO_PRESSURE_COST,
    LIAO_START_MONTH,
    _COMMERCIAL_FACILITY_BONUS,
    _collect_commercial_tax,
    _commercial_facility_mult,
    _trade_route_income,
    _update_reserve_ledger,
    run_economy,
)
from ming_world_engine.rules.liao_bridge import (
    current_liao_view,
    derive_liao_from_armies,
    liao_delta,
    sync_liao_soft_from_armies,
)
from ming_world_engine.rules.presence import compute_region_presence, contested_camps
from ming_world_engine.rules.region_control import (
    controller_camp,
    fiscal_remit_factor,
    is_hostile_controlled_ming_region,
    is_ming_action_allowed,
    is_ming_administerable,
    owner_camp,
    run_region_control_tick,
)
from ming_world_engine.rules.army_actions import (
    attack_army,
    equip_army,
    is_sea_edge,
    merge_army,
    move_army,
    recruit_army,
    reinforce_army,
    resupply_army,
    split_army,
    train_army,
)
from ming_world_engine.domain.offices import OFFICE_ORDER, OFFICE_SPECS
from ming_world_engine.rules.occupation import occupied_regions, run_occupation_tick
from ming_world_engine.rules.dushi import allocate_dushi_extra, run_dushi_budget
from ming_world_engine.rules.command_group import assign_army_officer, remove_army_officer
from ming_world_engine.rules.terminal import check_terminal, run_summary
from ming_world_engine.rules.tech import (
    initial_tech_registry,
    tech_unlocked,
    unlock_tech,
)
from ming_world_engine.rules.succession import (
    LEADER_SEATS,
    REMOVED_LEADER_STATUSES,
    SUCCESSION_CHAINS,
    _auto_relocate_capital_after_loss,
    _capital_fallback_score,
    run_succession,
)
from ming_world_engine.rules.power_ai import (
    AI_POWER_IDS,
    HOUJIN_FORAGE_RATE,
    HOUJIN_OWNED_TAX_RATE,
    HOUJIN_REINFORCE_AMOUNT,
    HOUJIN_REINFORCE_THRESHOLD,
    HOUJIN_SIEGE_PATIENCE,
    _houjin_controls,
    _houjin_greedy_policy,
    _ming_army_in_region,
    _weakest_ming_neighbor,
    control_power,
    run_houjin_economy,
    run_powers_act,
)
from ming_world_engine.rules.event_cards import card_pool, scan_cards
from ming_world_engine.rules.event_scan import scan_default_rule_layers
from ming_world_engine.rules.frontier_fiscal import (
    allocate_frontier_subsidy,
    run_frontier_command_economy,
)
from ming_world_engine.rules.gentry_flight import run_frontier_likin, run_gentry_flight
from ming_world_engine.rules.rebel_entification import run_rebel_army_absorption
from ming_world_engine.rules.fiscal_accounting import (
    _account_rule_fiscal_deltas,
    _ledger_add,
)
from ming_world_engine.rules.capital import relocate_capital
from ming_world_engine.rules.consensus import (
    BASE_CONSENSUS_DELTAS,
    apply_consensus_effect,
    crisis_modifier,
)
from ming_world_engine.rules.action_execution import (
    CAPTURE_BONUS_MAX,
    _COASTAL_REGIONS,
    _FISCAL_EFFECT_KINDS,
    _SHIPYARD_REGIONS,
    _fiscal_snapshot,
    _military_payer,
    _record_fiscal_effect,
    _region_cannon_manpower,
    apply_action,
    apply_action_measured,
    apply_military_action,
    build_facility,
    order_cost,
    upgrade_unit,
)
from ming_world_engine.rules.reforms import reform_case_strength
from ming_world_engine.rules.rebellion import (
    BLOCKADE_CAP_PER_EFF,
    BLOCKADE_CHOKE_FRAC,
    BLOCKADE_CONTAINED_MOBILITY,
    BLOCKADE_PARTIAL_FLOOR,
    IGNITE,
    REBEL_CHANNELS,
    REBEL_DESERT_FRAC,
    REBEL_FOOD_NEED,
    REBEL_FOOD_STOCK_MONTHS,
    REBEL_FORAGE_FRAC,
    REBEL_LOOT_RATE,
    REBEL_MOBILITY_RECOVER,
    REBEL_POOL_COOL,
    REBEL_RECRUIT_CONV,
    REBEL_SPREAD_RATE,
    REBEL_SPREAD_THRESHOLD,
    REBEL_STARVE_FRAC,
    REBEL_TERRAIN,
    _account_event_rebel_deltas,
    _has_fuel,
    _rebel_add,
    _new_rebel_delta,
    fire_bandit,
    fire_defect,
    fire_spread,
    run_rebellion,
    terrain_blockade_mult,
)
from ming_world_engine.rules.personnel import (
    BUREAUCRACY_EYES,
    LOYAL_EYES,
    REGISTERED_DUSHI_THEATER_OFFICES,
    _active_ming_character,
    _official_key_for_character,
    appoint_theater_commander,
    appoint_office,
    assign_official,
    capable_agent,
    dismiss_office,
    ensure_personnel_state,
    find_character_id,
    governance_multiplier,
    province_official,
    recall_person,
    release_person_seat,
    restore_historical_dushi_seat,
    seat_rows,
    set_seat,
    theater_to_registered_dushi_office,
)
from ming_world_engine.debugging import debug_snapshot
from ming_world_engine.observation import (
    crisis_windows,
    observe,
    observed_snapshot,
    reset_observer,
    visible_active_issue_titles,
)
from ming_world_engine.rendering import render_debug_report, render_observed_report

ACADEMY_GARRISON_MONTHS = 12   # 在军校区驻防满此月数 → 得 "协同" skill

# 经济稳态地基：中央常态公共开支（常备军+行政）。太平年景，地方上缴的盈余应大致覆盖它，
# 系统收敛到稳态。外力（后金→辽饷）将作为额外开支叠加在它之上、打破这个平衡。
# PR-008：随 14 区版图重配——14 区太平上缴总额 ~123，故 upkeep 抬到 120（太平略有结余、可持稳）。
CENTRAL_UPKEEP = 120.0

# PR-022 大明财政地基：把中央常态开支拆成【行政】+【宗禄】两笔（初始总额不变，账目更清楚）。
# 宗禄是随宗室人口复利增长、政治上几乎动不得的固定寄生索取——崇祯朝比张居正时更肿
# （宗室 ~20万、宗禄银占岁入 ~8.66% 且在涨）。PR-022 只拆账、growth=0；PR-023+ 才让它涨/可裁。
ZONGLU_INITIAL_DUE = 30.0     # 宗禄初值（≈中央开支 1/4）
assert CENTRAL_ADMIN_UPKEEP + ZONGLU_INITIAL_DUE == CENTRAL_UPKEEP, "拆账须保持初始总额不变"
ZONGLU_POLITICAL_SENSITIVITY = 0.85  # 动皇帝亲戚，改革代价高（PR-023 占理钩子读它）

# 后金压力 → 辽饷（PR-003；Balance Pass A 改为 pressure-driven）：
# 旧版 cost 随月份无限线性增长 → "时间本身"成了死因。改成：辽饷 = 基数 + 压力分量 + 哗变 surge，
# 辽东压力另受后金"大举进攻"的离散 impulse 推动，而非每月自动无限上涨。糙系数，待 playtest 调。
LIAO_SURGE_DECAY = 0.0     # 第一版 surge 不衰减；保留以备后续调
LIAO_GROWTH = 1.5          # 已停用（旧无限 time-ramp 的斜率）；保留常量名仅作历史注记


def configure_stdio() -> None:
    for stream_name in ("stdin", "stdout", "stderr"):
        stream = getattr(sys, stream_name)
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")


def _region_kind(name: str) -> str:
    if name in HOUJIN_REGION_IDS:
        return "homeland"
    if name in FRONTIER_REGION_IDS:
        return "frontier"
    return "province"


def _ming_region_neighbors(name: str) -> list[str]:
    """大明行政区邻接 = 旧 REGION_GRAPH + 跨阵营边镇连边（供军队移动；民变循环会跳过非 province 邻接）。"""
    return list(REGION_GRAPH[name]) + list(MING_FRONTIER_EXTRA_NEIGHBORS.get(name, ()))


def _ming_region_meta(name: str, tax_base: float) -> dict:
    econ = REGION_ECONOMY.get(name, ("", 0.0))
    return {
        "id": name,
        "name": name,
        "owner_id": "ming",
        "controller_id": "ming",       # 藩镇细化见 PR-017c（关宁/东江接管边镇 controller）
        "fiscal_owner_id": "ming",
        "mode": "administered",
        "kind": _region_kind(name),
        "terrain": "frontier" if name in FRONTIER_REGION_IDS else "interior",
        "forage_base": float(tax_base),
        "fortification": _FORTIFICATION.get(name, 15.0),
        "garrison_power_id": _FRONTIER_GARRISON_POWER.get(name, "ming"),
        "garrison_manpower": _GARRISON_MANPOWER.get(name, 2.0),
        # 刀4 地图经济：
        "specialty": econ[0],            # 特产（flavor + 未来设施/事件前置）
        "commercial_base": float(econ[1]),  # 商业税基（江南富甲）
        "facilities": [],                # 刀4b 建造：城防/关隘/炮厂/屯田/市舶司/钞关
    }


def _houjin_regions() -> dict[str, dict]:
    """后金本土地块：进统一版图，但不进大明行政循环（tax_base=0、不冒流寇）。

    core_population：义务兵硬顶用的本部人口（`rules/obligation.py`，design doc
    `ignorance/ming_military_development_plan.md` §4）——按 forage_base 2:1 比例
    换算（80:40 → 400:200），不是史实人口数字，是这套抽象兵力单位下的换算值。
    """
    spec = {
        "沈阳/盛京": {"forage_base": 80.0, "fortification": 45.0, "garrison_manpower": 15.0, "unrest": 8.0, "core_population": 400.0},
        "赫图阿拉/建州": {"forage_base": 40.0, "fortification": 35.0, "garrison_manpower": 8.0, "unrest": 5.0, "core_population": 200.0},
    }
    regions: dict[str, dict] = {}
    for name, vals in spec.items():
        regions[name] = {
            "id": name,
            "name": name,
            "owner_id": "houjin",
            "controller_id": "houjin",
            "fiscal_owner_id": "houjin",
            "mode": "administered",
            "kind": "homeland",
            "terrain": "homeland",
            "forage_base": vals["forage_base"],
            "fortification": vals["fortification"],
            "garrison_power_id": "houjin",
            "garrison_manpower": vals["garrison_manpower"],
            "core_population": vals["core_population"],
            # 通用数值字段（供 region predicate / UI / 军事层；不进大明财政/民变）：
            "tax_base": 0.0,
            "dark_flow": 0.0,
            "unrest": float(vals["unrest"]),
            "misery": 0.0,
            "rebel_power": 0.0,
            "devastation": 0.0,
            "bureaucracy": 0.0,
            "neighbors": list(HOUJIN_ADJACENCY[name]),
        }
    return regions


def _taiwan_region() -> dict[str, dict]:
    """台湾/大员：荷兰东印度公司(dutch_voc)殖民地。进统一版图，但不进大明行政循环
    （tax_base=0、不冒流寇），照抄 `_houjin_regions()` 的兜底数值字段模式（防
    predicate/UI KeyError）。E1(R7 depth plan)：为 E2"攻台战役"铺路的静态锚点——
    这里只是一块可攻可守的殖民地，受降/商路等战役奖励在 E2 的战役结算里另算。
    """
    return {
        "台湾/大员": {
            "id": "台湾/大员",
            "name": "台湾/大员",
            "owner_id": "dutch_voc",
            "controller_id": "dutch_voc",
            "fiscal_owner_id": "dutch_voc",
            "mode": "administered",
            "kind": "colony",
            "terrain": "island",
            "forage_base": 15.0,
            "fortification": 50.0,  # 热兰遮棱堡
            "garrison_power_id": "dutch_voc",
            "garrison_manpower": 3.0,
            # 通用数值字段（供 region predicate / UI / 军事层；不进大明财政/民变）：
            "tax_base": 0.0,
            "dark_flow": 0.0,
            "unrest": 0.0,
            "misery": 0.0,
            "rebel_power": 0.0,
            "devastation": 0.0,
            "bureaucracy": 0.0,
            "neighbors": ["福建"],  # R7 E2：改挂福建(泉州为攻台跳板)，不再挂江南
        },
    }


def initial_world() -> dict:
    ming_regions = {
        name: {
            **_ming_region_meta(name, tax_base),
            "tax_base": float(tax_base),
            # PR-022 财政地基：在册/隐田/损失三分（registered 初值=tax_base；hidden 是脱册储备，
            # 不进 run_economy 征税，清丈 PR-023 才回收）；leakage/last_reserve_delta 为只读诊断。
            "registered_base": float(tax_base),
            "hidden_base": float(tax_base) * HIDDEN_RATIO.get(name, 0.0),
            "lost_base": 0.0,
            "leakage_pressure": 0.0,
            "last_reserve_delta": 0.0,
            "dark_flow": dark_flow,
            "unrest": float(unrest),
            "misery": float(misery),
            "rebel_power": 0.0,
            # 流寇内生状态（无外生衰减；下降只经明确损耗通道）：
            "rebel_food": 0.0,        # 流寇余粮（月）
            "rebel_mobility": 1.0,    # 机动度 0~1（封锁压低 → 粮道窄）
            "rebel_org": 0.2,         # 组织度 0~1（高则抗逃散；随时间渐强）
            "rebel_support": max(0.0, min(1.0, float(misery) / 100.0)),  # 民众向背 0~1
            "recruit_pool": 0.0,      # 欲反新兵池（misery/民变积累 → 招募成军）
            "rebel_delta": _new_rebel_delta(),  # 当月账目（每月在 step 重置）
            "capture_bonus": 0.0,  # A4：长期财政捕获能力提升（上限 CAPTURE_BONUS_MAX）
            "devastation": 0.0,    # A5：战乱破坏的长期记忆（残破/粮仓空虚/税基受损）
            "bureaucracy": default_bureaucracy(name),  # A7：常规官僚质量（撑"吏"层）
            "neighbors": _ming_region_neighbors(name),
        }
        for name, (tax_base, dark_flow, unrest, misery) in REGION_INIT.items()
    }
    # 统一版图 = 大明行政区 + 后金本土 + 台湾荷兰殖民地；provinces 是其中大明子集，引用
    # 【同一批 dict】（无双份漂移）。
    regions = {**ming_regions, **_houjin_regions(), **_taiwan_region()}
    world = {
        "month": 0,
        # PR-023：事件层(剧本事件/危机) + 卡片层默认【拔掉】——确定性轨道先做完整游戏，
        # 事件回头作为"博弈点"（事件=势力目标）一起接回。引擎保留，仅不在主循环自动触发。
        "event_layer_enabled": False,
        # R7 O1/O2：观察层轻雾开关。0=无雾(默认，等价直接看 debug_snapshot)；
        # 1=只雾敌军(见 ui/fog_filter.py)。absent 视为 0。
        "fog_level": 0,
        # 辽饷抽象先【归 0】——停止 void 扣款 / 与军队层双重计费。旧 HOUJIN_IMPULSES 计时器路径保留但关。
        "liao_cost_enabled": False,
        # 刀9：辽饷重建为「督师预算」管道(国库→督师→边军单次扣费),默认开 = 恢复核心财政张力。
        "dushi_budget_enabled": True,
        # PR-026 slice B：非玩家势力(后金…)由 greedy AI 驱动、每月行动。测静态势力机制时可设 False。
        "ai_powers_enabled": True,
        "observer_log": [],
        "game_over": None,
        "rebel_peak": 0.0,  # 刀11：全局流寇火势峰值(RunSummary 计分用)
        "capital_history": [],
        "treasury": 300.0,
        "regions": regions,
        "provinces": {name: regions[name] for name in MING_ADMIN_REGION_IDS},
        "officials": {
            "孙传庭": {"character_id": "sun_chuanting", "province": "陕西", "loyalty": 70.0, "role": "弹压"},
            "玄默": {"character_id": "xuan_mo", "province": "河南", "loyalty": 60.0, "role": "弹压"},
            "许鼎臣": {"character_id": "xu_dingchen", "province": "山西", "loyalty": 70.0, "role": "弹压"},
        },
        "last_seen": {},
        "liao": {  # 辽饷与辽东边防（PR-003）
            "cost": 0.0, "surge": 0.0, "arrears": 0.0,
            "morale": 70.0, "loyalty": 70.0, "pressure": 0.0, "mutiny": False,
        },
        "consensus": {  # 朝廷共识 / 时代束缚层（PR-006，真实层，普通模式只露 band）
            "orthodoxy": 70.0,        # 礼法/祖制正当性：净向下、靠赈济/增饷托住的"倒置单摆"杆
            "reform": 25.0,           # 改革/新法可接受度
            "eunuch_tolerance": 20.0, # 朝廷对内廷干政的容忍度
        },
        "bankruptcy_streak": 0,  # A6：连续府库见底的月数（>0 时国家机器空转、伤官僚/共识/地方）
        # 刀1.5 迁都：国都【可变】——首领失都而殒的判据走这里。崇祯迁都→明都改→失北京也不殒（南渡主动版）。
        "capital": {"ming": "北直隶/京师", "houjin": "沈阳/盛京"},
        # 刀2 科技数据层：所有科技 present + 默认全开；tech_gating_enabled 是给事件层"打开科技"留的缝。
        "tech_gating_enabled": False,
        "tech": initial_tech_registry(),
        # 刀5b 单位升级 tier（per-power；研发/事件层解锁）：{势力: {兵种: tier}}。默认空 = 全 tier0。
        "unit_tier": {},
        # 刀4 商道：两端我方控制 + 不残破才通，产商业税。海贸·月港 = 未来"荷兰商路→西洋火器"的钩子。
        "trade_routes": default_trade_routes(),
        "last_fiscal": {         # A1：上月财政分解（"银子去哪了"），只读，供 Debug 仪表盘
            "regional_remit": 0.0,
            "commercial_tax": 0.0,        # 刀4：商业税（江南/运河等 + 商道关税）
            "central_upkeep": 0.0,        # = central_admin_upkeep + zonglu_paid（向后兼容口径）
            "central_admin_upkeep": 0.0,  # PR-022：中央开支拆账——行政部分
            "zonglu_due": 0.0,            # PR-022：宗禄应付
            "zonglu_paid": 0.0,           # PR-022：宗禄实付
            "zonglu_shortfall": 0.0,      # PR-022：宗禄欠付
            "liao_due": 0.0,
            "liao_paid": 0.0,
            "liao_shortfall": 0.0,
            "action_spending": 0.0,
            "tax_pulse_income": 0.0,
            "spending_cuts": 0.0,
            "rule_effects": 0.0,
            "ending_treasury": 0.0,
        },
        # PR-022 固定寄生索取（宗禄/冗费槽位）：growth=0、PR-022 不涨；PR-023+ 才让宗室复利推高、可裁。
        "fixed_claims": {
            "zonglu": {
                "due": ZONGLU_INITIAL_DUE,
                "growth": 0.0,
                "arrears": 0.0,
                "political_sensitivity": ZONGLU_POLITICAL_SENSITIVITY,
            },
            # 刀9 督师预算(辽饷还魂):due 月度动态算(随边军规模),国库自动付、欠付累 arrears。
            "dushi_liaodong": {
                "due": 0.0,
                "paid": 0.0,
                "arrears": 0.0,
                "political_sensitivity": 0.40,  # 边饷动得起(不像宗禄那么烫手)= 占理钩子
            },
        },
        # PR-022 储备账（只读月度，仿 last_fiscal）：储备 stock 总量 + 漏损诊断。run_economy 末尾刷新。
        "last_reserve_ledger": {
            "registered_base_total": 0.0,
            "hidden_base_total": 0.0,
            "lost_base_total": 0.0,
            "leakage_pressure_avg": 0.0,
            "projected_leakage": 0.0,
            "taxpayer_burden_index": 0.0,
            "zonglu_due": 0.0,
            "zonglu_paid": 0.0,
            "zonglu_shortfall": 0.0,
        },
    }
    ensure_minimal_event_anchors(world)
    sync_official_characters(world)
    from ming_world_engine.agents.dialogue_memory import ensure_dialogue_memory_state
    from ming_world_engine.agents.edict_delivery import ensure_edict_delivery_state
    from ming_world_engine.agents.fact_triples import ensure_fact_state
    from ming_world_engine.agents.messages import ensure_message_state
    from ming_world_engine.agents.power_agent_runtime import ensure_power_agent_state
    from ming_world_engine.agents.relations import ensure_relation_state, seed_initial_relations

    ensure_message_state(world)
    ensure_edict_delivery_state(world)
    ensure_dialogue_memory_state(world)
    ensure_relation_state(world)
    ensure_fact_state(world)
    ensure_power_agent_state(world)
    seed_initial_relations(world)
    ensure_personnel_state(world)  # 刀7：官职/任职 seats（人职分离真值面）
    # Stamp only config fields here; preserve WP01's exact flat runtime surface.
    apply_run_config(world, build_run_config(), project_runtime=False)
    return world


def sync_official_characters(world: dict) -> None:
    """Keep legacy official locations aligned with their character anchors."""

    ensure_minimal_event_anchors(world)
    for name, official in world.get("officials", {}).items():
        character_id = official.get("character_id")
        if not character_id:
            continue
        character = world["characters"].get(character_id)
        if not isinstance(character, dict):
            continue
        province = official.get("province", "")
        if province:
            character["location"] = province
            if not character.get("authority_scope"):
                character["authority_scope"] = (province,)
        character["loyalty"] = float(official.get("loyalty", character.get("loyalty", 50.0)))
        character.setdefault("name", name)


LIAODONG_THEATER_SCOPE = ("辽东/关宁", "山海关", "蓟镇", "东江/皮岛")


def finish_month_after_event_scan(world: dict, month: int) -> None:
    run_region_control_tick(world)  # PR-020a：月底更新 administered/contested，影响下一月财政
    run_occupation_tick(world)      # 刀10：占领的反作用力（维持费/抵抗/夺回/编户转正），接控制权之后
    run_succession(world)           # 继位/迁都：首都失守自动迁往本方最高税基地区；非首都原因仍可继位
    world["month"] = month + 1
    # 刀11：流寇峰值追踪 + 终局判定（撑到X年/南渡/继位链耗尽=亡），首次满足设 game_over。
    world["rebel_peak"] = max(
        float(world.get("rebel_peak", 0.0)),
        sum(float(p.get("rebel_power", 0.0)) for p in world["provinces"].values()),
    )
    check_terminal(world)


def _drive_campaign_headless(world: dict) -> None:
    """非 interactive 时用 default_history provider 把在场战役驱到底。

    T2c：day-0「默认历史」一次即结算；若战役已进多日链（如中途关掉
    interactive），逐日答历史选项。有界循环防剧本残缺时悬置。
    """
    from ming_world_engine.tactical import (
        campaign_step,
        campaign_view,
        choose_campaign_decision,
    )

    for _ in range(8):
        if not world.get("active_campaign"):
            return
        decision = choose_campaign_decision(campaign_view(world), provider="default_history")
        result = campaign_step(world, decision)
        if not isinstance(result, dict) or result.get("status") in {"error", "awaiting_manual_campaign"}:
            return


def step(
    world: dict,
    month: int,
    planned: list[tuple[PlayerAction, float]],
    rng: random.Random,
    *,
    power_phase_hook: Callable[[dict], Collection[str]] | None = None,
) -> tuple[list[str], list[str], list[EventLogEntry], float]:
    if world.get("active_campaign"):
        # 战役悬置期 step 一律 no-op（交 campaign_step 驱动）。若 interactive 已被
        # 关掉（headless），先把残局按默认历史驱完（含 resume 月尾），本次仍返回
        # no-op——下一次 step 从恢复后的世界正常开月。
        if not bool(world.get("interactive_campaign", False)):
            _drive_campaign_headless(world)
        return [], [], [], 0.0

    # 一个月可下多道旨意：逐条应用（各自改写 env、各自全价扣成本、效力按本省道次递减），月度动力学只跑一次。
    # 先扫出本月被封锁的省（顺序无关）——封锁会让同月赈济不漏给流寇，故需在应用前就备好。
    ensure_minimal_event_anchors(world)
    restore_historical_dushi_seat(world)
    treasury_before = world["treasury"]
    world["_fiscal_work"] = {  # A1：本月财政分解工作区（apply_action 往里累加，run_economy 定稿）
        "action_spending": 0.0,
        "tax_pulse_income": 0.0,
        "spending_cuts": 0.0,
    }
    for prov in world["provinces"].values():  # 重置本月流寇账目与封锁容量工作区
        prov["rebel_delta"] = _new_rebel_delta()
        prov["_blockade_capacity"] = 0.0
        prov["_rp_start"] = prov["rebel_power"]  # 月初火势，供账目核对/不变量检查
        prov["last_reserve_delta"] = 0.0  # PR-024：月初清零；清丈把回收量累加进来，run_economy 不再清零
    blockaded = frozenset(
        action.province
        for action, _ in planned
        if action.kind == "军事封锁" and action.province is not None
    )
    confirmations = [
        apply_action_measured(world, action, factor, blockaded)
        for action, factor in planned
    ]
    spent = treasury_before - world["treasury"]  # 只量旨意本身的支出，不含当月税收进项
    run_economy(world, rng)
    run_houjin_economy(world)       # PR-026：后金本土经济（forage→后金库），供其 greedy 行动（slice B）
    run_frontier_command_economy(world)  # 设计债 B1：关宁/东江本地截留 → 各自 treasury（薄收入相）
    run_frontier_likin(world)       # 设计债 B2：关宁/东江对过境商道抽厘金 → 各自 treasury
    run_rebel_army_absorption(world)  # 设计债 A5：流寇实体化——驻地省份 rebel_power 月度裹挟进军队 manpower
    run_army_logistics(world)       # PR-017：后勤在战斗前（补给/士气/疲劳演化，不扣 treasury）
    if power_phase_hook is None:
        run_powers_act(world)       # PR-026 slice B：默认路径逐字节保持原 greedy 行为
    else:
        suppressed_power_ids = power_phase_hook(world)
        run_powers_act(world, suppressed_power_ids=suppressed_power_ids)
    run_contested_attrition(world)  # PR-017：达门槛的交战区低烈度损耗（写 battle_log）
    sync_liao_soft_from_armies(world)  # PR-019：只同步压力/军心，不替换辽饷扣款来源
    run_rebellion(world)             # 本月 army_absorption 已记入 rebel_delta，这里定稿 net_delta
    run_gentry_flight(world)        # 设计债 B2：高压/高危省缙绅逃亡 → 隐流跨省传染(距离衰减)
    # PR-023：事件层 + 卡片层默认拔掉，只在 world["event_layer_enabled"] 为真时触发。
    # 引擎(scan_cards / scan_default_rule_layers)及其触发条件机制全保留——回头作"博弈点"接回。
    if world.get("event_layer_enabled", False):
        fired = scan_cards(world)
        fired_events = scan_default_rule_layers(world)
    else:
        fired = []
        fired_events = []
    if world.get("active_campaign"):
        if not bool(world.get("interactive_campaign", False)):
            _drive_campaign_headless(world)
        if world.get("active_campaign"):
            campaign = world["active_campaign"]
            if isinstance(campaign, dict):
                campaign["resume_phase"] = "after_event_scan"
                campaign["resume_month"] = month
            return confirmations, fired, fired_events, spent
    finish_month_after_event_scan(world, month)
    return confirmations, fired, fired_events, spent


# ---------------------------------------------------------------------------
# 结构化快照 API（PR-009 Debug Dashboard 用）。
# UI 不该去 parse CLI 文本；这里给出 observed / truth 两套结构化视图。
# 不改任何核心结算公式——只是把既有的 observe()/band/危机判定重新打包成 dict。
# ---------------------------------------------------------------------------


def help_text() -> str:
    return f"""可用命令：
  空过
  加税 <省> <数额>
  增饷 <省> <数额>
  赈济 <省> <数额>
  剿匪 <省> <数额>
  封锁 <省> <数额>
  裁驿 <省>
  核账 <省>
  派太监 <省>
  派官 <人物> <地区>
  调任 <人物> <地区>
  督师 <人物> <战区>
  任命 <人物> <官职>   官职见人事面板（京官/巡抚/武职，人事免银）
  罢免 <官职>
  召回 <人物>
  派将 <军队> <人物> <职位>   刀8b：指挥组配将（副将/参谋/后勤/监军）
  卸将 <军队> <职位>
  整顿财税 <省> <数额>
  招抚 <省> <数额>
  清丈 <省> <数额>
  核优免 <省> <数额>
  裁宗禄 <数额>
  拨饷 督师 <数额>   刀9：额外拨督师饷,偿欠饷+稳辽东边军
  拨饷 关宁 <数额>   设计债 B1：协饷,进关宁军镇自有金库
  拨饷 东江 <数额>   设计债 B1：协饷,进东江镇自有金库
  迁都 <省>
  募兵 <地区> <数额>
  练兵 <军队> <数额>
  配械 <军队> <数额>
  补给 <军队> <数额>
  进军 <军队> <地区>
  攻击 <我军> <敌军>
  分兵 <军队> <数额>
  合兵 <军队甲> <军队乙>
  建造 <省> <设施>   设施：城防/关隘/炮厂/屯田/市舶司/钞关/造船所/军营/军校
  升级 <兵种>         兵种升级：燧发枪/近代骑兵/法国炮
  help
  quit

省份：{'、'.join(PROVINCE_ORDER)}
一行可下多条旨意，用 ; ， 、 分隔，每条各自算成本：
  示例：赈济 陕西 100; 剿匪 陕西 80; 加税 河南 50
  改革示例：清丈 江南/南直隶 100; 裁宗禄 20; 核优免 河南 50
  军事示例：练兵 关宁军 50; 配械 关宁军 50
  军事示例：进军 后金主力 辽东/关宁; 攻击 后金主力 关宁军
"""


def main_loop(debug: bool, months: int, seed: int, script: str | None = None) -> int:
    rng = random.Random(seed)
    world = initial_world()
    reset_observer(world)
    fired: list[str] = []
    fired_events: list[EventLogEntry] = []

    script_queue: list[str] = []
    if script:
        with open(script, encoding="utf-8") as handle:
            script_queue = [line.rstrip("\n") for line in handle]

    def read_order(prompt: str) -> str:
        # 先把剧本逐行喂下去（# 行当旁白、空行忽略），剧本走完转交互 input()——
        # 于是可"沿剧本路径走，再在它周围随便拐"。
        while script_queue:
            line = script_queue.pop(0)
            stripped = line.strip()
            if not stripped:
                continue
            if stripped.startswith("#"):
                print(stripped)
                continue
            print(f"{prompt}{line}    ← 剧本")
            return line
        return input(prompt)

    print("Ming Sketch PR-002: rebel_power（起义规模维）")
    print("玩家默认只看奏报；使用 --debug 才显示 truth（含 rebel_power 火势）。")
    print(help_text())

    for month in range(months):
        print(render_observed_report(world, month, fired, fired_events))
        if debug:
            print(render_debug_report(world, fired, fired_events))

        while True:
            try:
                raw = read_order("\n旨意（可一行多条，分号隔开）> ")
            except EOFError:
                print("\n输入结束。")
                return 0

            segments = split_orders(raw)

            if len(segments) == 1 and segments[0] in {
                "help", "帮助", "？", "?", "quit", "exit", "退出",
            }:
                if segments[0] in {"quit", "exit", "退出"}:
                    print("已退出。")
                    return 0
                print(help_text())
                continue

            try:
                actions = [parse_action(seg) for seg in segments]
            except ValueError as exc:
                print(f"命令错误：{exc}")
                continue

            if any(a[0] in {"help", "quit"} for a in actions):
                print("命令错误：help / quit 不能和其他旨意写在同一行。")
                continue

            try:
                planned = plan_orders(actions)
            except ValueError as exc:
                print(f"命令错误：{exc}")
                continue
            break

        confirmations, fired, fired_events, spent = step(world, month, planned, rng)
        if confirmations:
            for line in confirmations:
                print(line)
            if len(confirmations) > 1:
                print(f"（本月共下 {len(confirmations)} 道旨，旨意支出 {round(spent)} 银）")
        else:
            print("本月不下新旨。")

        # 刀11 终局：社稷倾覆/撑到目标年 → 报结局并收场。
        over = world.get("game_over")
        if over:
            label = {"survived": "★ 社稷得保", "southern_ming": "◇ 南渡偏安", "fallen": "✗ 社稷倾覆"}.get(
                over.get("outcome"), over.get("outcome")
            )
            print(f"\n【终局·{label}】{over.get('reason', '')}（第 {over.get('survival_months')} 月）")
            break

    print(render_observed_report(world, months, fired, fired_events))
    if debug:
        print(render_debug_report(world, fired, fired_events))
    print("\n月份已结束。")
    return 0


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run the interactive Ming sketch.")
    parser.add_argument("--debug", action="store_true", help="show hidden truth values")
    parser.add_argument("--months", type=int, default=36, help="number of months to play")
    parser.add_argument("--seed", type=int, default=0, help="RNG seed")
    parser.add_argument(
        "--script",
        type=str,
        default=None,
        help="先按剧本文件逐月下旨（# 行为旁白），剧本走完转交互——可沿剧本路径走、再在其周围随便拐",
    )
    return parser.parse_args()


def main() -> int:
    configure_stdio()
    args = parse_args()
    if args.months <= 0:
        raise SystemExit("--months must be greater than 0")
    return main_loop(
        debug=args.debug, months=args.months, seed=args.seed, script=args.script
    )


if __name__ == "__main__":
    raise SystemExit(main())
