from __future__ import annotations

from copy import deepcopy

from ming_world_engine.config import feature_enabled
from ming_world_engine.deliberation.action_governance import (
    get_action_governance_spec,
    validate_declared_local_modifier,
)
from ming_world_engine.domain.actions import MILITARY_ACTIONS, PlayerAction
from ming_world_engine.domain.action_specs import FACILITY_SPECS, UNIT_UPGRADES
from ming_world_engine.domain.symbols import ACTION_CORE_IDS
from ming_world_engine.rules._shared import _power_side, clamp
from ming_world_engine.rules.army_actions import (
    attack_army,
    equip_army,
    merge_army,
    move_army,
    recruit_army,
    reinforce_army,
    resupply_army,
    split_army,
    train_army,
)
from ming_world_engine.rules.capacity import capacity_remaining, consume_capacity
from ming_world_engine.rules.capital import relocate_capital
from ming_world_engine.rules.command_group import assign_army_officer, remove_army_officer
from ming_world_engine.rules.consensus import apply_consensus_effect
from ming_world_engine.rules.dushi import (
    FrontierSettlementOutcome,
    allocate_dushi_extra,
    apply_frontier_settlement,
    format_frontier_settlement,
    plan_frontier_pay,
)
from ming_world_engine.rules.frontier_fiscal import allocate_frontier_subsidy
from ming_world_engine.rules.fiscal_accounting import (
    FISCAL_ACTION_EFFECT_RECORD,
    _ledger_add,
    _record_treasury_flow,
)
from ming_world_engine.rules.personnel import (
    appoint_office,
    appoint_theater_commander,
    assign_official,
    capable_agent,
    dismiss_office,
    find_character_id,
    governance_multiplier,
    province_official,
    recall_person,
    seat_holder,
    seat_of_person,
)
from ming_world_engine.rules.rebellion import (
    BLOCKADE_CAP_PER_EFF,
    _rebel_add,
    terrain_blockade_mult,
)
from ming_world_engine.rules.reforms import reform_case_strength
from ming_world_engine.rules.region_control import (
    is_hostile_controlled_ming_region,
    is_ming_action_allowed,
)
from ming_world_engine.rules.tech import tech_unlocked
from ming_world_engine.rules.transport import (
    TRANSPORT_SOURCE_EXHAUSTED,
    apply_transport_cut,
    plan_transport_cut,
)


# ── 刀4b 建造设施 ─────────────────────────────────────────────────────────────
_COASTAL_REGIONS = frozenset({"江南/南直隶", "东江/皮岛", "山东", "江淮/淮扬"})  # 市舶司限沿海/海港
_SHIPYARD_REGIONS = frozenset({"山东", "江南/南直隶", "江淮/淮扬"})  # 造船所限不冻港（辽东/东江冰封不能造船）
CAPTURE_BONUS_MAX = 0.08  # A4：单区长期财政捕获加成上限（长期改革有斜率、但不会无限提款）


def order_cost(kind: str, amount: int) -> float:
    """这道旨意要花多少库银（加税/裁驿/空过 不花钱）。"""
    if kind in {"增饷", "赈济", "剿匪", "军事封锁", "整顿财税", "招抚"}:
        return float(amount)
    if kind == "核账":
        return 20.0
    if kind == "派太监":
        return 40.0
    if kind in {"清丈", "核优免"}:  # PR-024：清丈/核优免要派人丈量核查，按规模花钱（裁宗禄不花钱=省钱）
        return float(amount) * 0.3
    return 0.0


def _region_cannon_manpower(world: dict, region_name: str) -> float:
    """该区驻军（明侧、active/routed）的火炮兵力合计（= Σ manpower × 火炮 share）。军校"够数火炮"前置用。"""
    total = 0.0
    for army in world.get("armies", {}).values():
        if not isinstance(army, dict) or army.get("location") != region_name:
            continue
        if army.get("status") not in ("active", "routed"):
            continue
        mix = army.get("unit_mix") or {}
        total += float(army.get("manpower", 0.0)) * float(mix.get("火炮", 0.0))
    return total


def build_facility(world: dict, region_name: str, facility: str) -> str:
    """建设施：须明控 + 满足科技前置（科技闸开时）+ 未重复 + 银够。城防即时抬 fortification，
    其余效果在 战斗(城防/关隘) / 补给(屯田/关隘) / 募兵(炮厂) / 商业税(市舶司/钞关) 层按 facilities 读取。"""
    spec = FACILITY_SPECS.get(facility)
    if spec is None:
        return f"未知设施：{facility}（可建：{'/'.join(FACILITY_SPECS)}）。"
    region = world.get("regions", {}).get(region_name)
    if region is None:
        return f"未知地区：{region_name}。"
    if region.get("controller_id") != "ming":
        return f"{region_name}不在大明控制下，不能建造。"
    tech = spec.get("tech")
    if tech and not tech_unlocked(world, tech):
        return f"{facility}需先有【{tech}】科技（事件层尚未打开）。"
    if spec.get("coastal") and region_name not in _COASTAL_REGIONS:
        return f"{facility}只能建在沿海/海港之省。"
    if spec.get("shipyard") and region_name not in _SHIPYARD_REGIONS:
        return f"{facility}只能建在不冻港（山东/江南/江淮）——辽东/东江冰封，造不了船。"
    facilities = region.setdefault("facilities", [])
    if facility in facilities:
        return f"{region_name}已建{facility}。"
    req_fac = spec.get("requires_facility")
    if req_fac and req_fac not in facilities:
        return f"{facility}须先在{region_name}建{req_fac}。"
    req_cannon = spec.get("requires_cannon")
    if req_cannon:
        have = _region_cannon_manpower(world, region_name)
        if have < float(req_cannon):
            return f"{facility}须{region_name}驻军火炮 ≥ {float(req_cannon):g}（够数火炮方激发；现 {have:.1f}）。"
    cost = float(spec["cost"])
    if cost > world["treasury"] + 1e-9:
        return f"库银不足，{region_name}建{facility}未能办（需 {round(cost)}，库银仅 {round(world['treasury'])}）。"
    world["treasury"] -= cost
    _ledger_add(world, "action_spending", cost)
    facilities.append(facility)
    if facility == "城防":  # 即时抬 fortification（供 presence/UI 等读 fortification 的系统）
        region["fortification"] = min(100.0, float(region.get("fortification", 15.0)) + 25.0)
    return f"已在{region_name}建{facility}（{spec['desc']}）。"


# R7 L1 任免交接钩子：任命/罢免/召回真的改变了 seat 归属时，往 person:/office: 记忆
# 各记一笔"交接"。函数内 lazy import agents.dialogue_memory——rules 层不在模块顶层依赖
# agents 层（沿用本仓库既有的"就地 import 破环"惯例，如 events.py 对 tactical.campaign
# 的引用），且这只是记忆侧记账、不影响任何 rules 层自身的判定逻辑。
def _record_office_handover_note(
    world: dict, office_id: str, new_holder_id: str | None, previous_holder_id: str | None
) -> None:
    from ming_world_engine.agents.dialogue_memory import record_scoped_note

    characters = world.get("characters", {})
    prev_name = (
        str(characters.get(previous_holder_id, {}).get("name", previous_holder_id))
        if previous_holder_id
        else "此前空缺"
    )
    if new_holder_id:
        new_name = str(characters.get(new_holder_id, {}).get("name", new_holder_id))
        text = f"{new_name}接任，{prev_name}离任"
    else:
        text = f"{prev_name}离任，{office_id}出缺"
    record_scoped_note(world, f"office:{office_id}", kind="handover", text=text)


def _record_person_career_note(world: dict, person_id: str, text: str) -> None:
    from ming_world_engine.agents.dialogue_memory import record_scoped_note

    record_scoped_note(world, f"person:{person_id}", kind="career", text=text, outcome="none")


def _actor_army(world: dict, actor: str | None) -> dict | None:
    if not actor:
        return None
    armies = world.get("armies", {})
    army = armies.get(actor)
    if army is None:
        for candidate in armies.values():
            if isinstance(candidate, dict) and candidate.get("name") == actor:
                army = candidate
                break
    return army if isinstance(army, dict) else None


def _military_payer(world: dict, action: PlayerAction) -> str:
    """这道军事命令由哪个势力出钱：actor 是军队→该军 power_id；募兵→按该区归属（后金本土→后金）。"""
    if action.actor:
        army = _actor_army(world, action.actor)
        if army is not None:
            return str(army.get("power_id", "ming"))
        return "ming"
    if action.kind == "募兵" and action.province:
        region = world.get("regions", {}).get(action.province, {})
        return str(region.get("garrison_power_id") or region.get("owner_id") or "ming")
    return "ming"


# 义务兵成本折扣（design doc `ignorance/ming_military_development_plan.md` §4.3；rules/obligation.py
# 人口硬顶的姊妹机制）：练兵/配械对 manpower_model=="obligation" 的军队打折——基础训练/军械半价，
# 但火器/火炮按该军 unit_mix 里的火器+火炮占比不打折（"满清本部便宜的是基础军事化能力，不是火器工业"）。
# 现银/裹挟兵种（manpower_model!="obligation"）一律全价，行为不变。cash_upkeep/horse 折扣在当前
# 模型里没有对应的花费点（没有被动维持费、没有单独的"买马"动作）可挂，未实现。
OBLIGATION_TRAINING_COST_MULTIPLIER = 0.50
OBLIGATION_BASIC_ARMS_COST_MULTIPLIER = 0.50
OBLIGATION_FIREARM_ARTILLERY_COST_MULTIPLIER = 1.00


def _obligation_cost_multiplier(army: dict | None, kind: str) -> float:
    if not isinstance(army, dict) or army.get("manpower_model", "cash") != "obligation":
        return 1.0
    if kind == "练兵":
        return OBLIGATION_TRAINING_COST_MULTIPLIER
    if kind == "配械":
        mix = army.get("unit_mix") or {}
        firearm_share = max(0.0, min(1.0, float(mix.get("火器", 0.0)) + float(mix.get("火炮", 0.0))))
        return (
            firearm_share * OBLIGATION_FIREARM_ARTILLERY_COST_MULTIPLIER
            + (1.0 - firearm_share) * OBLIGATION_BASIC_ARMS_COST_MULTIPLIER
        )
    return 1.0


def apply_military_action(world: dict, action: PlayerAction) -> str:
    """PR-017d：玩家军事命令转发——效果在 rules/army_actions，钱按 actor 所属势力扣 + 记 ledger。

    进军/攻击免费；募兵/练兵/配械/补给按数额扣库银，且校验失败（未知军队/非邻接等）
    不扣钱、不改 state。军事命令不走民政共识/经手人折扣。
    """
    kind = action.kind
    if kind == "进军":
        if not action.actor or not action.province:
            return "进军缺少军队或地区。"
        try:
            return move_army(world, action.actor, action.province)
        except ValueError as exc:
            return f"未能进军：{exc}"
    if kind == "攻击":
        if not action.actor or not action.target:
            return "攻击缺少我军或敌军。"
        try:
            return attack_army(world, action.actor, action.target)
        except ValueError as exc:
            return f"未能交战：{exc}"
    if kind == "分兵":  # 通用：明/后金/流寇皆可。免费（改编，不扣钱）。
        if not action.actor:
            return "分兵缺少军队。"
        try:
            return split_army(world, action.actor, action.amount)
        except ValueError as exc:
            return f"未能分兵：{exc}"
    if kind == "合兵":
        if not action.actor or not action.target:
            return "合兵缺少军队（甲、乙）。"
        try:
            return merge_army(world, action.actor, action.target)
        except ValueError as exc:
            return f"未能合兵：{exc}"

    cost = float(action.amount)
    if kind in {"练兵", "配械"}:
        cost *= _obligation_cost_multiplier(_actor_army(world, action.actor), kind)
    payer = _military_payer(world, action)              # PR-026：这道命令由哪个势力出钱
    payer_is_ming = _power_side(payer) == "ming"
    balance = (
        world["treasury"]
        if payer_is_ming
        else float(world.get("powers", {}).get(payer, {}).get("treasury", 0.0))
    )
    reinforce = kind == "募兵" and action.actor and not action.province  # 后金/流寇：给具名军续力
    if kind == "募兵" and not reinforce:
        if not action.province:
            return "募兵缺少地区。"
        allowed, reason = is_ming_action_allowed(world, action.province, kind)
        if not allowed:
            return f"命令未办：{reason}。"
    if kind in {"募兵", "练兵", "配械"}:  # M3：招兵机构/工坊月度吞吐上限，不是有钱就能无限出货
        remaining = capacity_remaining(world, payer, kind)
        if remaining is not None and float(action.amount) > remaining + 1e-9:
            return f"本月{kind}产能已尽（{payer}余{round(remaining, 1)}），未能办。"
    if cost > balance + 1e-9:
        return f"库银不足，{kind}未能办（需 {round(cost)}，库银仅 {round(balance)}）。"
    try:
        if kind == "募兵":
            if reinforce:
                msg = reinforce_army(world, action.actor, action.amount)
            elif action.province:
                msg = recruit_army(world, action.province, action.amount)
            else:
                raise ValueError("募兵缺少地区。")
        else:  # 练兵 / 配械 / 补给
            if not action.actor:
                raise ValueError(f"{kind}缺少军队。")
            helper = {"练兵": train_army, "配械": equip_army, "补给": resupply_army}[kind]
            msg = helper(world, action.actor, action.amount)
    except ValueError as exc:  # 校验失败 → 不扣钱、不改 state
        return f"命令未办：{exc}"
    # PR-026：按 actor 所属势力扣钱——明方→中央库(记 action_spending)，后金/流寇→各自 power 库。
    if payer_is_ming:
        world["treasury"] -= cost
        _ledger_add(world, "action_spending", cost)
    else:
        world["powers"][payer]["treasury"] = balance - cost
    if kind in {"募兵", "练兵", "配械"}:
        consume_capacity(world, payer, kind, float(action.amount))
    return msg


def _apply_action_core(
    world: dict,
    action: PlayerAction,
    factor: float = 1.0,
    blockaded: frozenset[str] = frozenset(),
    *,
    implementation_cost_multiplier: float = 1.0,
    execution_status: dict[str, object] | None = None,
) -> str:
    # factor = 该旨意在本省本月的"效力折扣"（同省第 1/2/3/4/5 道 = 100/85/70/55/40%）。
    # 成本照 amount 全收，只有效用乘 factor——猛堆同一省是花全价收递减。
    # blockaded = 本月有军事封锁的省集合；封锁会把赈粮护住、不漏给流寇（封锁+赈济协同，1+1>2）。
    kind, province_name, amount = action
    provinces = world["provinces"]
    if type(implementation_cost_multiplier) not in (int, float) or not (
        0.0 < float(implementation_cost_multiplier) <= 1.0
    ):
        raise ValueError("implementation cost multiplier must be in (0, 1]")
    multiplier = float(implementation_cost_multiplier)
    if multiplier != 1.0:
        action_id = ACTION_CORE_IDS.get(kind)
        if action_id is None:
            raise ValueError("implementation cost modifier requires a canonical action")
        validate_declared_local_modifier(
            action_id=action_id,
            modifier_channel="implementation_cost_multiplier",
            modifier_value=multiplier,
        )

    if kind == "空过":
        return "本月不下新旨。"
    if kind in {"派官", "调任"}:
        if action.actor is None or province_name is None:
            raise ValueError(f"{kind}缺少人物或地区。")
        allowed, reason = is_ming_action_allowed(world, province_name, kind)
        if not allowed:
            note = "此地已失控，官员不能赴任" if is_hostile_controlled_ming_region(world, province_name) else reason
            return f"{province_name}{kind}未能办：{note}。"
        return assign_official(world, action.actor, province_name)
    if kind == "督师":
        if action.actor is None or province_name is None:
            raise ValueError("督师缺少人物或战区。")
        allowed, reason = is_ming_action_allowed(world, province_name, kind)
        if not allowed:
            note = "此地已失控，官员不能赴任" if is_hostile_controlled_ming_region(world, province_name) else reason
            return f"{province_name}{kind}未能办：{note}。"
        return appoint_theater_commander(world, action.actor, province_name)
    # 刀7 人事（免银、不占省内政令 slot；政治代价=③共识层将来定价，①只记 via_libu）：
    if kind == "任命":
        if action.actor is None or action.target is None:
            raise ValueError("任命缺少人物或官职。")
        office_id = str(action.target)
        previous_holder = seat_holder(world, office_id)
        msg = appoint_office(world, action.actor, office_id)
        new_holder = seat_holder(world, office_id)
        if new_holder != previous_holder:  # 真的换人了(非拒绝、非"已在任上"幂等空操作)
            _record_office_handover_note(world, office_id, new_holder, previous_holder)
        return msg
    if kind == "罢免":
        if action.target is None:
            raise ValueError("罢免缺少官职。")
        office_id = str(action.target)
        previous_holder = seat_holder(world, office_id)
        msg = dismiss_office(world, office_id)
        if previous_holder and seat_holder(world, office_id) is None:
            _record_office_handover_note(world, office_id, None, previous_holder)
            _record_person_career_note(world, previous_holder, f"卸任{office_id}")
        return msg
    if kind == "召回":
        if action.actor is None:
            raise ValueError("召回缺少人物。")
        try:
            person_id = find_character_id(world, action.actor)
        except ValueError:
            person_id = None
        previous_office = seat_of_person(world, person_id) if person_id else None
        msg = recall_person(world, action.actor)
        if person_id and previous_office and seat_of_person(world, person_id) is None:
            _record_office_handover_note(world, previous_office, None, person_id)
            _record_person_career_note(world, person_id, f"卸任{previous_office}")
        return msg
    if kind in MILITARY_ACTIONS:  # PR-017d 军事命令：转发到军事处理（不走民政共识/经手人）
        return apply_military_action(world, action)
    if kind == "裁宗禄":  # PR-024：国策、无省——裁减宗禄（动皇帝亲戚）。省钱不花钱、不走经手人折扣。
        strength = reform_case_strength(world, kind)
        zonglu = world["fixed_claims"]["zonglu"]
        cut = min(zonglu["due"], float(amount) * strength)
        zonglu["due"] = max(0.0, zonglu["due"] - cut)
        apply_consensus_effect(world, "裁宗禄", None, 1.0)
        if execution_status is not None:
            execution_status.update(
                {"action_kind": "cut_stipends", "succeeded": True}
            )
        return f"已裁宗禄 {round(cut)}/月（占理 {round(strength * 100)}%，动宗藩、伤礼法）。"
    if kind == "拨饷":  # 刀9：拨督师饷；设计债 B1：拨协饷予关宁/东江自有金库（国策、无省、单次扣费）。
        target = str(action.target or "督师")
        if target == "督师":
            treasury_before = float(world.get("treasury", 0.0))
            message = allocate_dushi_extra(world, float(action.amount or 0))
            actual_debit = max(0.0, treasury_before - float(world.get("treasury", 0.0)))
            if actual_debit > 1e-9:
                _ledger_add(world, "action_spending", actual_debit)
            return message
        power_id = {"关宁": "guanning", "东江": "dongjiang_command"}.get(target)
        if power_id is None:
            return f"未知拨饷对象：{target}。"
        return allocate_frontier_subsidy(world, power_id, float(action.amount or 0))
    if kind == "派将":  # 刀8b：军队指挥组配将（走 command_group，validator 内置）。
        if action.target is None or action.actor is None or action.role is None:
            raise ValueError("派将缺少军队/人物/职位。")
        return assign_army_officer(world, action.target, action.actor, action.role)
    if kind == "卸将":  # 刀8b：卸去指挥组职位。
        if action.target is None or action.role is None:
            raise ValueError("卸将缺少军队/职位。")
        return remove_army_officer(world, action.target, action.role)
    if kind == "迁都":  # 刀1.5：崇祯迁都（南渡主动版）。国策、走 relocate_capital。
        if province_name is None:
            return "迁都缺少目标省。"
        return relocate_capital(world, province_name)
    if kind == "建造":  # 刀4b：建设施——走 build_facility（自校验/扣银/记 ledger）。
        if province_name is None:
            return "建造缺少目标省。"
        return build_facility(world, province_name, action.target or "")
    if kind == "升级":  # 刀5b：研发单位升级——走 upgrade_unit（自校验/扣银/记 ledger）。
        return upgrade_unit(world, action.target or "")
    if province_name is None:
        raise ValueError("缺少省份。")
    allowed, reason = is_ming_action_allowed(world, province_name, kind)
    if not allowed:
        if kind == "裁驿" and "驿传已裁尽" in reason:
            return (
                f"{province_name}裁驿未能办：{reason}。"
                f"[{TRANSPORT_SOURCE_EXHAUSTED}]"
            )
        return f"{province_name}{kind}未能办：{reason}。"

    # 库银硬约束：没融资、没银子就不能办事。花不起就不办、不改任何 state。
    cost = order_cost(kind, amount)
    if multiplier != 1.0:
        cost *= multiplier
    if cost > world["treasury"] + 1e-9:
        if kind == "增饷" and province_name == "辽东/关宁":
            frontier_pay_outcome = plan_frontier_pay(
                world, province_name, float(amount), factor
            )
            return (
                f"库银不足，{province_name}{kind}未能办（需 {round(cost)}，"
                f"库银仅 {round(world['treasury'])}）；"
                f"{format_frontier_settlement(frontier_pay_outcome, purpose='辽东增饷、安定军心与缓解压力')}。"
            )
        return f"库银不足，{province_name}{kind}未能办（需 {round(cost)}，库银仅 {round(world['treasury'])}）。"

    frontier_pay_outcome: FrontierSettlementOutcome | None = None
    if kind == "增饷" and province_name == "辽东/关宁":
        frontier_pay_outcome = plan_frontier_pay(world, province_name, float(amount), factor)
        if not frontier_pay_outcome.applicable:
            return (
                f"{province_name}增饷未能办（{frontier_pay_outcome.reason}）；"
                f"{format_frontier_settlement(frontier_pay_outcome, purpose='辽东增饷、安定军心与缓解压力')}。"
            )

    # 前置已过、此旨必执行 → 计入朝廷共识（空过/库银不足已 early-return，不会误计）。
    # Transport consumption owns one atomic candidate transaction below, so
    # its legacy consensus side effect must be committed with the source,
    # treasury, social costs, ledger and typed receipt rather than beforehand.
    if kind != "裁驿":
        apply_consensus_effect(world, kind, province_name, factor)

    # A1 财政分解：记录本月行动支出（凡消耗库银的旨意；空过/库银不足已 early-return，不会误计）。
    if cost > 0:
        _ledger_add(world, "action_spending", cost)

    province = provinces[province_name]
    # PR-004/005/A7：政令经"经手人"落地——官>太监>吏>无，效率递减；无经手人则大打折扣。
    agent = capable_agent(world, province_name)
    gov = {"官": 1.15, "太监": 1.05, "吏": 0.90, "无": 0.70}[agent]
    # 刀8a：该省在任民政长官(巡抚/布政使) → competence 缩放效力，盖过 flat 官/吏 乘子
    #   （能臣巡抚同样赈济更有效、庸官浪费银子）。空缺/非设官省回落上面的经手人机制。
    #   财政改革类(清丈/整顿财税/核优免)看 fiscal 维，余者看 administration 维。
    gov_domain = "fiscal" if kind in {"清丈", "整顿财税", "核优免"} else "administration"
    seat_gov = governance_multiplier(world, province_name, gov_domain)
    if seat_gov is not None:
        gov = seat_gov
    eff = amount * factor * gov  # 打过折 + (民政长官 competence / 经手人) 效率 的有效力度
    tail = "" if factor >= 0.999 else f"（效力 {round(factor * 100)}%）"
    if agent == "无" and seat_gov is None:
        tail += "（无得力之臣，政令难行）"

    if kind == "加税":
        # 当月就把银子征进库；但【能征多少要看这省还榨得出多少】——
        # 民困越接近爆表(160)越榨不出钱，民困满则征银归零。
        # 这就堵掉"反正民困封顶、再加税也白拿钱"的洞：榨干的省不是提款机。
        # 代价：民困一次性加一坨（长线扳机）+ 隐流抬一档。系数 0.6 是糙的，待调。
        levy = eff * 0.6 * (1.0 - province["misery"] / 160.0)
        world["treasury"] += levy
        _ledger_add(world, "tax_pulse_income", levy)
        province["misery"] = clamp(province["misery"] + eff * 0.35, high=160.0)
        province["dark_flow"] = min(0.60, province["dark_flow"] + 0.05 * factor)
        return f"已向{province_name}加税 {amount}，征银 {round(levy)}{tail}。"

    if kind == "增饷":
        # 发军饷：安军心(回补本省官 loyalty)+ 官军弹压(压 unrest)。不碰 misery——那是赈济的活。
        # 这是 loyalty 唯一的回补来源：将领离心不再是单向死局。
        world["treasury"] -= amount
        province["unrest"] = clamp(province["unrest"] - eff * 0.40)
        for official in world["officials"].values():
            if official["province"] == province_name:
                official["loyalty"] = min(100.0, official["loyalty"] + eff * 0.5)
        # A3：增饷辽东/关宁 → 偿欠饷、缓辽东压力、补军心忠诚（辽饷不再是纯死亡时钟，有手可控）。
        liao_note = ""
        settlement_note = ""
        if province_name == "辽东/关宁":
            if frontier_pay_outcome is None:  # defensive: planning precedes every Liao mutation
                raise RuntimeError("missing Liao pay settlement")
            apply_frontier_settlement(world, frontier_pay_outcome)
            liao = world["liao"]
            liao["pressure"] = max(0.0, liao["pressure"] - eff * 0.08)
            liao["morale"] = min(100.0, liao["morale"] + eff * 0.10)
            liao["loyalty"] = min(100.0, liao["loyalty"] + eff * 0.08)
            liao_note = "，并稍解辽东欠饷/军心"
            settlement_note = (
                "；"
                + format_frontier_settlement(
                    frontier_pay_outcome, purpose="辽东增饷、安定军心与缓解压力"
                )
            )
        return f"已向{province_name}增饷 {amount}{liao_note}{tail}{settlement_note}。"

    if kind == "赈济":
        # ★赈灾的粮会流到反贼那里★：有流寇在，赈粮就被截走一截——流寇越多截得越多。
        #   到百姓手里的少了（misery 降得少），截走的反倒喂大了流寇。
        #   ★但本月同省若有军事封锁★：粮道被官军把住，赈粮不漏给流寇、尽数到人——这就是封锁+赈济的协同。
        world["treasury"] -= amount
        rp = province["rebel_power"]
        sealed = province_name in blockaded
        leak = 0.0 if sealed else min(0.85, rp / 120.0)
        to_people = eff * (1.0 - leak)
        province["misery"] = max(0.0, province["misery"] - to_people * 0.45)
        province["unrest"] = clamp(province["unrest"] - to_people * 0.12)
        province["dark_flow"] = max(0.05, province["dark_flow"] - 0.01 * factor)
        captured = eff * leak * 0.4  # 被流寇截走的赈粮 → 壮大流寇（记入 loot_gain 增益通道）
        province["rebel_power"] = min(999.0, rp + captured)
        if captured:
            _rebel_add(province, "loot_gain", captured)
        if sealed:
            note = "，封锁护粮、尽数到人"
        elif leak > 0.05:
            note = f"，约 {round(leak * 100)}% 被流寇截走"
        else:
            note = ""
        return f"已向{province_name}赈济 {amount}{note}{tail}。"

    if kind == "裁驿":
        candidate = deepcopy(world)
        apply_consensus_effect(candidate, kind, province_name, factor)
        outcome = plan_transport_cut(candidate, province_name, factor=factor)
        receipt = apply_transport_cut(
            candidate,
            outcome,
            record_treasury_flow=_record_treasury_flow,
        )
        if receipt is None:  # defensive: the common execute gate ran above
            return (
                f"{province_name}裁驿未能办：驿传已裁尽，本局不可再次裁撤。"
                f"[{TRANSPORT_SOURCE_EXHAUSTED}]"
            )
        original = deepcopy(world)
        try:
            world.clear()
            world.update(candidate)
        except Exception:
            world.clear()
            world.update(original)
            raise
        if execution_status is not None:
            execution_status.update(
                {"action_kind": "cut_transport", "succeeded": True}
            )
        return (
            f"已裁撤{province_name}驿传：实际入库 {receipt['treasury_gain']:g}；"
            f"民困 {receipt['misery_before']:g}→{receipt['misery_after']:g}"
            f"（+{receipt['misery_delta']:g}），骚动 "
            f"{receipt['unrest_before']:g}→{receipt['unrest_after']:g}"
            f"（+{receipt['unrest_delta']:g}）；驿传节余已裁尽，"
            f"剩余 0 次 / 0，本局不可恢复{tail}；"
            f"凭据 {receipt['transaction_id']}。"
        )

    if kind == "核账":
        # 核账要花钱派人（不再是白嫖的 dark_flow 橡皮擦），且查账会短期激起官场震动(unrest)。
        world["treasury"] -= 20.0
        province["dark_flow"] = max(0.05, province["dark_flow"] - 0.10 * factor)
        province["unrest"] = clamp(province["unrest"] + 3.0 * factor)
        # A4：核账带来一点长期财政捕获改善（小步、封顶）。
        province["capture_bonus"] = min(
            CAPTURE_BONUS_MAX, province["capture_bonus"] + 0.005 * factor
        )
        # A3：核账辽东/关宁 → 削辽饷浮费 surge、缓辽东压力。
        liao_note = ""
        if province_name == "辽东/关宁":
            liao = world["liao"]
            liao["surge"] = max(0.0, liao["surge"] - 3.0 * factor)
            liao["pressure"] = max(0.0, liao["pressure"] - 2.0 * factor)
            liao_note = "，辽饷浮费略减"
        return f"已命人核查{province_name}账册，耗银 20{liao_note}{tail}。"

    if kind == "清丈":
        # PR-024：清丈隐田——把脱册的 hidden_base 搬回 registered_base/tax_base（出路本体，命名 channel）。
        # 占理强度调制实际回收量；【不做缙绅反扑】（=③共识/LLM 层）。eff 已含道次折扣+经手人效率。
        world["treasury"] -= cost  # 丈量开销（order_cost 已算、affordability 已查）
        strength = reform_case_strength(world, kind)
        recovered = min(province["hidden_base"], eff * strength)
        province["hidden_base"] -= recovered
        province["registered_base"] += recovered
        province["tax_base"] += recovered
        province["last_reserve_delta"] = province.get("last_reserve_delta", 0.0) + recovered
        if execution_status is not None:
            execution_status.update(
                {"action_kind": "land_survey", "succeeded": True}
            )
        return f"已清丈{province_name}，隐田回册 {round(recovered)}（占理 {round(strength * 100)}%）{tail}。"

    if kind == "核优免":
        # PR-024：核诡寄/投献——堵漏(dark_flow↓，比核账更狠) + 核出部分诡寄田回册。
        world["treasury"] -= cost
        strength = reform_case_strength(world, kind)
        province["dark_flow"] = max(0.05, province["dark_flow"] - 0.15 * factor * strength)
        recovered = min(province["hidden_base"], eff * 0.3 * strength)
        province["hidden_base"] -= recovered
        province["registered_base"] += recovered
        province["tax_base"] += recovered
        province["last_reserve_delta"] = province.get("last_reserve_delta", 0.0) + recovered
        if execution_status is not None:
            execution_status.update(
                {"action_kind": "audit_exemption", "succeeded": True}
            )
        return f"已核{province_name}优免，堵投献漏、回册 {round(recovered)}{tail}。"

    if kind == "派太监":
        # 太监替你看/办这一省（即便当地文官已离心）。代价：
        #   ① 举朝文官忌恨、忠诚齐跌（别省可能因此变瞎 / 政令难行）；
        #   ② 太监到任无人可用、自养私网 → 本省 dark_flow 渐增（见 run_economy）。
        world["treasury"] -= 40.0
        province["eunuch"] = True
        for official in world["officials"].values():
            official["loyalty"] = max(0.0, official["loyalty"] - 10.0)
        return f"已遣镇守太监入{province_name}——事能办、那省复明，然举朝文官离心，其私网将日蠹地方。"

    if kind == "剿匪":
        # 进剿 = 明确的武力压制（combat_loss）：直接砍 rebel_power，但【砍不干净】(25% floor)
        #   +【会反弹】(扰民推高 misery/unrest) +【留疤】(devastation 升)。
        world["treasury"] -= amount
        rp = province["rebel_power"]
        new_rp = max(rp * 0.25, rp - eff * 1.2)
        _rebel_add(province, "combat_loss", rp - new_rp)
        province["rebel_power"] = new_rp
        province["misery"] = clamp(province["misery"] + eff * 0.10, high=160.0)
        province["unrest"] = clamp(province["unrest"] + 5.0 * factor)
        province["devastation"] = clamp(province["devastation"] + eff * 0.03)  # A5 战乱留痕
        return f"已调兵进剿{province_name}流寇，耗银 {amount}{tail}。"

    if kind == "军事封锁":
        # 封锁 = 合围/断粮道，是【容量约束】：设立围堵容量(取决于投入兵力 eff、守将忠诚、地形)，
        #   run_rebellion 里与火势比较——围堵成功(容量≥火势)才封死机动 + 绞断补给(→饿损/直接损耗)；
        #   围堵不足只削机动、绝不直接砍火势（大寇破弱围）。代价仍是坚壁清野伤民。
        world["treasury"] -= amount
        _, commander_loyalty = province_official(world, province_name)
        cap = (
            eff * BLOCKADE_CAP_PER_EFF
            * terrain_blockade_mult(province_name)
            * (0.6 + 0.4 * commander_loyalty / 100.0)
        )
        province["_blockade_capacity"] = province.get("_blockade_capacity", 0.0) + cap
        province["misery"] = clamp(province["misery"] + eff * 0.30, high=160.0)
        province["unrest"] = clamp(province["unrest"] + eff * 0.10)
        province["devastation"] = clamp(province["devastation"] + eff * 0.04)  # A5 坚壁清野留痕
        return f"已对{province_name}行军事封锁、合围断补（坚壁清野，民困骤升）{tail}。"

    if kind == "整顿财税":
        # A4 长期财政控制器：花钱提升该区"中央财政捕获率"(capture_bonus，封顶)，压隐流，
        #    但触动地方官场(unrest 微升)。这是玩家除一次性加税脉冲外，唯一的长期财政 slope-control。
        world["treasury"] -= cost
        province["capture_bonus"] = min(
            CAPTURE_BONUS_MAX, province["capture_bonus"] + eff * 0.0004
        )
        province["dark_flow"] = max(0.05, province["dark_flow"] - 0.02 * factor)
        province["unrest"] = clamp(province["unrest"] + 2.0 * factor)
        if execution_status is not None:
            execution_status.update(
                {"action_kind": "fiscal_reform", "succeeded": True}
            )
        return f"已在{province_name}整顿财税 {amount}，长期上缴渐增、隐流稍抑{tail}。"

    if kind == "招抚":
        # 招抚 = 明确的招安政策（amnesty_absorption）：以钱粮收编流寇、疏导欲反新兵。
        #   组织度越高的流寇越难招（要价高/不信任）；这是除武力外让大寇消减的另一条明路。
        world["treasury"] -= amount
        rp = province["rebel_power"]
        org = province.get("rebel_org", 0.2)
        absorbed = min(rp, eff * 0.5 * (1.0 - 0.5 * org))
        province["rebel_power"] = max(0.0, rp - absorbed)
        _rebel_add(province, "amnesty_absorption", absorbed)
        province["recruit_pool"] = max(0.0, province.get("recruit_pool", 0.0) - eff * 0.5)
        province["unrest"] = clamp(province["unrest"] - eff * 0.15)
        return f"已在{province_name}行招抚，收编流寇 {round(absorbed)}{tail}。"

    raise ValueError(f"未实现动作：{kind}")


def _governed_action_id(
    world: dict, action: PlayerAction
) -> str | None:
    """Return a feature-on governed action ID without changing legacy paths."""

    if not feature_enabled(world, "deliberation"):
        return None
    action_id = ACTION_CORE_IDS.get(action.kind)
    if action_id is None:
        return None
    try:
        get_action_governance_spec(action_id)
    except ValueError:
        return None
    return action_id


def apply_action(
    world: dict,
    action: PlayerAction,
    factor: float = 1.0,
    blockaded: frozenset[str] = frozenset(),
) -> str:
    """Apply one action, routing feature-on governed actions transactionally."""

    if _governed_action_id(world, action) is not None:
        # Local import keeps the generic rules layer independent at import time
        # and lets the coordinator call the private legacy core.
        from ming_world_engine.deliberation.governed_action_execution import (
            execute_governed_action_transaction,
        )

        return execute_governed_action_transaction(
            world,
            action,
            factor,
            blockaded,
            core_apply=_apply_action_core,
            fiscal_snapshot=_fiscal_snapshot,
            record_fiscal_effect=_record_fiscal_effect,
        )
    return _apply_action_core(world, action, factor, blockaded)


# DAO9b/R2B：财政动作实际效果遥测（measurement only，不改任何公式/参数/校验）。
# 把财政相关动作执行前后的世界结构量(库银/税基/隐流漏损/民乱)记进 world["fiscal_effect_log"]，
# 用来量"audit/fiscal_reform 到底带来多少实际财政改善"——回答 arrears 是 prompt 问题还是 fiscal mechanics 问题。
_FISCAL_EFFECT_KINDS = {
    "加税": "raise_tax",
    "核账": "audit",
    "整顿财税": "fiscal_reform",
    "清丈": "land_survey",
    "核优免": "audit_exemption",
}


def _fiscal_snapshot(world: dict, province_name) -> dict:
    province = world.get("provinces", {}).get(province_name, {})
    if not isinstance(province, dict):
        province = {}
    return {
        "treasury": float(world.get("treasury", 0.0)),
        "tax_base": float(province["tax_base"]) if "tax_base" in province else None,
        "leakage": float(province["dark_flow"]) if "dark_flow" in province else None,
        "unrest": float(province["unrest"]) if "unrest" in province else None,
    }


def _record_fiscal_effect(world: dict, fiscal_kind: str, province_name, before: dict, after: dict) -> None:
    def _delta(key):
        b, a = before.get(key), after.get(key)
        return round(a - b, 4) if (b is not None and a is not None) else None

    delta_treasury = round(after["treasury"] - before["treasury"], 4)
    world.setdefault("fiscal_effect_log", []).append(
        {
            "record_kind": FISCAL_ACTION_EFFECT_RECORD,
            "month": int(world.get("month", 0)),
            "account": "ming",
            "channel": fiscal_kind,
            "delta": delta_treasury,
            "account_balance_before": round(before["treasury"], 4),
            "account_balance_after": round(after["treasury"], 4),
            "source_kind": "player_action",
            "source_id": fiscal_kind,
            "transfer_id": None,
            "counterparty_account": None,
            "counterparty_delta": None,
            "campaign_id": None,
            "day": None,
            "choice": None,
            "region_id": str(province_name) if province_name else None,
            "route_id": None,
            "action_kind": fiscal_kind,
            "target_region": str(province_name) if province_name else None,
            "treasury_before": round(before["treasury"], 4),
            "treasury_after": round(after["treasury"], 4),
            "tax_base_before": before["tax_base"],
            "tax_base_after": after["tax_base"],
            "leakage_before": before["leakage"],
            "leakage_after": after["leakage"],
            "unrest_before": before["unrest"],
            "unrest_after": after["unrest"],
            "delta_treasury": delta_treasury,
            "delta_tax_base": _delta("tax_base"),
            "delta_leakage": _delta("leakage"),
            "delta_unrest": _delta("unrest"),
        }
    )


def apply_action_measured(world, action, factor, blockaded):
    """apply_action + fiscal-effect telemetry. Identical behavior; only adds a log row."""

    fiscal_kind = _FISCAL_EFFECT_KINDS.get(action.kind)
    if fiscal_kind is None:
        return apply_action(world, action, factor, blockaded)
    if _governed_action_id(world, action) is not None:
        # The coordinator records telemetry inside the same candidate
        # transaction as effects and optional assistance consumption.
        return apply_action(world, action, factor, blockaded)
    before = _fiscal_snapshot(world, action.province)
    result = apply_action(world, action, factor, blockaded)
    after = _fiscal_snapshot(world, action.province)
    _record_fiscal_effect(world, fiscal_kind, action.province, before, after)
    return result


# ── 刀5b 单位升级研发 ─────────────────────────────────────────────────────────
def upgrade_unit(world: dict, name: str, power_id: str = "ming") -> str:
    """研发单位升级：world["unit_tier"][势力][兵种]=1 → 该兵种战力↑（法国炮另消红衣炮到场延迟）。
    科技闸开时需前置科技（事件层"打开科技"）；默认全开 = 可自由研发。"""
    spec = UNIT_UPGRADES.get(name)
    if spec is None:
        return f"未知升级：{name}（可研：{'/'.join(UNIT_UPGRADES)}）。"
    tier = world.setdefault("unit_tier", {}).setdefault(power_id, {})
    if all(int(tier.get(t, 0)) >= 1 for t in spec["boosts"]):
        return f"{name}已研发。"
    tech = spec.get("tech")
    if tech and not tech_unlocked(world, tech):
        return f"{name}需先有【{tech}】科技（事件层尚未打开）。"
    cost = float(spec["cost"])
    if cost > world["treasury"] + 1e-9:
        return f"库银不足，研发{name}未能办（需 {round(cost)}，库银仅 {round(world['treasury'])}）。"
    world["treasury"] -= cost
    _ledger_add(world, "action_spending", cost)
    for t in spec["boosts"]:
        tier[t] = 1
    return f"已研发{name}（{spec['desc']}）。"


__all__ = [
    "CAPTURE_BONUS_MAX",
    "OBLIGATION_BASIC_ARMS_COST_MULTIPLIER",
    "OBLIGATION_FIREARM_ARTILLERY_COST_MULTIPLIER",
    "OBLIGATION_TRAINING_COST_MULTIPLIER",
    "_COASTAL_REGIONS",
    "_FISCAL_EFFECT_KINDS",
    "_SHIPYARD_REGIONS",
    "_actor_army",
    "_fiscal_snapshot",
    "_military_payer",
    "_obligation_cost_multiplier",
    "_record_fiscal_effect",
    "_region_cannon_manpower",
    "apply_action",
    "apply_action_measured",
    "apply_military_action",
    "build_facility",
    "order_cost",
    "upgrade_unit",
]
