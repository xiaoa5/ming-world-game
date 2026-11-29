"""Stable asset ids for the formation-map renderer."""

from __future__ import annotations

from types import MappingProxyType


FORMATION_ASSETS = MappingProxyType(
    {
        "formation_base": "assets/maps/formation_base.png",
        "great_wall_strip": "assets/maps/great_wall_strip.png",
        "place_capital": "assets/icons/place_capital.png",
        "place_fortress": "assets/icons/place_fortress.png",
        "place_enemy_camp": "assets/icons/place_enemy_camp.png",
        "place_city": "assets/icons/place_city.png",
        "place_rich_city": "assets/icons/place_rich_city.png",
        "badge_rebel_fire": "assets/icons/badge_rebel_fire.png",
        "badge_battle": "assets/icons/badge_battle.png",
        "badge_enemy_flag": "assets/icons/badge_enemy_flag.png",
        "badge_misery": "assets/icons/badge_misery.png",
        "banner_ming": "assets/icons/banner_ming.png",
        "banner_houjin": "assets/icons/banner_houjin.png",
        "banner_rebel": "assets/icons/banner_rebel.png",
        "wall_gate": "assets/icons/wall_gate.png",
        "frame": "assets/ui/frame.png",
        "scroll_panel": "assets/ui/scroll_panel.png",
        "compass": "assets/ui/compass.png",
    }
)

REQUIRED_FORMATION_ASSET_IDS = tuple(FORMATION_ASSETS)

__all__ = ["FORMATION_ASSETS", "REQUIRED_FORMATION_ASSET_IDS"]
