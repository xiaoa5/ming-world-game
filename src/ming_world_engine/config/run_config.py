"""Versioned, serializable run-configuration snapshots."""

from __future__ import annotations

from collections.abc import Mapping, MutableMapping
from copy import deepcopy
from types import MappingProxyType
from typing import Any

from .features import FEATURE_NAMES, FEATURE_REGISTRY, validate_feature_overrides


RUN_CONFIG_SCHEMA_VERSION = 1
RULESET_VERSION = "2026.07.control-plane.3"
DEFAULT_PROFILE_ID = "legacy_compat_v0"
DEFAULT_PROFILE_VERSION = 1
DEFAULT_SCENARIO_PACK_ID = "balanced_base"
DEFAULT_SEED = 0

RUNTIME_DEFAULTS: Mapping[str, bool | int] = MappingProxyType(
    {
        "event_layer_enabled": False,
        "interactive_campaign": False,
        "fog_level": 0,
        "liao_cost_enabled": False,
        "dushi_budget_enabled": True,
        "ai_powers_enabled": True,
        "tech_gating_enabled": False,
    }
)
RUNTIME_NAMES: tuple[str, ...] = tuple(RUNTIME_DEFAULTS)
_BOOL_RUNTIME_NAMES = frozenset(name for name in RUNTIME_NAMES if name != "fog_level")


def _require_nonempty_string(value: Any, *, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise TypeError(f"{field} must be a non-empty string")
    return value


def _validate_runtime_value(name: str, value: Any, *, context: str) -> bool | int:
    if name not in RUNTIME_DEFAULTS:
        raise ValueError(f"unknown runtime setting: {name!r}")
    if name in _BOOL_RUNTIME_NAMES:
        if type(value) is not bool:
            raise TypeError(f"{context}[{name!r}] must be a bool")
        return value
    if type(value) is not int or value < 0:
        raise TypeError(f"{context}['fog_level'] must be a non-negative int")
    return value


def validate_runtime_settings(
    settings: Mapping[str, Any] | None,
    *,
    context: str = "runtime settings",
    require_complete: bool = False,
) -> dict[str, bool | int]:
    """Validate and copy a sparse or complete runtime-setting map."""

    if settings is None:
        settings = {}
    if not isinstance(settings, Mapping):
        raise TypeError(f"{context} must be a mapping")
    unknown = set(settings).difference(RUNTIME_NAMES)
    if unknown:
        raise ValueError(f"unknown runtime settings: {sorted(unknown)!r}")
    if require_complete and set(settings) != set(RUNTIME_NAMES):
        missing = sorted(set(RUNTIME_NAMES).difference(settings))
        raise ValueError(f"{context} is missing runtime settings: {missing!r}")
    validated = {
        name: _validate_runtime_value(name, value, context=context)
        for name, value in settings.items()
    }
    if require_complete:
        return {name: validated[name] for name in RUNTIME_NAMES}
    return validated


def _validate_complete_feature_map(
    settings: Mapping[str, Any],
    *,
    context: str,
) -> dict[str, bool]:
    if not isinstance(settings, Mapping):
        raise TypeError(f"{context} must be a mapping")
    if set(settings) != set(FEATURE_NAMES):
        missing = sorted(set(FEATURE_NAMES).difference(settings))
        unknown = sorted(set(settings).difference(FEATURE_NAMES))
        raise ValueError(
            f"{context} must contain exactly the feature registry; "
            f"missing={missing!r}, unknown={unknown!r}"
        )
    validated = validate_feature_overrides(settings, context=context)
    return {name: validated[name] for name in FEATURE_NAMES}


def build_run_config(
    *,
    profile_id: str = DEFAULT_PROFILE_ID,
    profile_version: int = DEFAULT_PROFILE_VERSION,
    scenario_pack_id: str = DEFAULT_SCENARIO_PACK_ID,
    seed: int = DEFAULT_SEED,
    feature_defaults: Mapping[str, Any] | None = None,
    runtime_defaults: Mapping[str, Any] | None = None,
    feature_overrides: Mapping[str, Any] | None = None,
    runtime_overrides: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Resolve immutable defaults plus sparse overrides into a plain snapshot."""

    profile_id = _require_nonempty_string(profile_id, field="profile_id")
    scenario_pack_id = _require_nonempty_string(
        scenario_pack_id, field="scenario_pack_id"
    )
    if type(profile_version) is not int or profile_version < 1:
        raise TypeError("profile_version must be a positive int")
    if type(seed) is not int:
        raise TypeError("seed must be an int")

    if feature_defaults is None:
        effective_features = {
            name: FEATURE_REGISTRY[name].default_enabled for name in FEATURE_NAMES
        }
    else:
        effective_features = _validate_complete_feature_map(
            feature_defaults, context="feature defaults"
        )
    resolved_feature_overrides = validate_feature_overrides(feature_overrides)
    effective_features.update(resolved_feature_overrides)

    if runtime_defaults is None:
        effective_runtime = dict(RUNTIME_DEFAULTS)
    else:
        effective_runtime = validate_runtime_settings(
            runtime_defaults,
            context="runtime defaults",
            require_complete=True,
        )
    resolved_runtime_overrides = validate_runtime_settings(runtime_overrides)
    effective_runtime.update(resolved_runtime_overrides)

    return {
        "schema_version": RUN_CONFIG_SCHEMA_VERSION,
        "ruleset_version": RULESET_VERSION,
        "profile_id": profile_id,
        "profile_version": profile_version,
        "scenario_pack_id": scenario_pack_id,
        "seed": seed,
        "feature_overrides": resolved_feature_overrides,
        "runtime_overrides": resolved_runtime_overrides,
        "effective_features": effective_features,
        "effective_runtime": effective_runtime,
    }


def validate_run_config(config: Mapping[str, Any]) -> None:
    """Reject malformed or internally inconsistent current-schema snapshots."""

    if not isinstance(config, Mapping):
        raise TypeError("run config must be a mapping")
    if (
        type(config.get("schema_version")) is not int
        or config["schema_version"] != RUN_CONFIG_SCHEMA_VERSION
    ):
        raise ValueError(
            f"unsupported run-config schema version: {config.get('schema_version')!r}"
        )
    if config.get("ruleset_version") != RULESET_VERSION:
        raise ValueError(f"unsupported ruleset version: {config.get('ruleset_version')!r}")
    _require_nonempty_string(config.get("profile_id"), field="profile_id")
    _require_nonempty_string(config.get("scenario_pack_id"), field="scenario_pack_id")
    if type(config.get("profile_version")) is not int or config["profile_version"] < 1:
        raise TypeError("profile_version must be a positive int")
    if type(config.get("seed")) is not int:
        raise TypeError("seed must be an int")

    overrides = validate_feature_overrides(config.get("feature_overrides"))
    effective_features = _validate_complete_feature_map(
        config.get("effective_features"), context="effective features"
    )
    runtime_overrides = validate_runtime_settings(config.get("runtime_overrides"))
    effective_runtime = validate_runtime_settings(
        config.get("effective_runtime"),
        context="effective runtime",
        require_complete=True,
    )
    for name, enabled in overrides.items():
        if effective_features[name] is not enabled:
            raise ValueError(f"feature override {name!r} disagrees with effective value")
    for name, value in runtime_overrides.items():
        if effective_runtime[name] != value:
            raise ValueError(f"runtime override {name!r} disagrees with effective value")


def apply_run_config(
    world: MutableMapping[str, Any],
    config: Mapping[str, Any],
    *,
    project_runtime: bool = True,
) -> dict[str, Any]:
    """Install a validated, detached config snapshot on a world under construction."""

    validate_run_config(config)
    snapshot = deepcopy(dict(config))
    world["run_config"] = snapshot
    world["features"] = dict(snapshot["feature_overrides"])
    if project_runtime:
        world.update(snapshot["effective_runtime"])
    return snapshot


def ensure_run_config(
    world: MutableMapping[str, Any],
    *,
    scenario_pack_id: str | None = None,
    seed: int | None = None,
) -> dict[str, Any]:
    """Migrate a legacy world without touching gameplay stocks, packs, or RNG."""

    existing = world.get("run_config")
    if existing is not None:
        validate_run_config(existing)
        if scenario_pack_id is not None and existing["scenario_pack_id"] != scenario_pack_id:
            raise ValueError("existing run config has a different scenario_pack_id")
        if seed is not None and existing["seed"] != seed:
            raise ValueError("existing run config has a different seed")
        if world.get("features", {}) != existing["feature_overrides"]:
            raise ValueError("world feature overrides disagree with run config")
        return existing

    raw_features = world.get("features", {})
    if not isinstance(raw_features, Mapping):
        raise TypeError("world['features'] must be a mapping")
    known_features = {
        name: value for name, value in raw_features.items() if name in FEATURE_REGISTRY
    }
    unknown_features = {
        name: deepcopy(value)
        for name, value in raw_features.items()
        if name not in FEATURE_REGISTRY
    }
    known_features = validate_feature_overrides(
        known_features, context="legacy feature overrides"
    )

    runtime_overrides: dict[str, bool | int] = {}
    for name, default in RUNTIME_DEFAULTS.items():
        if name not in world:
            continue
        value = _validate_runtime_value(
            name, world[name], context="legacy runtime settings"
        )
        if value != default:
            runtime_overrides[name] = value

    experiment = world.get("experiment")
    inferred_scenario_pack_id = (
        experiment.get("pack_id") if isinstance(experiment, Mapping) else None
    )
    resolved_scenario_pack_id = (
        scenario_pack_id
        if scenario_pack_id is not None
        else inferred_scenario_pack_id or DEFAULT_SCENARIO_PACK_ID
    )
    resolved_seed = world.get("seed", DEFAULT_SEED) if seed is None else seed
    config = build_run_config(
        scenario_pack_id=resolved_scenario_pack_id,
        seed=resolved_seed,
        feature_overrides=known_features,
        runtime_overrides=runtime_overrides,
    )
    config["legacy_migrated"] = True
    config["legacy_unknown_feature_overrides"] = unknown_features
    world["run_config"] = config
    world["features"] = dict(known_features)
    return config


def _mutable_world_config(world: MutableMapping[str, Any]) -> dict[str, Any]:
    config = ensure_run_config(world)
    if not isinstance(config, dict):
        raise TypeError("world['run_config'] must be a mutable plain dict")
    return config


def _record_debug_config_change(
    config: dict[str, Any],
    *,
    month: int,
    surface: str,
    name: str,
    old: bool | int,
    new: bool | int,
    reason: str,
) -> None:
    if old == new:
        return
    log = config.setdefault("config_change_log", [])
    if not isinstance(log, list):
        raise TypeError("run_config['config_change_log'] must be a list")
    log.append(
        {
            "month": month,
            surface: name,
            "old": old,
            "new": new,
            "reason": str(reason),
        }
    )


def set_feature_override_for_debug(
    world: MutableMapping[str, Any],
    name: str,
    enabled: bool,
    *,
    reason: str = "",
) -> dict[str, Any]:
    """Change one future-facing gate explicitly; historical state is untouched."""

    override = validate_feature_overrides(
        {name: enabled}, context="debug feature override"
    )
    config = _mutable_world_config(world)
    old = config["effective_features"][name]
    config["feature_overrides"][name] = override[name]
    config["effective_features"][name] = override[name]
    world["features"] = dict(config["feature_overrides"])
    _record_debug_config_change(
        config,
        month=int(world.get("month", 0) or 0),
        surface="feature",
        name=name,
        old=old,
        new=override[name],
        reason=reason,
    )
    return config


def set_runtime_override_for_debug(
    world: MutableMapping[str, Any],
    name: str,
    value: bool | int,
    *,
    reason: str = "",
) -> dict[str, Any]:
    """Synchronize one debug runtime override with its legacy flat mirror."""

    override = validate_runtime_settings(
        {name: value}, context="debug runtime override"
    )
    config = _mutable_world_config(world)
    old = config["effective_runtime"][name]
    config["runtime_overrides"][name] = override[name]
    config["effective_runtime"][name] = override[name]
    # Always repair the compatibility mirror, even when the effective value did
    # not change and therefore does not warrant another change-log entry.
    world[name] = override[name]
    _record_debug_config_change(
        config,
        month=int(world.get("month", 0) or 0),
        surface="runtime",
        name=name,
        old=old,
        new=override[name],
        reason=reason,
    )
    return config
