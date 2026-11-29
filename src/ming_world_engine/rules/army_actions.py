"""Player military command helpers (PR-017).

纯效果实现：训练/配械/补给/进军/攻击/募兵。不在此扣 treasury（由 ming_sketch.apply_action
统一扣钱 + 记 ledger），校验失败抛 ValueError（调用方据此不扣钱、不改 state）。
"""

from __future__ import annotations

from typing import Any

from ming_world_engine.domain.armies import canonical_army_reference
from ming_world_engine.domain.regions import canonical_region_id
from ming_world_engine.rules.army_logistics import clamp
from ming_world_engine.rules.battles import resolve_battle
from ming_world_engine.rules.dushi import (
    apply_frontier_settlement,
    format_frontier_settlement,
    plan_frontier_resupply,
)
from ming_world_engine.rules.liao_bridge import FRONTIER_ARMY_IDS
from ming_world_engine.rules.obligation import max_mobilization
from ming_world_engine.rules.region_control import is_ming_action_allowed

_LEVY_BY_REGION = {"辽东/关宁": "guanning_army", "北直隶/京师": "jingying"}
_LEVY_MIX = {"步兵": 0.9, "火器": 0.1}  # 新募乡勇：以步兵为主、少量火器


def _mix_of(army: dict[str, Any]) -> dict[str, float]:
    mix = army.get("unit_mix")
    return dict(mix) if isinstance(mix, dict) and mix else {"步兵": 1.0}


def _blend_mix(
    mix_a: dict[str, float], wa: float, mix_b: dict[str, float], wb: float
) -> dict[str, float]:
    """按权重（兵力）加权平均两份兵种构成。"""
    total = wa + wb
    if total <= 0.0:
        return dict(mix_a)
    keys = set(mix_a) | set(mix_b)
    return {k: (mix_a.get(k, 0.0) * wa + mix_b.get(k, 0.0) * wb) / total for k in keys}


def find_army_id(world: dict[str, Any], name_or_id: str) -> str:
    armies = world.get("armies", {})
    name_or_id = canonical_army_reference(name_or_id)
    if name_or_id in armies:
        return name_or_id
    for army_id, army in armies.items():
        if army.get("name") == name_or_id:
            return army_id
    raise ValueError(f"未知军队：{name_or_id}")


def _active_army(world: dict[str, Any], name_or_id: str) -> tuple[str, dict]:
    army_id = find_army_id(world, name_or_id)
    army = world["armies"][army_id]
    if army.get("status") != "active":
        raise ValueError(f"{army.get('name', army_id)}当前为{army.get('status')}，不能行动。")
    return army_id, army


def _movable_army(world: dict[str, Any], name_or_id: str) -> tuple[str, dict]:
    """可移动的军队 = active 或 routed——routed 的移动是【撤退/收拢溃兵】（仍不能攻击，攻击另查 active）。"""
    army_id = find_army_id(world, name_or_id)
    army = world["armies"][army_id]
    if army.get("status") not in ("active", "routed"):
        raise ValueError(f"{army.get('name', army_id)}当前为{army.get('status')}，不能行动。")
    return army_id, army


def train_army(world: dict[str, Any], name_or_id: str, amount: int) -> str:
    _, army = _active_army(world, name_or_id)
    army["training"] = clamp(army["training"] + amount * 0.18 * (1.0 - army["training"] / 100.0))
    army["fatigue"] = clamp(army["fatigue"] + amount * 0.02)
    return f"已练{army['name']} {amount}，训练增至 {army['training']:.0f}。"


def equip_army(world: dict[str, Any], name_or_id: str, amount: int) -> str:
    _, army = _active_army(world, name_or_id)
    army["equipment"] = clamp(army["equipment"] + amount * 0.20 * (1.0 - army["equipment"] / 100.0))
    return f"已为{army['name']}配械 {amount}，军械增至 {army['equipment']:.0f}。"


def resupply_army(world: dict[str, Any], name_or_id: str, amount: int) -> str:
    army_id, army = _active_army(world, name_or_id)
    if army_id in FRONTIER_ARMY_IDS:
        outcome = plan_frontier_resupply(world, army_id, amount)
        if not outcome.applicable:
            raise ValueError(f"辽东补给结算不可执行：{outcome.reason}")
        apply_frontier_settlement(world, outcome)
        return (
            f"已为{army['name']}补给 {amount}，补给增至 {army['supply']:.0f}；"
            f"{format_frontier_settlement(outcome, purpose='指定边军补给')}。"
        )
    army["supply"] = clamp(army["supply"] + amount * 0.35)
    army["arrears"] = max(0.0, army.get("arrears", 0.0) - amount * 0.1)
    return f"已为{army['name']}补给 {amount}，补给增至 {army['supply']:.0f}。"


# 刀6 海路：岛屿所有边都是海路边——跨海/登岛须有船(水师)。后金无船 → 困在陆地。
# 台湾/大员(E1)同理：无水师明军进不去，天然给出"必须先造船"的门槛。
_SEA_ISLANDS = frozenset({"东江/皮岛", "台湾/大员"})


def is_sea_edge(a: str, b: str) -> bool:
    """a↔b 是否海路边（任一端是岛 = 跨海，须有船）。"""
    return a in _SEA_ISLANDS or b in _SEA_ISLANDS


def _has_navy(army: dict[str, Any]) -> bool:
    """军中有水师 = 有船，可走海路/登岛。"""
    return float((army.get("unit_mix") or {}).get("水师", 0.0)) > 0.0


def _is_pure_cavalry(army: dict[str, Any]) -> bool:
    """纯骑兵军 = 骑兵为主、几无步兵/火器/火炮（无慢腿拖累）→ 可闪击 2 区。"""
    mix = army.get("unit_mix") or {}
    foot = float(mix.get("步兵", 0.0)) + float(mix.get("火器", 0.0)) + float(mix.get("火炮", 0.0))
    return float(mix.get("骑兵", 0.0)) > 0.5 and foot < 0.15


def _cannon_keeps_pace(world: dict[str, Any], army: dict[str, Any]) -> bool:
    """法国炮(5b 升级)跟得上步兵 = 无到场延迟。5b 接 per-power tier；现默认 tier 0（红衣大炮）→ False。"""
    tier = world.get("unit_tier", {}).get(army.get("power_id"), {}).get("火炮", 0)
    return int(tier) >= 1


def move_army(world: dict[str, Any], name_or_id: str, region_id: str) -> str:
    _, army = _movable_army(world, name_or_id)  # routed 军可移动 = 撤退（否则一次溃败=永久卡死）
    dest = canonical_region_id(region_id)
    if dest not in world.get("regions", {}):
        raise ValueError(f"未知地区：{region_id}")
    current = army["location"]
    neighbors = set(world["regions"][current].get("neighbors", ()))
    blitz = False
    if dest != current and dest not in neighbors:
        # 纯骑兵闪击：一回合走 2 区（邻居的邻居），到达即可立即攻击（己巳之变式）。
        two_hop = {n2 for n in neighbors for n2 in world["regions"].get(n, {}).get("neighbors", ())}
        if _is_pure_cavalry(army) and dest in two_hop:
            blitz = True
        else:
            raise ValueError(f"{dest}非{current}的邻接地区，不能进军（纯骑兵可闪击 2 区）。")
    if is_sea_edge(current, dest) and not _has_navy(army):
        raise ValueError(f"{current}↔{dest}须跨海，无船(水师)不能走海路/登岛（造船所造船）。")
    army["location"] = dest
    routed = army.get("status") == "routed"
    army["fatigue"] = clamp(army["fatigue"] + (10.0 if blitz else 8.0 if routed else 5.0))
    army["supply"] = clamp(army["supply"] - (7.0 if blitz else 5.0))
    # 红衣大炮太慢：带炮进军 → 炮晚 2 月到场（本月起攻城/野战无炮火力；守城仍算；法国炮则跟得上）。
    if float((army.get("unit_mix") or {}).get("火炮", 0.0)) > 0.0 and not _cannon_keeps_pace(world, army):
        army["cannon_lag"] = 2
    if routed:
        return f"已令溃散的{army['name']}撤往{dest}（俟安全处重整）。"
    if blitz:
        return f"已令{army['name']}骑兵闪击{dest}（2 区急进、到达即可攻击）。"
    return f"已令{army['name']}进军{dest}。"


def attack_army(world: dict[str, Any], attacker_name: str, defender_name: str) -> str:
    attacker_id = find_army_id(world, attacker_name)
    defender_id = find_army_id(world, defender_name)
    return resolve_battle(world, attacker_id, defender_id).summary


def reinforce_army(world: dict[str, Any], name_or_id: str, amount: int) -> str:
    """续力：给具名军从本土补充兵员（非明势力用，如后金从沈阳/赫图阿拉抽八旗）。保持原兵种配比；
    八旗动员高效 → gain = amount/10（明乡勇 /20）。义务兵硬顶：只对 manpower_model=="obligation"
    的军队生效（目前仅后金），续力不能把 manpower/base_manpower 顶过人口硬顶
    （见 rules/obligation.py；ledger_id 缺省退化用 power_id）。cash/unrest 军不查、不受限。"""
    army_id = find_army_id(world, name_or_id)
    army = world["armies"][army_id]
    new_manpower = float(army.get("manpower", 0.0)) + float(amount) / 10.0
    cap = None
    if army.get("manpower_model", "cash") == "obligation":
        ledger_id = str(army.get("ledger_id") or army.get("power_id", ""))
        cap = max_mobilization(world, ledger_id)
    capped_note = ""
    if cap is not None and new_manpower > cap:
        new_manpower = cap
        capped_note = f"，已达本部动员上限 {cap:.0f}"
    army["manpower"] = new_manpower
    base_cap = cap if cap is not None else float("inf")
    army["base_manpower"] = min(max(float(army.get("base_manpower", 0.0)), new_manpower), base_cap)  # 续力抬高恢复上限，但不过人口硬顶
    return f"已为{army.get('name', army_id)}续力 {int(amount)}（兵力增至 {army['manpower']:.1f}{capped_note}）。"


def recruit_army(world: dict[str, Any], region_id: str, amount: int) -> str:
    region_id = canonical_region_id(region_id)
    region = world.get("regions", {}).get(region_id)
    if region is None:
        raise ValueError(f"未知地区：{region_id}")
    if region.get("owner_id") != "ming":
        raise ValueError(f"{region_id}非大明辖区，不能募兵。")
    allowed, reason = is_ming_action_allowed(world, region_id, "募兵")
    if not allowed:
        raise ValueError(reason)

    army_id = _LEVY_BY_REGION.get(region_id, f"ming_levy_{region_id}")
    armies = world.setdefault("armies", {})
    gain = amount / 20.0
    # 刀4b 炮厂：募兵得红夷大炮、军械精良；刀6 造船所：募兵得水师(可走海路/登岛)。
    facs = region.get("facilities", ())
    has_foundry = "炮厂" in facs
    recruit_training = 20.0
    recruit_equipment = 40.0 if has_foundry else 25.0
    if "造船所" in facs:
        levy_mix = {"步兵": 0.6, "水师": 0.4}
    elif has_foundry:
        levy_mix = {"步兵": 0.7, "火器": 0.2, "火炮": 0.1}
    else:
        levy_mix = _LEVY_MIX

    army = armies.get(army_id)
    if army is None:
        army = {
            "id": army_id, "name": f"{region_id}乡勇", "power_id": "ming",
            "location": region_id, "commander_id": None,
            "manpower": gain, "base_manpower": gain,
            "training": recruit_training, "equipment": recruit_equipment,
            "supply": 50.0, "morale": 45.0, "loyalty": 50.0, "mobility": 30.0,
            "fatigue": 0.0, "arrears": 0.0, "status": "active",
            "unit_mix": dict(levy_mix), "tags": ("ming", "levy"), "last_logistics": None,
        }
        armies[army_id] = army
    else:
        old = army["manpower"]
        total = old + gain
        if total > 0:
            army["training"] = (army["training"] * old + recruit_training * gain) / total
            army["equipment"] = (army["equipment"] * old + recruit_equipment * gain) / total
            army["unit_mix"] = _blend_mix(_mix_of(army), old, levy_mix, gain)  # 新兵稀释/炮厂掺火炮
        army["manpower"] = total
        army["base_manpower"] = max(float(army.get("base_manpower", 0.0)), total)  # 募兵抬高恢复上限
        army["status"] = "active"

    region["unrest"] = clamp(region.get("unrest", 0.0) + amount * 0.03)
    region["misery"] = min(160.0, region.get("misery", 0.0) + amount * 0.02)
    return f"已在{region_id}募兵 {amount}（{army['name']}增至 {army['manpower']:.1f}）。"


# ── 分兵 / 合兵（通用军事操作——明 / 后金 / 流寇 皆可，作用于任意军队）────────────────
SPLIT_MIN_SIZE = 8.0  # 分兵后两边都至少留这么多兵（防过度细分成无用碎兵）
_DETACH_FIELDS = ("training", "equipment", "supply", "morale", "loyalty", "mobility", "fatigue")


def _next_detachment_id(world: dict[str, Any], power_id: str) -> str:
    armies = world.get("armies", {})
    n = 1
    while f"{power_id}_det_{n}" in armies:
        n += 1
    return f"{power_id}_det_{n}"


def split_army(world: dict[str, Any], source_name: str, amount: int) -> str:
    """分兵：从源军分出 amount 兵力，成立一支同质量、同地、同势力的新偏师（覆盖多个方向）。

    偏师质量(训练/军械/士气…)继承源军（同一批兵）；源军与偏师都须 ≥ SPLIT_MIN_SIZE（防细分）。
    通用：偏师 power_id = 源军 power_id（明分出明、后金分出后金、流寇分出流寇）。
    """
    _, src = _active_army(world, source_name)
    amount = float(amount)
    if amount < SPLIT_MIN_SIZE:
        raise ValueError(f"分兵至少 {int(SPLIT_MIN_SIZE)}。")
    remaining = float(src.get("manpower", 0.0)) - amount
    if remaining < SPLIT_MIN_SIZE:
        raise ValueError(
            f"{src.get('name')}兵力不足以分出 {int(amount)}（分后两边都须 ≥ {int(SPLIT_MIN_SIZE)}）。"
        )
    power_id = str(src.get("power_id", "ming"))
    det_id = _next_detachment_id(world, power_id)
    det: dict[str, Any] = {
        "id": det_id,
        "name": f"{src.get('name', power_id)}偏师{det_id.rsplit('_', 1)[-1]}",
        "power_id": power_id,
        "location": src.get("location"),
        "commander_id": None,
        "manpower": amount,
        "base_manpower": amount,
        "arrears": 0.0,
        "status": "active",
        "unit_mix": _mix_of(src),  # 偏师继承源军兵种构成（同一批兵）
        "garrison_months": int(src.get("garrison_months", 0)),  # 同一批受训兵
        "skills": tuple(src.get("skills", ())),                 # 协同等练度 carry 给偏师
        "cannon_lag": int(src.get("cannon_lag", 0)),            # 炮的到场状态同源军
        "tags": tuple(src.get("tags", ())),
        "last_logistics": None,
        # 兵源账本跟兵走：源军若是义务兵(受人口硬顶)，偏师同样是，不能靠分兵洗成无上限现银兵。
        "manpower_model": src.get("manpower_model", "cash"),
        "ledger_id": src.get("ledger_id"),
    }
    for field in _DETACH_FIELDS:
        det[field] = float(src.get(field, 0.0))  # 质量继承源军
    src["manpower"] = remaining
    world.setdefault("armies", {})[det_id] = det
    return f"已分兵：{src.get('name')}分出 {int(amount)} 成立{det['name']}（{src.get('name')}余 {int(remaining)}）。"


def merge_army(world: dict[str, Any], name_a: str, name_b: str) -> str:
    """合兵：同势力 + 同地 + 皆 active 的两军合一。质量按兵力加权平均（新兵并进老兵会稍稀释=软代价）。"""
    a_id, a = _active_army(world, name_a)
    b_id, b = _active_army(world, name_b)
    if a_id == b_id:
        raise ValueError("不能与自身合兵。")
    if a.get("power_id") != b.get("power_id"):
        raise ValueError("不同势力的军队不能合兵。")
    if a.get("location") != b.get("location"):
        raise ValueError("两军不在同一地区，不能合兵。")
    if a.get("manpower_model", "cash") != b.get("manpower_model", "cash"):
        raise ValueError("不同兵源制度（义务兵/现银/裹挟）的军队不能无损合兵。")
    ma, mb = float(a.get("manpower", 0.0)), float(b.get("manpower", 0.0))
    total = ma + mb
    if total <= 0.0:
        raise ValueError("无兵可合。")
    # 军A(第一参数)恒为存活者、吸收军B（"合兵 <主> <从>"，存活 id 可预测）。质量按兵力加权平均。
    for field in _DETACH_FIELDS:
        a[field] = (float(a.get(field, 0.0)) * ma + float(b.get(field, 0.0)) * mb) / total
    a["unit_mix"] = _blend_mix(_mix_of(a), ma, _mix_of(b), mb)  # 兵种构成按兵力加权
    a["arrears"] = float(a.get("arrears", 0.0)) + float(b.get("arrears", 0.0))
    a["manpower"] = total
    a["status"] = "active"
    # 刀8b M1：军B消亡前先卸任其主将 + 指挥组，否则那些人挂在一个已删除的 army_id 上
    # 变成悬空引用（既不能再被派、也不会被系统自动摘掉）。卸任落 personnel_log 供审计。
    unassigned: list[str] = []
    b_commander = b.get("commander_id")
    if b_commander:
        unassigned.append(str(b_commander))
    group = b.get("command_group")
    if isinstance(group, dict):
        unassigned.extend(str(pid) for pid in group.values() if pid)
    for person_id in unassigned:
        world.setdefault("personnel_log", []).append({
            "month": int(world.get("month", 0)),
            "action": "army_merged_unassigned",
            "office_id": None,
            "person_id": person_id,
            "army_id": b_id,
            "ok": True,
            "errors": [],
        })
    del world["armies"][b_id]
    return f"已合兵：{b.get('name')} 并入 {a.get('name')}（兵力 {int(total)}）。"
