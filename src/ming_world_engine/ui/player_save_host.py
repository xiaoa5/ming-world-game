"""Save-only formal Host facade for H5-A fixed-slot snapshots.

This module deliberately has no Streamlit or Player LLM runtime dependency.
It observes one coherent set of Player/Court/Deliberation/Delegation objects,
builds the closed ``.mwesave`` bundle, and delegates the only filesystem
mutation to :class:`FixedSlotStore`. Save actions never enter a gameplay
event, revision, or nonce pipeline.
"""

from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass
from typing import Any

from ming_world_engine.court.runtime import PlayerCourtRuntimeSession
from ming_world_engine.delegation import DELEGATION_STATE_KEY
from ming_world_engine.persistence.mwesave import build_mwesave, inspect_mwesave_bytes
from ming_world_engine.persistence.mwesave_v2 import (
    build_mwesave_v2, inspect_supported_mwesave_bytes,
)
from ming_world_engine.persistence.save_codec_v2 import capture_save_documents_v2
from ming_world_engine.persistence.save_codec import capture_save_documents
from ming_world_engine.persistence.slot_store import (
    FixedSlotStore,
    SLOT_IDS,
    SaveDurabilityStatus,
)
from ming_world_engine.player.chapters import chapter_status, get_chapter_spec
from ming_world_engine.player.delegation_month_runtime import DelegationMonthRuntimeSession
from ming_world_engine.player.delegation_runtime import PlayerDelegationRuntimeSession
from ming_world_engine.player.deliberation_runtime import PlayerDeliberationRuntimeSession
from ming_world_engine.player.session import PlayerSession
from ming_world_engine.rules.terminal import MING_CAPITAL_SEAT


SAVE_HOST_RECEIPT_SCHEMA = {"name": "mwe.save_host_receipt", "version": 1}
_LIVE_ORDER_STATUSES = frozenset({"active", "returning"})


@dataclass(frozen=True, slots=True)
class SavePreview:
    """Small player-safe preview; never an authority for restoration."""

    month: int
    chapter_id: str
    chapter_title: str
    chapter_status: str
    capital: str
    profile_id: str
    has_active_campaign: bool
    has_active_order: bool

    def public_record(self) -> dict[str, Any]:
        return {
            "month": self.month,
            "chapter_id": self.chapter_id,
            "chapter_title": self.chapter_title,
            "chapter_status": self.chapter_status,
            "capital": self.capital,
            "profile_id": self.profile_id,
            "has_active_campaign": self.has_active_campaign,
            "has_active_order": self.has_active_order,
        }


@dataclass(frozen=True, slots=True)
class SaveSlotView:
    """Safe read-only result for one of the three fixed save slots."""

    slot_id: str
    exists: bool
    valid: bool
    preview: Mapping[str, Any] | None = None
    size_bytes: int | None = None
    bundle_sha256: str = ""
    content_root_sha256: str = ""
    error_code: str = ""
    message: str = ""


@dataclass(frozen=True, slots=True)
class SaveHostReceipt:
    """Sanitized result of one native Host save action."""

    accepted: bool
    slot_id: str
    status: str
    error_code: str
    message: str
    replaced: bool = False
    size_bytes: int | None = None
    bundle_sha256: str = ""
    content_root_sha256: str = ""
    durability_status: SaveDurabilityStatus | None = None
    warning_code: str = ""
    warning: str = ""

    def public_record(self) -> dict[str, Any]:
        return {
            "schema": dict(SAVE_HOST_RECEIPT_SCHEMA),
            "accepted": self.accepted,
            "slot_id": self.slot_id,
            "status": self.status,
            "error_code": self.error_code,
            "message": self.message,
            "replaced": self.replaced,
            "size_bytes": self.size_bytes,
            "bundle_sha256": self.bundle_sha256,
            "content_root_sha256": self.content_root_sha256,
            "durability_status": (
                self.durability_status.value if self.durability_status else None
            ),
            "warning_code": self.warning_code,
            "warning": self.warning,
        }


@dataclass(frozen=True, slots=True)
class _SourceGuard:
    """Explicit before-image for proving that save is observational."""

    object_ids: tuple[int, int, int, int, int]
    world_id: int
    rng_id: int
    nonce_ids: tuple[int, int, int, int]
    player: PlayerSession
    rng_state: object
    court: PlayerCourtRuntimeSession
    deliberation: PlayerDeliberationRuntimeSession
    delegation: PlayerDelegationRuntimeSession
    delegation_month: DelegationMonthRuntimeSession


def _validate_slot_id(slot_id: str) -> str:
    if type(slot_id) is not str or slot_id not in SLOT_IDS:
        raise ValueError("save slot must be one of the three fixed slot ids")
    return slot_id


def _active_order_present(world: Mapping[str, Any]) -> bool:
    raw_state = world.get(DELEGATION_STATE_KEY)
    if not isinstance(raw_state, Mapping):
        return False
    orders = raw_state.get("operational_orders")
    if not isinstance(orders, Mapping):
        return False
    return any(
        isinstance(order, Mapping)
        and str(order.get("status", "")).strip() in _LIVE_ORDER_STATUSES
        for order in orders.values()
    )


def build_current_save_preview(session: PlayerSession) -> SavePreview:
    """Project the current session into the bounded H5-A preview."""

    if type(session) is not PlayerSession:
        raise TypeError("session must be an exact PlayerSession")
    spec = get_chapter_spec(session.chapter_id)
    capital_state = session.world.get("capital")
    capital = (
        str(capital_state.get("ming", MING_CAPITAL_SEAT))
        if isinstance(capital_state, Mapping)
        else MING_CAPITAL_SEAT
    )
    return SavePreview(
        month=int(session.world.get("month", 0)),
        chapter_id=session.chapter_id,
        chapter_title=spec.title,
        chapter_status=chapter_status(session.world, chapter_id=session.chapter_id),
        capital=capital,
        profile_id=session.profile_id,
        has_active_campaign=isinstance(session.world.get("active_campaign"), Mapping),
        has_active_order=_active_order_present(session.world),
    )


def _inspection_value(inspection: Any, name: str, default: Any = None) -> Any:
    if isinstance(inspection, Mapping):
        return inspection.get(name, default)
    return getattr(inspection, name, default)


def safe_inspection_preview(inspection: Any) -> Mapping[str, Any] | None:
    """Adapt this inspection only; unconfirmed flags remain absent/unknown."""

    raw = _inspection_value(inspection, "preview")
    if not isinstance(raw, Mapping):
        return None
    allowed: dict[str, Any] = {}
    for key in (
        "month",
        "chapter_id",
        "chapter_title",
        "chapter_status",
        "capital",
        "profile_id",
    ):
        if key in raw and isinstance(raw[key], (str, bool, int)):
            allowed[key] = raw[key]
    for display_key, stored_key in (
        ("has_active_campaign", "active_campaign"),
        ("has_active_order", "active_order"),
    ):
        values = [raw[key] for key in (display_key, stored_key) if key in raw]
        if values and all(type(value) is bool and value is values[0] for value in values):
            allowed[display_key] = values[0]
    return allowed


def _safe_inspection_preview(inspection: Any) -> Mapping[str, Any] | None:
    """Preserve the original private entry point for existing callers."""

    return safe_inspection_preview(inspection)


def inspect_save_slot(store: FixedSlotStore, slot_id: str) -> SaveSlotView:
    """Inspect one fixed slot without exposing its filesystem path."""

    slot = _validate_slot_id(slot_id)
    try:
        if not store.slot_exists(slot):
            return SaveSlotView(
                slot_id=slot,
                exists=False,
                valid=False,
                error_code="empty_slot",
                message="该槽位尚无存档。",
            )
        inspection = store.inspect_slot(slot)
    except (OSError, TypeError, ValueError):
        return SaveSlotView(
            slot_id=slot,
            exists=True,
            valid=False,
            error_code="invalid_bundle",
            message="该槽位中的存档损坏或不符合当前格式。",
        )
    return SaveSlotView(
        slot_id=slot,
        exists=True,
        valid=True,
        preview=safe_inspection_preview(inspection),
        size_bytes=_inspection_value(inspection, "bundle_size_bytes"),
        bundle_sha256=str(_inspection_value(inspection, "bundle_sha256", "")),
        content_root_sha256=str(
            _inspection_value(inspection, "content_root_sha256", "")
        ),
    )


def read_save_slot_bundle(store: FixedSlotStore, slot_id: str) -> bytes:
    """Return a validated bundle from one fixed slot for native download."""

    slot = _validate_slot_id(slot_id)
    data = store.read_slot_bytes(slot)
    inspect_supported_mwesave_bytes(data)
    return data


def _capture_guard(
    session: PlayerSession,
    court_runtime: PlayerCourtRuntimeSession,
    deliberation_runtime: PlayerDeliberationRuntimeSession,
    delegation_runtime: PlayerDelegationRuntimeSession,
    delegation_month_runtime: DelegationMonthRuntimeSession,
) -> _SourceGuard:
    return _SourceGuard(
        object_ids=(
            id(session),
            id(court_runtime),
            id(deliberation_runtime),
            id(delegation_runtime),
            id(delegation_month_runtime),
        ),
        world_id=id(session.world),
        rng_id=id(session.rng),
        nonce_ids=(
            id(session.processed_nonces),
            id(court_runtime.processed_nonces),
            id(deliberation_runtime.processed_nonces),
            id(delegation_runtime.processed_nonces),
        ),
        player=deepcopy(session),
        rng_state=deepcopy(session.rng.getstate()),
        court=deepcopy(court_runtime),
        deliberation=deepcopy(deliberation_runtime),
        delegation=deepcopy(delegation_runtime),
        delegation_month=deepcopy(delegation_month_runtime),
    )


_PLAYER_FIELDS_EXCEPT_RNG = (
    "world",
    "profile_id",
    "scenario_pack_id",
    "seed",
    "chapter_id",
    "view_mode",
    "feature_overrides",
    "pending_orders",
    "revision",
    "processed_nonces",
    "observed",
    "observed_month",
    "debug",
    "last_month_receipt",
    "last_campaign_result",
    "recent_history",
    "feedback",
    "next_queue_number",
    "processed_nonce_limit",
    "history_limit",
)


def _assert_source_unchanged(
    guard: _SourceGuard,
    session: PlayerSession,
    court_runtime: PlayerCourtRuntimeSession,
    deliberation_runtime: PlayerDeliberationRuntimeSession,
    delegation_runtime: PlayerDelegationRuntimeSession,
    delegation_month_runtime: DelegationMonthRuntimeSession,
) -> None:
    if guard.object_ids != (
        id(session),
        id(court_runtime),
        id(deliberation_runtime),
        id(delegation_runtime),
        id(delegation_month_runtime),
    ):
        raise RuntimeError("save source identity changed")
    if id(session.world) != guard.world_id or id(session.rng) != guard.rng_id:
        raise RuntimeError("save source world or RNG identity changed")
    if guard.nonce_ids != (
        id(session.processed_nonces),
        id(court_runtime.processed_nonces),
        id(deliberation_runtime.processed_nonces),
        id(delegation_runtime.processed_nonces),
    ):
        raise RuntimeError("save source nonce identity changed")
    if session.rng.getstate() != guard.rng_state:
        raise RuntimeError("save source RNG state changed")
    if any(
        getattr(session, field_name) != getattr(guard.player, field_name)
        for field_name in _PLAYER_FIELDS_EXCEPT_RNG
    ):
        raise RuntimeError("save source PlayerSession changed")
    if (
        court_runtime != guard.court
        or deliberation_runtime != guard.deliberation
        or delegation_runtime != guard.delegation
        or delegation_month_runtime != guard.delegation_month
    ):
        raise RuntimeError("save source continuation runtime changed")


def _capture_documents(
    session: PlayerSession,
    court_runtime: PlayerCourtRuntimeSession,
    deliberation_runtime: PlayerDeliberationRuntimeSession,
    delegation_runtime: PlayerDelegationRuntimeSession,
    delegation_month_runtime: DelegationMonthRuntimeSession,
) -> dict[str, dict[str, Any]]:
    return capture_save_documents(
        session=session,
        court_runtime=court_runtime,
        deliberation_runtime=deliberation_runtime,
        delegation_runtime=delegation_runtime,
        delegation_month_runtime=delegation_month_runtime,
    )


def save_player_snapshot(
    session: PlayerSession,
    court_runtime: PlayerCourtRuntimeSession,
    deliberation_runtime: PlayerDeliberationRuntimeSession,
    delegation_runtime: PlayerDelegationRuntimeSession,
    delegation_month_runtime: DelegationMonthRuntimeSession,
    store: FixedSlotStore,
    *,
    slot_id: str,
    confirm_overwrite: bool = False,
) -> SaveHostReceipt:
    """Capture and atomically write one save without changing live state."""

    return _save_player_snapshot(session, court_runtime, deliberation_runtime,
        delegation_runtime, delegation_month_runtime, store, slot_id=slot_id,
        confirm_overwrite=confirm_overwrite, v2=False)


def save_player_snapshot_v2(
    session: PlayerSession,
    court_runtime: PlayerCourtRuntimeSession,
    deliberation_runtime: PlayerDeliberationRuntimeSession,
    delegation_runtime: PlayerDelegationRuntimeSession,
    delegation_month_runtime: DelegationMonthRuntimeSession,
    store: FixedSlotStore,
    *, slot_id: str, confirm_overwrite: bool = False,
) -> SaveHostReceipt:
    """Formal H5-B save: capture the live graph directly with order authority."""
    return _save_player_snapshot(session, court_runtime, deliberation_runtime,
        delegation_runtime, delegation_month_runtime, store, slot_id=slot_id,
        confirm_overwrite=confirm_overwrite, v2=True)


def _save_player_snapshot(
    session, court_runtime, deliberation_runtime, delegation_runtime,
    delegation_month_runtime, store, *, slot_id, confirm_overwrite, v2,
) -> SaveHostReceipt:

    slot = _validate_slot_id(slot_id)
    if type(confirm_overwrite) is not bool:
        raise TypeError("confirm_overwrite must be an exact bool")
    try:
        exists = store.slot_exists(slot)
    except (OSError, ValueError):
        return SaveHostReceipt(
            accepted=False,
            slot_id=slot,
            status="failed",
            error_code="save_store_unavailable",
            message="存档目录暂时不可用，原槽位未改变。",
        )
    if exists and not confirm_overwrite:
        return SaveHostReceipt(
            accepted=False,
            slot_id=slot,
            status="rejected",
            error_code="overwrite_confirmation_required",
            message="该槽位已有存档；确认覆盖后才能写入。",
        )

    try:
        guard = _capture_guard(
            session,
            court_runtime,
            deliberation_runtime,
            delegation_runtime,
            delegation_month_runtime,
        )
        capture = capture_save_documents_v2 if v2 else _capture_documents
        documents = capture(
            session,
            court_runtime,
            deliberation_runtime,
            delegation_runtime,
            delegation_month_runtime,
        )
        _assert_source_unchanged(
            guard,
            session,
            court_runtime,
            deliberation_runtime,
            delegation_runtime,
            delegation_month_runtime,
        )
        bundle = (build_mwesave_v2 if v2 else build_mwesave)(documents)
        _assert_source_unchanged(
            guard,
            session,
            court_runtime,
            deliberation_runtime,
            delegation_runtime,
            delegation_month_runtime,
        )
        write_receipt = store.write_slot(
            slot,
            bundle,
            confirm_overwrite=confirm_overwrite,
        )
    except RuntimeError:
        return SaveHostReceipt(
            accepted=False,
            slot_id=slot,
            status="failed",
            error_code="save_source_invariant_failed",
            message="保存未通过只读状态检查。",
        )
    except (TypeError, ValueError):
        return SaveHostReceipt(
            accepted=False,
            slot_id=slot,
            status="rejected",
            error_code="save_contract_rejected",
            message="当前状态未通过存档契约检查，原槽位未改变。",
        )
    except OSError:
        return SaveHostReceipt(
            accepted=False,
            slot_id=slot,
            status="failed",
            error_code="save_write_failed",
            message="存档写入失败，原槽位未改变。",
        )

    durability_status = write_receipt.durability_status
    directory_sync_unconfirmed = (
        durability_status is SaveDurabilityStatus.DIRECTORY_SYNC_UNCONFIRMED
    )
    return SaveHostReceipt(
        accepted=True,
        slot_id=slot,
        status="saved",
        error_code="",
        message="存档已原子写入固定槽位。",
        replaced=bool(getattr(write_receipt, "replaced", exists)),
        size_bytes=write_receipt.size_bytes,
        bundle_sha256=write_receipt.bundle_sha256,
        content_root_sha256=write_receipt.content_root_sha256,
        durability_status=durability_status,
        warning_code=(
            "directory_sync_unconfirmed" if directory_sync_unconfirmed else ""
        ),
        warning=(
            "存档已完成原子替换，但目录同步未能确认；本次保存仍已接受。"
            if directory_sync_unconfirmed
            else ""
        ),
    )


__all__ = [
    "SAVE_HOST_RECEIPT_SCHEMA",
    "SaveHostReceipt",
    "SavePreview",
    "SaveSlotView",
    "build_current_save_preview",
    "inspect_save_slot",
    "read_save_slot_bundle",
    "safe_inspection_preview",
    "save_player_snapshot",
    "save_player_snapshot_v2",
]
