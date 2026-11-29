"""Historical skin labels for privileged UI/rendering layers.

Decision LLM contexts must not receive HistoricalSkin data. Skins are for
surface rendering/parsing at the boundary between player-facing text and the
symbolic core.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

from ming_world_engine.domain.symbols import (
    ACTION_CORE_IDS,
    ARMY_CORE_IDS,
    CHARACTER_CORE_IDS,
    CORE_ACTION_IDS,
    CORE_WEAPON_IDS,
    POWER_CORE_IDS,
    REGION_CORE_IDS,
    WEAPON_CORE_IDS,
)


@dataclass(frozen=True)
class HistoricalSkin:
    id: str
    entity_labels: dict[str, dict[str, str]]
    action_labels: dict[str, str]
    weapon_labels: dict[str, str]


_REGION_LABELS = {core: {"zh": label, "kind": "region"} for label, core in REGION_CORE_IDS.items()}
_POWER_LABELS = {
    "P00": {"zh": "大明中央", "kind": "power"},
    "P01": {"zh": "后金", "kind": "power"},
    "P02": {"zh": "关宁军镇", "kind": "power"},
    "P03": {"zh": "东江镇", "kind": "power"},
    "P04": {"zh": "陕西流寇", "kind": "power"},
    "P05": {"zh": "李自成部", "kind": "power"},
}
_ARMY_LABELS = {
    "A00": {"zh": "京营", "kind": "army"},
    "A01": {"zh": "东江镇兵", "kind": "army"},
    "A02": {"zh": "后金主力", "kind": "army"},
    "A03": {"zh": "关宁军", "kind": "army"},
    "A04": {"zh": "李自成部", "kind": "army"},
}
_CHARACTER_LABELS = {
    "O00": {"zh": "崇祯", "kind": "character"},
    "O01": {"zh": "袁崇焕", "kind": "character"},
    "O02": {"zh": "毛文龙", "kind": "character"},
    "O03": {"zh": "孙传庭", "kind": "character"},
    "O04": {"zh": "祖大寿", "kind": "character"},
    "O05": {"zh": "皇太极", "kind": "character"},
    "O06": {"zh": "李自成", "kind": "character"},
    "O07": {"zh": "张献忠", "kind": "character"},
    "O08": {"zh": "毕自严", "kind": "character"},
    "O09": {"zh": "韩爌", "kind": "character"},
    "O10": {"zh": "王承恩", "kind": "character"},
    "O11": {"zh": "徐光启", "kind": "character"},
    "O12": {"zh": "孙承宗", "kind": "character"},
}


def late_ming_skin() -> dict[str, Any]:
    skin = HistoricalSkin(
        id="late_ming",
        entity_labels={
            **_REGION_LABELS,
            **_POWER_LABELS,
            **_ARMY_LABELS,
            **_CHARACTER_LABELS,
        },
        action_labels={core: label for label, core in ACTION_CORE_IDS.items()},
        weapon_labels={core: label for core, label in CORE_WEAPON_IDS.items()},
    )
    return asdict(skin)


def _skin(skin: dict | None) -> dict:
    return dict(skin or late_ming_skin())


def _labels(mapping: dict[str, Any]) -> dict[str, str]:
    labels: dict[str, str] = {}
    for core_id, data in mapping.items():
        if not isinstance(data, dict):
            continue
        label = str(data.get("zh", "")).strip()
        if label:
            labels[label] = str(core_id)
    return labels


def render_core_entity(core_id: str, *, skin: dict | None = None, lang: str = "zh") -> str:
    labels = _skin(skin).get("entity_labels", {})
    try:
        value = labels[str(core_id)][lang]
    except KeyError as exc:
        raise ValueError(f"unknown core entity: {core_id}") from exc
    return str(value)


def parse_surface_entity(label: str, *, skin: dict | None = None) -> str:
    clean = str(label or "").strip()
    labels = _skin(skin).get("entity_labels", {})
    if clean in labels:
        return clean
    reverse = _labels(labels)
    if clean in reverse:
        return reverse[clean]
    raise ValueError(f"unknown surface entity: {label}")


def render_core_action(action_kind: str, *, skin: dict | None = None) -> str:
    labels = _skin(skin).get("action_labels", {})
    try:
        return str(labels[str(action_kind)])
    except KeyError as exc:
        raise ValueError(f"unknown core action: {action_kind}") from exc


def parse_surface_action(label: str, *, skin: dict | None = None) -> str:
    clean = str(label or "").strip()
    labels = _skin(skin).get("action_labels", {})
    if clean in labels:
        return clean
    reverse = {str(value): str(key) for key, value in labels.items()}
    if clean in reverse:
        return reverse[clean]
    try:
        return ACTION_CORE_IDS[clean]
    except KeyError as exc:
        raise ValueError(f"unknown surface action: {label}") from exc


def render_core_weapon(weapon_kind: str, *, skin: dict | None = None) -> str:
    labels = _skin(skin).get("weapon_labels", {})
    try:
        return str(labels[str(weapon_kind)])
    except KeyError as exc:
        raise ValueError(f"unknown core weapon: {weapon_kind}") from exc


def parse_surface_weapon(label: str, *, skin: dict | None = None) -> str:
    clean = str(label or "").strip()
    labels = _skin(skin).get("weapon_labels", {})
    if clean in labels:
        return clean
    reverse = {str(value): str(key) for key, value in labels.items()}
    if clean in reverse:
        return reverse[clean]
    try:
        return WEAPON_CORE_IDS[clean]
    except KeyError as exc:
        raise ValueError(f"unknown surface weapon: {label}") from exc


__all__ = [
    "HistoricalSkin",
    "late_ming_skin",
    "parse_surface_action",
    "parse_surface_entity",
    "parse_surface_weapon",
    "render_core_action",
    "render_core_entity",
    "render_core_weapon",
]
