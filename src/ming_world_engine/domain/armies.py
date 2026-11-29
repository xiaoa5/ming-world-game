"""Explicit army entities for the deterministic military layer (PR-017).

军队不是单值 strength：兵额/训练/军械/补给/士气/忠诚/机动/疲劳/欠饷 各自演化，
战斗力由它们算出。任何减员都必须能从 last_logistics 或 battle_log 解释（无凭空掉兵）。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

ARMY_ALIASES: dict[str, str] = {
    "关宁铁骑": "关宁军",
    "关宁兵": "关宁军",
    "关宁": "关宁军",
    "辽东军": "关宁军",
    "辽东总兵": "关宁军",
    "京师营": "京营",
    "京师兵": "京营",
    "东江兵": "东江镇兵",
    "东江军": "东江镇兵",
}


@dataclass
class ArmyState:
    id: str
    name: str
    power_id: str
    location: str
    commander_id: str | None = None

    manpower: float = 0.0       # 抽象兵力点（1 ≈ 1000 人，UI 不写死）
    base_manpower: float = 0.0  # 兵员恢复上限（=初始/最近募足兵额；0 → __post_init__ 设为 manpower）
    training: float = 50.0      # 0-100
    equipment: float = 50.0     # 0-100
    supply: float = 50.0        # 0-100
    morale: float = 50.0        # 0-100
    loyalty: float = 50.0       # 0-100

    mobility: float = 50.0      # 0-100
    fatigue: float = 0.0        # 0-100
    arrears: float = 0.0        # 欠饷/欠补给（抽象点）
    status: str = "active"      # active / offstage / routed / destroyed / mutiny

    # 兵种构成（占比，约和为 1）：骑兵/步兵/火器/火炮/水师。None = 纯步兵（旧行为）。
    # 火器/大炮 = 历史潮流（克步兵也克骑兵、不被骑兵克）；后金的马给骑兵加成；地形作用于骑兵。
    unit_mix: dict[str, float] | None = None

    # 刀5a 练度：在【军校】区驻防累计月数；满 12 → 得 "协同" skill（combined-arms 加成，carry）。
    garrison_months: int = 0
    skills: tuple[str, ...] = ()

    # 刀5c 红衣大炮太慢：进军后 >0 = 炮尚未到场，本月攻城/野战不计炮火力（守城仍算）。法国炮(5b)升级则不设。
    cannon_lag: int = 0

    tags: tuple[str, ...] = ()
    last_logistics: dict[str, Any] | None = None

    # 兵源制度（design doc `ignorance/ming_military_development_plan.md` §0/§4）：
    # obligation=义务兵(受 rules/obligation.py 人口硬顶) / cash=现银募兵(明军默认，无兵源上限)
    # / unrest=流寇裹挟。absent-by-default："cash" = 今天已有的无上限行为，向后兼容。
    manpower_model: str = "cash"
    # 这支军队的兵源账本 id（population/cash/unrest 池的分组键）。None → 退化用 power_id
    # （今天唯一有账本数据的势力=后金，ledger_id 与 power_id 同值）。
    ledger_id: str | None = None

    def __post_init__(self) -> None:
        if self.base_manpower <= 0.0:
            self.base_manpower = self.manpower  # 默认恢复上限 = 初始兵额


def minimal_armies() -> dict[str, ArmyState]:
    """开局军队锚点（PR-017）。houjin_main 初始在沈阳/盛京（更稳：战区由进军/事件触发）。"""
    return {
        "guanning_army": ArmyState(
            id="guanning_army", name="关宁军", power_id="guanning",
            location="辽东/关宁", commander_id="zu_dashou",
            manpower=35.0, training=65.0, equipment=60.0, supply=70.0,
            morale=70.0, loyalty=70.0, mobility=55.0,
            # 关宁铁骑 + 宁远红夷大炮：火炮重 → 守城极强(后金撞不开)、野战弱(炮攻城弱+到场延迟)=防御足够进攻不行。
            unit_mix={"步兵": 0.3, "骑兵": 0.25, "火器": 0.2, "火炮": 0.25},
            tags=("frontier", "ming", "guanning"),
        ),
        "jingying": ArmyState(
            id="jingying", name="京营", power_id="ming",
            location="北直隶/京师", commander_id=None,
            manpower=20.0, training=35.0, equipment=45.0, supply=60.0,
            morale=50.0, loyalty=55.0, mobility=35.0,
            unit_mix={"步兵": 0.6, "火器": 0.3, "火炮": 0.1},  # 神机营遗存：少量红夷大炮
            tags=("capital", "ming"),
        ),
        "dongjiang_garrison": ArmyState(
            id="dongjiang_garrison", name="东江镇兵", power_id="dongjiang_command",
            location="东江/皮岛", commander_id="mao_wenlong",
            manpower=18.0, training=40.0, equipment=35.0, supply=45.0,
            morale=55.0, loyalty=50.0, mobility=45.0,
            unit_mix={"步兵": 0.7, "水师": 0.3},  # 海岛镇兵：步兵 + 水师
            tags=("frontier", "ming", "dongjiang"),
        ),
        "houjin_main": ArmyState(
            id="houjin_main", name="后金主力", power_id="houjin",
            location="沈阳/盛京", commander_id="huangtaiji",
            manpower=45.0, training=75.0, equipment=65.0, supply=80.0,
            morale=80.0, loyalty=90.0, mobility=75.0,
            unit_mix={"骑兵": 0.6, "步兵": 0.4},  # 八旗：骑兵重、无火器（待孔有德降清）
            tags=("houjin", "cavalry"),
            manpower_model="obligation", ledger_id="houjin",  # 义务兵：受人口硬顶(rules/obligation.py)
        ),
        "li_zicheng_band": ArmyState(
            id="li_zicheng_band", name="李自成部", power_id="rebels_li_zicheng",
            location="陕西", commander_id="li_zicheng",
            manpower=0.0, training=25.0, equipment=20.0, supply=40.0,
            morale=60.0, loyalty=70.0, mobility=70.0, status="offstage",
            unit_mix={"步兵": 0.7, "骑兵": 0.3},  # 流寇：步兵众 + 马队
            tags=("rebel", "mobile"),
            manpower_model="unrest",  # 流寇裹挟：无兵源上限消费者(A4/A5)前，纯标注、无行为变化
        ),
        "dutch_garrison": ArmyState(
            id="dutch_garrison", name="荷兰守军", power_id="dutch_voc",
            location="台湾/大员", commander_id=None,
            manpower=6.0, training=80.0, equipment=85.0, supply=70.0,
            morale=70.0, loyalty=70.0, mobility=30.0,
            # 欧式职业军：小而极硬——棱堡(fortification=50) + 火炮/火器占比高，
            # 没有火炮/水师优势的进攻(纯步兵)撞不开（E1，用一个显式测试验证）。
            unit_mix={"火炮": 0.4, "火器": 0.4, "步兵": 0.2},
            tags=("dutch", "colonial"),
            manpower_model="cash",
        ),
    }


def canonical_army_reference(name_or_id: str) -> str:
    """Resolve common narrative army aliases without inventing new armies."""

    clean = str(name_or_id or "").strip()
    return ARMY_ALIASES.get(clean, clean)
