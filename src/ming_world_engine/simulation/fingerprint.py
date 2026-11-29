"""Canonical, gameplay-only world projections and deterministic fingerprints."""

from __future__ import annotations

import hashlib
import json
import math
from typing import Any

from ming_world_engine.rules import EventLogEntry, event_log_entry_to_dict


_CONFIG_ONLY_TOP_LEVEL_KEYS = frozenset(
    {
        "experiment",
        "experiment_log",
        "features",
        "interactive_campaign",
        "run_config",
        "seed",
    }
)


def _key_path(path: str, key: str) -> str:
    if key.isidentifier():
        return f"{path}.{key}"
    encoded = json.dumps(key, ensure_ascii=False)
    return f"{path}[{encoded}]"


def _canonicalize(
    value: Any,
    *,
    path: str,
    active_containers: dict[int, str],
) -> Any:
    value_type = type(value)
    if value is None or value_type in (str, bool, int):
        return value
    if value_type is float:
        if not math.isfinite(value):
            raise ValueError(f"non-finite float at {path}: {value!r}")
        return value
    if isinstance(value, EventLogEntry):
        return _canonicalize(
            event_log_entry_to_dict(value),
            path=path,
            active_containers=active_containers,
        )

    if isinstance(value, dict):
        container_id = id(value)
        if container_id in active_containers:
            origin = active_containers[container_id]
            raise ValueError(f"cycle detected at {path}; container began at {origin}")
        active_containers[container_id] = path
        try:
            result: dict[str, Any] = {}
            for key, item in value.items():
                if not isinstance(key, str):
                    raise TypeError(
                        f"non-string dict key at {path}: {key!r} "
                        f"({type(key).__name__})"
                    )
                item_path = _key_path(path, key)
                if key == "_fiscal_work":
                    raise ValueError(
                        f"transient mid-step _fiscal_work state at {item_path}"
                    )
                result[str(key)] = _canonicalize(
                    item,
                    path=item_path,
                    active_containers=active_containers,
                )
            return result
        finally:
            del active_containers[container_id]

    if isinstance(value, (list, tuple)):
        container_id = id(value)
        if container_id in active_containers:
            origin = active_containers[container_id]
            raise ValueError(f"cycle detected at {path}; container began at {origin}")
        active_containers[container_id] = path
        try:
            return [
                _canonicalize(
                    item,
                    path=f"{path}[{index}]",
                    active_containers=active_containers,
                )
                for index, item in enumerate(value)
            ]
        finally:
            del active_containers[container_id]

    qualified_type = f"{value_type.__module__}.{value_type.__qualname__}"
    raise TypeError(f"unsupported canonical value at {path}: {qualified_type}")


def canonical_gameplay_projection(world: dict[str, Any]) -> dict[str, Any]:
    """Return a detached plain-data projection of gameplay-relevant world state."""

    if not isinstance(world, dict):
        raise TypeError("world must be a dict")

    gameplay_world: dict[str, Any] = {}
    for key, value in world.items():
        if not isinstance(key, str):
            raise TypeError(
                f"non-string dict key at $: {key!r} ({type(key).__name__})"
            )
        if key not in _CONFIG_ONLY_TOP_LEVEL_KEYS:
            gameplay_world[str(key)] = value

    projection = _canonicalize(
        gameplay_world,
        path="$",
        active_containers={},
    )
    if not isinstance(projection, dict):  # pragma: no cover - construction invariant
        raise RuntimeError("canonical gameplay projection must be a dict")
    return projection


def canonical_json_bytes(value: Any) -> bytes:
    """Encode supported plain data as stable UTF-8 canonical JSON bytes."""

    canonical = _canonicalize(value, path="$", active_containers={})
    return json.dumps(
        canonical,
        allow_nan=False,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")


def canonical_gameplay_hash(world: dict[str, Any]) -> str:
    """Return the lowercase SHA-256 hex digest of canonical gameplay state."""

    projection = canonical_gameplay_projection(world)
    return hashlib.sha256(canonical_json_bytes(projection)).hexdigest()


__all__ = [
    "canonical_gameplay_hash",
    "canonical_gameplay_projection",
    "canonical_json_bytes",
]
