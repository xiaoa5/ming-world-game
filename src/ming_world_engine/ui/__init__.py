"""UI helper builders for debug and prototype surfaces."""

from ming_world_engine.ui.skin_render import (
    canonical_action_from_ui_kind,
    canonical_army_from_ui_id,
    canonical_character_from_ui_id,
    canonical_power_from_ui_id,
    canonical_region_from_ui_id,
    canonical_weapon_from_ui_kind,
    ui_label_for_action,
    ui_label_for_army,
    ui_label_for_character,
    ui_label_for_core_id,
    ui_label_for_entity,
    ui_label_for_power,
    ui_label_for_region,
    ui_label_for_weapon,
)
from ming_world_engine.ui.view_models import (
    band_label,
    build_army_view,
    build_character_view,
    build_map_view,
    build_power_view,
    build_region_view,
)

__all__ = [
    "band_label",
    "build_army_view",
    "build_character_view",
    "build_map_view",
    "build_power_view",
    "build_region_view",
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
