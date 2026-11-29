"""Detached strict V2 restoration; V1 remains inspection-only."""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
import random
from typing import Any

from ming_world_engine.court.runtime import PlayerCourtRuntimeSession
from ming_world_engine.debugging.snapshot import debug_snapshot
from ming_world_engine.player.delegation_month_runtime import DelegationMonthRuntimeSession
from ming_world_engine.player.delegation_runtime import PlayerDelegationRuntimeSession
from ming_world_engine.player.deliberation_runtime import PlayerDeliberationRuntimeSession
from ming_world_engine.player.session import PlayerSession
from ming_world_engine.scenarios.default import MING_ADMIN_REGION_IDS

from .mwesave import SaveInspection, canonical_json_bytes
from .mwesave_v2 import validate_supported_documents
from .save_codec_v2 import capture_save_documents_v2, decode_documents_v2, encode_value_v2
from .load_semantics import validate_decoded_continuation
from .save_codec import (
    COURT_RUNTIME_SAVED_FIELDS, DELEGATION_RUNTIME_SAVED_FIELDS,
    DELIBERATION_RUNTIME_SAVED_FIELDS, PLAYER_SESSION_SAVED_FIELDS,
    SaveCodecError,
)


@dataclass(frozen=True, slots=True)
class RestoredPlayerState:
    """Five detached state owners, private until a Host atomic commit."""

    player: PlayerSession
    court: PlayerCourtRuntimeSession
    deliberation: PlayerDeliberationRuntimeSession
    delegation: PlayerDelegationRuntimeSession
    delegation_month: DelegationMonthRuntimeSession

    def documents(self) -> dict[str, dict[str, Any]]:
        return capture_save_documents_v2(
            self.player, self.court, self.deliberation, self.delegation,
            self.delegation_month,
        )


@dataclass(frozen=True, slots=True)
class LoadedPlayerBundle:
    state: RestoredPlayerState
    inspection: SaveInspection
    source_commit: str | None


def _restore_region_aliases(world: dict[str, Any]) -> None:
    """Rebuild the engine's fixed administrative view, not new world truth.

    V2 owns insertion order. The static registry owns only region identity.
    Values AND nested orders must already agree; arbitrary equal maps are not
    merged. Assignment to existing keys retains saved province iteration order.
    """

    regions, provinces = world.get("regions"), world.get("provinces")
    if type(regions) is not dict or type(provinces) is not dict:
        raise SaveCodecError("region authority and administrative view are required")
    if set(provinces) != set(MING_ADMIN_REGION_IDS):
        raise SaveCodecError("administrative region inventory differs from the ruleset")
    for name in MING_ADMIN_REGION_IDS:
        if name not in regions or canonical_json_bytes(encode_value_v2(provinces[name])) != canonical_json_bytes(encode_value_v2(regions[name])):
            raise SaveCodecError("administrative view differs from region authority")
    for name in provinces:
        provinces[name] = regions[name]


def load_player_bundle(data: bytes) -> LoadedPlayerBundle:
    """Read a bounded immutable V2 input into independent continuation owners.

    All construction is operation-scoped. No observer reset, initialization,
    reducer, judgment, authorization or RNG draw occurs. The before/after
    canonical payload proof also detects any derived-projection mutation.
    """

    validated = validate_supported_documents(data, strict_load=True)
    documents = validated.documents
    values = decode_documents_v2(documents)
    validate_decoded_continuation(values)
    rng_record = values["state/rng.json"]
    rng = random.Random(0)
    rng.setstate((
        rng_record["state_version"], tuple(rng_record["state_vector"]),
        rng_record["gauss_next"],
    ))
    world = values["state/world.json"]["world"]
    _restore_region_aliases(world)
    player_record = values["state/player_session.json"]
    player = PlayerSession(
        world=world, rng=rng, debug=debug_snapshot(world, [], []),
        **{key: player_record[key] for key in PLAYER_SESSION_SAVED_FIELDS},
    )
    court_record = values["runtime/court.json"]
    court = PlayerCourtRuntimeSession(
        **{key: court_record[key] for key in COURT_RUNTIME_SAVED_FIELDS},
    )
    deliberation_record = values["runtime/deliberation.json"]
    deliberation = PlayerDeliberationRuntimeSession(
        **{key: deliberation_record[key] for key in DELIBERATION_RUNTIME_SAVED_FIELDS},
    )
    delegation_record = values["runtime/delegation.json"]
    delegation = PlayerDelegationRuntimeSession(
        **{key: delegation_record[key] for key in DELEGATION_RUNTIME_SAVED_FIELDS},
    )
    month_record = values["runtime/delegation_month.json"]
    month = DelegationMonthRuntimeSession(
        memo_limit=month_record["memo_limit"],
        summary_limit=month_record["summary_limit"],
        _plan_memos=OrderedDict(
            (row["scope_token"], row["memo"]) for row in month_record["plan_memos"]
        ),
        _public_summaries=month_record["public_summaries"],
    )
    state = RestoredPlayerState(player, court, deliberation, delegation, month)
    if canonical_json_bytes(state.documents()) != canonical_json_bytes(documents):
        raise SaveCodecError("restored continuation differs from validated V2 payloads")
    return LoadedPlayerBundle(state, validated.inspection, validated.source_commit)


__all__ = ["LoadedPlayerBundle", "RestoredPlayerState", "load_player_bundle"]
