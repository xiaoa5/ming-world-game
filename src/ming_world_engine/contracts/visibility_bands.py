"""Visibility-band vocabulary shared by observed consumers."""

from __future__ import annotations

UNREST_BANDS = frozenset({"鼎沸", "大乱", "骚动", "不稳", "平静"})
REBEL_BANDS = frozenset({"已成势", "有小股", "无"})
MISERY_BANDS = frozenset({"嗷嗷待哺", "困顿", "尚安"})
DEVASTATION_BANDS = frozenset({"重创", "残破", "无"})
CONSENSUS_BANDS = frozenset({"稳固", "尚可", "动摇", "涣散"})

UNKNOWN_BAND = "未明"
RUMOR_BAND = "有传闻"
FOG_SENTINEL_BANDS = frozenset({UNKNOWN_BAND, RUMOR_BAND})

SERIOUS_REBEL_BANDS = frozenset({"已成势"})
RUMOR_REBEL_BANDS = frozenset({"有传闻"})
SEVERE_MISERY_BANDS = frozenset({"嗷嗷待哺"})
SEVERE_DEVASTATION_BANDS = frozenset({"重创"})

REGION_FOG_BANDS_BY_FIELD = {
    "unrest_band": UNREST_BANDS,
    "rebel_band": REBEL_BANDS | FOG_SENTINEL_BANDS,
    "misery_band": MISERY_BANDS | frozenset({UNKNOWN_BAND}),
    "devastation_band": DEVASTATION_BANDS | frozenset({UNKNOWN_BAND}),
}

__all__ = [
    "CONSENSUS_BANDS",
    "DEVASTATION_BANDS",
    "FOG_SENTINEL_BANDS",
    "MISERY_BANDS",
    "REBEL_BANDS",
    "REGION_FOG_BANDS_BY_FIELD",
    "RUMOR_BAND",
    "RUMOR_REBEL_BANDS",
    "SERIOUS_REBEL_BANDS",
    "SEVERE_DEVASTATION_BANDS",
    "SEVERE_MISERY_BANDS",
    "UNKNOWN_BAND",
    "UNREST_BANDS",
]
