"""Forbidden-token checks for blind decision contexts.

These helpers are for tests and debug validation. They must not be applied to
canonical player-facing or historical-renderer text.
"""

from __future__ import annotations

from ming_world_engine.domain.characters import minimal_characters
from ming_world_engine.domain.offices import OFFICE_ORDER

# 手维护的时代/国家/兵器触发词(这些不在 offices/characters 注册表里,只能手列)。
_BASE_HISTORICAL_TOKENS: tuple[str, ...] = (
    "明",
    "大明",
    "崇祯",
    "后金",
    "满洲",
    "清",
    "李自成",
    "张献忠",
    "陕西",
    "河南",
    "辽东",
    "关宁",
    "孙传庭",
    "袁崇焕",
    "毛文龙",
    "红衣大炮",
    "红夷大炮",
    "努尔哈赤",
    "皇太极",
    "东江",
    "皮岛",
    "山海关",
    "ming",
    "houjin",
    "guanning",
    "shaanxi",
    "henan",
    "liaodong",
    "dongjiang",
    "pidao",
    "shanhaiguan",
)

_BASE_DECISION_EXTRA: tuple[str, ...] = (
    "皇帝",
    "内阁",
    "首辅",
    "票拟",
    "旨意",
    "户部",
    "兵部",
    "司礼监",
    "Ming",
    "Houjin",
    "Jurchen",
    "Manchu",
    "Qing",
    "Li Zicheng",
    "Shaanxi",
    "Liaodong",
    "Guanning",
)


def _dedup(*groups: tuple[str, ...]) -> tuple[str, ...]:
    seen: dict[str, None] = {}
    for group in groups:
        for token in group:
            clean = str(token).strip()
            if len(clean) >= 2:  # 去单字,防误伤合法别名/角色英文词
                seen.setdefault(clean, None)
    return tuple(seen)


def _character_name_tokens() -> tuple[str, ...]:
    # 人名锚点(徐光启/卢象升/毕自严/祖大寿…)自动入禁词,避免手维护漏项。
    return tuple(str(c.name).strip() for c in minimal_characters().values())


def _office_title_tokens() -> tuple[str, ...]:
    # 官职正名(吏部尚书/巡抚/督师/总兵/布政使…)自动入决策禁词。
    return tuple(str(office_id).strip() for office_id in OFFICE_ORDER)


# R1:禁词从注册表程序化生成 = 安全网随刀7 新增的人/职自动扩展,不再手维护漏项。
FORBIDDEN_HISTORICAL_TOKENS: tuple[str, ...] = _dedup(
    _BASE_HISTORICAL_TOKENS,
    _character_name_tokens(),
)

FORBIDDEN_DECISION_TOKENS: tuple[str, ...] = _dedup(
    FORBIDDEN_HISTORICAL_TOKENS,
    _BASE_DECISION_EXTRA,
    _office_title_tokens(),
)


def assert_no_forbidden_tokens(text: str, *, allowed: list[str] | None = None) -> None:
    """Raise AssertionError if `text` contains a forbidden historical token."""

    haystack = str(text)
    allowed_set = set(allowed or ())
    lower_haystack = haystack.lower()
    found: list[str] = []
    for token in FORBIDDEN_HISTORICAL_TOKENS:
        if token in allowed_set:
            continue
        if token.isascii():
            if token.lower() in lower_haystack:
                found.append(token)
        elif token in haystack:
            found.append(token)
    if found:
        raise AssertionError(f"forbidden historical tokens in blind text: {', '.join(found)}")


def assert_no_forbidden_decision_tokens(text: str, *, allowed: list[str] | None = None) -> None:
    """Raise AssertionError if a blind decision prompt leaks setting tokens."""

    haystack = str(text)
    allowed_set = set(allowed or ())
    lower_haystack = haystack.lower()
    found: list[str] = []
    for token in FORBIDDEN_DECISION_TOKENS:
        if token in allowed_set:
            continue
        if token.isascii():
            if token.lower() in lower_haystack:
                found.append(token)
        elif token in haystack:
            found.append(token)
    if found:
        raise AssertionError(f"forbidden decision tokens in blind text: {', '.join(dict.fromkeys(found))}")


__all__ = [
    "FORBIDDEN_DECISION_TOKENS",
    "FORBIDDEN_HISTORICAL_TOKENS",
    "assert_no_forbidden_decision_tokens",
    "assert_no_forbidden_tokens",
]
