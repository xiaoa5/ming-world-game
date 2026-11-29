"""Pure-read official knowledge projections for the Court V2 contract.

The functions in this module deliberately do not call observer refreshers or
state-seeding helpers.  They derive small, public-safe fact cards from existing
canonical logs and current army/control state, leaving the world and Player
session completely untouched.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
import math
from typing import Any, Literal

from ming_world_engine.domain.offices import OFFICE_SPECS


FactImportance = Literal["major", "normal"]
FactChannel = Literal[
    "direct_experience",
    "office_dispatch",
    "court_bulletin",
    "local_report",
]
FactConfidence = Literal["exact", "reported", "stale"]

_BULLETIN_OFFICES = frozenset({"内阁首辅", "兵部尚书", "司礼监掌印"})
_NEUTRAL_STATUSES = frozenset({"destroyed", "offstage"})
_OUTCOME_LABELS = {
    "attacker_win": "进攻方取胜",
    "defender_hold": "守方守住",
    "bloody_stalemate": "鏖战未决",
    "attrition": "交战消耗",
}
_VIEW_MODES = frozenset({"player_truth", "player_fog"})


@dataclass(frozen=True, slots=True)
class CourtFactV1:
    """One deterministic, JSON-safe fact card exposed to an official."""

    fact_id: str
    month: int
    kind: str
    title: str
    summary: str
    importance: FactImportance
    channel: FactChannel
    confidence: FactConfidence
    region_id: str | None
    army_ids: tuple[str, ...]
    character_ids: tuple[str, ...]
    source_refs: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "fact_id": self.fact_id,
            "month": self.month,
            "kind": self.kind,
            "title": self.title,
            "summary": self.summary,
            "importance": self.importance,
            "channel": self.channel,
            "confidence": self.confidence,
            "region_id": self.region_id,
            "army_ids": list(self.army_ids),
            "character_ids": list(self.character_ids),
            "source_refs": list(self.source_refs),
        }


def _mapping(value: object) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _rows(value: object) -> list[Mapping[str, Any]]:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes, bytearray)):
        return []
    return [row for row in value if isinstance(row, Mapping)]


def _text(value: object) -> str:
    return str(value or "").strip()


def _number(value: object) -> float:
    try:
        number = float(value or 0.0)
    except (TypeError, ValueError):
        return 0.0
    return round(number, 3) if math.isfinite(number) else 0.0


def _view_mode(value: str) -> str:
    clean = _text(value)
    if clean not in _VIEW_MODES:
        raise ValueError(f"unknown view_mode: {value!r}")
    return clean


def _band(value: object, *, low: float, high: float) -> str:
    number = _number(value)
    if number < low:
        return "low"
    if number >= high:
        return "high"
    return "medium"


def _loss_phrase(value: object, *, view_mode: str) -> str:
    if view_mode == "player_truth":
        return str(_number(value))
    return {
        "low": "轻微",
        "medium": "明显",
        "high": "严重",
    }[_band(value, low=1.0, high=8.0)]


def _camp_for(world: Mapping[str, Any], power_id: object) -> str:
    power = _mapping(_mapping(world.get("powers")).get(_text(power_id)))
    return _text(power.get("camp_id"))


def _ming_camp(world: Mapping[str, Any]) -> str:
    return _camp_for(world, "ming") or "ming_camp"


def _power_name(world: Mapping[str, Any], power_id: object) -> str:
    clean_id = _text(power_id)
    power = _mapping(_mapping(world.get("powers")).get(clean_id))
    return _text(power.get("name")) or clean_id or "未知势力"


def _army_name(world: Mapping[str, Any], army_id: object) -> str:
    clean_id = _text(army_id)
    army = _mapping(_mapping(world.get("armies")).get(clean_id))
    return _text(army.get("name")) or clean_id or "未知军队"


def _seat(world: Mapping[str, Any], office_id: str) -> Mapping[str, Any]:
    return _mapping(_mapping(world.get("seats")).get(office_id))


def _holder_id(world: Mapping[str, Any], office_id: str) -> str:
    return _text(_seat(world, office_id).get("person_id"))


def _battle_army_ids(battle: Mapping[str, Any]) -> tuple[str, ...]:
    values = [_text(battle.get("attacker_id")), _text(battle.get("defender_id"))]
    supports = battle.get("attacker_support_ids")
    if isinstance(supports, Sequence) and not isinstance(supports, (str, bytes, bytearray)):
        values.extend(_text(value) for value in supports)
    return tuple(dict.fromkeys(value for value in values if value))


def _battle_ref(battle: Mapping[str, Any], index: int) -> str:
    battle_id = _text(battle.get("battle_id"))
    return f"battle_log:{battle_id}" if battle_id else f"battle_log:index-{index}"


def _control_ref(index: int) -> str:
    return f"control_log:index-{index}"


def _current_holder(world: Mapping[str, Any], office_id: str) -> tuple[str, int] | None:
    seat = _seat(world, office_id)
    holder_id = _text(seat.get("person_id"))
    if not holder_id:
        return None
    try:
        since_month = int(seat.get("since_month", 0) or 0)
    except (TypeError, ValueError):
        since_month = 0
    return holder_id, since_month


def _battle_channel(
    world: Mapping[str, Any],
    office_id: str,
    battle: Mapping[str, Any],
    *,
    holder_since: int,
) -> FactChannel | None:
    spec = OFFICE_SPECS[office_id]
    region_id = _text(battle.get("region_id"))
    participants = _battle_army_ids(battle)
    month = int(battle.get("month", 0) or 0)
    if spec.army_id and spec.army_id in participants and month >= holder_since:
        return "direct_experience"
    if spec.kind == "military" and (
        (spec.army_id and spec.army_id in participants) or region_id in spec.region_scope
    ):
        return "office_dispatch"
    if spec.kind == "local" and region_id in spec.region_scope:
        return "local_report"
    if office_id == "兵部尚书":
        return "office_dispatch"
    return None


def _battle_fact(
    world: Mapping[str, Any],
    office_id: str,
    battle: Mapping[str, Any],
    index: int,
    *,
    holder_id: str,
    holder_since: int,
    view_mode: str,
) -> CourtFactV1 | None:
    channel = _battle_channel(
        world,
        office_id,
        battle,
        holder_since=holder_since,
    )
    if channel is None:
        return None
    attacker_id = _text(battle.get("attacker_id"))
    defender_id = _text(battle.get("defender_id"))
    region_id = _text(battle.get("region_id"))
    outcome = _text(battle.get("outcome"))
    battle_id = _text(battle.get("battle_id")) or f"index-{index}"
    attacker_name = _army_name(world, attacker_id)
    defender_name = _army_name(world, defender_id)
    outcome_label = _OUTCOME_LABELS.get(outcome, outcome or "战果未详")
    summary = (
        f"{attacker_name}与{defender_name}在{region_id or '未记名地区'}交战，"
        f"战果为{outcome_label}；进攻方损失{_loss_phrase(battle.get('attacker_losses'), view_mode=view_mode)}，"
        f"守方损失{_loss_phrase(battle.get('defender_losses'), view_mode=view_mode)}。"
    )
    return CourtFactV1(
        fact_id=f"battle:{battle_id}",
        month=int(battle.get("month", 0) or 0),
        kind="battle_result",
        title=f"{region_id or '前线'}战报",
        summary=summary,
        importance="normal",
        channel=channel,
        confidence="exact" if channel == "direct_experience" else "reported",
        region_id=region_id or None,
        army_ids=_battle_army_ids(battle),
        character_ids=(holder_id,),
        source_refs=(_battle_ref(battle, index),),
    )


def _control_channel(
    world: Mapping[str, Any],
    office_id: str,
    control: Mapping[str, Any],
) -> FactChannel | None:
    spec = OFFICE_SPECS[office_id]
    region_id = _text(control.get("region_id"))
    if spec.kind == "military" and region_id in spec.region_scope:
        return "office_dispatch"
    if spec.kind == "local" and region_id in spec.region_scope:
        return "local_report"
    if office_id == "兵部尚书":
        return "office_dispatch"
    return None


def _control_fact(
    world: Mapping[str, Any],
    office_id: str,
    control: Mapping[str, Any],
    index: int,
    *,
    holder_id: str,
) -> CourtFactV1 | None:
    if _text(control.get("type")) != "controller_change":
        return None
    channel = _control_channel(world, office_id, control)
    if channel is None:
        return None
    region_id = _text(control.get("region_id"))
    old_controller = _text(control.get("from_controller"))
    new_controller = _text(control.get("to_controller"))
    return CourtFactV1(
        fact_id=f"control:{index}:{region_id}",
        month=int(control.get("month", 0) or 0),
        kind="region_control_changed",
        title=f"{region_id}控制权变更",
        summary=(
            f"据控制簿，{region_id}已由{_power_name(world, old_controller)}"
            f"转由{_power_name(world, new_controller)}控制。"
        ),
        importance="normal",
        channel=channel,
        confidence="reported",
        region_id=region_id or None,
        army_ids=(),
        character_ids=(holder_id,),
        source_refs=(_control_ref(index),),
    )


def _latest_battle_with_army(
    world: Mapping[str, Any], army_id: str
) -> tuple[int, Mapping[str, Any]] | None:
    candidates = [
        (index, battle)
        for index, battle in enumerate(_rows(world.get("battle_log")))
        if army_id in _battle_army_ids(battle)
    ]
    if not candidates:
        return None
    return max(
        candidates,
        key=lambda item: (int(item[1].get("month", 0) or 0), item[0]),
    )


def _is_enemy_main(world: Mapping[str, Any], army_id: str, army: Mapping[str, Any]) -> bool:
    if _camp_for(world, army.get("power_id")) == _ming_camp(world):
        return False
    tags = army.get("tags")
    clean_tags = (
        {_text(tag) for tag in tags}
        if isinstance(tags, Sequence) and not isinstance(tags, (str, bytes, bytearray))
        else set()
    )
    return army_id.endswith("_main") or "主力" in _text(army.get("name")) or "main" in clean_tags


def _major_channel_for_battle(
    world: Mapping[str, Any],
    office_id: str,
    battle: Mapping[str, Any],
    *,
    holder_since: int,
) -> FactChannel | None:
    if office_id in _BULLETIN_OFFICES:
        return "court_bulletin"
    return _battle_channel(
        world,
        office_id,
        battle,
        holder_since=holder_since,
    )


def _enemy_main_facts(
    world: Mapping[str, Any],
    office_id: str,
    *,
    holder_id: str,
    holder_since: int,
) -> list[CourtFactV1]:
    facts: list[CourtFactV1] = []
    for army_id, value in sorted(_mapping(world.get("armies")).items(), key=lambda item: _text(item[0])):
        army = _mapping(value)
        clean_army_id = _text(army_id)
        status = _text(army.get("status"))
        if status not in _NEUTRAL_STATUSES or not _is_enemy_main(world, clean_army_id, army):
            continue
        latest = _latest_battle_with_army(world, clean_army_id)
        if latest is None:
            continue
        battle_index, battle = latest
        channel = _major_channel_for_battle(
            world,
            office_id,
            battle,
            holder_since=holder_since,
        )
        if channel is None:
            continue
        wording = "已覆灭" if status == "destroyed" else "已退出战场"
        region_id = _text(battle.get("region_id"))
        army_name = _army_name(world, clean_army_id)
        battle_id = _text(battle.get("battle_id")) or f"index-{battle_index}"
        facts.append(
            CourtFactV1(
                fact_id=f"enemy-main-neutralized:{clean_army_id}:{battle_id}",
                month=int(battle.get("month", 0) or 0),
                kind="enemy_main_neutralized",
                title=f"{army_name}{wording}",
                summary=(
                    f"{army_name}现{wording}；最近有据可查的相关战斗发生于{region_id}。"
                    "此事实只支持其主力已被中和，不据此声称由任何个人亲手歼灭。"
                ),
                importance="major",
                channel=channel,
                confidence="exact" if channel == "direct_experience" else "reported",
                region_id=region_id or None,
                army_ids=_battle_army_ids(battle),
                character_ids=(holder_id,),
                source_refs=(
                    _battle_ref(battle, battle_index),
                    f"armies:{clean_army_id}:status",
                ),
            )
        )
    return facts


def _enemy_powers(world: Mapping[str, Any]) -> list[tuple[str, Mapping[str, Any]]]:
    ming_camp = _ming_camp(world)
    values: list[tuple[str, Mapping[str, Any]]] = []
    for power_id, value in _mapping(world.get("powers")).items():
        power = _mapping(value)
        clean_id = _text(power_id)
        if _text(power.get("kind")) != "external_state":
            continue
        if _camp_for(world, clean_id) == ming_camp:
            continue
        values.append((clean_id, power))
    return sorted(values, key=lambda item: item[0])


def _homeland_regions(world: Mapping[str, Any], power_id: str, power: Mapping[str, Any]) -> tuple[str, ...]:
    rights = power.get("tax_rights")
    if isinstance(rights, Sequence) and not isinstance(rights, (str, bytes, bytearray)):
        regions = tuple(dict.fromkeys(_text(value) for value in rights if _text(value)))
        if regions:
            return regions
    return tuple(
        sorted(
            region_id
            for region_id, value in _mapping(world.get("regions")).items()
            if _text(_mapping(value).get("owner_id")) == power_id
        )
    )


def _captured_control_sources(
    world: Mapping[str, Any], captured_regions: Sequence[str]
) -> tuple[int, tuple[str, ...]]:
    region_set = set(captured_regions)
    matches = [
        (index, row)
        for index, row in enumerate(_rows(world.get("control_log")))
        if _text(row.get("type")) == "controller_change"
        and _text(row.get("region_id")) in region_set
        and _camp_for(world, row.get("to_controller")) == _ming_camp(world)
    ]
    if not matches:
        return int(world.get("month", 0) or 0), tuple(
            f"regions:{region_id}:controller" for region_id in captured_regions
        )
    latest_month = max(int(row.get("month", 0) or 0) for _, row in matches)
    refs = tuple(_control_ref(index) for index, _ in matches[-8:])
    return latest_month, refs


def _military_office_involved_in_regions(
    world: Mapping[str, Any], office_id: str, region_ids: set[str]
) -> bool:
    spec = OFFICE_SPECS[office_id]
    if spec.kind != "military" or not spec.army_id:
        return False
    army = _mapping(_mapping(world.get("armies")).get(spec.army_id))
    if _text(army.get("location")) in region_ids:
        return True
    return any(
        _text(battle.get("region_id")) in region_ids
        and spec.army_id in _battle_army_ids(battle)
        for battle in _rows(world.get("battle_log"))
    )


def _major_region_channel(
    world: Mapping[str, Any], office_id: str, region_ids: set[str]
) -> FactChannel | None:
    spec = OFFICE_SPECS[office_id]
    if office_id in _BULLETIN_OFFICES:
        return "court_bulletin"
    if _military_office_involved_in_regions(world, office_id, region_ids):
        return "office_dispatch"
    if spec.kind == "local" and region_ids.intersection(spec.region_scope):
        return "local_report"
    return None


def _enemy_homeland_facts(
    world: Mapping[str, Any],
    office_id: str,
    *,
    holder_id: str,
) -> list[CourtFactV1]:
    facts: list[CourtFactV1] = []
    ming_camp = _ming_camp(world)
    regions = _mapping(world.get("regions"))
    capitals = _mapping(world.get("capital"))
    for power_id, power in _enemy_powers(world):
        homeland = _homeland_regions(world, power_id, power)
        captured = tuple(
            region_id
            for region_id in homeland
            if _camp_for(world, _mapping(regions.get(region_id)).get("controller_id")) == ming_camp
        )
        if not captured:
            continue
        channel = _major_region_channel(world, office_id, set(captured))
        if channel is None:
            continue
        month, refs = _captured_control_sources(world, captured)
        power_name = _power_name(world, power_id)
        region_text = "、".join(captured)
        facts.append(
            CourtFactV1(
                fact_id=f"enemy-homeland-captured:{power_id}",
                month=month,
                kind="enemy_homeland_captured",
                title=f"{power_name}本土失陷",
                summary=f"据控制簿，{power_name}本土的{region_text}现由大明阵营控制。",
                importance="major",
                channel=channel,
                confidence="reported",
                region_id=captured[0] if len(captured) == 1 else None,
                army_ids=(),
                character_ids=(holder_id,),
                source_refs=refs,
            )
        )
        capital_id = _text(capitals.get(power_id))
        if capital_id and capital_id in captured:
            facts.append(
                CourtFactV1(
                    fact_id=f"enemy-capital-captured:{power_id}:{capital_id}",
                    month=month,
                    kind="enemy_capital_captured",
                    title=f"{power_name}都城失陷",
                    summary=f"据控制簿，{power_name}都城{capital_id}现由大明阵营控制。",
                    importance="major",
                    channel=channel,
                    confidence="reported",
                    region_id=capital_id,
                    army_ids=(),
                    character_ids=(holder_id,),
                    source_refs=refs,
                )
            )
    return facts


def _ming_capital_facts(
    world: Mapping[str, Any],
    office_id: str,
    *,
    holder_id: str,
) -> list[CourtFactV1]:
    capital_id = _text(_mapping(world.get("capital")).get("ming"))
    if not capital_id:
        return []
    channel = _major_region_channel(world, office_id, {capital_id})
    if channel is None:
        return []
    ming_camp = _ming_camp(world)
    facts: list[CourtFactV1] = []
    for index, row in enumerate(_rows(world.get("control_log"))):
        if _text(row.get("type")) != "controller_change" or _text(row.get("region_id")) != capital_id:
            continue
        old_camp = _camp_for(world, row.get("from_controller"))
        new_camp = _camp_for(world, row.get("to_controller"))
        if old_camp == ming_camp and new_camp and new_camp != ming_camp:
            kind = "ming_capital_lost"
            title = "京师失守"
            summary = f"据控制簿，京师{capital_id}已失于{_power_name(world, row.get('to_controller'))}。"
        elif old_camp and old_camp != ming_camp and new_camp == ming_camp:
            kind = "ming_capital_recaptured"
            title = "京师收复"
            summary = f"据控制簿，京师{capital_id}已由大明阵营收复。"
        else:
            continue
        facts.append(
            CourtFactV1(
                fact_id=f"{kind}:{index}:{capital_id}",
                month=int(row.get("month", 0) or 0),
                kind=kind,
                title=title,
                summary=summary,
                importance="major",
                channel=channel,
                confidence="reported",
                region_id=capital_id,
                army_ids=(),
                character_ids=(holder_id,),
                source_refs=(_control_ref(index),),
            )
        )
    return facts


def _campaign_facts(
    world: Mapping[str, Any],
    office_id: str,
    *,
    holder_id: str,
) -> list[CourtFactV1]:
    if office_id not in _BULLETIN_OFFICES:
        return []
    facts: list[CourtFactV1] = []
    for index, row in enumerate(_rows(world.get("campaign_log"))):
        status = _text(row.get("terminal_status") or row.get("result_status"))
        if status not in {"resolved", "completed", "settled"}:
            continue
        campaign_id = _text(row.get("campaign_id")) or f"index-{index}"
        title = _text(row.get("title")) or campaign_id
        month = int(row.get("resolved_month", row.get("started_month", 0)) or 0)
        facts.append(
            CourtFactV1(
                fact_id=f"major-campaign-resolved:{campaign_id}:{month}",
                month=month,
                kind="major_campaign_resolved",
                title=f"{title}已经结案",
                summary=f"朝廷战役簿记载：{title}已于第{month}月结案。",
                importance="major",
                channel="court_bulletin",
                confidence="reported",
                region_id=None,
                army_ids=(),
                character_ids=(holder_id,),
                source_refs=(f"campaign_log:{campaign_id}:{index}",),
            )
        )
    return facts


def _sort_and_bound(facts: Sequence[CourtFactV1], max_facts: int) -> list[CourtFactV1]:
    deduplicated: dict[str, CourtFactV1] = {}
    for fact in facts:
        existing = deduplicated.get(fact.fact_id)
        if existing is None or (fact.month, fact.channel) > (existing.month, existing.channel):
            deduplicated[fact.fact_id] = fact
    ordered = sorted(
        deduplicated.values(),
        key=lambda fact: (
            0 if fact.importance == "major" else 1,
            -fact.month,
            fact.fact_id,
        ),
    )
    return ordered[:max_facts]


def facts_for_official(
    world: Mapping[str, Any],
    office_id: str,
    *,
    max_facts: int = 12,
    view_mode: str = "player_truth",
) -> list[dict[str, Any]]:
    """Return the current holder's bounded facts without mutating any input.

    Major facts sort first, then newest month first, then stable ``fact_id``.
    Vacant offices receive no facts because there is no current official to brief.
    """

    if office_id not in OFFICE_SPECS:
        raise ValueError(f"unknown office: {office_id}")
    if (
        isinstance(max_facts, bool)
        or not isinstance(max_facts, int)
        or not 1 <= max_facts <= 12
    ):
        raise ValueError("max_facts must be between 1 and 12")
    clean_view_mode = _view_mode(view_mode)
    holder = _current_holder(world, office_id)
    if holder is None:
        return []
    holder_id, holder_since = holder
    facts: list[CourtFactV1] = []
    for index, battle in enumerate(_rows(world.get("battle_log"))):
        fact = _battle_fact(
            world,
            office_id,
            battle,
            index,
            holder_id=holder_id,
            holder_since=holder_since,
            view_mode=clean_view_mode,
        )
        if fact is not None:
            facts.append(fact)
    for index, control in enumerate(_rows(world.get("control_log"))):
        fact = _control_fact(
            world,
            office_id,
            control,
            index,
            holder_id=holder_id,
        )
        if fact is not None:
            facts.append(fact)
    facts.extend(
        _enemy_main_facts(
            world,
            office_id,
            holder_id=holder_id,
            holder_since=holder_since,
        )
    )
    facts.extend(_enemy_homeland_facts(world, office_id, holder_id=holder_id))
    facts.extend(_ming_capital_facts(world, office_id, holder_id=holder_id))
    facts.extend(_campaign_facts(world, office_id, holder_id=holder_id))
    return [fact.to_dict() for fact in _sort_and_bound(facts, max_facts)]


def own_army_for_official(
    world: Mapping[str, Any],
    office_id: str,
    *,
    view_mode: str = "player_truth",
) -> dict[str, Any] | None:
    """Expose only an incumbent military office's own operational army card."""

    if office_id not in OFFICE_SPECS:
        raise ValueError(f"unknown office: {office_id}")
    clean_view_mode = _view_mode(view_mode)
    spec = OFFICE_SPECS[office_id]
    holder_id = _holder_id(world, office_id)
    if not holder_id or not spec.army_id:
        return None
    army = _mapping(_mapping(world.get("armies")).get(spec.army_id))
    if not army:
        return None
    manpower: float | str = _number(army.get("manpower"))
    supply: float | str = _number(army.get("supply"))
    morale: float | str = _number(army.get("morale"))
    confidence = "exact"
    if clean_view_mode == "player_fog":
        manpower = _band(army.get("manpower"), low=15.0, high=35.0)
        supply = _band(army.get("supply"), low=35.0, high=65.0)
        morale = _band(army.get("morale"), low=35.0, high=65.0)
        confidence = "reported"
    return {
        "army_id": spec.army_id,
        "name": _army_name(world, spec.army_id),
        "location": _text(army.get("location")),
        "status": _text(army.get("status")),
        "manpower": manpower,
        "supply": supply,
        "morale": morale,
        "confidence": confidence,
    }


def build_official_briefing(
    world: Mapping[str, Any],
    office_id: str | None,
    *,
    max_facts: int = 12,
    view_mode: str = "player_truth",
) -> dict[str, Any]:
    """Build the Court V2 ``briefing`` public shape as a pure projection."""

    clean_view_mode = _view_mode(view_mode)
    if office_id not in OFFICE_SPECS:
        reason = (
            "尚未选择官职，未向任何官员投递事实。"
            if office_id is None
            else "所选官职无效，未向任何官员投递事实。"
        )
        return {
            "selected_office_id": None,
            "own_army": None,
            "facts": [],
            "limitations": [
                reason,
                "本投影不包含完整调试真值。",
            ],
        }
    holder_id = _holder_id(world, office_id)
    limitations = [
        "事实仅来自确定性战斗簿、控制簿、战役簿与当前官职所辖状态。",
        "direct_experience 只表示当前在任者任期内其绑定军队实际参与的战斗。",
        "office_dispatch、court_bulletin 与 local_report 均须表述为据报或据官署档案。",
        "confidence 为 stale 或信息受限时必须明确说明不确定性。",
        "本 briefing 只供奏对，不得声称已经执行新的旨意。",
        "未出现某项事实，不等于该事件未曾发生；本投影不包含完整调试真值。",
    ]
    if not holder_id:
        limitations.insert(0, "当前官职空缺，未向任何官员投递事实。")
    return {
        "selected_office_id": office_id,
        "own_army": own_army_for_official(
            world,
            office_id,
            view_mode=clean_view_mode,
        ),
        "facts": facts_for_official(
            world,
            office_id,
            max_facts=max_facts,
            view_mode=clean_view_mode,
        ),
        "limitations": limitations,
    }


official_briefing = build_official_briefing


__all__ = [
    "CourtFactV1",
    "build_official_briefing",
    "facts_for_official",
    "official_briefing",
    "own_army_for_official",
]
