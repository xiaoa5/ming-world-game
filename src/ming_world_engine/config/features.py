"""Canonical feature registry and pure feature-gate lookup semantics."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any


@dataclass(frozen=True, slots=True)
class FeatureSpec:
    """Stable, documentation-ready metadata for one gameplay feature gate."""

    name: str
    default_enabled: bool
    layer: str
    description: str
    off_behavior: str


FEATURE_SPECS: tuple[FeatureSpec, ...] = (
    FeatureSpec(
        "frontier_fiscal",
        True,
        "political_economy",
        "Frontier control and military pressure affect regional fiscal flows.",
        "Frontier-specific fiscal adjustments are skipped.",
    ),
    FeatureSpec(
        "frontier_likin",
        True,
        "political_economy",
        "Frontier conditions affect internal customs and likin-style revenue.",
        "Frontier-specific likin adjustments are skipped.",
    ),
    FeatureSpec(
        "gentry_flight",
        True,
        "political_economy",
        "Severe local conditions can displace gentry capital and capacity.",
        "Gentry-flight state transitions and their effects are skipped.",
    ),
    FeatureSpec(
        "conversion_friction",
        True,
        "political_economy",
        "Resource conversion is reduced by institutional friction.",
        "Conversion uses the legacy pre-friction amount.",
    ),
    FeatureSpec(
        "rebel_army_absorption",
        True,
        "rules",
        "Rebel forces absorb eligible local manpower and armed formations.",
        "Rebel absorption transfers are skipped.",
    ),
    FeatureSpec(
        "capacity_caps",
        True,
        "rules",
        "Institutional capacity limits eligible action throughput.",
        "Capacity-based action caps are skipped.",
    ),
    FeatureSpec(
        "obligation_caps",
        True,
        "rules",
        "Outstanding obligations limit eligible discretionary actions.",
        "Obligation-based action caps are skipped.",
    ),
    FeatureSpec(
        "command_group_effects",
        True,
        "rules",
        "Army command-group structure modifies military outcomes.",
        "Command-group modifiers are skipped while base army rules remain active.",
    ),
    FeatureSpec(
        "officer_battle_experience",
        True,
        "rules",
        "Officers gain battle experience and apply its downstream effects.",
        "Battle experience gains and experience-derived modifiers are skipped.",
    ),
    FeatureSpec(
        "arrears_mutiny",
        True,
        "rules",
        "Sustained military arrears can trigger frontier mutiny effects.",
        "Arrears remain recorded, but arrears-driven mutiny effects are skipped.",
    ),
    FeatureSpec(
        "consensus_effects",
        True,
        "rules",
        "Court consensus modifies eligible political and administrative outcomes.",
        "Consensus stocks remain visible, but their rule modifiers are skipped.",
    ),
    FeatureSpec(
        "deliberation",
        False,
        "deliberation",
        "Major policies can require deterministic central authorization and local cooperation.",
        "Legacy policy execution remains unchanged and requires no deliberation grant.",
    ),
)

if len({spec.name for spec in FEATURE_SPECS}) != len(FEATURE_SPECS):
    raise RuntimeError("feature registry contains duplicate names")

FEATURE_NAMES: tuple[str, ...] = tuple(spec.name for spec in FEATURE_SPECS)
FEATURE_REGISTRY: Mapping[str, FeatureSpec] = MappingProxyType(
    {spec.name: spec for spec in FEATURE_SPECS}
)


def get_feature_spec(name: str) -> FeatureSpec:
    """Return the registered specification or reject an unknown feature name."""

    try:
        return FEATURE_REGISTRY[name]
    except (KeyError, TypeError) as exc:
        raise ValueError(f"unknown feature: {name!r}") from exc


def validate_feature_overrides(
    overrides: Mapping[str, Any] | None,
    *,
    context: str = "feature overrides",
) -> dict[str, bool]:
    """Validate and copy a sparse map of registered boolean overrides."""

    if overrides is None:
        return {}
    if not isinstance(overrides, Mapping):
        raise TypeError(f"{context} must be a mapping")

    validated: dict[str, bool] = {}
    for name, enabled in overrides.items():
        get_feature_spec(name)
        if type(enabled) is not bool:
            raise TypeError(f"{context}[{name!r}] must be a bool")
        validated[name] = enabled
    return validated


def feature_enabled(world: Mapping[str, Any], name: str) -> bool:
    """Read one feature gate without filling, migrating, or mutating ``world``."""

    spec = get_feature_spec(name)
    run_config = world.get("run_config")
    if run_config is not None:
        if not isinstance(run_config, Mapping):
            raise TypeError("world['run_config'] must be a mapping")
        effective = run_config.get("effective_features")
        if not isinstance(effective, Mapping):
            raise ValueError("world['run_config']['effective_features'] must be a mapping")
        if name not in effective:
            raise ValueError(f"effective feature map is missing {name!r}")
        enabled = effective[name]
        if type(enabled) is not bool:
            raise TypeError(f"effective feature {name!r} must be a bool")
        return enabled

    overrides = world.get("features", {})
    if not isinstance(overrides, Mapping):
        raise TypeError("world['features'] must be a mapping")
    if name not in overrides:
        return spec.default_enabled
    enabled = overrides[name]
    if type(enabled) is not bool:
        raise TypeError(f"legacy feature override {name!r} must be a bool")
    return enabled
