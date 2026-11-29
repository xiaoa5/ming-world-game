"""Court advisor personas for the first LLM-first gameplay surface."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Advisor:
    id: str
    title: str
    focus: str


ADVISORS: dict[str, Advisor] = {
    "hubu": Advisor(
        id="hubu",
        title="户部尚书",
        focus="财政、税源、宗禄、辽饷、地方上缴",
    ),
    "bingbu": Advisor(
        id="bingbu",
        title="兵部尚书",
        focus="军队、后勤、辽东、后金、藩镇、防区",
    ),
    "neige": Advisor(
        id="neige",
        title="内阁首辅",
        focus="朝廷共识、改革阻力、危机优先级、政策取舍",
    ),
    "silijian": Advisor(
        id="silijian",
        title="司礼监秉笔",
        focus="内廷执行、非常手段、太监体系、快速处置",
    ),
}


def get_advisor(advisor_id: str) -> Advisor:
    try:
        return ADVISORS[advisor_id]
    except KeyError as exc:
        raise ValueError(f"unknown advisor: {advisor_id}") from exc
