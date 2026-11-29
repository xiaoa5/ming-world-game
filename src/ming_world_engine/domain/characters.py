"""Minimal character anchors for deterministic event rules."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class CharacterState:
    id: str
    name: str
    faction: str
    office: str = ""
    office_type: str = ""
    location: str = ""
    status: str = "active"
    loyalty: float = 50.0
    ability: float = 50.0
    authority_scope: tuple[str, ...] = ()
    tags: tuple[str, ...] = ()


# 刀7 人物 4 维 competence（military/administration/fiscal/logistics）。
# 由单标量 ability + tags/office_type 确定性派生——不是新真值，是旧真值的展开；
# 糙折扣系数待 playtest。②观察层读这个算 interpretation，③人格维度不在这里。
_MILITARY_TAGS = frozenset({
    "military_commander", "frontier_commander", "military_planner",
    "guanning", "dongjiang", "liaodong_expert", "named_rebel", "ruler",
})
_ADMIN_TAGS = frozenset({"local_official", "court"})
_FISCAL_TAGS = frozenset({"finance"})
_LOGISTICS_TAGS = frozenset({"finance", "military_planner"})


def derive_competence(
    ability: float,
    tags: tuple[str, ...] | list[str] = (),
    office_type: str = "",
) -> dict[str, float]:
    """ability(0-100) + tags → 4 维 competence(0-1)。纯函数、确定性。"""

    base = max(0.0, min(1.0, float(ability) / 100.0))
    tag_set = set(tags)

    def dim(full_tags: frozenset[str], full_types: tuple[str, ...], discount: float) -> float:
        if tag_set & full_tags or office_type in full_types:
            return round(base, 2)
        return round(base * discount, 2)

    return {
        "military": dim(_MILITARY_TAGS, ("military",), 0.45),
        "administration": dim(_ADMIN_TAGS, ("civil", "court", "ruler"), 0.55),
        "fiscal": dim(_FISCAL_TAGS, ("finance",), 0.40),
        "logistics": dim(_LOGISTICS_TAGS, ("finance",), 0.50),
    }


def minimal_characters() -> dict[str, CharacterState]:
    """Return the first public character anchors needed by event rules."""

    return {
        "yuan_chonghuan": CharacterState(
            id="yuan_chonghuan",
            name="袁崇焕",
            faction="ming",
            office="兵部右侍郎",
            office_type="military",
            location="北直隶/京师",
            status="active",
            loyalty=60.0,
            ability=78.0,
            authority_scope=(),
            tags=("liaodong_expert", "military_commander"),
        ),
        "mao_wenlong": CharacterState(
            id="mao_wenlong",
            name="毛文龙",
            faction="ming",
            office="东江总兵",
            office_type="military",
            location="东江/皮岛",
            status="active",
            loyalty=45.0,
            ability=65.0,
            authority_scope=("东江/皮岛",),
            tags=("dongjiang", "frontier_commander"),
        ),
        "sun_chuanting": CharacterState(
            id="sun_chuanting",
            name="孙传庭",
            faction="ming",
            office="陕西巡抚",
            office_type="civil",
            location="陕西",
            loyalty=70.0,
            ability=72.0,
            authority_scope=("陕西",),
            tags=("local_official", "military_commander"),
        ),
        "xuan_mo": CharacterState(
            id="xuan_mo",
            name="玄默",
            faction="ming",
            office="河南巡抚",
            office_type="civil",
            location="河南",
            loyalty=60.0,
            ability=58.0,
            authority_scope=("河南",),
            tags=("local_official",),
        ),
        "xu_dingchen": CharacterState(
            id="xu_dingchen",
            name="许鼎臣",
            faction="ming",
            office="山西巡抚",
            office_type="civil",
            location="山西",
            loyalty=70.0,
            ability=60.0,
            authority_scope=("山西",),
            tags=("local_official",),
        ),
        "bi_ziyan": CharacterState(
            id="bi_ziyan",
            name="毕自严",
            faction="ming",
            office="户部尚书",
            office_type="finance",
            location="北直隶/京师",
            loyalty=68.0,
            ability=76.0,
            tags=("finance", "court"),
        ),
        "han_kuang": CharacterState(
            id="han_kuang",
            name="韩爌",
            faction="ming",
            office="内阁辅臣",
            office_type="court",
            location="北直隶/京师",
            loyalty=66.0,
            ability=70.0,
            tags=("court",),
        ),
        "wang_chengen": CharacterState(
            id="wang_chengen",
            name="王承恩",
            faction="ming",
            office="司礼监太监",
            office_type="eunuch",
            location="北直隶/京师",
            loyalty=80.0,
            ability=58.0,
            tags=("eunuch", "court"),
        ),
        "cao_huachun": CharacterState(
            id="cao_huachun",
            name="曹化淳",
            faction="ming",
            office="司礼监太监",
            office_type="eunuch",
            location="北直隶/京师",
            loyalty=62.0,
            ability=62.0,
            tags=("eunuch", "court"),
        ),
        "xu_guangqi": CharacterState(
            id="xu_guangqi",
            name="徐光启",
            faction="ming",
            office="礼部侍郎",
            office_type="technical",
            location="北直隶/京师",
            loyalty=72.0,
            ability=82.0,
            tags=("technical", "court"),
        ),
        "sun_chengzong": CharacterState(
            id="sun_chengzong",
            name="孙承宗",
            faction="ming",
            office="致仕边臣",
            office_type="military",
            location="北直隶/京师",
            loyalty=72.0,
            ability=84.0,
            tags=("liaodong_expert", "military_commander"),
        ),
        "lu_xiangsheng": CharacterState(
            id="lu_xiangsheng",
            name="卢象升",
            faction="ming",
            office="兵部郎中",
            office_type="military",
            location="北直隶/京师",
            loyalty=76.0,
            ability=80.0,
            tags=("military_commander",),
        ),
        "yang_sichang": CharacterState(
            id="yang_sichang",
            name="杨嗣昌",
            faction="ming",
            office="兵部官员",
            office_type="military",
            location="北直隶/京师",
            loyalty=58.0,
            ability=68.0,
            tags=("court", "military_planner"),
        ),
        "gao_qiqian": CharacterState(
            id="gao_qiqian",
            name="高起潜",
            faction="ming",
            office="监军太监",
            office_type="eunuch",
            location="北直隶/京师",
            loyalty=55.0,
            ability=48.0,
            tags=("eunuch", "military"),
        ),
        "zu_dashou": CharacterState(
            id="zu_dashou",
            name="祖大寿",
            faction="ming",
            office="关宁总兵",
            office_type="military",
            location="辽东/关宁",
            loyalty=52.0,
            ability=70.0,
            authority_scope=("辽东/关宁",),
            tags=("guanning", "frontier_commander"),
        ),
        "kong_youde": CharacterState(
            id="kong_youde",
            name="孔有德",
            faction="ming",
            office="东江旧部",
            office_type="military",
            location="山东",
            loyalty=38.0,
            ability=62.0,
            tags=("dongjiang", "denglai"),
        ),
        "geng_zhongming": CharacterState(
            id="geng_zhongming",
            name="耿仲明",
            faction="ming",
            office="东江旧部",
            office_type="military",
            location="山东",
            loyalty=38.0,
            ability=58.0,
            tags=("dongjiang", "denglai"),
        ),
        "shang_kexi": CharacterState(
            id="shang_kexi",
            name="尚可喜",
            faction="ming",
            office="东江旧部",
            office_type="military",
            location="山东",
            loyalty=42.0,
            ability=60.0,
            tags=("dongjiang", "denglai"),
        ),
        "wang_jiayin": CharacterState(
            id="wang_jiayin",
            name="王嘉胤",
            faction="rebels",
            location="陕西",
            status="offstage",
            loyalty=0.0,
            ability=62.0,
            tags=("named_rebel",),
        ),
        "gao_yingxiang": CharacterState(
            id="gao_yingxiang",
            name="高迎祥",
            faction="rebels",
            location="陕西",
            status="offstage",
            loyalty=0.0,
            ability=68.0,
            tags=("named_rebel",),
        ),
        "huangtaiji": CharacterState(
            id="huangtaiji",
            name="皇太极",
            faction="houjin",
            location="辽东/关宁",
            loyalty=100.0,
            ability=85.0,
            tags=("ruler",),
        ),
        "lindan_khan": CharacterState(
            id="lindan_khan",
            name="林丹汗",
            faction="chahar",
            location="宣大",
            loyalty=100.0,
            ability=68.0,
            tags=("ruler", "external"),
        ),
        "li_zicheng": CharacterState(
            id="li_zicheng",
            name="李自成",
            faction="rebels",
            location="陕西",
            status="offstage",
            loyalty=0.0,
            ability=70.0,
            tags=("named_rebel",),
        ),
        "zhang_xianzhong": CharacterState(
            id="zhang_xianzhong",
            name="张献忠",
            faction="rebels",
            location="陕西",
            status="offstage",
            loyalty=0.0,
            ability=70.0,
            tags=("named_rebel",),
        ),
        # ── 继位链首领（人物·继位）：以势力为中心、预定单链。崇祯/皇太极在位(active)，余者 offstage 待继。
        "chongzhen": CharacterState(
            id="chongzhen", name="崇祯", faction="ming", office="皇帝", office_type="ruler",
            location="北直隶/京师", status="active", loyalty=100.0, ability=55.0,
            tags=("ruler", "emperor"),
        ),
        "dorgon": CharacterState(
            id="dorgon", name="多尔衮", faction="houjin", office="摄政王", office_type="ruler",
            location="沈阳/盛京", status="offstage", loyalty=100.0, ability=82.0,
            tags=("ruler", "regent"),  # 摄政、非帝
        ),
        "shunzhi": CharacterState(
            id="shunzhi", name="顺治", faction="houjin", office="皇帝", office_type="ruler",
            location="沈阳/盛京", status="offstage", loyalty=100.0, ability=58.0,
            tags=("ruler", "emperor"),
        ),
        "hongguang": CharacterState(
            id="hongguang", name="弘光帝（福王）", faction="ming", office="皇帝", office_type="ruler",
            location="江南/南直隶", status="offstage", loyalty=100.0, ability=32.0,
            tags=("ruler", "emperor", "southern_ming"),  # 南渡续命、昏弱
        ),
        "yongli": CharacterState(
            id="yongli", name="永历帝", faction="ming", office="皇帝", office_type="ruler",
            location="湖广", status="offstage", loyalty=100.0, ability=42.0,
            tags=("ruler", "emperor", "southern_ming"),
        ),
    }
