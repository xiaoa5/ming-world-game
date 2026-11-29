from __future__ import annotations


def reform_case_strength(world: dict, kind: str) -> float:
    """PR-024 改革'占理'强度（确定性占位）——危机越深 + 朝廷越认改革，改革越能落地。返回 ~0.3~1.5。

    这是【占理评分的缝】：将来换成 LLM 占理裁断（玩家自由文本论证 → 崇祯/朝堂判道理），
    规则壳封顶不变、LLM 只在壳内做判断。本 PR 先用确定性标量占位。
    呼应 crisis_modifier 里 "treasury<80 → 财政改革更被接受"（张居正的窗口）。
    """
    c = world["consensus"]
    treasury = world["treasury"]
    crisis = 1.0 if treasury < 80 else (0.5 if treasury < 200 else 0.0)
    reform_mood = c["reform"] / 100.0
    return max(0.3, min(1.5, 0.6 + 0.6 * reform_mood + 0.3 * crisis))


__all__ = [
    "reform_case_strength",
]
