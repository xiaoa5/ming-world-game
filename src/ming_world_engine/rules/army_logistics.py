"""Monthly army logistics tick (PR-017).

第一版不从 treasury 自动扣钱（避免与 liao 双扣）；只演化 supply/morale/loyalty/fatigue/mobility，
并写 last_logistics 账本。后金军在后金本土就食便宜（八旗就地自给）。
"""

from __future__ import annotations

from typing import Any

from ming_world_engine.config import feature_enabled
from ming_world_engine.rules.battles import effective_rout_threshold
from ming_world_engine.rules.command_group import SPECIALIST_LOYALTY_PULL, command_modifiers


def clamp(value: float, low: float = 0.0, high: float = 100.0) -> float:
    return max(low, min(high, value))


# 被击溃(routed)的军队不再永久卡死——会【重整】：休整回升军心、缓解疲劳，军心过线则 rally 回 active。
# 己方控制地重整快、敌控地慢（逼玩家先把溃军撤到安全处），否则一次溃败=永久废一支军、玩家零 agency。
RALLY_MORALE_GAIN = 12.0   # 己方/安定地每月重整回升的军心
RALLY_HOSTILE_GAIN = 3.0   # 敌控地难以重整
RALLY_THRESHOLD = 40.0     # 军心回到此线 → 重整完毕、回 active
_MING_SIDE_IDS = {"ming", "guanning", "dongjiang_command"}

# 刀4b 设施：屯田(军屯)/关隘(补给中转) → 驻军本地补给加成（加进 local_forage）。
_FACILITY_FORAGE = {"屯田": 0.6, "关隘": 0.3}
# 刀5a 训练设施：军营/军校 → 驻军每月训练增益；在军校驻防累计满期 → 得 "协同" skill（combined-arms）。
_FACILITY_TRAIN = {"军营": 5.0, "军校": 5.0}
_ACADEMY_MONTHS = 12
# 兵员恢复：active 军在【自家·非交战区·补给够】每月缓慢补回（本地征募/伤愈），封顶 base_manpower 防无限涨。
# 这让宁远这种要塞在后金 3 月攻坚→撤的间隙能回血、撑住 standoff，而不是被无尽 attrition 磨空。
MANPOWER_RECOVERY = 2.5


def _side_of(power_or_controller_id: str) -> str:
    if power_or_controller_id in _MING_SIDE_IDS:
        return "ming"
    if power_or_controller_id == "houjin":
        return "houjin"
    return "rebel"


def _rally_routed_army(army: dict[str, Any], region: Any, rally_mult: float = 1.0) -> None:
    safe = (
        isinstance(region, dict)
        and _side_of(str(army.get("power_id", "")))
        == _side_of(str(region.get("controller_id", "")))
    )
    # 刀8b：良将整溃军快(rally_mult)。
    army["morale"] = clamp(
        float(army.get("morale", 0.0)) + (RALLY_MORALE_GAIN if safe else RALLY_HOSTILE_GAIN) * rally_mult
    )
    army["fatigue"] = clamp(float(army.get("fatigue", 0.0)) - 6.0)
    if float(army.get("morale", 0.0)) >= RALLY_THRESHOLD:
        army["status"] = "active"  # 重整完毕——玩家重获调度权
        army["mobility"] = clamp(float(army.get("mobility", 0.0)) + 10.0)


def run_army_logistics(world: dict[str, Any]) -> None:
    regions = world.get("regions", {})
    powers = world.get("powers", {})
    for army in world.get("armies", {}).values():
        if not isinstance(army, dict):
            continue
        mods = command_modifiers(world, army)  # 刀8b：指挥组(commander/logistics)派生率加成
        if army.get("status") == "routed":  # 溃散军走重整路径（恢复 → rally 回 active）
            _rally_routed_army(army, regions.get(army.get("location")), rally_mult=mods["rally_mult"])
            continue
        if army.get("status") != "active":
            continue
        region = regions.get(army.get("location"))
        if not isinstance(region, dict):
            continue

        # 刀5a 训练设施：军营/军校长训练；军校驻防累计满期 → 得 "协同" skill（carry）。
        # 刀8b：良将操练(train_drill)叠加——即便无训练设施,得力主将也能练兵。
        facs = region.get("facilities", ())
        train_gain = sum(_FACILITY_TRAIN.get(f, 0.0) for f in facs) + mods["train_drill"]
        if train_gain:
            army["training"] = clamp(float(army.get("training", 0.0)) + train_gain)
        if "军校" in facs:
            army["garrison_months"] = int(army.get("garrison_months", 0)) + 1
            skills = tuple(army.get("skills", ()))
            if army["garrison_months"] >= _ACADEMY_MONTHS and "协同" not in skills:
                army["skills"] = skills + ("协同",)

        # 刀5c 红衣大炮逐月追近：cannon_lag 每月 -1，归 0 = 炮已到位（攻城/野战恢复炮火力）。
        if int(army.get("cannon_lag", 0)) > 0:
            army["cannon_lag"] = int(army["cannon_lag"]) - 1

        # 兵员恢复：自家·非交战区·补给够 → 缓慢补回（封顶 base_manpower）。让宁远在攻坚间隙回血、撑 standoff。
        cap = float(army.get("base_manpower", 0.0)) or float(army.get("manpower", 0.0))
        own_side = _side_of(str(army.get("power_id", ""))) == _side_of(str(region.get("controller_id", "")))
        if (own_side and region.get("mode") != "contested"
                and float(army.get("supply", 0.0)) > 40.0
                and float(army.get("manpower", 0.0)) < cap):
            army["manpower"] = min(cap, float(army.get("manpower", 0.0)) + MANPOWER_RECOVERY)

        manpower = float(army.get("manpower", 0.0))
        supply_need = manpower * 0.08
        devastation = float(region.get("devastation", 0.0))
        local_forage = float(region.get("forage_base", 0.0)) * 0.01 * (1.0 - devastation / 150.0)

        # 后金本土便宜养兵（八旗就地自给）。
        if army.get("power_id") == "houjin" and region.get("owner_id") == "houjin":
            supply_need *= 0.6
            local_forage *= 1.2

        # 刀4b 设施：屯田/关隘 给驻军本地补给加成。
        local_forage += sum(_FACILITY_FORAGE.get(f, 0.0) for f in region.get("facilities", ()))
        # 刀8b：良吏后勤 → 就食/补给效率提升。
        local_forage *= mods["supply_mult"]

        supply_delta = local_forage - supply_need
        morale_delta = mods["morale_support"]   # 刀8b：良将每月稳军心
        loyalty_delta = 0.0
        fatigue_delta = -mods["fatigue_relief"]  # 刀8b：良吏缓疲劳

        new_supply = clamp(float(army.get("supply", 0.0)) + supply_delta)
        if new_supply < 30.0:
            deficit = 30.0 - new_supply
            morale_delta -= deficit * 0.08
            fatigue_delta += deficit * 0.06

        arrears = float(army.get("arrears", 0.0))
        mutinied = False
        if arrears > 0.0:
            morale_delta -= arrears * 0.03
            loyalty_delta -= arrears * 0.02
            # PayArrears -> MutinyRisk (design doc §9.3/§12.4): sustained unpaid arrears can
            # rout an army on its own, not just as a side effect of losing a battle next.
            # 刀8b M1：与 battles._post_status 共用同一有效门槛(参谋拉低),两条触发路径不打架。
            if (
                feature_enabled(world, "arrears_mutiny")
                and float(army.get("morale", 0.0)) + morale_delta
                <= effective_rout_threshold(world, army)
            ):
                mutinied = True

        # 刀8b M1：监军(specialist)忠诚锚——在位则军忠每月向监军本人 loyalty 收敛。
        group = army.get("command_group", {}) if isinstance(army.get("command_group"), dict) else {}
        specialist_id = group.get("specialist")
        if feature_enabled(world, "command_group_effects") and specialist_id:
            character = world.get("characters", {}).get(specialist_id, {})
            spec_loyalty = float(character.get("loyalty", 50.0)) if isinstance(character, dict) else 50.0
            loyalty_delta += (spec_loyalty - float(army.get("loyalty", 0.0))) * SPECIALIST_LOYALTY_PULL

        # 疲劳高 → 机动降；疲劳随补给充足缓回。
        new_fatigue = clamp(float(army.get("fatigue", 0.0)) + fatigue_delta)
        mobility_delta = -0.05 * max(0.0, new_fatigue - 50.0)

        army["supply"] = new_supply
        army["morale"] = clamp(float(army.get("morale", 0.0)) + morale_delta)
        army["loyalty"] = clamp(float(army.get("loyalty", 0.0)) + loyalty_delta)
        army["fatigue"] = new_fatigue
        army["mobility"] = clamp(float(army.get("mobility", 0.0)) + mobility_delta)
        if mutinied and army.get("manpower", 0.0) > 1.0:
            army["status"] = "routed"

        army["last_logistics"] = {
            "supply_need": round(supply_need, 3),
            "local_forage": round(local_forage, 3),
            "supply_delta": round(supply_delta, 3),
            "morale_delta": round(morale_delta, 3),
            "loyalty_delta": round(loyalty_delta, 3),
            "fatigue_delta": round(fatigue_delta, 3),
            "mobility_delta": round(mobility_delta, 3),
            "arrears": round(arrears, 3),
            "mutinied": mutinied,
        }
