"""Narrow, read-only issue context for the three source-aware policy demos.

This module owns explanatory text only.  It has no dependency on world state
and grants no policy, voting, queue, or execution authority.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType


LAND_SURVEY_ISSUE_ID = "land_survey"
LAND_SURVEY_POLICY_ID = "land_survey"
LAND_SURVEY_SOURCE_OFFICE_IDS = (
    "office:grand_secretary",
    "office:revenue_minister",
    "office:censor_in_chief",
)
CUT_STIPENDS_ISSUE_ID = "cut_stipends"
CUT_STIPENDS_POLICY_ID = "cut_stipends"
CUT_STIPENDS_SOURCE_OFFICE_IDS = (
    "office:grand_secretary",
    "office:revenue_minister",
    "office:rites_minister",
    "office:censor_in_chief",
)
AUDIT_EXEMPTION_ISSUE_ID = "audit_exemption"
AUDIT_EXEMPTION_POLICY_ID = "audit_exemption"
AUDIT_EXEMPTION_SOURCE_OFFICE_IDS = (
    "office:grand_secretary",
    "office:revenue_minister",
    "office:censor_in_chief",
)


def _validate_text(value: object, *, field: str) -> None:
    if type(value) is not str or not value or value.strip() != value:
        raise ValueError(f"{field} must be a non-empty trimmed exact str")


def _validate_text_tuple(
    values: object,
    *,
    field: str,
    minimum: int = 1,
) -> None:
    if type(values) is not tuple or len(values) < minimum:
        raise ValueError(
            f"{field} must be an exact tuple with at least {minimum} values"
        )
    for value in values:
        _validate_text(value, field=f"{field} value")
    if len(set(values)) != len(values):
        raise ValueError(f"{field} cannot contain duplicate values")


@dataclass(frozen=True, slots=True)
class PolicyIssueContext:
    """Explanatory context for one policy issue, without gameplay authority."""

    issue_id: str
    policy_id: str
    title: str
    player_explanation: str
    official_brief: str
    what_it_is: tuple[str, ...]
    what_it_is_not: tuple[str, ...]
    intended_goals: tuple[str, ...]
    implementation_risks: tuple[str, ...]

    def __post_init__(self) -> None:
        for field in (
            "issue_id",
            "policy_id",
            "title",
            "player_explanation",
            "official_brief",
        ):
            _validate_text(getattr(self, field), field=field)
        for field in (
            "what_it_is",
            "what_it_is_not",
            "intended_goals",
            "implementation_risks",
        ):
            _validate_text_tuple(getattr(self, field), field=field)


@dataclass(frozen=True, slots=True)
class OfficeIssueLens:
    """One central office's bounded, issue-specific reading lens."""

    office_id: str
    responsibility: str
    likely_questions: tuple[str, ...]
    suggested_queries: tuple[str, ...]

    def __post_init__(self) -> None:
        _validate_text(self.office_id, field="office_id")
        _validate_text(self.responsibility, field="responsibility")
        _validate_text_tuple(self.likely_questions, field="likely_questions")
        _validate_text_tuple(self.suggested_queries, field="suggested_queries")


LAND_SURVEY_ISSUE_CONTEXT = PolicyIssueContext(
    issue_id=LAND_SURVEY_ISSUE_ID,
    policy_id=LAND_SURVEY_POLICY_ID,
    title="清丈",
    player_explanation=(
        "朝廷现有田赋依赖地方册籍记录田土归属和应纳税粮。多年买卖、兼并、"
        "寄名、投献与登记失真之后，实际占有的田土可能已与册籍不符。清丈是"
        "重新核定田亩、归属与纳粮责任，使实际田土和国家记录重新对应。它可能"
        "恢复漏失税源、减少赋役不均，也可能因丈量失实、地方豪强抵制、经费"
        "不足和扰民而造成新的问题。"
    ),
    official_brief=(
        "本议题讨论是否把清丈列为可执行国策。清丈不是直接提高税率，而是重新"
        "丈量田土、核对实际占有、修正版籍并确认税粮责任。官员应从本职出发"
        "评估财政收益、程序、舞弊、地方执行能力和民生风险；可使用史料 grep "
        "寻找依据，也可在没有直接命中时依据职责与当前说辞作出判断。"
    ),
    what_it_is=(
        "重新丈量田土",
        "核对实际占有与登记",
        "修正版籍或黄册记录",
        "重新确认税粮和差役责任",
    ),
    what_it_is_not=(
        "不是直接提高田赋税率",
        "不是地方官自行取得中央政策授权",
        "不是一次具体省份执行命令",
        "不是找到一条史料就自动通过政策",
    ),
    intended_goals=(
        "恢复遗漏税源",
        "减少赋役向弱户转嫁",
        "校正版籍和财政记录",
        "识别欺隐、诡寄、影射和投献",
    ),
    implementation_risks=(
        "地方官与豪强合谋或虚假丈量",
        "经费、人手与复核能力不足",
        "丈量扰民并激化地方抵触",
        "旧有权利与新册记录发生冲突",
        "短期成本高于短期财政回收",
    ),
)

GRAND_SECRETARY_LAND_SURVEY_LENS = OfficeIssueLens(
    office_id="office:grand_secretary",
    responsibility="统筹中央程序、官署分工、政策节奏与整体可行性。",
    likely_questions=(
        "各部职责是否清楚",
        "中央是否形成足够共识",
        "政策能否分阶段实行",
        "推进过急是否造成失控",
    ),
    suggested_queries=(
        "众论 不偏听",
        "分理 庶务",
        "遵古法 酌时宜",
    ),
)

REVENUE_MINISTER_LAND_SURVEY_LENS = OfficeIssueLens(
    office_id="office:revenue_minister",
    responsibility="负责田赋、版籍、经费、征收和财政可持续性。",
    likely_questions=(
        "能够恢复多少真实税源",
        "丈量和造册成本多高",
        "地方册籍是否可信",
        "是否会把正常灾伤优免误作欺隐",
    ),
    suggested_queries=(
        "田粮 版籍",
        "欺隐 诡寄",
        "灾伤 优免 税粮",
    ),
)

CENSOR_IN_CHIEF_LAND_SURVEY_LENS = OfficeIssueLens(
    office_id="office:censor_in_chief",
    responsibility="负责监察舞弊、官吏责任、复核和豪强规避法度。",
    likely_questions=(
        "地方官是否会包庇豪强",
        "谁负责复核丈量结果",
        "知情不举如何问责",
        "如何防止熟作荒或荒作熟",
    ),
    suggested_queries=(
        "知而不举",
        "踏勘不实",
        "通同作弊",
        "投献 官豪势要",
    ),
)


CUT_STIPENDS_ISSUE_CONTEXT = PolicyIssueContext(
    issue_id=CUT_STIPENDS_ISSUE_ID,
    policy_id=CUT_STIPENDS_POLICY_ID,
    title="裁宗禄",
    player_explanation=(
        "宗室岁禄是朝廷按宗室身份长期承担的固定支出。裁宗禄是在中央核定的"
        "范围内削减这项持续义务，以缓解积欠和财政压力；它不指定省份，也不"
        "需要地方官协作。此举可能改善经常收支，也可能触犯祖制、损害宗室生计"
        "与朝廷信用，因此必须同时衡量财力、礼制、程序和执行尺度。"
    ),
    official_brief=(
        "本议题讨论是否把裁宗禄列为可执行国策。裁宗禄由中央直接施行，授权"
        "通过后只决定裁减数额，不产生地区或地方协作阶段。官员应从本职评估"
        "积欠与财力、祖制与因时损益、程序正当性、执行尺度和冒滥舞弊；可使用"
        "史料 grep 寻找依据，也可在零查询或零命中时独立作出判断。"
    ),
    what_it_is=(
        "削减中央承担的宗室固定禄额",
        "按获授权的动态数额直接施行",
        "缓解宗禄积欠和持续财政压力",
        "由中央程序决定是否解锁国策",
    ),
    what_it_is_not=(
        "不是针对某个省份的行动",
        "不是地方官协作或地方 grant",
        "不是找到一条史料就自动通过政策",
        "不是由模型决定表决、授权或裁减数额",
    ),
    intended_goals=(
        "降低长期固定支出",
        "缓解宗禄积欠",
        "恢复经常收支的可持续性",
        "用明确程序约束裁减尺度",
    ),
    implementation_risks=(
        "触犯祖制与礼制正当性",
        "损害宗室生计和朝廷信用",
        "裁减尺度过急造成政治反弹",
        "名册与给付环节存在冒滥或执行不均",
        "绕过廷议会显著损害程序正当性",
    ),
)

GRAND_SECRETARY_CUT_STIPENDS_LENS = OfficeIssueLens(
    office_id="office:grand_secretary",
    responsibility="统筹中央程序、财礼协调、施行尺度与整体可行性。",
    likely_questions=(
        "户部与礼部的职责是否清楚",
        "财政需要与祖制约束如何协调",
        "裁减是否可按明确尺度施行",
        "中旨或廷议对程序正当性有何影响",
    ),
    suggested_queries=(
        "众论 不偏听",
        "因时损益",
        "宗禄 财用",
    ),
)

REVENUE_MINISTER_CUT_STIPENDS_LENS = OfficeIssueLens(
    office_id="office:revenue_minister",
    responsibility="负责宗禄积欠、国计收支、名册给付和财政可持续性。",
    likely_questions=(
        "宗禄积欠对国计造成多大压力",
        "拟裁数额能否改善持续收支",
        "名册和给付记录是否准确",
        "削减是否会把必要供给一并取消",
    ),
    suggested_queries=(
        "宗室 岁禄",
        "宗禄 积欠",
        "财用 困乏",
    ),
)

RITES_MINISTER_CUT_STIPENDS_LENS = OfficeIssueLens(
    office_id="office:rites_minister",
    responsibility="负责祖制、宗室名分、岁禄礼制与变通的正当程序。",
    likely_questions=(
        "宗室岁禄的祖制依据是什么",
        "袭封递减或减半是否有制度依据",
        "因时损益能否与名分秩序并行",
        "裁减是否损害宗室生计与朝廷信用",
    ),
    suggested_queries=(
        "祖制 宗室 岁禄",
        "袭封 减半",
        "因时损益 宗禄",
    ),
)

CENSOR_IN_CHIEF_CUT_STIPENDS_LENS = OfficeIssueLens(
    office_id="office:censor_in_chief",
    responsibility="负责监察冒滥、核实名册、程序问责与执行公平。",
    likely_questions=(
        "宗禄名册是否存在冒领或滥给",
        "裁减标准是否一体适用",
        "谁负责复核给付和追究舞弊",
        "程序是否足以约束选择性执行",
    ),
    suggested_queries=(
        "宗禄 冒滥",
        "名册 稽核",
        "通同作弊 岁禄",
    ),
)


AUDIT_EXEMPTION_ISSUE_CONTEXT = PolicyIssueContext(
    issue_id=AUDIT_EXEMPTION_ISSUE_ID,
    policy_id=AUDIT_EXEMPTION_POLICY_ID,
    title="核优免",
    player_explanation=(
        "优免是朝廷依法给予特定身份、灾伤田地或差役对象的减免。年月既久，"
        "合法优免、冒名脱免、诡寄投献和地方包庇可能混在同一册籍中。核优免"
        "是按地区和规模重新核验资格，使真正应免者继续受免、借名逃税逃役者"
        "重新入册。它与清丈共用同一套地区财政整顿流程，但关注的不是重新丈量"
        "全部田土，而是优免资格与身份记录。"
    ),
    official_brief=(
        "本议题讨论是否把核优免列为可执行国策。它采用地区加规模的行动形状，"
        "中央只决定政策是否合法；地方官协作只可降低某一条具体核查旨意的经办"
        "成本。核优免已有既定世界效果：减少地方暗流，并把一部分诡寄隐漏重新"
        "回册。官员可以翻阅史料，也可以在零查询或零命中时依据本职作出三态判断。"
    ),
    what_it_is=(
        "核验现有免税免役资格是否真实合法",
        "区分合法优免与冒名脱免、诡寄投献",
        "按地区与规模执行的财政清理行动",
        "在原有册籍和地方经办体系中完成复核",
    ),
    what_it_is_not=(
        "不是取消全部合法灾伤或身份优免",
        "不是直接提高税率",
        "不是重新丈量全部田土的第二次清丈",
        "不是地方官授予中央政策合法性",
        "不是找到一条史料就自动通过政策",
    ),
    intended_goals=(
        "减少冒领优免和逃避差役",
        "降低地方财政漏损",
        "把一部分诡寄隐漏重新纳入册籍",
        "保留真正合法的灾伤与身份减免",
    ),
    implementation_risks=(
        "把合法优免误判为舞弊",
        "地方官与豪强共同隐瞒名单",
        "核查名册和身份记录成本过高",
        "执行不一造成选择性追查",
        "短期官绅反弹与地方不满",
    ),
)

GRAND_SECRETARY_AUDIT_EXEMPTION_LENS = OfficeIssueLens(
    office_id="office:grand_secretary",
    responsibility="统筹中央程序、政策范围、官署分工和执行节奏。",
    likely_questions=(
        "核查范围是否足够明确",
        "如何避免把核优免变成全面追税",
        "户部与都察院如何分工",
        "合法优免怎样保留",
    ),
    suggested_queries=(
        "优免 不为常例",
        "以籍为定",
        "因时制宜",
    ),
)

REVENUE_MINISTER_AUDIT_EXEMPTION_LENS = OfficeIssueLens(
    office_id="office:revenue_minister",
    responsibility="负责优免名册、税役流失、财政回收和经办成本。",
    likely_questions=(
        "哪些优免有合法依据",
        "冒领优免造成多少漏损",
        "核查成本是否超过回收",
        "灾伤优免是否会被误伤",
    ),
    suggested_queries=(
        "优免税粮 灾伤",
        "诈冒脱免 避重就轻",
        "诡寄田地 瞒隐丁口",
    ),
)

CENSOR_IN_CHIEF_AUDIT_EXEMPTION_LENS = OfficeIssueLens(
    office_id="office:censor_in_chief",
    responsibility="负责监察包庇、虚假名册、官吏责任和复核公平。",
    likely_questions=(
        "地方官是否妄准脱免",
        "谁为虚假名册负责",
        "官绅勾结如何问责",
        "复核是否亲履从实",
    ),
    suggested_queries=(
        "官司妄准脱免",
        "知而不举",
        "通同作弊",
        "隐蔽差役 容隐",
    ),
)


_ISSUE_CONTEXTS = (
    LAND_SURVEY_ISSUE_CONTEXT,
    CUT_STIPENDS_ISSUE_CONTEXT,
    AUDIT_EXEMPTION_ISSUE_CONTEXT,
)
_OFFICE_LENSES = (
    GRAND_SECRETARY_LAND_SURVEY_LENS,
    REVENUE_MINISTER_LAND_SURVEY_LENS,
    CENSOR_IN_CHIEF_LAND_SURVEY_LENS,
)
_CUT_STIPENDS_OFFICE_LENSES = (
    GRAND_SECRETARY_CUT_STIPENDS_LENS,
    REVENUE_MINISTER_CUT_STIPENDS_LENS,
    RITES_MINISTER_CUT_STIPENDS_LENS,
    CENSOR_IN_CHIEF_CUT_STIPENDS_LENS,
)
_AUDIT_EXEMPTION_OFFICE_LENSES = (
    GRAND_SECRETARY_AUDIT_EXEMPTION_LENS,
    REVENUE_MINISTER_AUDIT_EXEMPTION_LENS,
    CENSOR_IN_CHIEF_AUDIT_EXEMPTION_LENS,
)

POLICY_ISSUE_CONTEXT_REGISTRY: Mapping[str, PolicyIssueContext] = (
    MappingProxyType({context.issue_id: context for context in _ISSUE_CONTEXTS})
)
OFFICE_ISSUE_LENS_REGISTRY: Mapping[str, OfficeIssueLens] = MappingProxyType(
    {lens.office_id: lens for lens in _OFFICE_LENSES}
)
CUT_STIPENDS_OFFICE_ISSUE_LENS_REGISTRY: Mapping[str, OfficeIssueLens] = (
    MappingProxyType(
        {lens.office_id: lens for lens in _CUT_STIPENDS_OFFICE_LENSES}
    )
)
AUDIT_EXEMPTION_OFFICE_ISSUE_LENS_REGISTRY: Mapping[str, OfficeIssueLens] = (
    MappingProxyType(
        {lens.office_id: lens for lens in _AUDIT_EXEMPTION_OFFICE_LENSES}
    )
)
POLICY_OFFICE_ISSUE_LENS_REGISTRY: Mapping[
    str, Mapping[str, OfficeIssueLens]
] = MappingProxyType(
    {
        LAND_SURVEY_ISSUE_ID: OFFICE_ISSUE_LENS_REGISTRY,
        CUT_STIPENDS_ISSUE_ID: CUT_STIPENDS_OFFICE_ISSUE_LENS_REGISTRY,
        AUDIT_EXEMPTION_ISSUE_ID: AUDIT_EXEMPTION_OFFICE_ISSUE_LENS_REGISTRY,
    }
)


def validate_policy_issue_context_registry(
    registry: Mapping[str, PolicyIssueContext] = POLICY_ISSUE_CONTEXT_REGISTRY,
) -> None:
    """Reject key drift or expansion beyond the three active demo issues."""

    expected = (
        LAND_SURVEY_ISSUE_ID,
        CUT_STIPENDS_ISSUE_ID,
        AUDIT_EXEMPTION_ISSUE_ID,
    )
    if tuple(registry) != expected:
        raise ValueError("issue context registry must contain the three locked issues")
    for issue_id, context in registry.items():
        if type(context) is not PolicyIssueContext:
            raise TypeError("issue context registry values must be PolicyIssueContext")
        if context.issue_id != issue_id:
            raise ValueError("issue context registry key differs from issue_id")
        if context.policy_id != issue_id:
            raise ValueError("issue context must target its same-named policy")


def validate_office_issue_lens_registry(
    registry: Mapping[str, OfficeIssueLens] = OFFICE_ISSUE_LENS_REGISTRY,
) -> None:
    """Reject identity drift or expansion beyond the three central demo seats."""

    if tuple(registry) != LAND_SURVEY_SOURCE_OFFICE_IDS:
        raise ValueError("office lens registry contains unsupported seats")
    for office_id, lens in registry.items():
        if type(lens) is not OfficeIssueLens:
            raise TypeError("office lens registry values must be OfficeIssueLens")
        if office_id != lens.office_id:
            raise ValueError("office lens registry key differs from office_id")


def validate_policy_office_issue_lens_registry(
    registry: Mapping[
        str, Mapping[str, OfficeIssueLens]
    ] = POLICY_OFFICE_ISSUE_LENS_REGISTRY,
) -> None:
    """Reject issue/office combinations outside the three locked profiles."""

    expected_offices = {
        LAND_SURVEY_ISSUE_ID: LAND_SURVEY_SOURCE_OFFICE_IDS,
        CUT_STIPENDS_ISSUE_ID: CUT_STIPENDS_SOURCE_OFFICE_IDS,
        AUDIT_EXEMPTION_ISSUE_ID: AUDIT_EXEMPTION_SOURCE_OFFICE_IDS,
    }
    if tuple(registry) != tuple(expected_offices):
        raise ValueError("policy office lens registry contains unsupported issues")
    for issue_id, office_ids in expected_offices.items():
        lenses = registry[issue_id]
        if not isinstance(lenses, MappingProxyType):
            raise TypeError("policy office lens registry must be immutable")
        if tuple(lenses) != office_ids:
            raise ValueError("policy office lens registry contains unsupported seats")
        for office_id, lens in lenses.items():
            if type(lens) is not OfficeIssueLens:
                raise TypeError("policy office lens values must be OfficeIssueLens")
            if lens.office_id != office_id:
                raise ValueError("policy office lens key differs from office_id")


validate_policy_issue_context_registry()
validate_office_issue_lens_registry()
validate_policy_office_issue_lens_registry()


def get_policy_issue_context(issue_id: str) -> PolicyIssueContext:
    """Return the one active issue context or fail closed."""

    if type(issue_id) is not str:
        raise TypeError("issue_id must be an exact str")
    try:
        return POLICY_ISSUE_CONTEXT_REGISTRY[issue_id]
    except KeyError as exc:
        raise ValueError(f"unsupported issue context: {issue_id!r}") from exc


def get_office_issue_lens(
    office_id: str,
    *,
    issue_id: str = LAND_SURVEY_ISSUE_ID,
) -> OfficeIssueLens:
    """Return an exact office lens for one of the three source-aware issues."""

    if type(office_id) is not str:
        raise TypeError("office_id must be an exact str")
    if type(issue_id) is not str:
        raise TypeError("issue_id must be an exact str")
    try:
        return POLICY_OFFICE_ISSUE_LENS_REGISTRY[issue_id][office_id]
    except KeyError as exc:
        raise ValueError(
            f"unsupported office issue lens: {(issue_id, office_id)!r}"
        ) from exc


__all__ = [
    "AUDIT_EXEMPTION_ISSUE_CONTEXT",
    "AUDIT_EXEMPTION_ISSUE_ID",
    "AUDIT_EXEMPTION_OFFICE_ISSUE_LENS_REGISTRY",
    "AUDIT_EXEMPTION_POLICY_ID",
    "AUDIT_EXEMPTION_SOURCE_OFFICE_IDS",
    "CENSOR_IN_CHIEF_AUDIT_EXEMPTION_LENS",
    "CENSOR_IN_CHIEF_CUT_STIPENDS_LENS",
    "CENSOR_IN_CHIEF_LAND_SURVEY_LENS",
    "CUT_STIPENDS_ISSUE_CONTEXT",
    "CUT_STIPENDS_ISSUE_ID",
    "CUT_STIPENDS_OFFICE_ISSUE_LENS_REGISTRY",
    "CUT_STIPENDS_POLICY_ID",
    "CUT_STIPENDS_SOURCE_OFFICE_IDS",
    "GRAND_SECRETARY_AUDIT_EXEMPTION_LENS",
    "GRAND_SECRETARY_CUT_STIPENDS_LENS",
    "GRAND_SECRETARY_LAND_SURVEY_LENS",
    "LAND_SURVEY_ISSUE_CONTEXT",
    "LAND_SURVEY_ISSUE_ID",
    "LAND_SURVEY_POLICY_ID",
    "LAND_SURVEY_SOURCE_OFFICE_IDS",
    "OFFICE_ISSUE_LENS_REGISTRY",
    "POLICY_OFFICE_ISSUE_LENS_REGISTRY",
    "POLICY_ISSUE_CONTEXT_REGISTRY",
    "REVENUE_MINISTER_CUT_STIPENDS_LENS",
    "REVENUE_MINISTER_AUDIT_EXEMPTION_LENS",
    "REVENUE_MINISTER_LAND_SURVEY_LENS",
    "RITES_MINISTER_CUT_STIPENDS_LENS",
    "OfficeIssueLens",
    "PolicyIssueContext",
    "get_office_issue_lens",
    "get_policy_issue_context",
    "validate_office_issue_lens_registry",
    "validate_policy_office_issue_lens_registry",
    "validate_policy_issue_context_registry",
]
