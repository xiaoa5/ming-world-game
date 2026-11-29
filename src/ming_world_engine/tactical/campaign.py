"""Tactical campaign driver: day-cadence decision chain over the strategic world.

T2c（多日决策链）语义:

- day-0 ``command_choice``（默认历史 / 亲自指挥）——T2a/T2b 原样保留:
  「默认历史」= lump 包 ``default_history_effects`` 一次写回（headless/回归路径）。
- 「亲自指挥」= 进入 day script（``tactical/campaigns/``）: spawn 战役作用域的
  入塞偏师 → 逐日决策节点 → 历史选项纯脚本 effect（三日之和 == lump 包,parity
  由测试锁死）,非历史主动选项可挂 ``resolve_battle``（emergent 结果直接写进
  军队/battle_log = 战略层真实代价）→ 末日结算: 移除偏师、清 ``active_campaign``、
  恢复被冻结的月尾（``resume_phase``,T2a 机制）。
- ``pending_decision`` 只存展示字段（kind/day/prompt/options[id,label,summary]）;
  effects/battle 由 (campaign_id, day, choice_id) 从剧本反查,不把 dataclass
  塞进 world。
- C3 seam: ``choose_campaign_decision(view, provider)`` 节点感知——
  ``default_history`` 对 day-0 答「默认历史」,对日节点答该日 historical 选项;
  ``human`` 返回 None（等玩家）; 将来 ``llm_dushi`` 同签名接入。
"""

from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
from typing import Any

from ming_world_engine.delegation.committed_contacts import (
    committed_contact_candidate,
    committed_contact_production_enabled,
    is_committed_contact_candidate,
    record_committed_enemy_contacts,
)
from ming_world_engine.delegation.reducer import (
    capital_relief_lifecycle_pending,
    close_returned_operational_orders,
    start_capital_relief_return_if_resolved,
)

from ming_world_engine.tactical.campaigns import (
    CAMPAIGNS,
    JISI_DAY_SCRIPT,
    JISI_RAIDERS_ID,
    jisi_raider_army,
)

JISI_LUBIAN_CAMPAIGN_ID = "jisi_lubian"
DEFAULT_CAMPAIGN_PROVIDER = "auto"
DEFAULT_HISTORY_PROVIDERS = frozenset({"auto", "default_history"})
CAMPAIGN_DECISION_META_KEY = "_campaign_decision_meta"

# R7 E2：泛化点——day_script 里凡是"这场战役动态绑定的那支军"都用这个哨兵字面量
# （台湾远征的远征军在"出征"那一刻才知道是哪支既有明军；己巳的攻击方是写死的
# JISI_ATTACKER_ID 常量，从不使用这个哨兵）。必须与
# `tactical/campaigns/taiwan.py` 里的同名字面量保持一致——两处不用 import 互相
# 引用是为了避免 campaign.py ↔ campaigns/__init__.py ↔ campaigns/taiwan.py 的循环导入。
CAMPAIGN_ARMY_TOKEN = "$campaign_army"

# 向后兼容读面（tests/UI 曾用）: day-1 节点的选项集。
JISI_TACTICAL_CHOICE_OPTIONS = tuple(
    {"id": option["id"], "label": option["label"], "summary": option["summary"]}
    for option in JISI_DAY_SCRIPT[0]["options"]
)


def _campaign_meta(campaign_id: str) -> dict:
    return CAMPAIGNS.get(campaign_id, {})


def campaign_command_options(campaign_id: str) -> tuple[dict, ...]:
    """day-0 指挥选择节点的选项（注册表数据,含朝议备选项的 effects）。"""

    return tuple(_campaign_meta(campaign_id).get("command_options", ()))


def _command_option(campaign_id: str, choice_id: str) -> dict | None:
    for option in campaign_command_options(campaign_id):
        if str(option.get("id", "")) == choice_id:
            return option
    return None


def _day_script(campaign_id: str) -> tuple[dict, ...]:
    return tuple(_campaign_meta(campaign_id).get("day_script", ()))


def _script_node(campaign_id: str, day: int) -> dict | None:
    for node in _day_script(campaign_id):
        if int(node.get("day", 0)) == day:
            return node
    return None


def _option_for(campaign_id: str, day: int, choice_id: str) -> dict | None:
    node = _script_node(campaign_id, day)
    if node is None:
        return None
    for option in node.get("options", ()):
        if str(option.get("id", "")) == choice_id:
            return option
    return None


def _historical_option(campaign_id: str, day: int) -> dict | None:
    node = _script_node(campaign_id, day)
    if node is None:
        return None
    for option in node.get("options", ()):
        if option.get("historical"):
            return option
    return None


def _label_map(campaign_id: str) -> dict[str, str]:
    labels: dict[str, str] = {}
    for option in campaign_command_options(campaign_id):
        labels[str(option["label"])] = str(option["id"])
    for node in _day_script(campaign_id):
        for option in node.get("options", ()):
            labels[str(option["label"])] = str(option["id"])
    return labels


def _pending_node_view(node: Mapping[str, Any]) -> dict:
    """剧本节点 → 可入 world 的展示节点（不含 effects/battle dataclass）。"""

    return {
        "kind": "jisi_tactical_choice",
        "day": int(node.get("day", 0)),
        "prompt": str(node.get("prompt", "")),
        "options": [
            {
                "id": str(option.get("id", "")),
                "label": str(option.get("label", "")),
                "summary": str(option.get("summary", "")),
            }
            for option in node.get("options", ())
        ],
    }


def _command_choice_node(campaign_id: str) -> dict[str, Any] | None:
    """day-0 节点（注册表驱动；展示字段 only,effects 由驱动按 id 反查）。"""

    options = campaign_command_options(campaign_id)
    if not options:
        return None
    return {
        "kind": "command_choice",
        "prompt": str(_campaign_meta(campaign_id).get("command_prompt", "")),
        "options": [
            {
                "id": str(option.get("id", "")),
                "label": str(option.get("label", "")),
                "summary": str(option.get("summary", "")),
            }
            for option in options
        ],
    }


def build_campaign_state(
    campaign_id: str,
    world: dict,
    *,
    provider: str = "human",
) -> dict:
    """Build campaign state without mutating ``world``."""

    meta = _campaign_meta(campaign_id)
    return {
        "campaign_id": campaign_id,
        "title": str(meta.get("title", campaign_id)),
        "provider": provider,
        "started_month": int(world.get("month", 0) or 0),
        "day": 0,
        "total_days": 0,
        "log": [],
        "decisions": [],
        "pending_decision": _command_choice_node(campaign_id),
        "accumulated_effects": [],
        "resolved": False,
    }


def campaign_view(world: dict) -> dict:
    active = world.get("active_campaign")
    return deepcopy(active) if isinstance(active, dict) else {}


def choose_campaign_decision(
    view: Mapping[str, Any],
    provider: str = "default_history",
) -> dict | None:
    """C3 seam: 给定 campaign view + provider，产出该节点的决策（或 None=等玩家）。"""

    clean_provider = str(provider).strip()
    if clean_provider not in DEFAULT_HISTORY_PROVIDERS:
        return None  # human/player（等外部输入）；未知 provider 同样不代答
    pending = view.get("pending_decision") if isinstance(view, Mapping) else None
    if isinstance(pending, Mapping) and pending.get("kind") == "jisi_tactical_choice":
        campaign_id = str(view.get("campaign_id", ""))
        day = int(pending.get("day", 0) or 0)
        option = _historical_option(campaign_id, day)
        if option is not None:
            return {"choice": str(option["id"])}
    return {"choice": "default_history"}


def default_history_effects(campaign_id: str) -> tuple[Any, ...]:
    """各博弈点的史实结算包（原 EventRule effects 原样搬移,parity 测试锁死）。"""

    from ming_world_engine.rules import historical_events as anchors

    bundles = {
        "jisi_lubian": anchors.JISI_LUBIAN_DEFAULT_HISTORY_EFFECTS,
        "mao_wenlong": anchors.MAO_WENLONG_DEFAULT_HISTORY_EFFECTS,
        "yuan_xialing": anchors.YUAN_XIALING_DEFAULT_HISTORY_EFFECTS,
    }
    return bundles.get(campaign_id, ())


def _scoped_army(campaign_id: str) -> Mapping[str, Any] | None:
    """本战役专属、即生即灭的偏师声明（{"army_id","factory"}），无则 None
    （台湾远征没有——远征军是既有明军，不 spawn/不结算移除）。"""

    scoped = _campaign_meta(campaign_id).get("scoped_army")
    return scoped if isinstance(scoped, Mapping) else None


def _resolve_army_token(active: Mapping[str, Any], token: str) -> str:
    """把 CAMPAIGN_ARMY_TOKEN 哨兵换成本局绑定的真实 army_id；其余字符串原样返回。"""

    if token == CAMPAIGN_ARMY_TOKEN:
        return str(active.get("bound_army_id", "") or "")
    return str(token)


def _defender_id_for(campaign_id: str, active: Mapping[str, Any], battle_spec: Mapping[str, Any]) -> str:
    """这场战斗的防守方是谁：battle_spec 显式给了 defender_id 就用它(哨兵照样换)；
    否则退化到本战役的 scoped_army（= 己巳"永远打偏师"的隐含默认，零数据改动兼容）。"""

    if "defender_id" in battle_spec:
        return _resolve_army_token(active, str(battle_spec["defender_id"]))
    scoped = _scoped_army(campaign_id)
    return str(scoped.get("army_id", "")) if scoped else ""


def _apply_effects(
    world: dict, effects: tuple[Any, ...], active: Mapping[str, Any] | None = None
) -> None:
    from dataclasses import replace

    from ming_world_engine.rules.events import ModifyArmyEffect, apply_event_effect

    for inner_effect in effects:
        if (
            active is not None
            and isinstance(inner_effect, ModifyArmyEffect)
            and inner_effect.army_id == CAMPAIGN_ARMY_TOKEN
        ):
            inner_effect = replace(inner_effect, army_id=_resolve_army_token(active, CAMPAIGN_ARMY_TOKEN))
        apply_event_effect(world, inner_effect)


def _choice_id(campaign_id: str, decision: Mapping[str, Any]) -> str:
    raw_choice = str(decision.get("choice", "")).strip()
    if raw_choice in {"default_history", "默认历史"}:
        return "default_history"
    if raw_choice in {"human_command", "亲自指挥"}:
        return "human_command"
    labels = _label_map(campaign_id)
    if raw_choice in labels:
        return labels[raw_choice]
    return raw_choice


def _record_decision(
    active: dict,
    decision: Mapping[str, Any],
    *,
    day: int,
    kind: str,
    choice: str,
    result: str,
    battle: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Append compact, JSON-safe provenance without changing the legacy log shape."""

    meta = decision.get(CAMPAIGN_DECISION_META_KEY)
    if not isinstance(meta, Mapping):
        meta = {}
    requested_provider = str(meta.get("requested_provider") or active.get("provider") or "human")
    provider = str(meta.get("provider") or requested_provider)
    if not meta and choice == "default_history":
        provider = "default_history"
    fallback = bool(meta.get("fallback", False))
    fallback_reason = meta.get("fallback_reason")
    entry: dict[str, Any] = {
        "day": int(day),
        "kind": str(kind),
        "choice": str(choice),
        "requested_provider": requested_provider,
        "provider": provider,
        "fallback": fallback,
        "fallback_to_default_history": fallback,
        "fallback_reason": str(fallback_reason) if fallback_reason else None,
        "result": str(result),
    }
    if isinstance(battle, Mapping):
        entry["battle"] = {
            "battle_id": str(battle.get("battle_id", "")),
            "outcome": str(battle.get("outcome", "")),
            "attacker_losses": float(battle.get("attacker_losses", 0.0) or 0.0),
            "defender_losses": float(battle.get("defender_losses", 0.0) or 0.0),
            "summary": str(battle.get("summary", "")),
        }
    active.setdefault("decisions", []).append(entry)
    return entry


def _append_campaign_history(
    world: dict,
    active: dict,
    *,
    terminal_status: str = "resolved",
) -> dict[str, Any]:
    """Append one durable settlement record for ``active`` and return a copy."""

    existing = active.get("_history_record")
    if isinstance(existing, dict):
        return deepcopy(existing)

    campaign_id = str(active.get("campaign_id", ""))
    decisions = [deepcopy(item) for item in active.get("decisions", []) if isinstance(item, dict)]
    battle_outcomes: list[dict[str, Any]] = []
    for item in decisions:
        battle = item.get("battle")
        if isinstance(battle, Mapping):
            battle_outcomes.append(
                {
                    "day": int(item.get("day", 0) or 0),
                    "choice": str(item.get("choice", "")),
                    **deepcopy(dict(battle)),
                }
            )

    resume_month = active.get("resume_month")
    record: dict[str, Any] = {
        "campaign_id": campaign_id,
        "title": str(active.get("title") or _campaign_meta(campaign_id).get("title", campaign_id)),
        "started_month": int(active.get("started_month", world.get("month", 0)) or 0),
        "resolved_month": int(world.get("month", 0) or 0),
        "resume_phase": active.get("resume_phase"),
        "resume_month": int(resume_month) if resume_month is not None else None,
        "decisions": decisions,
        "battle_outcomes": battle_outcomes,
        "terminal_status": str(terminal_status),
        "result_status": str(terminal_status),
    }
    history = world.get("campaign_log")
    if not isinstance(history, list):
        history = []
        world["campaign_log"] = history
    history.append(record)
    active["_history_record"] = deepcopy(record)
    return deepcopy(record)


def _advance_jisi_order_lifecycle(world: dict, history_record: Mapping[str, Any]) -> None:
    cause_id = ":".join(
        (
            JISI_LUBIAN_CAMPAIGN_ID,
            str(int(history_record.get("started_month", 0) or 0)),
            str(int(history_record.get("resolved_month", 0) or 0)),
        )
    )
    start_capital_relief_return_if_resolved(world, cause_id=cause_id)
    close_returned_operational_orders(world, cause_id=f"campaign:{cause_id}")


def _settle_and_resume(world: dict, active: dict) -> tuple[list, dict[str, Any]]:
    """Settle once, persist history, clear active state, then resume month-end."""

    campaign_id = str(active.get("campaign_id", ""))
    scoped = _scoped_army(campaign_id)
    if scoped:
        world.get("armies", {}).pop(str(scoped["army_id"]), None)  # 偏师北返出塞（或已覆灭）
    active["resolved"] = True
    active["pending_decision"] = None
    log = deepcopy(active.get("log", []))
    history_record = _append_campaign_history(world, active)
    resume_phase = active.get("resume_phase")
    resume_month = active.get("resume_month")
    world.pop("active_campaign", None)
    if campaign_id == JISI_LUBIAN_CAMPAIGN_ID:
        _advance_jisi_order_lifecycle(world, history_record)
    if resume_phase == "after_event_scan":
        from ming_sketch import finish_month_after_event_scan

        finish_month_after_event_scan(world, int(resume_month))
    return log, history_record


def _battle_precondition_error(
    world: dict, campaign_id: str, active: Mapping[str, Any], battle_spec: Mapping[str, Any]
) -> str:
    armies = world.get("armies", {})
    attacker_id = _resolve_army_token(active, str(battle_spec.get("attacker_id", "")))
    attacker = armies.get(attacker_id)
    if not isinstance(attacker, dict) or attacker.get("status") != "active":
        return "我军已不堪出战，此策不可行。"
    defender_id = _defender_id_for(campaign_id, active, battle_spec)
    defender = armies.get(defender_id)
    if not isinstance(defender, dict) or defender.get("status") not in {"active", "routed"}:
        return "敌军已溃散或不存在，无仗可打。"
    return ""


def _record_jisi_campaign_contact(world: dict, active: Mapping[str, Any]) -> None:
    if active.get("campaign_id") != JISI_LUBIAN_CAMPAIGN_ID:
        return
    cause_id = ":".join(
        (
            JISI_LUBIAN_CAMPAIGN_ID,
            str(int(active.get("started_month", 0) or 0)),
            str(int(active.get("day", 0) or 0)),
        )
    )
    record_committed_enemy_contacts(
        world,
        cause_kind="campaign",
        cause_id=cause_id,
        subject_ids=(JISI_RAIDERS_ID,),
    )


def _resolve_tactical_choice(world: dict, active: dict, decision: Mapping[str, Any]) -> dict:
    campaign_id = str(active.get("campaign_id", ""))
    day = int(active.get("day", 0) or 0)
    choice = _choice_id(campaign_id, decision)
    option = _option_for(campaign_id, day, choice)
    if option is None:
        return {
            "status": "error",
            "resolved": False,
            "error": f"invalid campaign decision: {choice}",
        }

    battle_spec = option.get("battle")
    if isinstance(battle_spec, Mapping):
        error = _battle_precondition_error(world, campaign_id, active, battle_spec)
        if error:
            return {"status": "error", "resolved": False, "error": error}

    _apply_effects(world, tuple(option.get("effects", ())), active)

    battle_summary: dict[str, Any] | None = None
    if isinstance(battle_spec, Mapping):
        from ming_world_engine.rules.battles import resolve_battle

        attacker_id = _resolve_army_token(active, str(battle_spec["attacker_id"]))
        defender_id = _defender_id_for(campaign_id, active, battle_spec)
        result = resolve_battle(
            world,
            attacker_id,
            defender_id,
            str(battle_spec["region_id"]),
        )
        battle_summary = {
            "battle_id": result.battle_id,
            "outcome": result.outcome,
            "attacker_losses": result.attacker_losses,
            "defender_losses": result.defender_losses,
            "summary": result.summary,
        }
        # R7 E2 泛化点：胜/负各自的追加结算(受降 vs 兵败)——静态 effects 打不出"按战斗结果分叉",
        # 这是唯一的例外口子，只在声明了对应 key 时生效(己巳的选项从不声明,行为不变)。
        outcome_key = "battle_win_effects" if result.outcome == "attacker_win" else "battle_loss_effects"
        _apply_effects(world, tuple(option.get(outcome_key, ())), active)

    log_entry: dict[str, Any] = {
        "day": day,
        "kind": "jisi_tactical_choice",
        "choice": choice,
        "result": "resolved",
    }
    if battle_summary is not None:
        log_entry["battle_outcome"] = battle_summary["outcome"]
        log_entry["battle_id"] = battle_summary["battle_id"]
    active.setdefault("log", []).append(log_entry)
    active.setdefault("accumulated_effects", []).append(
        {"day": day, "choice": choice}
        | ({"battle_outcome": battle_summary["outcome"]} if battle_summary else {})
    )
    _record_decision(
        active,
        decision,
        day=day,
        kind="jisi_tactical_choice",
        choice=choice,
        result="resolved",
        battle=battle_summary,
    )

    total_days = int(active.get("total_days", 0) or 0)
    # R7 E2 泛化点：某些分支(如强攻)无论输赢都是终局，不必走满剩下的日链
    # （台湾 day-2 的"强攻"；己巳的选项从不声明 terminal，行为不变）。
    if bool(option.get("terminal")) or day >= total_days:
        log, history_record = _settle_and_resume(world, active)
        result_dict: dict[str, Any] = {
            "status": "resolved",
            "choice": choice,
            "resolved": True,
            "error": "",
            "log": log,
            "campaign_record": history_record,
        }
        if battle_summary is not None:
            result_dict["battle"] = battle_summary
        return result_dict

    next_day = day + 1
    active["day"] = next_day
    next_node = _script_node(campaign_id, next_day)
    if next_node is None:  # 剧本残缺护栏：当场结算，不悬置世界
        log, history_record = _settle_and_resume(world, active)
        return {
            "status": "resolved",
            "choice": choice,
            "resolved": True,
            "error": "",
            "log": log,
            "campaign_record": history_record,
        }
    _apply_effects(world, tuple(next_node.get("raider_setup", ())))
    _record_jisi_campaign_contact(world, active)
    active["pending_decision"] = _pending_node_view(next_node)
    result_dict = {
        "status": "awaiting_tactical_choice",
        "resolved": False,
        "error": "",
        "view": campaign_view(world),
    }
    if battle_summary is not None:
        result_dict["battle"] = battle_summary
    return result_dict


def _campaign_step_mutating(world: dict, decision: Mapping[str, Any] | None = None) -> dict:
    active = world.get("active_campaign")
    if not isinstance(active, dict):
        return {"status": "idle", "resolved": False, "error": ""}

    pending = active.get("pending_decision")
    if isinstance(pending, Mapping) and pending.get("kind") == "manual_not_implemented":
        return {"status": "awaiting_manual_campaign", "resolved": False, "error": ""}
    if isinstance(pending, Mapping) and pending.get("kind") == "jisi_tactical_choice":
        if decision is None:
            return {
                "status": "awaiting_decision",
                "view": campaign_view(world),
                "resolved": False,
                "error": "",
            }
        return _resolve_tactical_choice(world, active, decision)

    if not isinstance(pending, Mapping) or pending.get("kind") != "command_choice":
        return {
            "status": "awaiting_decision",
            "view": campaign_view(world),
            "resolved": False,
            "error": "",
        }
    if decision is None:
        return {
            "status": "awaiting_decision",
            "view": campaign_view(world),
            "resolved": False,
            "error": "",
        }

    campaign_id = str(active.get("campaign_id", ""))
    choice = _choice_id(campaign_id, decision)
    if choice == "default_history":
        active.setdefault("log", []).append(
            {
                "day": int(active.get("day", 0) or 0),
                "kind": "command_choice",
                "choice": "default_history",
                "result": "resolved",
            }
        )
        _apply_effects(world, tuple(default_history_effects(campaign_id)))
        _record_decision(
            active,
            decision,
            day=int(active.get("day", 0) or 0),
            kind="command_choice",
            choice="default_history",
            result="resolved",
        )
        log, history_record = _settle_and_resume(world, active)
        return {
            "status": "resolved",
            "choice": "default_history",
            "resolved": True,
            "error": "",
            "log": log,
            "campaign_record": history_record,
        }

    if choice == "human_command":
        script = _day_script(campaign_id)
        if not script:
            return {
                "status": "error",
                "resolved": False,
                "error": f"unsupported campaign command choice: {campaign_id}",
            }
        meta = _campaign_meta(campaign_id)
        # R7 E2 泛化点：resolve_army——把本局"这场战役动态绑定的那支军"存进
        # active["bound_army_id"]（台湾远征：出征那一刻挑一支福建境内的明军；
        # 己巳没声明这个钩子，bound_army_id 就不设，行为不变——己巳的攻击方是
        # 写死的 JISI_ATTACKER_ID 常量，从不读这个字段）。
        resolve_army = meta.get("resolve_army")
        if callable(resolve_army):
            bound_army_id = resolve_army(world)
            if not bound_army_id:
                return {
                    "status": "error",
                    "resolved": False,
                    "error": f"no eligible army to bind for campaign: {campaign_id}",
                }
            active["bound_army_id"] = bound_army_id
        active.setdefault("log", []).append(
            {
                "day": int(active.get("day", 0) or 0),
                "kind": "command_choice",
                "choice": "human_command",
                "result": "awaiting_tactical_choice",
            }
        )
        # 战役作用域偏师入场（结算时移除）；已存在则不重置（防重复 launch）。
        # 无 scoped_army 声明的战役(如台湾远征)整段 no-op——远征军是既有明军,不 spawn。
        scoped = _scoped_army(campaign_id)
        if scoped:
            world.setdefault("armies", {}).setdefault(str(scoped["army_id"]), scoped["factory"]())
        first_node = script[0]
        active["total_days"] = len(script)
        active["day"] = int(first_node.get("day", 1))
        _apply_effects(world, tuple(first_node.get("raider_setup", ())), active)
        _record_jisi_campaign_contact(world, active)
        active["pending_decision"] = _pending_node_view(first_node)
        _record_decision(
            active,
            decision,
            day=0,
            kind="command_choice",
            choice="human_command",
            result="awaiting_tactical_choice",
        )
        return {
            "status": "awaiting_tactical_choice",
            "resolved": False,
            "error": "",
            "view": campaign_view(world),
        }

    # 朝议决策备选项（注册表带 effects）：选中即当场结算（无日链）。
    alternative = _command_option(campaign_id, choice)
    if alternative is not None and alternative.get("effects"):
        active.setdefault("log", []).append(
            {
                "day": int(active.get("day", 0) or 0),
                "kind": "command_choice",
                "choice": choice,
                "result": "resolved",
            }
        )
        _apply_effects(world, tuple(alternative["effects"]))
        _record_decision(
            active,
            decision,
            day=int(active.get("day", 0) or 0),
            kind="command_choice",
            choice=choice,
            result="resolved",
        )
        log, history_record = _settle_and_resume(world, active)
        return {
            "status": "resolved",
            "choice": choice,
            "resolved": True,
            "error": "",
            "log": log,
            "campaign_record": history_record,
        }

    return {
        "status": "error",
        "resolved": False,
        "error": f"invalid campaign decision: {choice}",
    }


def campaign_step(world: dict, decision: Mapping[str, Any] | None = None) -> dict:
    """Resolve one campaign node, adding a candidate transaction only for contacts."""

    active = world.get("active_campaign")
    campaign_id = str(active.get("campaign_id", "")) if isinstance(active, Mapping) else ""
    transaction_required = campaign_id == JISI_LUBIAN_CAMPAIGN_ID and (
        committed_contact_production_enabled(world) or capital_relief_lifecycle_pending(world)
    )
    if decision is None or not transaction_required or is_committed_contact_candidate(world):
        return _campaign_step_mutating(world, decision)
    candidate = deepcopy(world)
    with committed_contact_candidate(candidate):
        result = _campaign_step_mutating(candidate, decision)
    if result.get("status") == "error":
        return result
    world.clear()
    world.update(candidate)
    return result


def _apply_launch_campaign_effect_mutating(world: dict, effect: Any) -> None:
    """Apply or stage a launch-campaign effect.

    Headless ``auto`` resolves through ``campaign_step`` immediately. Interactive
    sessions keep ``active_campaign`` for the caller to drive.
    """

    provider = str(getattr(effect, "provider", DEFAULT_CAMPAIGN_PROVIDER))
    campaign_id = str(getattr(effect, "campaign_id", ""))
    if isinstance(world.get("active_campaign"), dict):
        # 同月双 launch 护栏：已有战役悬置（interactive 冻结中）时，新事件按
        # 默认历史当场结算——绝不覆盖在场战役、也不丢事件。
        offstage = build_campaign_state(campaign_id, world, provider="default_history")
        spawned_scoped_id: str | None = None
        if campaign_id == JISI_LUBIAN_CAMPAIGN_ID:
            scoped = _scoped_army(campaign_id)
            if scoped:
                scoped_id = str(scoped["army_id"])
                armies = world.setdefault("armies", {})
                if scoped_id not in armies:
                    armies[scoped_id] = scoped["factory"]()
                    spawned_scoped_id = scoped_id
        decision = {
            "choice": "default_history",
            CAMPAIGN_DECISION_META_KEY: {
                "requested_provider": provider,
                "provider": "default_history",
                "fallback": False,
                "fallback_reason": None,
            },
        }
        _apply_effects(world, tuple(default_history_effects(campaign_id)))
        offstage.setdefault("log", []).append(
            {
                "day": 0,
                "kind": "command_choice",
                "choice": "default_history",
                "result": "resolved",
            }
        )
        _record_decision(
            offstage,
            decision,
            day=0,
            kind="command_choice",
            choice="default_history",
            result="resolved",
        )
        offstage["resolved"] = True
        offstage["pending_decision"] = None
        history_record = _append_campaign_history(world, offstage)
        if campaign_id == JISI_LUBIAN_CAMPAIGN_ID:
            # The durable offstage history is the committed launch fact.  The
            # scoped raider remains present just long enough for the canonical
            # observation command to snapshot it, then is removed in the same
            # outer transaction.
            _record_jisi_campaign_contact(world, offstage)
            if spawned_scoped_id is not None:
                world.get("armies", {}).pop(spawned_scoped_id, None)
            _advance_jisi_order_lifecycle(world, history_record)
        return
    active = build_campaign_state(
        campaign_id,
        world,
        provider=provider,
    )
    world["active_campaign"] = active
    if campaign_id == JISI_LUBIAN_CAMPAIGN_ID:
        scoped = _scoped_army(campaign_id)
        if scoped:
            world.setdefault("armies", {}).setdefault(str(scoped["army_id"]), scoped["factory"]())
        _record_jisi_campaign_contact(world, active)
    if not bool(world.get("interactive_campaign", False)) and provider in DEFAULT_HISTORY_PROVIDERS:
        decision = choose_campaign_decision(campaign_view(world), provider="default_history")
        campaign_step(world, decision)


def apply_launch_campaign_effect(world: dict, effect: Any) -> None:
    """Apply a launch atomically when Jisi contact/order consumers exist."""

    campaign_id = str(getattr(effect, "campaign_id", ""))
    transaction_required = campaign_id == JISI_LUBIAN_CAMPAIGN_ID and (
        committed_contact_production_enabled(world) or capital_relief_lifecycle_pending(world)
    )
    if not transaction_required or is_committed_contact_candidate(world):
        _apply_launch_campaign_effect_mutating(world, effect)
        return
    candidate = deepcopy(world)
    with committed_contact_candidate(candidate):
        _apply_launch_campaign_effect_mutating(candidate, effect)
    world.clear()
    world.update(candidate)
