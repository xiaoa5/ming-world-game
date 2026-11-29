from __future__ import annotations


_MING_SIDE_POWER_IDS = frozenset({"ming", "guanning", "dongjiang_command"})


def _power_side(power_id: str) -> str:
    """势力归属侧：明方(含藩镇关宁/东江) / houjin / rebel——决定军费从哪本库扣。"""
    if power_id in _MING_SIDE_POWER_IDS:
        return "ming"
    if power_id == "houjin":
        return "houjin"
    return "rebel"


def clamp(value: float, low: float = 0.0, high: float = 100.0) -> float:
    return max(low, min(high, value))


def unrest_band(value: float) -> str:
    if value >= 80:
        return "鼎沸"
    if value >= 60:
        return "大乱"
    if value >= 40:
        return "骚动"
    if value >= 20:
        return "不稳"
    return "平静"


def rebel_band(rp: float) -> str:
    if rp > 50:
        return "已成势"
    if rp > 5:
        return "有小股"
    return "无"


def misery_band(m: float) -> str:
    if m > 80:
        return "嗷嗷待哺"
    if m > 40:
        return "困顿"
    return "尚安"


def devastation_band(d: float) -> str:
    if d > 60:
        return "重创"
    if d > 20:
        return "残破"
    return "无"


def consensus_band(value: float) -> str:
    if value >= 75:
        return "稳固"
    if value >= 50:
        return "尚可"
    if value >= 30:
        return "动摇"
    return "涣散"


def parse_amount(raw: str) -> int:
    try:
        amount = int(raw)
    except ValueError as exc:
        raise ValueError("数额必须是整数。") from exc
    if amount <= 0:
        raise ValueError("数额必须大于 0。")
    if amount > 200:
        raise ValueError("数额太大；当前草图单次上限为 200。")
    return amount


def split_orders(line: str) -> list[str]:
    """一行可下多条旨意，用 ; ； , ， 、 任意分隔；每条都各自算成本。空行=本月不下旨。"""
    text = line.strip()
    for sep in ("；", "，", "、", ","):
        text = text.replace(sep, ";")
    return [seg.strip() for seg in text.split(";") if seg.strip()]


__all__ = [
    "_MING_SIDE_POWER_IDS",
    "_power_side",
    "clamp",
    "unrest_band",
    "rebel_band",
    "misery_band",
    "devastation_band",
    "consensus_band",
    "parse_amount",
    "split_orders",
]
