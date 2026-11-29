"""Complete, identity-preserving PlayerSession rollback snapshots."""

from __future__ import annotations

from collections import OrderedDict
from copy import deepcopy
from dataclasses import dataclass, fields
from typing import Any

from ming_world_engine.player.session import PlayerSession
from ming_world_engine.simulation.fingerprint import canonical_gameplay_hash


@dataclass(slots=True)
class PlayerSessionSnapshot:
    """Capture every PlayerSession field without serializing the session."""

    world_ref: dict[str, Any]
    world: dict[str, Any]
    world_hash: str
    rng_ref: Any
    rng_state: object
    other_refs: dict[str, Any]
    other_values: dict[str, Any]

    @classmethod
    def capture(cls, session: PlayerSession) -> "PlayerSessionSnapshot":
        names = [item.name for item in fields(session) if item.name not in {"world", "rng"}]
        return cls(
            world_ref=session.world,
            world=deepcopy(session.world),
            world_hash=canonical_gameplay_hash(session.world),
            rng_ref=session.rng,
            rng_state=session.rng.getstate(),
            other_refs={name: getattr(session, name) for name in names},
            other_values={name: deepcopy(getattr(session, name)) for name in names},
        )

    def changed_except(
        self,
        session: PlayerSession,
        *,
        allowed_fields: frozenset[str] = frozenset(),
    ) -> bool:
        """Report drift while ignoring explicitly allowed non-world fields."""

        try:
            if (
                session.world is not self.world_ref
                or session.world != self.world
                or canonical_gameplay_hash(session.world) != self.world_hash
                or session.rng is not self.rng_ref
                or session.rng.getstate() != self.rng_state
            ):
                return True
        except Exception:
            return True
        for name, expected in self.other_values.items():
            if name in allowed_fields:
                continue
            current = getattr(session, name)
            original = self.other_refs[name]
            if current != expected:
                return True
            if isinstance(original, (list, dict, OrderedDict)) and current is not original:
                return True
        return False

    def changed(self, session: PlayerSession) -> bool:
        return self.changed_except(session)

    @staticmethod
    def _restore_mutable(original: Any, value: Any) -> Any:
        detached = deepcopy(value)
        if isinstance(original, list) and isinstance(detached, list):
            original[:] = detached
            return original
        if isinstance(original, (dict, OrderedDict)) and isinstance(detached, dict):
            original.clear()
            original.update(detached)
            return original
        return detached

    def restore(self, session: PlayerSession) -> None:
        self.world_ref.clear()
        self.world_ref.update(deepcopy(self.world))
        session.world = self.world_ref
        self.rng_ref.setstate(self.rng_state)
        session.rng = self.rng_ref
        for name, value in self.other_values.items():
            setattr(
                session,
                name,
                self._restore_mutable(self.other_refs[name], value),
            )


__all__ = ["PlayerSessionSnapshot"]
