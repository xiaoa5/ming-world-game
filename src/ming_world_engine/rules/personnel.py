"""刀7 人事真值层：任职 seats + 任命/罢免/召回（确定性动作）。

人职分离的真值面：
- 官职注册表 = domain/offices.py（静态）。
- 任职关系 = world["seats"][office_id] = {person_id, since_month, via_libu}。
- 动作走 validator，错误返回字符串、不抛（army_actions 惯例）。
- via_libu 默认 False（玩家直任）。吏部推荐路径（Codex ②层）将来置 True
  ——①层不为绕过吏部定价（那是③共识层的活），只留字段。

刀7 是零生效 substrate：任命只改 seats/人物/commander_id/officials 经手人
（后者是既有机制——任命巡抚 ≈ 派官，走的是 assign_official 早就开的口），
不新增任何经济/军事公式。生效在刀8。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ming_world_engine.domain.offices import (
    INITIAL_SEAT_HOLDERS,
    OFFICE_ORDER,
    OFFICE_SPECS,
    REGION_TO_CIVIL_OFFICE,
    OfficeSpec,
)
from ming_world_engine.domain.regions import VALID_PROVINCES, canonical_region_id
from ming_world_engine.rules.anchors import ensure_minimal_event_anchors
from ming_world_engine.rules.region_control import (
    is_hostile_controlled_ming_region,
    is_ming_administerable,
)

_LOCAL_ROLE = {"local": "巡抚", "military": "守将"}

# PR-004：官员 = 眼 + 手。那省有"得力之臣"(loyalty≥LOYAL_EYES) → 观察更准(无延迟/无瞒报、详报流寇民困)
# + 施政加成；无得力之臣（怠慢→离心→loyalty 跌破）→ 那省变瞎(奏报滞后失实) + 政令大打折扣。
LOYAL_EYES = 40.0

# Balance Pass A 新阈值：
BUREAUCRACY_EYES = 0.35   # A7：bureaucracy ≥ 此值 → 该区有"吏"层（打折的眼+手）

# 刀8a：民政长官 competence → 省内政效力乘子。在任 = 0.75 + 0.5×competence(能臣办事猛、庸官浪费),
# 空缺/非 MVP 设官省 = None(回落既有"经手人"机制,不无端罚)。
GOVERNANCE_BASE_MULT = 0.75
GOVERNANCE_COMPETENCE_MULT = 0.5


def province_official(world: dict, province_name: str) -> tuple[str | None, float]:
    """返回该省最忠诚的弹压官 (名, loyalty)；无官则 (None, 0.0)。"""
    if not is_ming_administerable(world, province_name):
        return None, 0.0
    best_name, best_loyalty = None, -1.0
    for name, official in world["officials"].items():
        if official["province"] == province_name and official["loyalty"] > best_loyalty:
            best_name, best_loyalty = name, official["loyalty"]
    return (best_name, best_loyalty) if best_name is not None else (None, 0.0)


def capable_agent(world: dict, province_name: str) -> str:
    """该省替你办事/看事的经手人：忠诚文官'官' > 镇守太监'太监' > 常规胥吏'吏' > '无'。
    A7：'吏'层让 14 区不再非"官"即"瞎"——bureaucracy 够格(≥BUREAUCRACY_EYES)就有个打折的眼+手。"""
    if not is_ming_administerable(world, province_name):
        return "无"
    _, loyalty = province_official(world, province_name)
    if loyalty >= LOYAL_EYES:
        return "官"
    if world["provinces"][province_name].get("eunuch"):
        return "太监"
    if world["provinces"][province_name].get("bureaucracy", 0.0) >= BUREAUCRACY_EYES:
        return "吏"
    return "无"


def _official_key_for_character(world: dict, character_id: str, character: dict) -> str:
    for name, official in world.get("officials", {}).items():
        if official.get("character_id") == character_id:
            return name
    return str(character.get("name", character_id))


def find_character_id(world: dict, name_or_id: str) -> str:
    ensure_minimal_event_anchors(world)
    if name_or_id in world["characters"]:
        return name_or_id
    for character_id, character in world["characters"].items():
        if character.get("name") == name_or_id:
            return character_id
    raise ValueError(f"未知人物：{name_or_id}")


def _active_ming_character(world: dict, name_or_id: str) -> tuple[str, dict]:
    character_id = find_character_id(world, name_or_id)
    character = world["characters"][character_id]
    if character.get("faction") != "ming":
        raise ValueError(f"{character.get('name', name_or_id)}并非大明人物，不能调派。")
    if character.get("status") != "active":
        raise ValueError(f"{character.get('name', name_or_id)}当前状态为{character.get('status')}，不能调派。")
    return character_id, character


def assign_official(
    world: dict,
    character_name_or_id: str,
    province_name: str,
    role: str | None = None,
) -> str:
    province = canonical_region_id(province_name)
    if province not in VALID_PROVINCES:
        raise ValueError(f"未知省份：{province_name}")

    character_id, character = _active_ming_character(world, character_name_or_id)
    key = _official_key_for_character(world, character_id, character)
    existing = world.setdefault("officials", {}).get(key, {})
    # 刀7：人若在任（seat），先卸——派官改派不留假在任。existing 先取，弹压等 role 不丢。
    released = release_person_seat(world, character_id)
    world["officials"][key] = {
        "character_id": character_id,
        "province": province,
        "loyalty": float(character.get("loyalty", existing.get("loyalty", 50.0))),
        "role": role or existing.get("role", "经办"),
    }
    display_role = str(world["officials"][key].get("role") or "经办")
    character["office"] = f"{province}{display_role}官"
    character["office_type"] = "civil"
    character["location"] = province
    character["authority_scope"] = (province,)
    note = f"（卸{released}）" if released else ""
    return f"已调{character.get('name', key)}赴{province}经办地方事务{note}。"


REGISTERED_DUSHI_THEATER_OFFICES = {"辽东/关宁": "蓟辽督师"}


def theater_to_registered_dushi_office(theater: str) -> str | None:
    return REGISTERED_DUSHI_THEATER_OFFICES.get(theater)


def appoint_theater_commander(
    world: dict,
    character_name_or_id: str,
    theater_name: str,
) -> str:
    theater = canonical_region_id(theater_name)
    if theater not in VALID_PROVINCES:
        raise ValueError(f"未知战区：{theater_name}")

    office_id = theater_to_registered_dushi_office(theater)
    if office_id is None:
        return f"未注册督师辖区：{theater}。"

    character_id, character = _active_ming_character(world, character_name_or_id)
    incumbent = seat_holder(world, office_id)
    release_person_seat(world, character_id)  # 刀7：先卸现任 seat，不留假在任
    if incumbent is not None and incumbent != character_id:
        _vacate(world, office_id)
    spec = OFFICE_SPECS[office_id]
    office = office_id
    scope = tuple(spec.region_scope)
    if office_id == "蓟辽督师":
        _sync_jiliao_flags(world, character_id)
    set_seat(world, office_id, character_id)  # 督师命令与 任命 蓟辽督师 同一 seat 真值

    character["office"] = office
    character["office_type"] = "military"
    character["location"] = theater
    character["authority_scope"] = scope
    key = _official_key_for_character(world, character_id, character)
    world.setdefault("officials", {})[key] = {
        "character_id": character_id,
        "province": theater,
        "loyalty": float(character.get("loyalty", 50.0)),
        "role": "督师",
    }
    return f"已命{character.get('name', key)}督师{theater}，节制所辖战区。"


def restore_historical_dushi_seat(world: dict[str, Any]) -> None:
    """Reconcile older saves where Yuan's event recorded his post only on the character."""
    theater = "辽东/关宁"
    office_id = REGISTERED_DUSHI_THEATER_OFFICES[theater]
    person_id = "yuan_chonghuan"
    flags = world.get("flags", {})
    if (
        not flags.get("yuan_liaodong_appointment")
        or not flags.get("liaodong_commander_assigned")
        or seat_holder(world, office_id) is not None
        or seat_of_person(world, person_id) is not None
    ):
        return
    person = world.get("characters", {}).get(person_id, {})
    if (
        person.get("status") == "active"
        and person.get("faction") == "ming"
        and person.get("office") == office_id
        and person.get("location") == theater
    ):
        appoint_theater_commander(world, person_id, theater)


def governance_multiplier(world: dict[str, Any], region_id: str, domain: str = "administration") -> float | None:
    """该省民政长官 competence 缩放内政效力。None = 此省无设官/空缺 → 调用方用既有经手人机制。"""

    office_id = REGION_TO_CIVIL_OFFICE.get(region_id)
    if office_id is None:
        return None
    holder = seat_holder(world, office_id)
    if not holder:
        return None  # 空缺 → 回落 capable_agent(无得力之臣自然打折)
    competence = world.get("characters", {}).get(holder, {}).get("competence", {})
    value = float(competence.get(domain, 0.0)) if isinstance(competence, dict) else 0.0
    return round(GOVERNANCE_BASE_MULT + GOVERNANCE_COMPETENCE_MULT * max(0.0, min(1.0, value)), 4)


def ensure_personnel_state(world: dict[str, Any]) -> None:
    """Seed world["seats"]/world["personnel_log"]；不动人物与 officials（零变更开局）。"""

    seats = world.setdefault("seats", {})
    for office_id in OFFICE_ORDER:
        seats.setdefault(office_id, {
            "person_id": INITIAL_SEAT_HOLDERS[office_id],
            "since_month": 0,
            "via_libu": False,
        })
    world.setdefault("personnel_log", [])


def seat_holder(world: dict[str, Any], office_id: str) -> str | None:
    seat = world.get("seats", {}).get(office_id)
    if isinstance(seat, dict):
        person_id = seat.get("person_id")
        return str(person_id) if person_id else None
    return None


def seat_of_person(world: dict[str, Any], person_id: str) -> str | None:
    for office_id, seat in world.get("seats", {}).items():
        if isinstance(seat, dict) and seat.get("person_id") == person_id:
            return str(office_id)
    return None


def _find_character(world: dict[str, Any], name_or_id: str) -> tuple[str, dict] | None:
    characters = world.get("characters", {})
    if name_or_id in characters:
        return name_or_id, characters[name_or_id]
    for character_id, character in characters.items():
        if isinstance(character, dict) and character.get("name") == name_or_id:
            return character_id, character
    return None


PERSONNEL_ACTION_KINDS: dict[str, str] = {
    "appoint_office": "任命",
    "dismiss_office": "罢免",
    "recall_person": "召回",
}


@dataclass(frozen=True, slots=True)
class PersonnelIntentValidation:
    """Detached semantic validation for one formal personnel order.

    The result carries stable blocker codes and canonical identifiers.  Callers
    must never infer acceptance by parsing the legacy Chinese execution text.
    This function deliberately does not call ``ensure_personnel_state`` or
    ``find_character_id`` because both may normalize/mutate an incomplete
    world; formal Court validation is strictly read-only.
    """

    action_id: str
    kind: str | None
    accepted: bool
    office_id: str | None
    character_id: str | None
    character_name: str | None
    current_office: str | None
    transfer_from_office_id: str | None
    canonical_command: str | None
    estimated_cost: float
    blockers: tuple[str, ...]


def validate_personnel_intent(
    world: dict[str, Any],
    *,
    action_id: str,
    office_id: str | None = None,
    character_id: str | None = None,
) -> PersonnelIntentValidation:
    """Purely validate an appointment, dismissal, or recall intent.

    The conditions intentionally mirror the production ``appoint_office``,
    ``dismiss_office`` and ``recall_person`` rules.  Validation reads the
    current seats, characters, officials, and control state but never writes
    them, appends a rejection log, or advances any observer state.
    """

    clean_action_id = str(action_id or "").strip()
    clean_office_id = str(office_id or "").strip() or None
    clean_character_id = str(character_id or "").strip() or None
    kind = PERSONNEL_ACTION_KINDS.get(clean_action_id)
    blockers: list[str] = []
    resolved_character_id: str | None = clean_character_id
    character: dict[str, Any] | None = None
    current_office: str | None = None
    transfer_from: str | None = None

    def stable_character() -> tuple[str, dict[str, Any]] | None:
        characters = world.get("characters", {})
        if not isinstance(characters, dict) or clean_character_id not in characters:
            return None
        value = characters[clean_character_id]
        return (
            (clean_character_id, value)
            if isinstance(value, dict) and clean_character_id is not None
            else None
        )

    if kind is None:
        blockers.append("unknown_personnel_action")
    elif kind == "任命":
        if clean_office_id not in OFFICE_SPECS:
            blockers.append("unknown_office")
        if clean_character_id is None:
            blockers.append("character_required")
        else:
            found = stable_character()
            if found is None:
                blockers.append("unknown_character")
            else:
                resolved_character_id, character = found
                current_office = seat_of_person(world, resolved_character_id)
                if character.get("faction") != "ming":
                    blockers.append("non_ming_character")
                if character.get("status") != "active":
                    blockers.append("inactive_character")
                location = str(character.get("location", ""))
                if location and is_hostile_controlled_ming_region(world, location):
                    blockers.append("uncontrolled_location")
        if clean_office_id in OFFICE_SPECS:
            incumbent = seat_holder(world, clean_office_id)
            if incumbent is not None:
                blockers.append(
                    "already_holds_target"
                    if incumbent == resolved_character_id
                    else "office_occupied"
                )
        if (
            current_office is not None
            and clean_office_id in OFFICE_SPECS
            and current_office != clean_office_id
        ):
            transfer_from = current_office
    elif kind == "罢免":
        if clean_character_id is not None:
            blockers.append("unexpected_character")
        if clean_office_id not in OFFICE_SPECS:
            blockers.append("unknown_office")
        else:
            resolved_character_id = seat_holder(world, clean_office_id)
            if resolved_character_id is None:
                blockers.append("office_vacant")
            else:
                found = _find_character(world, resolved_character_id)
                if found is not None:
                    resolved_character_id, character = found
                current_office = clean_office_id
    elif kind == "召回":
        if clean_office_id is not None:
            blockers.append("unexpected_office")
        if clean_character_id is None:
            blockers.append("character_required")
        else:
            found = stable_character()
            if found is None:
                blockers.append("unknown_character")
            else:
                resolved_character_id, character = found
                current_office = seat_of_person(world, resolved_character_id)
                officials = world.get("officials", {})
                has_official_entry = isinstance(officials, dict) and any(
                    isinstance(row, dict)
                    and row.get("character_id") == resolved_character_id
                    for row in officials.values()
                )
                if current_office is None and not has_official_entry:
                    blockers.append("recall_not_required")

    character_name = (
        str(character.get("name", resolved_character_id)).strip()
        if character is not None and resolved_character_id is not None
        else None
    )
    canonical_command: str | None = None
    if not blockers and kind == "任命" and character_name and clean_office_id:
        canonical_command = f"任命 {character_name} {clean_office_id}"
    elif not blockers and kind == "罢免" and clean_office_id:
        canonical_command = f"罢免 {clean_office_id}"
    elif not blockers and kind == "召回" and character_name:
        canonical_command = f"召回 {character_name}"

    return PersonnelIntentValidation(
        action_id=clean_action_id,
        kind=kind,
        accepted=not blockers,
        office_id=clean_office_id,
        character_id=resolved_character_id,
        character_name=character_name,
        current_office=current_office,
        transfer_from_office_id=transfer_from,
        canonical_command=canonical_command,
        estimated_cost=0.0,
        blockers=tuple(blockers),
    )


def _log(
    world: dict[str, Any],
    action: str,
    office_id: str,
    person_id: str | None,
    via_libu: bool,
    *,
    ok: bool = True,
    errors: list[str] | None = None,
) -> None:
    world.setdefault("personnel_log", []).append({
        "month": int(world.get("month", 0)),
        "action": action,
        "office_id": office_id,
        "person_id": person_id,
        "via_libu": via_libu,
        "ok": bool(ok),
        "errors": list(errors or ()),
    })


def _reject(world: dict[str, Any], action: str, office_id: str, person_id: str | None, message: str) -> str:
    """被拒的任免也落账(ok=False),供 ②层避免重复推荐 + 审计;返回原拒绝文案不变。"""
    _log(world, action, office_id, person_id, False, ok=False, errors=[message])
    return message


def set_seat(
    world: dict[str, Any],
    office_id: str,
    person_id: str | None,
    via_libu: bool = False,
    *,
    log_person_id: str | None = None,
) -> None:
    """低层 seat 写入（含日志）。供 appoint/dismiss 与 ming_sketch 督师桥共用。"""

    ensure_personnel_state(world)
    world["seats"][office_id] = {
        "person_id": person_id,
        "since_month": int(world.get("month", 0)),
        "via_libu": via_libu,
    }
    _log(
        world,
        "任命" if person_id else "出缺",
        office_id,
        log_person_id if log_person_id is not None else person_id,
        via_libu,
    )


def _sync_army_commander(world: dict[str, Any], spec: OfficeSpec, person_id: str | None) -> None:
    if not spec.army_id:
        return
    army = world.get("armies", {}).get(spec.army_id)
    if isinstance(army, dict):
        army["commander_id"] = person_id


def _upsert_official_entry(world: dict[str, Any], spec: OfficeSpec, person_id: str, character: dict) -> None:
    """地方/武职任职 → 既有 officials 经手人库（与 派官 同一机制，非新效果面）。"""

    role = _LOCAL_ROLE.get(spec.kind)
    if role is None or not spec.region_scope:
        return
    key = str(character.get("name", person_id))
    province = spec.region_scope[0]
    existing = world.setdefault("officials", {}).get(key, {})
    world["officials"][key] = {
        "character_id": person_id,
        "province": province,
        "loyalty": float(character.get("loyalty", existing.get("loyalty", 50.0))),
        "role": existing.get("role", role),  # 保留弹压等既有 role，不覆盖
    }


def _remove_official_entry(world: dict[str, Any], person_id: str) -> None:
    officials = world.get("officials", {})
    for key in [k for k, v in officials.items() if isinstance(v, dict) and v.get("character_id") == person_id]:
        del officials[key]


def _apply_office_to_character(world: dict[str, Any], spec: OfficeSpec, character: dict) -> None:
    character["office"] = spec.id
    character["office_type"] = {"court": "court", "local": "civil", "military": "military"}[spec.kind]
    character["authority_scope"] = tuple(spec.region_scope)
    if spec.region_scope:
        character["location"] = spec.region_scope[0]
    else:
        character["location"] = world.get("capital", {}).get("ming", "北直隶/京师")


def _sync_jiliao_flags(world: dict[str, Any], person_id: str | None) -> None:
    """蓟辽督师任免 ↔ 既有辽东战区 flags（与 appoint_theater_commander 同语义）。"""

    flags = world.setdefault("flags", {})
    flags["liaodong_commander_assigned"] = person_id is not None
    flags["yuan_has_dongjiang_authority"] = person_id == "yuan_chonghuan"


def appoint_office(
    world: dict[str, Any],
    person_name_or_id: str,
    office_id: str,
    via_libu: bool = False,
) -> str:
    ensure_personnel_state(world)
    spec = OFFICE_SPECS.get(office_id)
    if spec is None:
        return _reject(world, "任命", office_id, None, f"未知官职：{office_id}（可任：{'/'.join(OFFICE_ORDER)}）")
    found = _find_character(world, person_name_or_id)
    if found is None:
        return _reject(world, "任命", office_id, None, f"未知人物：{person_name_or_id}")
    person_id, character = found
    name = str(character.get("name", person_id))
    if character.get("faction") != "ming":
        return _reject(world, "任命", office_id, person_id, f"{name}并非大明人物，不能任官。")
    if character.get("status") != "active":
        return _reject(world, "任命", office_id, person_id, f"{name}当前状态为{character.get('status')}，不能任官。")
    location = str(character.get("location", ""))
    if location and is_hostile_controlled_ming_region(world, location):
        return _reject(world, "任命", office_id, person_id, f"{name}身在{location}（已失控），召之不至，不能任官。")

    current = seat_holder(world, office_id)
    if current == person_id:
        return f"{name}已在{office_id}任上。"  # 幂等空操作,非拒绝,不落账
    if current is not None:
        incumbent = world.get("characters", {}).get(current, {})
        return _reject(world, "任命", office_id, person_id, f"{office_id}已由{incumbent.get('name', current)}担任，请先罢免。")

    # 一人一职：已有他职则自动去职（调任语义）。
    note = ""
    previous_office = seat_of_person(world, person_id)
    if previous_office:
        _vacate(world, previous_office, via_libu)
        note = f"（卸{previous_office}）"

    set_seat(world, office_id, person_id, via_libu)
    _apply_office_to_character(world, spec, character)
    _sync_army_commander(world, spec, person_id)
    _upsert_official_entry(world, spec, person_id, character)
    if office_id == "蓟辽督师":
        _sync_jiliao_flags(world, person_id)
    return f"已任命{name}为{office_id}{note}。"


def _vacate(world: dict[str, Any], office_id: str, via_libu: bool = False) -> str | None:
    """清空一个职位（含人物/军队/officials 反向同步）。返回去职者 person_id。"""

    spec = OFFICE_SPECS[office_id]
    person_id = seat_holder(world, office_id)
    if person_id is None:
        return None
    set_seat(world, office_id, None, via_libu, log_person_id=person_id)
    _sync_army_commander(world, spec, None)
    character = world.get("characters", {}).get(person_id)
    if isinstance(character, dict):
        character["office"] = "赋闲"
        character["office_type"] = ""
        character["authority_scope"] = ()
        character["location"] = world.get("capital", {}).get("ming", "北直隶/京师")
        _remove_official_entry(world, person_id)
    if office_id == "蓟辽督师":
        _sync_jiliao_flags(world, None)
    return person_id


def release_person_seat(world: dict[str, Any], person_id: str) -> str | None:
    """卸去某人现任 seat（若有），返回所卸官职。供 派官/督师 旧路径保持 seat 真值一致。"""

    ensure_personnel_state(world)
    office_id = seat_of_person(world, person_id)
    if office_id:
        _vacate(world, office_id)
    return office_id


def dismiss_office(world: dict[str, Any], office_id: str) -> str:
    ensure_personnel_state(world)
    if office_id not in OFFICE_SPECS:
        return _reject(world, "罢免", office_id, None, f"未知官职：{office_id}（可任：{'/'.join(OFFICE_ORDER)}）")
    person_id = _vacate(world, office_id)
    if person_id is None:
        return f"{office_id}本就空缺。"  # 幂等空操作,非拒绝
    name = world.get("characters", {}).get(person_id, {}).get("name", person_id)
    return f"已罢免{name}，{office_id}出缺。"


def recall_person(world: dict[str, Any], person_name_or_id: str) -> str:
    ensure_personnel_state(world)
    found = _find_character(world, person_name_or_id)
    if found is None:
        return _reject(world, "召回", "", None, f"未知人物：{person_name_or_id}")
    person_id, character = found
    name = str(character.get("name", person_id))
    office_id = seat_of_person(world, person_id)
    if office_id:
        _vacate(world, office_id)
        return f"已召回{name}（卸{office_id}），回京待用。"
    # 无 seat 但有 派官 留下的经手人条目 → 一并撤回（同一召回语义）。
    officials = world.get("officials", {})
    had_entry = any(
        isinstance(v, dict) and v.get("character_id") == person_id for v in officials.values()
    )
    if had_entry:
        _remove_official_entry(world, person_id)
        character["location"] = world.get("capital", {}).get("ming", "北直隶/京师")
        character["authority_scope"] = ()
        _log(world, "召回", "", person_id, False)
        return f"已召回{name}，回京待用。"
    return f"{name}并无在外任职，无须召回。"


def seat_rows(world: dict[str, Any]) -> list[dict[str, Any]]:
    """官职/任职一览（debug_snapshot/UI 用，纯读）。"""

    ensure_personnel_state(world)
    characters = world.get("characters", {})
    rows: list[dict[str, Any]] = []
    for office_id in OFFICE_ORDER:
        spec = OFFICE_SPECS[office_id]
        seat = world["seats"][office_id]
        person_id = seat.get("person_id")
        character = characters.get(person_id, {}) if person_id else {}
        rows.append({
            "office_id": office_id,
            "kind": spec.kind,
            "scope": list(spec.region_scope),
            "army_id": spec.army_id or "",
            "person_id": person_id or "",
            "holder_name": character.get("name", "") if person_id else "",
            "loyalty": float(character.get("loyalty", 0.0)) if person_id else None,
            "competence": dict(character.get("competence", {})) if person_id else {},
            "since_month": int(seat.get("since_month", 0)),
            "via_libu": bool(seat.get("via_libu", False)),
        })
    return rows


__all__ = [
    "BUREAUCRACY_EYES",
    "GOVERNANCE_BASE_MULT",
    "GOVERNANCE_COMPETENCE_MULT",
    "LOYAL_EYES",
    "PERSONNEL_ACTION_KINDS",
    "PersonnelIntentValidation",
    "REGISTERED_DUSHI_THEATER_OFFICES",
    "_active_ming_character",
    "_official_key_for_character",
    "appoint_theater_commander",
    "appoint_office",
    "assign_official",
    "capable_agent",
    "dismiss_office",
    "ensure_personnel_state",
    "find_character_id",
    "governance_multiplier",
    "province_official",
    "recall_person",
    "release_person_seat",
    "seat_holder",
    "seat_of_person",
    "seat_rows",
    "set_seat",
    "theater_to_registered_dushi_office",
    "validate_personnel_intent",
]
