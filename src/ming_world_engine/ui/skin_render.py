"""Historical-skin label helpers for UI-only surfaces.

These helpers are privileged display helpers. They may render late-Ming labels
from CoreID or canonical references, but their output must not be passed into
Decision LLM contexts.
"""

from __future__ import annotations

from ming_world_engine.domain.skins import (
    render_core_action,
    render_core_entity,
    render_core_weapon,
)
from ming_world_engine.domain.symbols import (
    CORE_ACTION_IDS,
    CORE_ARMY_IDS,
    CORE_CHARACTER_IDS,
    CORE_POWER_IDS,
    CORE_REGION_IDS,
    CORE_WEAPON_IDS,
    from_core_action_kind,
    from_core_army_id,
    from_core_character_id,
    from_core_power_id,
    from_core_region_id,
    from_core_weapon_kind,
    to_core_action_kind,
    to_core_army_id,
    to_core_character_id,
    to_core_entity_id,
    to_core_power_id,
    to_core_region_id,
    to_core_weapon_kind,
)


def _clean(value: object) -> str:
    return str(value or "").strip()


def _entity_label(core_id: str, *, skin: dict | None = None) -> str:
    try:
        return render_core_entity(core_id, skin=skin)
    except ValueError:
        return core_id


def _action_label(core_kind: str, *, skin: dict | None = None) -> str:
    try:
        return render_core_action(core_kind, skin=skin)
    except ValueError:
        return core_kind


def _weapon_label(core_kind: str, *, skin: dict | None = None) -> str:
    try:
        return render_core_weapon(core_kind, skin=skin)
    except ValueError:
        return core_kind


def ui_label_for_core_id(core_id: str, *, skin: dict | None = None) -> str:
    """Render a known CoreID or abstract action/weapon kind for UI display."""

    clean = _clean(core_id)
    if clean in CORE_REGION_IDS or clean in CORE_POWER_IDS or clean in CORE_ARMY_IDS or clean in CORE_CHARACTER_IDS:
        return _entity_label(clean, skin=skin)
    if clean in CORE_ACTION_IDS:
        return _action_label(clean, skin=skin)
    if clean in CORE_WEAPON_IDS:
        return _weapon_label(clean, skin=skin)
    return clean


def ui_label_for_region(region_or_core_id: str, *, skin: dict | None = None) -> str:
    clean = _clean(region_or_core_id)
    if clean in CORE_REGION_IDS:
        return _entity_label(clean, skin=skin)
    if clean.startswith("region:"):
        clean = clean.split(":", 1)[1].strip()
    try:
        return _entity_label(to_core_region_id(clean), skin=skin)
    except ValueError:
        return _clean(region_or_core_id)


def ui_label_for_power(power_or_core_id: str, *, skin: dict | None = None) -> str:
    clean = _clean(power_or_core_id)
    if clean in CORE_POWER_IDS:
        return _entity_label(clean, skin=skin)
    if clean.startswith("power:"):
        clean = clean.split(":", 1)[1].strip()
    try:
        return _entity_label(to_core_power_id(clean), skin=skin)
    except ValueError:
        return _clean(power_or_core_id)


def ui_label_for_army(army_or_core_id: str, *, skin: dict | None = None) -> str:
    clean = _clean(army_or_core_id)
    if clean in CORE_ARMY_IDS:
        return _entity_label(clean, skin=skin)
    if clean.startswith("army:"):
        clean = clean.split(":", 1)[1].strip()
    try:
        return _entity_label(to_core_army_id(clean), skin=skin)
    except ValueError:
        return _clean(army_or_core_id)


def ui_label_for_character(character_or_core_id: str, *, skin: dict | None = None) -> str:
    clean = _clean(character_or_core_id)
    if clean in CORE_CHARACTER_IDS:
        return _entity_label(clean, skin=skin)
    for prefix in ("official:", "character:"):
        if clean.startswith(prefix):
            clean = clean.split(":", 1)[1].strip()
            break
    try:
        return _entity_label(to_core_character_id(clean), skin=skin)
    except ValueError:
        return _clean(character_or_core_id)


def ui_label_for_action(action_or_core_kind: str, *, skin: dict | None = None) -> str:
    clean = _clean(action_or_core_kind)
    if clean in CORE_ACTION_IDS:
        return _action_label(clean, skin=skin)
    try:
        return _action_label(to_core_action_kind(clean), skin=skin)
    except ValueError:
        return clean


def ui_label_for_weapon(weapon_or_core_kind: str, *, skin: dict | None = None) -> str:
    clean = _clean(weapon_or_core_kind)
    if clean in CORE_WEAPON_IDS:
        return _weapon_label(clean, skin=skin)
    try:
        return _weapon_label(to_core_weapon_kind(clean), skin=skin)
    except ValueError:
        return clean


def ui_label_for_entity(entity_ref: str, *, skin: dict | None = None) -> str:
    """Best-effort UI label for canonical or prefixed entity references."""

    clean = _clean(entity_ref)
    core_id, kind = to_core_entity_id(clean)
    if core_id:
        return ui_label_for_core_id(core_id, skin=skin)
    if kind:
        return kind
    return clean


def canonical_region_from_ui_id(region_or_core_id: str) -> str:
    clean = _clean(region_or_core_id)
    if clean in CORE_REGION_IDS:
        return from_core_region_id(clean)
    if clean.startswith("region:"):
        clean = clean.split(":", 1)[1].strip()
    return clean


def canonical_power_from_ui_id(power_or_core_id: str) -> str:
    clean = _clean(power_or_core_id)
    if clean in CORE_POWER_IDS:
        return from_core_power_id(clean)
    if clean.startswith("power:"):
        clean = clean.split(":", 1)[1].strip()
    return clean


def canonical_army_from_ui_id(army_or_core_id: str) -> str:
    clean = _clean(army_or_core_id)
    if clean in CORE_ARMY_IDS:
        return from_core_army_id(clean)
    if clean.startswith("army:"):
        clean = clean.split(":", 1)[1].strip()
    return clean


def canonical_character_from_ui_id(character_or_core_id: str) -> str:
    clean = _clean(character_or_core_id)
    if clean in CORE_CHARACTER_IDS:
        return from_core_character_id(clean)
    for prefix in ("official:", "character:"):
        if clean.startswith(prefix):
            clean = clean.split(":", 1)[1].strip()
            break
    return clean


def canonical_action_from_ui_kind(action_or_core_kind: str) -> str:
    clean = _clean(action_or_core_kind)
    if clean in CORE_ACTION_IDS:
        return from_core_action_kind(clean)
    return clean


def canonical_weapon_from_ui_kind(weapon_or_core_kind: str) -> str:
    clean = _clean(weapon_or_core_kind)
    if clean in CORE_WEAPON_IDS:
        return from_core_weapon_kind(clean)
    return clean


__all__ = [
    "canonical_action_from_ui_kind",
    "canonical_army_from_ui_id",
    "canonical_character_from_ui_id",
    "canonical_power_from_ui_id",
    "canonical_region_from_ui_id",
    "canonical_weapon_from_ui_kind",
    "ui_label_for_action",
    "ui_label_for_army",
    "ui_label_for_character",
    "ui_label_for_core_id",
    "ui_label_for_entity",
    "ui_label_for_power",
    "ui_label_for_region",
    "ui_label_for_weapon",
]
