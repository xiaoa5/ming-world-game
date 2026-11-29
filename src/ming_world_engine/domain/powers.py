"""Power anchors: central state, frontier commands, rebels, external states.

PR-017c：PowerState 升级为可表达"半自治军镇"（藩镇）——它们有局部税/人事/军权、
守土责任、对中央的补贴需求，以及三分 shadow（财政/人事/军事影子成本）。所有新字段都给
默认值，且保留 leader_id 等旧字段，避免破坏既有锚点/测试。
"""

from __future__ import annotations

from dataclasses import dataclass

from ming_world_engine.domain.regions import CANONICAL_REGIONS


@dataclass
class PowerState:
    id: str
    name: str
    kind: str = "central_state"  # central_state / frontier_command / rebel_power / external_state / maritime_enclave
    leader_id: str | None = None  # 保留旧字段（houjin 等在用）
    camp_id: str = ""
    overlord_id: str | None = None

    # 权力边界（哪些区有税/人事/军权、守哪些区）
    treasury: float = 0.0
    tax_rights: tuple[str, ...] = ()
    personnel_rights: tuple[str, ...] = ()
    military_rights: tuple[str, ...] = ()
    defense_regions: tuple[str, ...] = ()

    # 自治度：越高，中央控制越弱、本地执行越顺
    autonomy_tax: float = 0.0
    autonomy_personnel: float = 0.0
    autonomy_military: float = 0.0

    # 中央补贴 / 藩镇财政
    subsidy_from: str | None = None
    subsidy_need: float = 0.0
    subsidy_received: float = 0.0
    arrears: float = 0.0
    loyalty_to_overlord: float = 100.0

    # 三分 shadow（影子成本：制度摩擦）
    fiscal_shadow: float = 0.0
    personnel_shadow: float = 0.0
    military_shadow: float = 0.0

    # 既有字段保留
    cohesion: float = 50.0
    supply: float = 50.0
    military_strength: float = 50.0
    leverage: float = 50.0
    stance_to_ming: str = "neutral"
    controlled_regions: tuple[str, ...] = ()
    tags: tuple[str, ...] = ()

    # 设计债 B4（军事计划 §10.3 Fanzhen）：勤王强度/倒戈风险公式的两个静态输入——
    # call_to_arms_strength=朝廷"传檄勤王"的号召力度基线（未来"勤王"旨意可临时抬升，
    # 本条目只填公式读数，不做那道旨意）；ambition=藩镇领导层野心基线（各镇按史实取值，
    # 非藩镇/量级 0 的势力不受影响——absent-by-default）。
    call_to_arms_strength: float = 0.5
    ambition: float = 0.0


def minimal_powers() -> dict[str, PowerState]:
    """中央政权、藩镇/军镇、流寇、外部政权的最小锚点集。"""

    return {
        "ming": PowerState(
            id="ming",
            name="大明中央",
            kind="central_state",
            camp_id="ming_camp",
            leader_id="chongzhen",  # 继位链：崇祯→弘光(南渡)→永历
            treasury=300.0,
            tax_rights=CANONICAL_REGIONS,
            personnel_rights=CANONICAL_REGIONS,
            military_rights=CANONICAL_REGIONS,
            defense_regions=CANONICAL_REGIONS,
            fiscal_shadow=0.20,
            personnel_shadow=0.25,
            military_shadow=0.30,
            stance_to_ming="self",
            controlled_regions=("北直隶/京师", "江南/南直隶"),
        ),
        "guanning": PowerState(
            id="guanning",
            name="关宁军镇",
            kind="frontier_command",
            camp_id="ming_camp",
            overlord_id="ming",
            tax_rights=("辽东/关宁",),
            personnel_rights=("辽东/关宁", "山海关"),
            military_rights=("辽东/关宁", "山海关"),
            defense_regions=("辽东/关宁", "山海关"),
            autonomy_tax=30.0,
            autonomy_personnel=60.0,
            autonomy_military=80.0,
            subsidy_from="ming",
            subsidy_need=20.0,
            subsidy_received=20.0,
            loyalty_to_overlord=70.0,
            military_shadow=0.12,
            cohesion=55.0,
            supply=45.0,
            military_strength=60.0,
            leverage=55.0,
            stance_to_ming="aligned",
            controlled_regions=("辽东/关宁",),
            ambition=0.15,  # 设计债 B4：关宁将门总体依附朝廷,野心基线低
        ),
        "dongjiang_command": PowerState(
            id="dongjiang_command",
            name="东江镇",
            kind="frontier_command",
            camp_id="ming_camp",
            overlord_id="ming",
            personnel_rights=("东江/皮岛",),
            military_rights=("东江/皮岛",),
            defense_regions=("东江/皮岛",),
            autonomy_tax=10.0,
            autonomy_personnel=70.0,
            autonomy_military=80.0,
            subsidy_from="ming",
            subsidy_need=12.0,
            subsidy_received=12.0,
            loyalty_to_overlord=55.0,
            fiscal_shadow=0.35,
            military_shadow=0.10,
            cohesion=45.0,
            supply=40.0,
            military_strength=45.0,
            leverage=40.0,
            stance_to_ming="aligned",
            controlled_regions=("东江/皮岛",),
            ambition=0.35,  # 设计债 B4：东江镇史有孔有德/耿仲明/尚可喜降清先例,野心基线更高
        ),
        "houjin": PowerState(
            id="houjin",
            name="后金",
            kind="external_state",
            leader_id="huangtaiji",
            camp_id="houjin_camp",
            treasury=80.0,  # PR-026：后金起始战争储备（八旗低 shadow；本土 forage 月入另算）
            tax_rights=("沈阳/盛京", "赫图阿拉/建州"),
            personnel_rights=("沈阳/盛京", "赫图阿拉/建州"),
            military_rights=("沈阳/盛京", "赫图阿拉/建州"),
            defense_regions=("沈阳/盛京", "赫图阿拉/建州", "辽东/关宁"),
            autonomy_military=90.0,
            military_shadow=0.08,
            cohesion=70.0,
            supply=65.0,
            military_strength=75.0,
            leverage=70.0,
            stance_to_ming="hostile",
            controlled_regions=("沈阳/盛京", "赫图阿拉/建州"),
        ),
        # rebels_shaanxi = 弥散的陕西地方匪患（既有锚点，事件在用）；
        # rebels_li_zicheng = 李自成的具名队伍（其军队 power_id 指向它）。二者并存、语义不同。
        "rebels_shaanxi": PowerState(
            id="rebels_shaanxi",
            name="陕西流寇",
            kind="rebel_power",
            camp_id="rebel_camp",
            cohesion=20.0,
            supply=20.0,
            military_strength=15.0,
            leverage=15.0,
            stance_to_ming="hostile",
            controlled_regions=("陕西",),
        ),
        "rebels_li_zicheng": PowerState(
            id="rebels_li_zicheng",
            name="李自成部",
            kind="rebel_power",
            camp_id="rebel_camp",
            leader_id="gao_yingxiang",  # 继位链：高迎祥→李自成（闯王/大顺）
            cohesion=25.0,
            supply=25.0,
            military_strength=20.0,
            leverage=20.0,
            stance_to_ming="hostile",
        ),
        # E1(R7 depth plan)：台湾/大员的荷兰殖民者。明-荷永久判敌对（机制上允许玩家绕过
        # E2 战役直接【攻击】荷兰守军——接受此旁门，但战役奖励只走 E2 战役结算，裸攻只得地、
        # 不得商路/技师）。不参与大陆战局：不与 rebel_camp/houjin_camp 敌对，不进 AI_POWER_IDS
        # （静默——永不主动行动）。
        "dutch_voc": PowerState(
            id="dutch_voc",
            name="荷兰东印度公司",
            kind="colonial_company",
            camp_id="dutch_camp",
            treasury=80.0,
            stance_to_ming="trade",
            controlled_regions=("台湾/大员",),
        ),
    }


# 阵营敌对关系：用于判定同地军队是否交战（同 camp / 非敌对 camp 不算交战）。
HOSTILE_CAMPS: frozenset[frozenset[str]] = frozenset(
    {
        frozenset(("ming_camp", "houjin_camp")),
        frozenset(("ming_camp", "rebel_camp")),
        frozenset(("houjin_camp", "rebel_camp")),
        frozenset(("ming_camp", "dutch_camp")),  # E1：明-荷可交战；荷兰不掺和大陆战局
    }
)


def are_hostile_camps(camp_a: str, camp_b: str) -> bool:
    """两个阵营是否敌对。空阵营或同阵营返回 False。"""
    if not camp_a or not camp_b or camp_a == camp_b:
        return False
    return frozenset((camp_a, camp_b)) in HOSTILE_CAMPS
