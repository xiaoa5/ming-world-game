"""Immutable, ordered world-profile presets for the feature control plane."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType

from .features import FEATURE_NAMES
from .run_config import RUNTIME_DEFAULTS


# Deliberation is an opt-in integration feature in WP07B.  Existing profiles
# must not start enabling it merely because the append-only registry grows.
_ESTABLISHED_FEATURE_NAMES: tuple[str, ...] = tuple(
    name for name in FEATURE_NAMES if name != "deliberation"
)


@dataclass(frozen=True, slots=True)
class WorldProfile:
    """A versioned set of feature and runtime defaults for new worlds."""

    id: str
    version: int
    label: str
    description: str
    status: str
    feature_defaults: Mapping[str, bool]
    runtime_defaults: Mapping[str, bool | int]


def _feature_defaults(enabled_names: tuple[str, ...]) -> Mapping[str, bool]:
    unknown = set(enabled_names).difference(FEATURE_NAMES)
    if unknown:
        raise RuntimeError(f"profile contains unknown features: {sorted(unknown)!r}")
    enabled = frozenset(enabled_names)
    return MappingProxyType({name: name in enabled for name in FEATURE_NAMES})


def _runtime_defaults(
    **overrides: bool | int,
) -> Mapping[str, bool | int]:
    unknown = set(overrides).difference(RUNTIME_DEFAULTS)
    if unknown:
        raise RuntimeError(
            f"profile contains unknown runtime settings: {sorted(unknown)!r}"
        )
    values = dict(RUNTIME_DEFAULTS)
    values.update(overrides)
    return MappingProxyType(values)


PROFILE_SPECS: tuple[WorldProfile, ...] = (
    WorldProfile(
        id="legacy_compat_v0",
        version=1,
        label="Legacy compatibility",
        description="Preserves the WP01 feature and runtime defaults.",
        status="compatibility",
        feature_defaults=_feature_defaults(_ESTABLISHED_FEATURE_NAMES),
        runtime_defaults=_runtime_defaults(),
    ),
    WorldProfile(
        id="minimal_diagnostic_v0",
        version=1,
        label="Minimal diagnostic",
        description=(
            "Disables all controlled features while retaining the legacy headless "
            "runtime baseline."
        ),
        status="diagnostic",
        feature_defaults=_feature_defaults(()),
        runtime_defaults=_runtime_defaults(),
    ),
    WorldProfile(
        id="full_simulation_v0",
        version=1,
        label="Full simulation",
        description=(
            "Enables all established simulation features and deterministic headless "
            "events; opt-in integration features remain disabled."
        ),
        status="simulation",
        feature_defaults=_feature_defaults(_ESTABLISHED_FEATURE_NAMES),
        runtime_defaults=_runtime_defaults(event_layer_enabled=True),
    ),
    WorldProfile(
        id="playable_core_candidate_v0",
        version=1,
        label="Playable core candidate",
        description=(
            "Candidate interactive preset for later playtesting; not the default."
        ),
        status="candidate",
        feature_defaults=_feature_defaults(
            (
                "capacity_caps",
                "obligation_caps",
                "arrears_mutiny",
                "consensus_effects",
            )
        ),
        runtime_defaults=_runtime_defaults(
            event_layer_enabled=True,
            interactive_campaign=True,
        ),
    ),
    WorldProfile(
        id="ming_demo_playable_v1",
        version=1,
        label="Ming demo playable",
        description=(
            "Formal playable preset with the complete deliberation-enabled "
            "configuration frozen for measurement."
        ),
        status="playable",
        feature_defaults=_feature_defaults(
            (
                "capacity_caps",
                "obligation_caps",
                "arrears_mutiny",
                "consensus_effects",
                "deliberation",
            )
        ),
        runtime_defaults=_runtime_defaults(
            event_layer_enabled=True,
            interactive_campaign=True,
        ),
    ),
)

if len({profile.id for profile in PROFILE_SPECS}) != len(PROFILE_SPECS):
    raise RuntimeError("profile registry contains duplicate ids")

PROFILE_NAMES: tuple[str, ...] = tuple(profile.id for profile in PROFILE_SPECS)
PROFILE_REGISTRY: Mapping[str, WorldProfile] = MappingProxyType(
    {profile.id: profile for profile in PROFILE_SPECS}
)


def get_profile(name: str) -> WorldProfile:
    """Return one registered profile or reject an unknown profile id."""

    try:
        return PROFILE_REGISTRY[name]
    except (KeyError, TypeError) as exc:
        raise ValueError(f"unknown profile: {name!r}") from exc
