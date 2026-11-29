"""Bounded V2 preparation and single-generation, offline Host publication.

One browser session owns one handle and at most one detached candidate. Input
bytes are operation-owned; no file path, provider configuration or background
task is retained. Publication is a single Python reference assignment and does
not call Streamlit (whose state access may yield a rerun/stop).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from contextlib import contextmanager
from copy import deepcopy
from hashlib import sha256
from threading import Lock, RLock
from secrets import token_hex
from typing import Any, BinaryIO

from ming_world_engine.persistence.load_session import (
    LoadedPlayerBundle, RestoredPlayerState, load_player_bundle,
)
from ming_world_engine.persistence.mwesave import MAX_BUNDLE_BYTES, canonical_json_bytes
from ming_world_engine.persistence.mwesave_v2 import SaveCompatibilityError
from ming_world_engine.player.llm_runtime import (
    PlayerLLMRuntimeSession, create_player_llm_runtime_session,
)
from ming_world_engine.ui.player_contracts import build_player_state_v1
from ming_world_engine.ui.player_court_integration import build_player_court_component_state
from ming_world_engine.ui.player_deliberation_projection_v3 import build_player_deliberation_state_v3
from ming_world_engine.ui.player_delegation_projection_v2 import build_player_delegation_state_v2


@dataclass(slots=True)
class HostGeneration:
    state: RestoredPlayerState
    llm: PlayerLLMRuntimeSession
    epoch: int = 0
    notifications: dict[str, Any] = field(default_factory=dict)
    instance_id: str = field(default_factory=lambda: token_hex(16), repr=False)

    @property
    def widget_identity(self) -> str:
        return f"{self.instance_id}:{self.epoch}"

    @property
    def widget_suffix(self) -> str:
        return "" if self.epoch == 0 else f":epoch:{self.widget_identity}"

    @property
    def component_key(self) -> str:
        base = "mwe_formal_player_ui_v1"
        return base + self.widget_suffix


@dataclass(frozen=True, slots=True)
class PreparedLoad:
    loaded: LoadedPlayerBundle = field(repr=False)
    origin: HostGeneration = field(repr=False)
    current_fingerprint: str
    bundle_sha256: str
    source_id: str
    token: str


@dataclass(frozen=True, slots=True)
class LoadReceipt:
    accepted: bool
    error_code: str
    message: str
    warning_code: str = ""


def continuation_fingerprint(state: RestoredPlayerState) -> str:
    """P2: all five safe owners, exact RNG and saved plain-map order."""
    return sha256(b"mwe-host-confirm-v2\0" + canonical_json_bytes(state.documents())).hexdigest()


def read_bounded_upload(upload: BinaryIO) -> bytes:
    """Read one receiver-bounded upload, never trusting its supplied filename."""
    size = getattr(upload, "size", None)
    if type(size) is not int or not 0 < size <= MAX_BUNDLE_BYTES:
        raise ValueError("upload size is outside the save limit")
    upload.seek(0)
    data = upload.read(MAX_BUNDLE_BYTES + 1)
    if type(data) is not bytes or len(data) != size or len(data) > MAX_BUNDLE_BYTES:
        raise ValueError("upload read differs from its bounded size")
    return data


def validate_candidate_projection(state: RestoredPlayerState) -> None:
    """Exercise real public projections on one disposable detached copy.

    Some presentation runtimes lazily refresh caches. Their outputs/check-only
    caches never replace saved continuation owners or supply hidden truth.
    """
    candidate = deepcopy(state)
    projections = (
        build_player_state_v1(candidate.player),
        build_player_court_component_state(candidate.player, candidate.court),
        build_player_deliberation_state_v3(candidate.player, candidate.deliberation),
        build_player_delegation_state_v2(candidate.player, candidate.delegation),
    )
    for value in projections:
        canonical_json_bytes(value)


@dataclass(slots=True)
class PlayerHostHandle:
    generation: HostGeneration
    pending: PreparedLoad | None = field(default=None, repr=False)
    last_receipt: LoadReceipt | None = None
    _operation: Any = field(default_factory=Lock, repr=False)
    _render: Any = field(default_factory=RLock, repr=False)

    @contextmanager
    def render_scope(self):
        """Keep an interrupted old ScriptRunner's owners out of a new render.

        Reentrant only for same-thread native controls during this render;
        the separate operation lock still forbids nested logical operations.
        """
        acquired = self._render.acquire(blocking=False)
        try:
            yield acquired
        finally:
            if acquired:
                self._render.release()

    def _acquire_operation(self) -> bool:
        if not self._render.acquire(blocking=False):
            return False
        if not self._operation.acquire(blocking=False):
            self._render.release()
            return False
        return True

    def _release_operation(self) -> None:
        self._operation.release()
        self._render.release()

    def cancel(self) -> None:
        self.pending = None

    def accepts_epoch(self, rendered: HostGeneration) -> bool:
        return self.generation is rendered

    @contextmanager
    def mutation(self, rendered: HostGeneration):
        """Fail-fast shared admission for gameplay, provider, save and new game.

        The framework may interrupt with BaseException; finally still releases
        the single session-owned guard. No queued work or retries are created.
        """
        acquired = self._acquire_operation()
        if not acquired:
            yield False
            return
        try:
            admitted = self.generation is rendered
            yield admitted
        finally:
            self._release_operation()

    def invalidate_changed_preview(self) -> None:
        if not self._acquire_operation():
            return
        try:
            candidate = self.pending
            if candidate is not None and (
                candidate.origin is not self.generation
                or continuation_fingerprint(self.generation.state) != candidate.current_fingerprint
            ):
                self.pending = None
        except (TypeError, ValueError, KeyError, OverflowError):
            self.pending = None
        finally:
            self._release_operation()

    def prepare(self, data: bytes, *, source_id: str) -> LoadReceipt:
        if not self._acquire_operation():
            return LoadReceipt(False, "load_busy", "已有读档操作正在处理。")
        try:
            self.pending = None
            origin = self.generation
            before = continuation_fingerprint(origin.state)
            loaded = load_player_bundle(data)
            validate_candidate_projection(loaded.state)
            if self.generation is not origin or continuation_fingerprint(origin.state) != before:
                return LoadReceipt(False, "load_confirmation_stale", "当前局已变化，请重新预览。")
            digest = sha256(data).hexdigest()
            token = sha256(canonical_json_bytes([origin.instance_id, origin.epoch, before, digest, source_id])).hexdigest()
            self.pending = PreparedLoad(loaded, origin, before, digest, source_id, token)
            return LoadReceipt(True, "", "预览已验证；确认后替换当前局，模型连接将保持离线。")
        except SaveCompatibilityError as exc:
            return LoadReceipt(False, exc.code, str(exc))
        except (OSError, TypeError, ValueError, KeyError, OverflowError):
            return LoadReceipt(False, "load_invalid_bundle", "存档未通过完整性或续玩契约检查，当前局未改变。")
        finally:
            self._release_operation()

    def commit(self, *, token: str, source_id: str, source_digest: str) -> LoadReceipt:
        if not self._acquire_operation():
            return LoadReceipt(False, "load_busy", "已有读档操作正在处理。")
        try:
            pending, self.pending = self.pending, None
            if (pending is None or pending.token != token or pending.source_id != source_id
                    or pending.bundle_sha256 != source_digest or self.generation is not pending.origin
                    or continuation_fingerprint(self.generation.state) != pending.current_fingerprint):
                return LoadReceipt(False, "load_confirmation_stale", "预览或当前局已变化，请重新预览。")
            old = self.generation
            candidate = HostGeneration(pending.loaded.state, create_player_llm_runtime_session(),
                old.epoch + 1, instance_id=old.instance_id)
            # The sole commit point. No framework access, callbacks or I/O here.
            self.generation = candidate
            receipt = LoadReceipt(True, "", "已恢复，模型连接保持离线。")
            self.last_receipt = receipt
            # Existing urllib clients have no persistent pool. A future owned
            # client may expose close; invoke it once, after commit, no retry.
            try:
                close = getattr(old.llm.client, "close", None)
                if callable(close):
                    close()
            except Exception:
                receipt = LoadReceipt(True, "", receipt.message, "old_client_cleanup_unconfirmed")
                self.last_receipt = receipt
            return receipt
        except (TypeError, ValueError, KeyError):
            return LoadReceipt(False, "load_confirmation_stale", "当前局已变化，请重新预览。")
        finally:
            self._release_operation()

    def publish_new_game_locked(self, state: RestoredPlayerState) -> None:
        """Publish inside the Host mutation admission held by the caller."""
        self.pending = None
        self.generation = HostGeneration(state, self.generation.llm, self.generation.epoch + 1,
            instance_id=self.generation.instance_id)
        self.last_receipt = None
