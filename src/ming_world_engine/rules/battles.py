"""Deterministic battle resolver + contested-zone attrition (PR-017).

确定性、可 seed、可复盘：第一版不引入随机战斗。战斗力由军队多维属性 + 制度系数（command
efficiency / 守土加成 / 地形）算出。两类损耗都写 battle_log，军队不许凭空减员。
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import asdict, dataclass
from typing import Any

from ming_world_engine.delegation.committed_contacts import (
    MVP_COMMITTED_CONTACT_SUBJECTS,
    committed_contact_transaction_required,
    is_committed_contact_candidate,
    record_committed_enemy_contacts,
)

from ming_world_engine.domain import are_hostile_camps
from ming_world_engine.rules.command_group import (
    battle_command_bonus,
    record_battle_experience,
    rout_resistance,
)
from ming_world_engine.rules.obligation import record_combat_losses
from ming_world_engine.rules.presence import (
    active_armies_in_region,
    camp_id_for_power,
    compute_region_presence,
    contested_camps,
)
from ming_world_engine.rules.rebellion import record_rebel_army_combat_loss
from ming_world_engine.rules.region_control import defensive_presence_multiplier

# 地形只给【守方】加成；攻方固定 1.0。后金本土易守。糙值，待 playtest 调。
DEFENDER_TERRAIN_MULT = {
    "山海关": 1.35,
    "蓟镇": 1.20,
    "宣大": 1.15,
    "辽东/关宁": 1.10,
    "东江/皮岛": 1.10,
    "陕西": 1.10,
    "沈阳/盛京": 1.20,
    "赫图阿拉/建州": 1.15,
}

# ── PR-018 兵种 + 地形（自身乘数；战斗是 ratio 制，火器对火器在比值里抵消、对步兵自然 ×3）──
# 设计（用户拍板）：火器/大炮 = 历史潮流，克步兵【也克骑兵】、不被骑兵克。克火器的唯一办法是
# 你也上火器（孙元化→红夷大炮 / 孔有德 1633 降清把炮带给后金 = 事件层 unlock_tech 的活）。
# 后金早期靠 骑兵+马+平原 野战碾压，撞上红夷大炮守城(宁远)就崩；apex = 骑兵+火器+大炮(拿破仑)。
# 平衡靠 科技门槛 + 成本 + 地形，不是相克三角；火器 dominant 是对的（潮流），偏易亦认。
FIREPOWER_GAIN = 2.0            # 火器+大炮 share=1.0 → 攻击 ×3（“铺满 = 3 倍”）
FIREPOWER_GAIN_DEFEND = 2.6    # 大炮守城更狠（宁远红夷大炮）
HOUJIN_HORSE_GAIN = 0.5        # 后金产的马：骑兵 share=1.0 → ×1.5
COMPOSITION_MULT_CAP = 3.6     # 安全封顶（火器守城 ~3.6；骑兵+平原 ~2.25；留住 combined-arms ~3x）

# 骑兵地形系数（只作用于骑兵 share）：平原强 / 水网·山地弱。糙值，待 playtest 调。
CAVALRY_TERRAIN = {
    "辽东/关宁": 0.5, "沈阳/盛京": 0.5, "蓟镇": 0.5, "宣大": 0.5,
    "北直隶/京师": 0.5, "山东": 0.5, "河南": 0.5, "江淮/淮扬": 0.5,
    "江南/南直隶": -0.3, "东江/皮岛": -0.3, "湖广": -0.3,
    "陕西": -0.2, "四川": -0.2, "山西": -0.2, "山海关": -0.2, "赫图阿拉/建州": -0.2,
}

# 兵种 → 所需科技：未解锁则该兵种 share 不计入火力（默认全解锁 = 都算）。
_FIREPOWER_TECH = {"火器": "火器", "火炮": "西洋火器"}


def _unit_mix(army: dict) -> dict[str, float]:
    """军队兵种构成；缺省 = 纯步兵（乘数 1.0 = 旧行为，向后兼容手搓军队）。"""
    mix = army.get("unit_mix")
    if not isinstance(mix, dict) or not mix:
        return {"步兵": 1.0}
    return mix


def _tech_ok(world: dict[str, Any], tech_id: str) -> bool:
    """读 world 的科技闸（不 import ming_sketch，避免环依赖）；闸关 → 视为已解锁。"""
    if not world.get("tech_gating_enabled", False):
        return True
    entry = world.get("tech", {}).get(tech_id)
    return bool(entry.get("unlocked", True)) if isinstance(entry, dict) else True


def _firepower_share(world: dict[str, Any], army: dict, exclude_cannon: bool = False) -> float:
    """军中火器 + 大炮占比（受科技门槛；exclude_cannon = 红衣炮未到场则不计火炮，刀5c）。"""
    mix = _unit_mix(army)
    total = 0.0
    for unit, tech in _FIREPOWER_TECH.items():
        if exclude_cannon and unit == "火炮":
            continue
        if _tech_ok(world, tech):
            total += float(mix.get(unit, 0.0))
    return total


_FACILITY_DEFENSE = {"城防": 0.30, "关隘": 0.15}  # 刀4b 设施给【守方】的战力加成


def _facility_defense_mult(world: dict[str, Any], region_id: str | None) -> float:
    region = world.get("regions", {}).get(region_id)
    if not isinstance(region, dict):
        return 1.0
    return 1.0 + sum(_FACILITY_DEFENSE.get(f, 0.0) for f in region.get("facilities", ()))


COORDINATION_GAIN = 1.2  # 刀5a 协同：均衡军(炮/骑/步 min~0.33)→ ×1.4；纯一种 min=0→无加成。糙值待标定


def _coordination_mult(army: dict) -> float:
    """协同 combined-arms：有 "协同" skill 才生效，按 炮/骑/步 三军【最弱】那条腿的占比加成（短板定上限）。"""
    if "协同" not in tuple(army.get("skills", ())):
        return 1.0
    mix = _unit_mix(army)
    min_arm = min(
        float(mix.get("火炮", 0.0)),
        float(mix.get("骑兵", 0.0)),
        float(mix.get("步兵", 0.0)) + float(mix.get("火器", 0.0)),  # 火器 = 火力步兵，计入"步"腿
    )
    return 1.0 + COORDINATION_GAIN * min_arm


# 刀5b 单位升级 tier：per-power 升级某兵种 → 该兵种按占比给战力加成（燧发枪/近代骑兵/法国炮）。
# 法国炮(火炮 tier≥1)另在 army_actions 消除红衣炮到场延迟（刀5c）。糙值待标定。
_TIER_GAIN = {"火器": 0.30, "步兵": 0.15, "骑兵": 0.30, "火炮": 0.20}


def _tier_combat_mult(world: dict[str, Any], army: dict) -> float:
    tiers = world.get("unit_tier", {}).get(army.get("power_id"))
    if not isinstance(tiers, dict) or not tiers:
        return 1.0
    mix = _unit_mix(army)
    bonus = sum(
        _TIER_GAIN.get(typ, 0.0) * float(mix.get(typ, 0.0))
        for typ, lvl in tiers.items() if int(lvl) >= 1
    )
    return 1.0 + bonus


def composition_multiplier(
    world: dict[str, Any], army: dict, region_id: str | None, role: str
) -> float:
    """兵种 + 地形的战斗力乘数（自身项；克制由 ratio 制天然实现）。封顶 COMPOSITION_MULT_CAP。"""
    mix = _unit_mix(army)
    cav = float(mix.get("骑兵", 0.0))

    gain = FIREPOWER_GAIN_DEFEND if role == "defender" else FIREPOWER_GAIN
    # 刀5c：攻城/野战时若红衣炮未到场(cannon_lag>0) 则本月不计火炮；守城仍算（守城直接用）。
    exclude_cannon = role == "attacker" and int(army.get("cannon_lag", 0)) > 0
    mult = 1.0 + gain * _firepower_share(world, army, exclude_cannon)  # 火器/大炮 = 潮流
    if str(army.get("power_id")) == "houjin":
        mult *= 1.0 + HOUJIN_HORSE_GAIN * cav                    # 后金的马
    terrain = CAVALRY_TERRAIN.get(region_id, 0.0)
    if terrain:
        mult *= max(0.4, 1.0 + terrain * cav)                   # 骑兵地形适性
    return min(mult, COMPOSITION_MULT_CAP)


PURSUABLE_DEFENDER_STATUSES = {"active", "routed"}
ROUTED_DEFENDER_SCORE_MULT = 0.35
ROUTED_DEFENDER_MIN_LOSS_RATE = 0.35
ATTACKER_SUPPORT_SCORE_MULT = 0.75


@dataclass
class BattleResult:
    battle_id: str
    month: int
    type: str                 # battle / contested_attrition
    region_id: str
    attacker_id: str
    defender_id: str
    attacker_score: float
    defender_score: float
    ratio: float
    outcome: str
    attacker_losses: float
    defender_losses: float
    devastation_delta: float
    summary: str
    attacker_support_ids: tuple[str, ...] = ()


def battle_result_to_dict(result: BattleResult) -> dict[str, Any]:
    return asdict(result)


def _clamp(value: float, low: float = 0.0, high: float = 100.0) -> float:
    return max(low, min(high, value))


def _commander_ability(world: dict[str, Any], army: dict) -> float:
    commander_id = army.get("commander_id")
    if not commander_id:
        return 50.0
    character = world.get("characters", {}).get(commander_id)
    if not isinstance(character, dict):
        return 50.0
    return float(character.get("ability", 50.0))


def effective_combat_power(
    world: dict[str, Any],
    army_id: str,
    region_id: str | None = None,
    role: str = "attacker",
) -> float:
    army = world["armies"][army_id]
    region_id = region_id or army.get("location")

    raw = (
        float(army.get("manpower", 0.0))
        * (0.5 + 0.5 * float(army.get("training", 0.0)) / 100.0)
        * (0.5 + 0.5 * float(army.get("equipment", 0.0)) / 100.0)
        * (0.4 + 0.6 * float(army.get("supply", 0.0)) / 100.0)
        * (0.5 + 0.5 * float(army.get("morale", 0.0)) / 100.0)
    )
    raw *= 0.80 + _commander_ability(world, army) / 250.0
    raw *= 1.0 + battle_command_bonus(world, army)  # 刀8b M1：指挥组(主将/副将)在 ability 之上再加成
    raw *= max(0.35, 1.0 - float(army.get("fatigue", 0.0)) / 150.0)

    power = world.get("powers", {}).get(army.get("power_id"), {})
    shadow = float(power.get("military_shadow", 0.0))
    defense_regions = tuple(power.get("defense_regions", ()))
    if region_id in defense_regions:
        shadow -= 0.10
    shadow += min(0.20, float(power.get("arrears", 0.0)) * 0.005)
    command_efficiency = max(0.40, min(1.20, 1.0 - shadow))

    home_defense_bonus = (
        1.15 if power.get("kind") == "frontier_command" and region_id in defense_regions else 1.0
    )
    terrain_mult = DEFENDER_TERRAIN_MULT.get(region_id, 1.0) if role == "defender" else 1.0
    comp = composition_multiplier(world, army, region_id, role)  # 兵种 + 骑兵地形
    fort_mult = _facility_defense_mult(world, region_id) if role == "defender" else 1.0  # 城防/关隘
    coord = _coordination_mult(army)  # 刀5a 协同（combined-arms 练度奖励，要 "协同" skill）
    tier = _tier_combat_mult(world, army)  # 刀5b 单位升级（燧发枪/近代骑兵/法国炮）

    return raw * command_efficiency * home_defense_bonus * terrain_mult * comp * fort_mult * coord * tier


def _battle_id(world: dict[str, Any], month: int, region_id: str) -> str:
    return f"b{month}-{len(world.get('battle_log', []))}-{region_id}"


def _ledger_id_for(army: dict[str, Any]) -> str:
    """Which obligation ledger (rules/obligation.py) this army's losses count against;
    falls back to power_id when the army has no explicit ledger_id (today's only
    case with real ledger data anyway)."""

    return str(army.get("ledger_id") or army.get("power_id", ""))


# Shared with rules/army_logistics.py: an army whose morale sinks this low is no
# longer combat-capable, whether that happened via battle or sustained arrears.
ROUT_MORALE_THRESHOLD = 15.0


def effective_rout_threshold(world: dict[str, Any], army: dict) -> float:
    """刀8b M1：参谋(staff)拉低有效溃散门槛,但门槛不许被拉到荒谬低——保底 5.0。

    battles._post_status 与 army_logistics 的欠饷哗变检查共用此函数,确保两条触发路径
    对"这支军还扛不扛得住"的判断永远一致(不会一边用生门槛一边用熟门槛)。
    """
    return max(5.0, ROUT_MORALE_THRESHOLD - rout_resistance(world, army))


def _post_status(world: dict[str, Any], army: dict) -> None:
    if army.get("manpower", 0.0) <= 1.0:
        army["status"] = "destroyed"
    elif army.get("morale", 0.0) <= effective_rout_threshold(world, army) or army.get("manpower", 0.0) <= 5.0:
        army["status"] = "routed"


def _attacker_participants(
    world: dict[str, Any],
    attacker_id: str,
    defender_id: str,
    region_id: str,
) -> list[tuple[str, dict, float]]:
    armies = world["armies"]
    attacker = armies[attacker_id]
    attacker_camp = camp_id_for_power(world, attacker.get("power_id"))
    participants = [
        (attacker_id, attacker, effective_combat_power(world, attacker_id, region_id, role="attacker"))
    ]
    for army_id, army in armies.items():
        if army_id in {attacker_id, defender_id}:
            continue
        if army.get("status") != "active" or army.get("location") != region_id:
            continue
        if camp_id_for_power(world, army.get("power_id")) != attacker_camp:
            continue
        support_score = (
            effective_combat_power(world, army_id, region_id, role="attacker")
            * ATTACKER_SUPPORT_SCORE_MULT
        )
        participants.append((army_id, army, support_score))
    return participants


def _apply_attacker_side_results(
    world: dict[str, Any],
    participants: list[tuple[str, dict, float]],
    total_loss: float,
    morale_delta: float,
) -> None:
    total_score = sum(max(0.0, score) for _, _, score in participants)
    total_manpower = sum(max(0.0, float(army.get("manpower", 0.0))) for _, army, _ in participants)
    for _, army, score in participants:
        if total_score > 0.0:
            share = max(0.0, score) / total_score
        elif total_manpower > 0.0:
            share = max(0.0, float(army.get("manpower", 0.0))) / total_manpower
        else:
            share = 0.0
        army["manpower"] = max(0.0, army["manpower"] - total_loss * share)
        army["morale"] = _clamp(army["morale"] + morale_delta)
        army["fatigue"] = _clamp(army.get("fatigue", 0.0) + 6.0)
        _post_status(world, army)


def _resolve_battle_mutating(
    world: dict[str, Any],
    attacker_id: str,
    defender_id: str,
    region_id: str | None = None,
) -> BattleResult:
    armies = world["armies"]
    if attacker_id not in armies or defender_id not in armies:
        raise ValueError("未知军队。")
    attacker = armies[attacker_id]
    defender = armies[defender_id]
    if attacker.get("status") != "active":
        raise ValueError("进攻方军队须为 active 才能交战。")
    defender_status = defender.get("status")
    if defender_status not in PURSUABLE_DEFENDER_STATUSES:
        raise ValueError("防守方军队须为 active 或 routed 才能被攻击。")
    defender_was_routed = defender_status == "routed"

    region_id = region_id or attacker.get("location")
    if attacker.get("location") != region_id or defender.get("location") != region_id:
        raise ValueError("两军不在同一地区，无法交战。")

    camp_a = camp_id_for_power(world, attacker.get("power_id"))
    camp_d = camp_id_for_power(world, defender.get("power_id"))
    if not are_hostile_camps(camp_a, camp_d):
        raise ValueError("同阵营或非敌对阵营，不能交战。")

    attacker_participants = _attacker_participants(world, attacker_id, defender_id, region_id)
    support_ids = tuple(army_id for army_id, _, _ in attacker_participants[1:])
    a_score = sum(score for _, _, score in attacker_participants)
    d_score = effective_combat_power(world, defender_id, region_id, role="defender")
    if defender_was_routed:
        d_score *= ROUTED_DEFENDER_SCORE_MULT
    ratio = a_score / max(d_score, 1e-6)
    attacker_manpower = sum(float(army.get("manpower", 0.0)) for _, army, _ in attacker_participants)

    if ratio >= 1.25:
        outcome = "attacker_win"
        a_loss = attacker_manpower * 0.05 * min(1.5, d_score / max(a_score, 1e-6))
        d_loss = defender["manpower"] * 0.18
        attacker_morale_delta = 3
        defender["morale"] = _clamp(defender["morale"] - 10)
        dev = 4.0
    elif ratio <= 0.80:
        outcome = "defender_hold"
        a_loss = attacker_manpower * 0.16
        d_loss = defender["manpower"] * 0.06 * min(1.5, a_score / max(d_score, 1e-6))
        attacker_morale_delta = -8
        defender["morale"] = _clamp(defender["morale"] + 2)
        dev = 3.0
    else:
        outcome = "bloody_stalemate"
        a_loss = attacker_manpower * 0.10
        d_loss = defender["manpower"] * 0.10
        attacker_morale_delta = -3
        defender["morale"] = _clamp(defender["morale"] - 3)
        dev = 5.0

    if defender_was_routed:
        d_loss = max(d_loss, defender["manpower"] * ROUTED_DEFENDER_MIN_LOSS_RATE)
        defender["morale"] = _clamp(defender["morale"] - 8)
        defender["supply"] = _clamp(defender.get("supply", 0.0) - 6)

    _apply_attacker_side_results(world, attacker_participants, a_loss, attacker_morale_delta)
    defender["manpower"] = max(0.0, defender["manpower"] - d_loss)
    defender["fatigue"] = _clamp(defender.get("fatigue", 0.0) + 6.0)
    _post_status(world, defender)

    region = world["regions"][region_id]
    region["devastation"] = _clamp(region.get("devastation", 0.0) + dev)
    if "unrest" in region:
        region["unrest"] = _clamp(region.get("unrest", 0.0) + dev * 0.5)

    month = int(world.get("month", 0))
    attacker_names = [army.get("name", army_id) for army_id, army, _ in attacker_participants]
    attacker_label = "+".join(attacker_names)
    result = BattleResult(
        battle_id=_battle_id(world, month, region_id),
        month=month,
        type="battle",
        region_id=region_id,
        attacker_id=attacker_id,
        defender_id=defender_id,
        attacker_score=round(a_score, 3),
        defender_score=round(d_score, 3),
        ratio=round(ratio, 3),
        outcome=outcome,
        attacker_losses=round(a_loss, 3),
        defender_losses=round(d_loss, 3),
        devastation_delta=dev,
        summary=f"{attacker_label} 攻 {defender.get('name', defender_id)} 于 {region_id}：{outcome}",
        attacker_support_ids=support_ids,
    )
    world.setdefault("battle_log", []).append(battle_result_to_dict(result))
    # 义务兵人口存量记账：losses 全额记在主攻方名下（简化——本游戏目前无跨势力联合攻击，
    # attacker_participants 的支援方与主攻方同势力时不影响归属）。无人口台账的账本 no-op。
    record_combat_losses(world, _ledger_id_for(attacker), a_loss)
    record_combat_losses(world, _ledger_id_for(defender), d_loss)
    # 流寇裹挟兵(manpower_model=="unrest")真实战损回流该省的 rebel_power/rebel_org；
    # 其余兵源模式（cash/obligation）no-op（obligation 已经在上面记过账）。
    record_rebel_army_combat_loss(world, attacker, a_loss)
    record_rebel_army_combat_loss(world, defender, d_loss)
    # 刀8b M2：主将/副将/参谋跟着打的这一仗涨 military competence；run_contested_attrition
    # 的低烈度摩擦不算历练(防靠互相消耗刷经验)。
    record_battle_experience(world, attacker, won=outcome == "attacker_win")
    record_battle_experience(world, defender, won=outcome == "defender_hold")
    return result


def resolve_battle(
    world: dict[str, Any],
    attacker_id: str,
    defender_id: str,
    region_id: str | None = None,
) -> BattleResult:
    """Resolve a battle, atomically committing eligible bounded contacts."""

    armies = world.get("armies")
    attacker = armies.get(attacker_id) if isinstance(armies, dict) else None
    prospective_subject_ids = [attacker_id, defender_id]
    if isinstance(attacker, dict):
        battle_region = str(region_id or attacker.get("location", ""))
        attacker_camp = camp_id_for_power(world, attacker.get("power_id"))
        for subject_id in sorted(MVP_COMMITTED_CONTACT_SUBJECTS):
            subject = armies.get(subject_id) if isinstance(armies, dict) else None
            if (
                subject_id not in prospective_subject_ids
                and isinstance(subject, dict)
                and subject.get("status") == "active"
                and subject.get("location") == battle_region
                and camp_id_for_power(world, subject.get("power_id")) == attacker_camp
            ):
                prospective_subject_ids.append(subject_id)
    if not committed_contact_transaction_required(world, prospective_subject_ids):
        return _resolve_battle_mutating(world, attacker_id, defender_id, region_id)
    if is_committed_contact_candidate(world):
        result = _resolve_battle_mutating(world, attacker_id, defender_id, region_id)
        record_committed_enemy_contacts(
            world,
            cause_kind="battle",
            cause_id=result.battle_id,
            subject_ids=(attacker_id, defender_id, *result.attacker_support_ids),
        )
        return result
    candidate = deepcopy(world)
    result = _resolve_battle_mutating(candidate, attacker_id, defender_id, region_id)
    record_committed_enemy_contacts(
        candidate,
        cause_kind="battle",
        cause_id=result.battle_id,
        subject_ids=(attacker_id, defender_id, *result.attacker_support_ids),
    )
    world.clear()
    world.update(candidate)
    return result


def run_contested_attrition(world: dict[str, Any]) -> list[BattleResult]:
    """每月对所有【达到交战门槛】的地区计算低烈度损耗（区别于玩家手动高烈度攻击）。

    第一版只让区内实际有 army 的双方减员；静态守备只参与门槛，不直接减员（避免无 army 账本不清）。
    """
    results: list[BattleResult] = []
    month = int(world.get("month", 0))
    for region_id in list(world.get("regions", {}).keys()):
        hostile = contested_camps(world, region_id)
        if not hostile:
            continue
        region = world["regions"][region_id]
        defender_camp = camp_id_for_power(world, region.get("controller_id"))
        presence = compute_region_presence(world, region_id)
        armies_here = active_armies_in_region(world, region_id)
        if len(armies_here) < 2:
            continue  # 需要双方都有实际军队才产生减员

        total_dev = 0.0
        for army in armies_here:
            own_camp = camp_id_for_power(world, army.get("power_id"))
            opponent = sum(s for c, s in presence.items() if c != own_camp and are_hostile_camps(c, own_camp))
            if opponent <= 0.0:
                continue
            own = max(presence.get(own_camp, 0.0), 1e-6)
            loss_rate = 0.01 + 0.02 * opponent / (own + opponent)
            if own_camp == defender_camp:  # 守方在自家要塞：城防+火炮(红夷大炮城墙)减损耗，攻方撞墙流血
                loss_rate /= defensive_presence_multiplier(world, region_id, defender_camp)
            manpower_loss = army["manpower"] * loss_rate
            army["manpower"] = max(0.0, army["manpower"] - manpower_loss)
            army["supply"] = _clamp(army.get("supply", 0.0) - (2.0 + 0.03 * opponent))
            army["morale"] = _clamp(army.get("morale", 0.0) - 0.8)
            army["fatigue"] = _clamp(army.get("fatigue", 0.0) + 1.5)
            _post_status(world, army)
            record_combat_losses(world, _ledger_id_for(army), manpower_loss)
            record_rebel_army_combat_loss(world, army, manpower_loss)
            total_dev += 1.0
            result = BattleResult(
                battle_id=_battle_id(world, month, region_id),
                month=month,
                type="contested_attrition",
                region_id=region_id,
                attacker_id=army["id"],
                defender_id=region.get("controller_id", ""),
                attacker_score=round(opponent, 3),
                defender_score=round(own, 3),
                ratio=round(opponent / own, 3),
                outcome="attrition",
                attacker_losses=round(manpower_loss, 3),
                defender_losses=0.0,
                devastation_delta=1.0,
                summary=f"{region_id} 交战区摩擦：{army.get('name', army['id'])} 损 {round(manpower_loss, 1)}",
            )
            world.setdefault("battle_log", []).append(battle_result_to_dict(result))
            results.append(result)

        region["devastation"] = _clamp(region.get("devastation", 0.0) + min(total_dev, 1.0) * 1.0)
        if "unrest" in region:
            region["unrest"] = _clamp(region.get("unrest", 0.0) + 0.5)
    return results
