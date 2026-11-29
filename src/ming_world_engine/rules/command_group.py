"""刀8b 军队指挥组:一军最多 5 个武将 slot,人员配置影响军务派生率。

slot:commander / deputy / staff / logistics / specialist。
- **commander** 由武职 seat 驱动(任命 关宁主将 → army.commander_id,刀7);其 ability 已进
  battle(battles._commander_ability),competence 在此另加 logistics-tick 增益。
- **其余 4 slot** 由 `派将 <军> <人> <职位>` 填(本模块),`卸将 <军> <职位>` 卸。

v1 只 commander+logistics 生效,且**只走派生率**(训练/补给/军心/疲劳/整溃),**不碰 battle 乘子链**。

M1(R7 depth plan)补 deputy/staff/specialist 三个此前挂而不接的 slot:
- **deputy(副将)**:battle_command_bonus 里补位——主将出缺时 deputy 顶(打折覆盖),否则锦上添花。
- **staff(参谋)**:rout_resistance 抬高有效溃散门槛(battles.effective_rout_threshold),
  参谋越强、这支军越扛得住军心探底、不那么容易整支溃散。
- **specialist(监军)**:忠诚锚——army.loyalty 每月向监军本人 loyalty 收敛
  (见 army_logistics.run_army_logistics),监军忠则军忠、监军首鼠则军心跟着摇。

人岗匹配从 competence 维度涌现:良将(military)操练/稳军心/battle 加成强,良吏(logistics)就食/缓疲强,
参谋(military)扛溃散强。乘法独立,与军校"协同"skill 并存。
"""

from __future__ import annotations

from typing import Any

from ming_world_engine.config import feature_enabled
from ming_world_engine.domain.armies import canonical_army_reference
from ming_world_engine.rules.region_control import is_hostile_controlled_ming_region

COMMAND_SLOTS: tuple[str, ...] = ("commander", "deputy", "staff", "logistics", "specialist")
ASSIGNABLE_SLOTS: tuple[str, ...] = ("deputy", "staff", "logistics", "specialist")  # commander 走武职 seat
_SLOT_ALIASES = {
    "副将": "deputy", "deputy": "deputy",
    "参谋": "staff", "谋主": "staff", "staff": "staff",
    "后勤": "logistics", "军需": "logistics", "logistics": "logistics",
    "监军": "specialist", "专长": "specialist", "specialist": "specialist",
}
_MING_SIDE_IDS = {"ming", "guanning", "dongjiang_command"}

# ── 派生率增益糙值(待 sweep) ────────────────────────────────
COMMAND_DRILL_BASE = 3.0       # 良将每月基础操练(×commander military)
SUPPLY_FROM_LOG = 0.4          # 良吏就食/补给效率(local_forage ×(1+log×此))
COMMAND_MORALE_SUPPORT = 1.5   # 良将每月稳军心(×commander military)
COMMAND_FATIGUE_RELIEF = 2.0   # 良吏每月缓疲劳(×logistics)
RALLY_FROM_CMD = 0.5           # 良将整溃军快(rally gain ×(1+military×此))

# ── M1: battle 乘子链 + 溃散门槛 + 忠诚锚 糙值(待 sweep;标定见 M1 commit) ──
BATTLE_CMD_FROM_MIL = 0.15      # 主将 military → battle_command_bonus 系数
BATTLE_CMD_FROM_DEPUTY = 0.05   # 副将 military → 额外锦上添花系数(即便主将在位)
DEPUTY_COVER = 0.7              # 主将出缺时,副将顶替的折扣(副将×此 vs 主将)
ROUT_RESIST_FROM_STAFF = 5.0    # 参谋 military → 拉低有效溃散门槛的军心点数
SPECIALIST_LOYALTY_PULL = 0.05  # 监军在位 → army.loyalty 每月向监军 loyalty 收敛的比例

# ── M2: 军官历练(战斗经验 → military competence 成长) ──────────────────
BATTLE_EXPERIENCE_GAIN = 0.01        # 每仗(赢/输皆算)military competence 增量
BATTLE_EXPERIENCE_CAP_BONUS = 0.2    # 封顶 = 首次记录时的 base + 此值
DEFEAT_LOYALTY_PENALTY = 1.0         # 败仗额外扣忠诚(怨望)


def _competence(world: dict[str, Any], person_id: str | None, dim: str) -> float:
    if not person_id:
        return 0.0
    character = world.get("characters", {}).get(person_id, {})
    comp = character.get("competence", {}) if isinstance(character, dict) else {}
    value = float(comp.get(dim, 0.0)) if isinstance(comp, dict) else 0.0
    return max(0.0, min(1.0, value))


def command_modifiers(world: dict[str, Any], army: dict[str, Any]) -> dict[str, float]:
    """指挥组 → 军务派生率乘子/增量。commander=army.commander_id,logistics=command_group['logistics']。"""
    if not feature_enabled(world, "command_group_effects"):
        return {
            "train_drill": 0.0,
            "supply_mult": 1.0,
            "morale_support": 0.0,
            "fatigue_relief": 0.0,
            "rally_mult": 1.0,
        }
    cmd_mil = _competence(world, army.get("commander_id"), "military")
    group = army.get("command_group", {}) if isinstance(army.get("command_group"), dict) else {}
    log = _competence(world, group.get("logistics"), "logistics")
    return {
        "train_drill": COMMAND_DRILL_BASE * cmd_mil,
        "supply_mult": 1.0 + SUPPLY_FROM_LOG * log,
        "morale_support": COMMAND_MORALE_SUPPORT * cmd_mil,
        "fatigue_relief": COMMAND_FATIGUE_RELIEF * log,
        "rally_mult": 1.0 + RALLY_FROM_CMD * cmd_mil,
    }


def battle_command_bonus(world: dict[str, Any], army: dict[str, Any]) -> float:
    """指挥组(主将/副将)→ battle 乘子链加成(乘在 _commander_ability 系数之上,不取代它)。

    主将出缺时副将顶替(打折),主将在位时副将仍额外锦上添花——鼓励满编而非只堆主将。
    """
    if not feature_enabled(world, "command_group_effects"):
        return 0.0
    group = army.get("command_group", {}) if isinstance(army.get("command_group"), dict) else {}
    commander_mil = _competence(world, army.get("commander_id"), "military")
    deputy_mil = _competence(world, group.get("deputy"), "military")
    cmd_mil = max(commander_mil, deputy_mil * DEPUTY_COVER)
    return BATTLE_CMD_FROM_MIL * cmd_mil + BATTLE_CMD_FROM_DEPUTY * deputy_mil


def rout_resistance(world: dict[str, Any], army: dict[str, Any]) -> float:
    """参谋(staff)military → 拉低有效溃散门槛的军心点数(见 battles.effective_rout_threshold)。"""
    if not feature_enabled(world, "command_group_effects"):
        return 0.0
    group = army.get("command_group", {}) if isinstance(army.get("command_group"), dict) else {}
    staff_mil = _competence(world, group.get("staff"), "military")
    return ROUT_RESIST_FROM_STAFF * staff_mil


def record_battle_experience(world: dict[str, Any], army: dict[str, Any], won: bool) -> None:
    """M2:主将+副将+参谋三人打过一仗就长 military competence(封顶=首次记录时的
    base+0.2),赢输皆算(败仗也是历练);败仗额外扣忠诚(怨望)。无主将的军(流寇/乡勇等)整支 no-op。

    `derive_competence` 只在人物**缺** competence 键时才补算(见 rules/anchors.py)——这里写
    进去的值会持久生效、不会被后续重算覆盖。
    """
    if not feature_enabled(world, "officer_battle_experience"):
        return
    commander_id = army.get("commander_id")
    if not commander_id:
        return
    group = army.get("command_group", {}) if isinstance(army.get("command_group"), dict) else {}
    participant_ids = [commander_id, group.get("deputy"), group.get("staff")]
    characters = world.get("characters", {})
    for person_id in participant_ids:
        if not person_id:
            continue
        character = characters.get(person_id)
        if not isinstance(character, dict):
            continue
        character["battle_count"] = int(character.get("battle_count", 0)) + 1
        if won:
            character["victory_count"] = int(character.get("victory_count", 0)) + 1
        else:
            character["loyalty"] = max(0.0, float(character.get("loyalty", 50.0)) - DEFEAT_LOYALTY_PENALTY)
        comp = character.setdefault("competence", {})
        mil = float(comp.get("military", 0.0))
        if "competence_military_base" not in character:
            character["competence_military_base"] = mil
        cap = float(character["competence_military_base"]) + BATTLE_EXPERIENCE_CAP_BONUS
        comp["military"] = min(cap, mil + BATTLE_EXPERIENCE_GAIN)


def _resolve_army(world: dict[str, Any], army_ref: str) -> tuple[str, dict] | None:
    armies = world.get("armies", {})
    ref = canonical_army_reference(str(army_ref).strip())  # 接受军队别名(同进军/攻击)
    if ref in armies and isinstance(armies[ref], dict):
        return ref, armies[ref]
    for army_id, army in armies.items():
        if isinstance(army, dict) and army.get("name") == ref:
            return army_id, army
    return None


def _resolve_person(world: dict[str, Any], person_ref: str) -> tuple[str, dict] | None:
    characters = world.get("characters", {})
    ref = str(person_ref).strip()
    if ref in characters and isinstance(characters[ref], dict):
        return ref, characters[ref]
    for pid, character in characters.items():
        if isinstance(character, dict) and character.get("name") == ref:
            return pid, character
    return None


def _army_court_commandable(army: dict[str, Any]) -> bool:
    return str(army.get("power_id", "")) in _MING_SIDE_IDS


def _detach_person_everywhere(world: dict[str, Any], person_id: str) -> None:
    """一人一岗:把某人从所有军的 command_group 里摘掉(派将=移防语义)。"""
    for army in world.get("armies", {}).values():
        if not isinstance(army, dict):
            continue
        group = army.get("command_group")
        if isinstance(group, dict):
            for role in [r for r, pid in group.items() if pid == person_id]:
                del group[role]


def assign_army_officer(world: dict[str, Any], army_ref: str, person_ref: str, role_ref: str) -> str:
    """派将 <军> <人> <职位>:把武将配进指挥组 slot。validator 错误返回字符串、不抛。"""
    role = _SLOT_ALIASES.get(str(role_ref).strip())
    if role is None or role not in ASSIGNABLE_SLOTS:
        return f"未知职位:{role_ref}(可派:副将/参谋/后勤/监军;主将走武职任命)"
    found_army = _resolve_army(world, army_ref)
    if found_army is None:
        return f"未知军队:{army_ref}"
    army_id, army = found_army
    if not _army_court_commandable(army):
        return f"{army.get('name', army_id)}非朝廷可命令之军,不能派将。"
    found_person = _resolve_person(world, person_ref)
    if found_person is None:
        return f"未知人物:{person_ref}"
    person_id, character = found_person
    name = str(character.get("name", person_id))
    if character.get("faction") != "ming":
        return f"{name}并非大明人物,不能派将。"
    if character.get("status") != "active":
        return f"{name}当前状态为{character.get('status')},不能派将。"
    location = str(character.get("location", ""))
    if location and is_hostile_controlled_ming_region(world, location):
        return f"{name}身在{location}(已失控),召之不至,不能派将。"
    if army.get("commander_id") == person_id:
        return f"{name}已是{army.get('name', army_id)}主将,不必再派。"

    _detach_person_everywhere(world, person_id)  # 一人一岗:先从他处卸
    group = army.setdefault("command_group", {})
    group[role] = person_id
    return f"已派{name}入{army.get('name', army_id)}任{role_ref}。"


def remove_army_officer(world: dict[str, Any], army_ref: str, role_ref: str) -> str:
    """卸将 <军> <职位>:卸去指挥组 slot。"""
    role = _SLOT_ALIASES.get(str(role_ref).strip())
    if role is None or role not in ASSIGNABLE_SLOTS:
        return f"未知职位:{role_ref}(可卸:副将/参谋/后勤/监军)"
    found_army = _resolve_army(world, army_ref)
    if found_army is None:
        return f"未知军队:{army_ref}"
    army_id, army = found_army
    group = army.get("command_group", {})
    if not isinstance(group, dict) or role not in group:
        return f"{army.get('name', army_id)}{role_ref}本就空缺。"
    pid = group.pop(role)
    name = world.get("characters", {}).get(pid, {}).get("name", pid)
    return f"已卸{army.get('name', army_id)}{role_ref}({name})。"
