"""官职注册表（刀7 人事真值地基）。

人职分离：OfficeSpec 是制度位（静态注册表），任职关系存 world["seats"]
（见 rules/personnel.py）。本模块只有数据，不读写 world、不做观察/推荐
——那些是 agents 层（②观察）的活。

MVP 官职面取自 court_office_personnel_military_skill_plan §11，对齐现有
地图/军队 fixture：蓟辽督师沿用 appoint_theater_commander 的现名；武职
绑 minimal_armies 的 army_id（无对应军的边镇守将只挂 region scope）。
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class OfficeSpec:
    id: str                      # 中文正名 = 真值键（盲名化在 agents 层做）
    kind: str                    # court | local | military
    region_scope: tuple[str, ...] = ()   # 辖区（local/边镇武职）
    army_id: str | None = None   # 武职绑定的军（任免桥接 commander_id）
    description: str = ""


# 蓟辽督师战区范围与 ming_sketch.LIAODONG_THEATER_SCOPE 保持一致（测试钉住）。
JILIAO_THEATER_SCOPE = ("辽东/关宁", "山海关", "蓟镇", "东江/皮岛")

OFFICE_SPECS: dict[str, OfficeSpec] = {
    # ── 京官 7 ──────────────────────────────────────────────
    "内阁首辅": OfficeSpec(id="内阁首辅", kind="court", description="汇总各部、票拟排序"),
    "吏部尚书": OfficeSpec(id="吏部尚书", kind="court", description="人事中枢：推荐/调任/罢免"),
    "户部尚书": OfficeSpec(id="户部尚书", kind="court", description="财政中枢：钱粮账册"),
    "兵部尚书": OfficeSpec(id="兵部尚书", kind="court", description="军政中枢：边报军令"),
    "礼部尚书": OfficeSpec(id="礼部尚书", kind="court", description="礼法正当性"),
    "左都御史": OfficeSpec(id="左都御史", kind="court", description="都察院：监察弹劾"),
    "司礼监掌印": OfficeSpec(id="司礼监掌印", kind="court", description="内廷枢纽"),
    # ── 地方官 6 ────────────────────────────────────────────
    "蓟辽督师": OfficeSpec(
        id="蓟辽督师", kind="local", region_scope=JILIAO_THEATER_SCOPE,
        description="辽东战区军政统筹（督师预算的载体，刀9）",
    ),
    "陕西巡抚": OfficeSpec(id="陕西巡抚", kind="local", region_scope=("陕西",)),
    "河南巡抚": OfficeSpec(id="河南巡抚", kind="local", region_scope=("河南",)),
    "山西巡抚": OfficeSpec(id="山西巡抚", kind="local", region_scope=("山西",)),
    "山东巡抚": OfficeSpec(id="山东巡抚", kind="local", region_scope=("山东",)),
    "江南布政使": OfficeSpec(id="江南布政使", kind="local", region_scope=("江南/南直隶",)),
    # ── 武职 5 ──────────────────────────────────────────────
    "关宁主将": OfficeSpec(id="关宁主将", kind="military", region_scope=("辽东/关宁",), army_id="guanning_army"),
    "东江主将": OfficeSpec(id="东江主将", kind="military", region_scope=("东江/皮岛",), army_id="dongjiang_garrison"),
    "京营提督": OfficeSpec(id="京营提督", kind="military", region_scope=("北直隶/京师",), army_id="jingying"),
    "山海关守将": OfficeSpec(id="山海关守将", kind="military", region_scope=("山海关",)),
    "宣大总兵": OfficeSpec(id="宣大总兵", kind="military", region_scope=("宣大",)),
}

OFFICE_ORDER: tuple[str, ...] = tuple(OFFICE_SPECS)

# 开局任职（从 characters fixture 的 office 字符串播种；None = 空缺）。
# 空缺是有意的玩法面：吏部尚书/兵部尚书等要玩家任命（或将来吏部推荐）。
INITIAL_SEAT_HOLDERS: dict[str, str | None] = {
    "内阁首辅": "han_kuang",
    "吏部尚书": None,
    "户部尚书": "bi_ziyan",
    "兵部尚书": None,
    "礼部尚书": None,        # 徐光启是礼部侍郎，尚书待任
    "左都御史": None,
    "司礼监掌印": "wang_chengen",
    "蓟辽督师": None,        # 1626 待任（袁崇焕是候选不是定数）
    "陕西巡抚": "sun_chuanting",
    "河南巡抚": "xuan_mo",
    "山西巡抚": "xu_dingchen",
    "山东巡抚": None,
    "江南布政使": None,
    "关宁主将": "zu_dashou",
    "东江主将": "mao_wenlong",
    "京营提督": None,        # jingying.commander_id 本就是 None
    "山海关守将": None,
    "宣大总兵": None,
}

assert set(INITIAL_SEAT_HOLDERS) == set(OFFICE_SPECS), "开局任职表与官职注册表不一致"


def office_kind_label(kind: str) -> str:
    return {"court": "京官", "local": "地方官", "military": "武职"}.get(kind, kind)


# 刀8a：一省一民政长官(巡抚/布政使)——单省辖区的 local 官 = 该省的文治长官。
# 蓟辽督师(多区战区)排除在外(它是军事统筹,不管省内政令)。region→office 反查表。
CIVIL_GOVERNOR_OFFICES: tuple[str, ...] = tuple(
    oid for oid, spec in OFFICE_SPECS.items() if spec.kind == "local" and len(spec.region_scope) == 1
)
REGION_TO_CIVIL_OFFICE: dict[str, str] = {
    OFFICE_SPECS[oid].region_scope[0]: oid for oid in CIVIL_GOVERNOR_OFFICES
}
