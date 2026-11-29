"""Helpers for seeding minimal event-layer anchors into sketch-style worlds."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from ming_world_engine.domain import minimal_armies, minimal_characters, minimal_powers
from ming_world_engine.domain.characters import derive_competence


def ensure_minimal_event_anchors(world: dict[str, Any]) -> None:
    """Seed the minimal anchors required by package-level event rules.

    This does not change the live sketch loop. It only prepares a world dict so
    predicates and event effects can read characters, powers, event flags, and
    event logs in tests or future integration points.
    """

    characters = world.setdefault("characters", {})
    for character_id, character in minimal_characters().items():
        characters.setdefault(character_id, asdict(character))
    for character in characters.values():
        # 刀7：competence 是 ability+tags 的确定性展开，对已存在的人物也补齐。
        if isinstance(character, dict) and "competence" not in character:
            character["competence"] = derive_competence(
                character.get("ability", 50.0),
                character.get("tags", ()),
                character.get("office_type", ""),
            )

    powers = world.setdefault("powers", {})
    for power_id, power in minimal_powers().items():
        powers.setdefault(power_id, asdict(power))

    ensure_minimal_army_anchors(world)

    world.setdefault("event_log", [])
    world.setdefault("event_flags", {})
    world.setdefault("active_issues", {})
    world.setdefault("issue_log", [])
    world.setdefault("flags", {})


def ensure_minimal_army_anchors(world: dict[str, Any]) -> None:
    """Seed world["armies"] and world["battle_log"] without overwriting existing state."""

    armies = world.setdefault("armies", {})
    for army_id, army in minimal_armies().items():
        armies.setdefault(army_id, asdict(army))
    world.setdefault("battle_log", [])
