"""Deterministic construction of configured simulation worlds."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from ming_sketch import initial_world
from ming_world_engine.config.profiles import get_profile
from ming_world_engine.config.run_config import apply_run_config, build_run_config

from .experiment_packs import apply_experiment_pack, get_experiment_pack


def _assert_factory_metadata(
    world: dict[str, Any],
    *,
    profile_id: str,
    scenario_pack_id: str,
    seed: int,
) -> None:
    """Fail loudly if construction surfaces ever drift out of agreement."""

    config = world.get("run_config")
    experiment = world.get("experiment")
    experiment_log = world.get("experiment_log")
    if not isinstance(config, dict):
        raise RuntimeError("world factory did not install a run config")
    if config.get("profile_id") != profile_id:
        raise RuntimeError("world factory profile metadata is inconsistent")
    if config.get("scenario_pack_id") != scenario_pack_id:
        raise RuntimeError("world factory scenario metadata is inconsistent")
    if config.get("seed") != seed or world.get("seed") != seed:
        raise RuntimeError("world factory seed metadata is inconsistent")
    if not isinstance(experiment, dict) or experiment.get("pack_id") != scenario_pack_id:
        raise RuntimeError("scenario pack metadata is inconsistent with run config")
    if not isinstance(experiment_log, list) or len(experiment_log) != 1:
        raise RuntimeError("world factory must apply exactly one scenario pack")
    if experiment_log[0].get("pack_id") != scenario_pack_id:
        raise RuntimeError("scenario pack log is inconsistent with run config")


def create_world(
    *,
    profile_id: str = "legacy_compat_v0",
    scenario_pack_id: str = "balanced_base",
    seed: int = 0,
    feature_overrides: Mapping[str, Any] | None = None,
    runtime_overrides: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Create one detached, serializable world from orthogonal config inputs.

    Profiles select rule/runtime defaults; scenario packs modify only starting
    world parameters. Inputs are fully validated before the base world is
    created, and no RNG or remote client is constructed here.
    """

    profile = get_profile(profile_id)
    pack = get_experiment_pack(scenario_pack_id)
    config = build_run_config(
        profile_id=profile.id,
        profile_version=profile.version,
        scenario_pack_id=pack.id,
        seed=seed,
        feature_defaults=profile.feature_defaults,
        runtime_defaults=profile.runtime_defaults,
        feature_overrides=feature_overrides,
        runtime_overrides=runtime_overrides,
    )

    world = initial_world()
    apply_run_config(world, config, project_runtime=True)
    world["seed"] = seed
    apply_experiment_pack(world, pack.id)
    _assert_factory_metadata(
        world,
        profile_id=profile.id,
        scenario_pack_id=pack.id,
        seed=seed,
    )
    return world


__all__ = ["create_world"]
