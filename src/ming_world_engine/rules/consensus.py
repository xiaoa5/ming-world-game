from __future__ import annotations

from ming_world_engine.config import feature_enabled
from ming_world_engine.rules._shared import clamp


# PR-006 基准共识代价（每道旨意对朝廷共识的基础影响）；PR-007 的危机窗口在此之上调制。
BASE_CONSENSUS_DELTAS: dict[str, dict[str, float]] = {
    "加税": {"reform": 0.5, "orthodoxy": -1.0},      # 推改革风、伤礼法
    "增饷": {"orthodoxy": 0.3},                       # 补军饷是正当支出
    "赈济": {"orthodoxy": 1.2},                       # 仁政，最托礼法正当性
    "剿匪": {"orthodoxy": -0.3},                      # 名义正当但扰民
    "军事封锁": {"orthodoxy": -1.0},                  # 有效但残酷、易被视为扰民
    "裁驿": {"reform": 0.3, "orthodoxy": -1.5},       # 省财但断治理网
    "核账": {"reform": 1.5, "orthodoxy": -0.5},       # 推改革但触官场
    "派太监": {"eunuch_tolerance": -3.0, "orthodoxy": -1.0},  # 能办事但坏外廷共识
    "整顿财税": {"reform": 1.0, "orthodoxy": -0.8},   # A4：长期财政改革，推改革风、触祖制
    "招抚": {"reform": 0.5, "orthodoxy": -0.5},        # 招安流寇：务实可行，但主战/祖制派视为示弱
    # PR-024 改革旨意：推改革风、触既得利益（缙绅/宗藩）。注意：这只是【共识层基础代价】，
    # 不是缙绅/宗藩的【主动反扑/阻力】——那是 ③ 共识/LLM 层的活，本轨道推迟。
    "清丈": {"reform": 2.0, "orthodoxy": -1.8},        # 重推改革、狠触缙绅（张居正的招，死后被反杀）
    "核优免": {"reform": 1.5, "orthodoxy": -1.2},      # 核诡寄/投献，触缙绅
    "裁宗禄": {"reform": 1.5, "orthodoxy": -2.5},      # 动皇帝亲戚，最伤礼法正当性
}


def crisis_modifier(
    world: dict, kind: str, province_name: str | None, deltas: dict[str, float]
) -> None:
    """PR-007 危机窗口：外部冲击只调制【共识代价曲线】，绝不动物质代价（anti-exploit）。
    国难之际，非常手段更易被朝议理解为权宜——惩罚减、增益升。糙阈值/系数，待 playtest 调。"""
    liao_pressure = world["liao"]["pressure"]
    treasury = world["treasury"]
    rebel = 0.0
    if province_name in world["provinces"]:
        rebel = world["provinces"][province_name]["rebel_power"]

    if liao_pressure > 60:  # 辽饷崩坏：查饷/补饷被理解为权宜
        if kind == "派太监":
            if deltas.get("orthodoxy", 0.0) < 0:
                deltas["orthodoxy"] *= 0.75
            if deltas.get("eunuch_tolerance", 0.0) < 0:
                deltas["eunuch_tolerance"] *= 0.75
        elif kind == "增饷":
            deltas["orthodoxy"] = deltas.get("orthodoxy", 0.0) + 0.5
        elif kind == "核账":
            deltas["reform"] = deltas.get("reform", 0.0) + 0.5

    if rebel > 50 and kind in ("军事封锁", "剿匪"):  # 流寇成势：非常之兵更被接受
        if deltas.get("orthodoxy", 0.0) < 0:
            deltas["orthodoxy"] *= 0.5

    if treasury < 80 and kind in ("核账", "加税"):  # 府库将罄：财政改革更被接受
        deltas["reform"] = deltas.get("reform", 0.0) + 0.5


def apply_consensus_effect(
    world: dict, kind: str, province_name: str | None, factor: float
) -> None:
    """PR-006 共识层 + PR-007 危机调制：旨意成功执行后改朝廷共识/官僚合作。
    只在旨意确实执行后调用（空过/库银不足已 early-return，不会误计）。"""
    if not feature_enabled(world, "consensus_effects"):
        return
    c = world["consensus"]
    deltas = dict(BASE_CONSENSUS_DELTAS.get(kind, {}))
    crisis_modifier(world, kind, province_name, deltas)  # 危机改代价曲线、不改物质代价
    for key, delta in deltas.items():
        c[key] = clamp(c[key] + delta * factor)

    # 额外官僚合作磨损（非共识值；共识已涣散/容忍已低时追加）
    def all_officials(delta: float) -> None:
        for official in world["officials"].values():
            official["loyalty"] = clamp(official["loyalty"] + delta)

    if kind == "加税" and c["orthodoxy"] < 30:
        all_officials(-1.0)
    elif kind == "裁驿":
        all_officials(-0.5)
    elif kind == "核账":
        all_officials(-0.5)
    elif kind == "派太监" and c["eunuch_tolerance"] < 20:
        all_officials(-3.0)


__all__ = [
    "BASE_CONSENSUS_DELTAS",
    "apply_consensus_effect",
    "crisis_modifier",
]
