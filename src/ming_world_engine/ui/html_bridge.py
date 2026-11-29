"""State builders + order validation for the HTML command-room components.

两个 HTML 组件（`ui/components/ming_main_ui` 主指挥台、`ui/components/jisi_board`
己巳战役室）是纯前端渲染壳：**状态全部由这里的 builder 生成注入,不在 JS 里硬编码
引擎数值**（单源 = 引擎/剧本;JS 只负责画）。

- `build_main_ui_state(debug, world, pending_orders, view_mode=...)`：主指挥台 state
  （地图节点/军队/危机/队列/战役 tab），消费 `debug_snapshot` 读面（真值玩法）。
- `build_jisi_board_state(world, last_result)`：战役室 state,消费
  `campaign_view` + 剧本选项（回执 = day script effect 的人话版）。
- `order_error(command)`：命令串合法性（HTML 队列事件进 Python 时逐条校验）。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from ming_world_engine.domain import are_hostile_camps
from ming_world_engine.domain.action_parser import parse_action
from ming_world_engine.rules.events import (
    AssignOfficialEffect,
    ModifyArmyEffect,
    ModifyCharacterEffect,
    ModifyConsensusEffect,
    ModifyLiaoEffect,
    ModifyPowerEffect,
    ModifyRegionEffect,
    ReleasePersonSeatEffect,
    RemoveOfficialEffect,
    SetFlagEffect,
)
from ming_world_engine.rules.presence import camp_id_for_power
from ming_world_engine.rules.time import month_index_to_year_month
from ming_world_engine.tactical import (
    CAMPAIGNS,
    JISI_LUBIAN_CAMPAIGN_ID,
    JISI_RAIDERS_ID,
    campaign_command_options,
    campaign_view,
)
from ming_world_engine.tactical.campaign import default_history_effects
from ming_world_engine.ui.formation_map import icon_id_for_region
from ming_world_engine.ui.map_layout import REGION_POS, REGION_SHORT_LABELS

_DELTA_LABELS = {
    "unrest": "民变",
    "devastation": "残破",
    "bureaucracy": "吏治",
    "pressure": "压力",
    "arrears": "欠饷",
    "leverage": "威势",
    "military_strength": "军力",
    "cohesion": "军心",
    "orthodoxy": "正统",
    "reform": "变法",
    "fatigue": "疲劳",
    "supply": "补给",
    "morale": "士气",
    "manpower": "兵力",
    "mobility": "机动",
}

_POWER_LABELS = {
    "houjin": "后金",
    "guanning": "关宁",
    "dongjiang_command": "东江",
    "ming": "大明",
}

_ARMY_LABELS = {
    "guanning_army": "关宁军",
    JISI_RAIDERS_ID: "入塞偏师",
}

_CHARACTER_LABELS = {
    "mao_wenlong": "毛文龙",
    "yuan_chonghuan": "袁崇焕",
}


def _format_deltas(deltas: Mapping[str, Any]) -> str:
    parts = []
    for key, value in deltas.items():
        label = _DELTA_LABELS.get(str(key), str(key))
        parts.append(f"{label} {float(value):+g}")
    return " / ".join(parts)


def describe_effects(effects: Sequence[Any]) -> list[list[str]]:
    """Humanize an EventEffect bundle into [subject, delta-text] receipt rows."""

    rows: list[list[str]] = []
    for effect in effects:
        if isinstance(effect, ModifyRegionEffect):
            rows.append([effect.region_id, _format_deltas(effect.deltas)])
        elif isinstance(effect, ModifyLiaoEffect):
            rows.append(["辽东", _format_deltas(effect.deltas)])
        elif isinstance(effect, ModifyPowerEffect):
            rows.append([_POWER_LABELS.get(effect.power_id, effect.power_id), _format_deltas(effect.deltas)])
        elif isinstance(effect, ModifyConsensusEffect):
            rows.append(["朝局", _format_deltas(effect.deltas)])
        elif isinstance(effect, ModifyArmyEffect):
            subject = _ARMY_LABELS.get(effect.army_id, effect.army_id)
            pieces = []
            location = effect.fields.get("location") if isinstance(effect.fields, Mapping) else None
            if location:
                pieces.append(f"移驻 {location}")
            if effect.deltas:
                pieces.append(_format_deltas(effect.deltas))
            rows.append([subject, " / ".join(pieces) or "整备"])
        elif isinstance(effect, ModifyCharacterEffect):
            subject = _CHARACTER_LABELS.get(effect.character_id, effect.character_id)
            fields = effect.fields if isinstance(effect.fields, Mapping) else {}
            text = str(fields.get("office") or fields.get("status") or "变动")
            rows.append([subject, text])
        elif isinstance(effect, RemoveOfficialEffect):
            rows.append([_CHARACTER_LABELS.get(effect.character_id, effect.character_id), "去职"])
        elif isinstance(effect, ReleasePersonSeatEffect):
            rows.append(
                [
                    _CHARACTER_LABELS.get(effect.character_id, effect.character_id),
                    "所任官职出缺",
                ]
            )
        elif isinstance(effect, AssignOfficialEffect):
            rows.append(
                [
                    _CHARACTER_LABELS.get(effect.character_id, effect.character_id),
                    f"任 {effect.province_id} {effect.role}",
                ]
            )
        elif isinstance(effect, SetFlagEffect):
            continue  # 内部旗标，不进玩家回执
        else:
            rows.append([type(effect).__name__, ""])
    return rows


def _campaign_option_payload(option: Mapping[str, Any]) -> dict:
    return {
        "id": str(option.get("id", "")),
        "label": str(option.get("label", "")),
        "summary": str(option.get("summary", "")),
        "historical": bool(option.get("historical", False)),
        "battle": bool(option.get("battle")),
        "receipt": describe_effects(tuple(option.get("effects", ()))),
    }


def _day_script_node(campaign_id: str, day: int) -> Mapping[str, Any] | None:
    """R7 E2 泛化：day_script 节点查找按 campaign_id 走注册表(此前写死只查
    JISI_DAY_SCRIPT——台湾远征等新战役的日链节点会被静默漏掉,查不到就渲染不出
    选项)。"""

    script = CAMPAIGNS.get(campaign_id, {}).get("day_script", ())
    for node in script:
        if int(node.get("day", 0)) == day:
            return node
    return None


def campaign_choice_label(choice_id: str) -> str:
    """Resolve a stored choice ID when the receipt has no campaign context."""
    labels = set()
    for campaign_id, meta in CAMPAIGNS.items():
        options = list(campaign_command_options(campaign_id))
        for node in meta.get("day_script", ()):
            options.extend(node.get("options", ()))
        labels.update(
            str(option["label"])
            for option in options
            if option.get("id") == choice_id and option.get("label")
        )
    if len(labels) == 1:
        return next(iter(labels))
    if choice_id == "default_history":
        return "依史实处置"
    if choice_id == "human_command":
        return "亲自指挥"
    return "战役决断"


def _command_choice_options(campaign_id: str) -> list[dict]:
    """day-0 节点选项（注册表驱动）：史实项回执 = 默认历史包；备选项回执 = 自带 effects。"""

    options: list[dict] = []
    for option in campaign_command_options(campaign_id):
        option_id = str(option.get("id", ""))
        if option_id == "default_history":
            effects = default_history_effects(campaign_id)
        else:
            effects = tuple(option.get("effects", ()))
        options.append(
            {
                "id": option_id,
                "label": str(option.get("label", "")),
                "summary": str(option.get("summary", "")),
                "historical": bool(option.get("historical", False)),
                "battle": False,
                "receipt": describe_effects(effects),
            }
        )
    return options


def build_jisi_board_state(world: Mapping[str, Any], last_result: Mapping[str, Any] | None = None) -> dict:
    """战役室 state：campaign_view + 剧本选项（含 effect 回执）+ 偏师位置。"""

    view = campaign_view(dict(world))
    month = int(world.get("month", 0))
    campaign_id = str(view.get("campaign_id", JISI_LUBIAN_CAMPAIGN_ID))
    meta = CAMPAIGNS.get(campaign_id, {})
    state: dict[str, Any] = {
        "campaign_id": campaign_id,
        "title": f"{meta.get('title', '战役')} · 督师战役室",
        "month": month,
        "month_end": month + 1,
        "day": int(view.get("day", 0) or 0),
        "total_days": int(view.get("total_days", 0) or 0),
        "log": list(view.get("log", [])),
        "raider_location": None,
        "options": [],
        "prompt": "",
        "pending_kind": "none",
        "last_result": None,
        "show_debug": False,
    }

    raiders = world.get("armies", {}).get(JISI_RAIDERS_ID)
    if isinstance(raiders, Mapping):
        state["raider_location"] = str(raiders.get("location", "")) or None

    pending = view.get("pending_decision")
    if isinstance(pending, Mapping):
        kind = str(pending.get("kind", ""))
        state["pending_kind"] = kind
        state["prompt"] = str(pending.get("prompt", ""))
        if kind == "command_choice":
            state["options"] = _command_choice_options(campaign_id)
        elif kind == "jisi_tactical_choice":
            day = int(pending.get("day", state["day"]) or 0)
            node = _day_script_node(campaign_id, day)
            if node is not None:
                state["day"] = day
                state["options"] = [
                    _campaign_option_payload(option) for option in node.get("options", ())
                ]
    elif view:
        state["pending_kind"] = "waiting"

    if isinstance(last_result, Mapping) and last_result.get("status") == "resolved":
        battle = last_result.get("battle")
        state["last_result"] = {
            "choice": str(last_result.get("choice", "")),
            "battle_outcome": str(battle.get("outcome", "")) if isinstance(battle, Mapping) else "",
            "summary": str(battle.get("summary", "")) if isinstance(battle, Mapping) else "",
        }
    return state


def _chongzhen_label(month: int) -> str:
    year, period = month_index_to_year_month(month)
    if year <= 1627:
        era = "天启七年"
    else:
        era = f"崇祯{year - 1627}年"
    return f"{era} · {year}-{period:02d}"


def _relation_to_player(world: Mapping[str, Any], power_id: Any) -> str:
    """Return an army power's canonical camp relation to the Ming player."""

    player_camp = camp_id_for_power(world, "ming")
    army_camp = camp_id_for_power(world, str(power_id or ""))
    if player_camp and army_camp == player_camp:
        return "friendly"
    if are_hostile_camps(player_camp, army_camp):
        return "hostile"
    return "neutral"


def build_main_ui_state(
    debug: Mapping[str, Any],
    world: Mapping[str, Any],
    pending_orders: Sequence[str] = (),
    last_error: str = "",
    *,
    view_mode: str = "debug",
) -> dict:
    """主指挥台 state：地图节点（省 + 敌巢 meta 节点）/军队/危机/队列/战役 tab。"""

    regions: list[dict] = []
    debug_regions = debug.get("regions", {})
    for name, row in debug_regions.items():
        x, y = REGION_POS.get(name, (None, None))
        regions.append(
            {
                "id": name,
                "label": REGION_SHORT_LABELS.get(name, name),
                "icon_id": icon_id_for_region(name),
                "x": x,
                "y": y,
                "controller_id": row.get("controller_id", "ming"),
                "mode": row.get("mode", "administered"),
                "neighbors": list(row.get("neighbors", ())),
                "unrest_band": row.get("unrest_band", "—"),
                "rebel_band": row.get("rebel_band", "—"),
                "misery_band": row.get("misery_band", "—"),
                "devastation_band": row.get("devastation_band", "—"),
                "badges": [],
            }
        )
    seen = {region["id"] for region in regions}
    for name, meta in debug.get("regions_meta", {}).items():
        if name in seen:
            continue
        x, y = REGION_POS.get(name, (None, None))
        regions.append(
            {
                "id": name,
                "label": REGION_SHORT_LABELS.get(name, name),
                "icon_id": icon_id_for_region(name),
                "x": x,
                "y": y,
                "controller_id": meta.get("controller_id", ""),
                "mode": meta.get("mode", ""),
                "neighbors": list(meta.get("neighbors", ())),
                "unrest_band": "—",
                "rebel_band": "—",
                "misery_band": "—",
                "devastation_band": "—",
                "badges": [],
            }
        )

    def _numeric_or_passthrough(value: Any, *, ndigits: int | None = None) -> Any:
        if isinstance(value, str):
            return value
        return round(float(value or 0.0), ndigits)

    armies: list[dict] = []
    canonical_armies = world.get("armies", {})
    for army_id, army in debug.get("armies", {}).items():
        if not isinstance(army, Mapping):
            continue
        if army.get("status") not in {"active", "routed"}:
            continue
        canonical_army = (
            canonical_armies.get(army_id) if isinstance(canonical_armies, Mapping) else None
        )
        relation_to_player = _relation_to_player(
            world,
            canonical_army.get("power_id") if isinstance(canonical_army, Mapping) else None,
        )
        commandable = (
            relation_to_player == "friendly"
            and isinstance(canonical_army, Mapping)
            and canonical_army.get("status") == "active"
            and army.get("status") == "active"
        )
        armies.append(
            {
                "id": army_id,
                "name": army.get("name", army_id),
                "power_id": army.get("power_id", ""),
                "relation_to_player": relation_to_player,
                "commandable": commandable,
                "location": army.get("location", ""),
                "status": army.get("status", ""),
                # R7 O2：这三个字段在 fog_level>=1 时可能已被 ui/fog_filter.py 换成 band
                # 字符串（如 "medium"）——原样透传，只对仍是数值的字段四舍五入。
                "morale": _numeric_or_passthrough(army.get("morale", 0.0)),
                "supply": _numeric_or_passthrough(army.get("supply", 0.0)),
                "manpower": _numeric_or_passthrough(army.get("manpower", 0.0), ndigits=1),
            }
        )

    liao = debug.get("liao", {})
    crisis = list(debug.get("crisis_windows", ()))
    month = int(debug.get("month", world.get("month", 0)))

    board = build_jisi_board_state(world)
    campaign = {
        "active": bool(world.get("active_campaign")),
        "pending_kind": board["pending_kind"] if bool(world.get("active_campaign")) else "none",
        "day": board["day"],
        "total_days": board["total_days"],
        "prompt": board["prompt"],
        "options": board["options"],
    }

    return {
        "month": month,
        "date_label": _chongzhen_label(month),
        "treasury": round(float(debug.get("treasury", 0.0))),
        "liao_pressure": round(float(liao.get("pressure", 0.0))),
        "liao_arrears": round(float(liao.get("arrears", 0.0))),
        "crisis_count": len(crisis),
        "crisis_list": crisis,
        "regions": regions,
        "armies": armies,
        "pending_orders": [str(order) for order in pending_orders],
        "event_layer_enabled": bool(world.get("event_layer_enabled", False)),
        "interactive_campaign": bool(world.get("interactive_campaign", False)),
        "view_mode": str(view_mode),
        "campaign": campaign,
        "last_error": last_error,
    }


def order_error(command: str) -> str:
    """Return "" if the command parses, else the parser error message."""

    clean = str(command or "").strip()
    if not clean:
        return "空命令"
    try:
        parse_action(clean)
    except Exception as exc:  # parser throws ValueError with用户可读信息
        return str(exc)
    return ""


def sanitize_orders(orders: Sequence[Any]) -> tuple[list[str], list[str]]:
    """Validate a queue from the HTML UI: return (valid_orders, error_messages)."""

    valid: list[str] = []
    errors: list[str] = []
    for order in orders:
        clean = str(order or "").strip()
        if not clean:
            continue
        error = order_error(clean)
        if error:
            errors.append(f"{clean}: {error}")
        else:
            valid.append(clean)
    return valid, errors


__all__ = [
    "build_jisi_board_state",
    "build_main_ui_state",
    "describe_effects",
    "order_error",
    "sanitize_orders",
]
