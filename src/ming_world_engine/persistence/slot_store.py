"""Fixed three-slot, crash-safe storage for verified ``.mwesave`` bytes."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import errno
from enum import Enum
from hashlib import sha256
import os
from pathlib import Path
import stat
import tempfile
import threading
from typing import Iterator

from .mwesave import (
    MAX_BUNDLE_BYTES,
    SaveContainerError,
    SaveInspection,
)
from .mwesave_v2 import (
    inspect_supported_mwesave_bytes as inspect_mwesave_bytes,
    inspect_supported_mwesave_path as inspect_mwesave_path,
)


SLOT_IDS = ("slot-1", "slot-2", "slot-3")
_SLOT_FILENAMES = {slot: f"{slot}.mwesave" for slot in SLOT_IDS}
_SLOT_LOCK_FILENAMES = {slot: f".{slot}.writer.lock" for slot in SLOT_IDS}
# Admits at most one writer in this process, including distinct store instances.
# The fixed per-slot OS lock below extends the same guarantee across processes.
# Both locks fail fast on contention; neither starts a thread or retries.
_PROCESS_WRITE_LOCK = threading.Lock()
_LOCK_BUSY_ERRNOS = {
    errno.EACCES,
    errno.EAGAIN,
    getattr(errno, "EDEADLK", errno.EAGAIN),
    getattr(errno, "EWOULDBLOCK", errno.EAGAIN),
}
_LOCK_BUSY_WINERRORS = {33, 36}


class SaveSlotStoreError(ValueError):
    """The fixed save store or a requested operation is unsafe."""


class InvalidSaveSlotError(SaveSlotStoreError):
    """A caller supplied something other than one of the three fixed slots."""


class SaveDurabilityStatus(str, Enum):
    """Typed durability reached after the atomic replacement commit point."""

    FULLY_SYNCED = "fully_synced"
    REPLACE_COMMITTED_PLATFORM_DEFAULT = "replace_committed_platform_default"
    DIRECTORY_SYNC_UNCONFIRMED = "directory_sync_unconfirmed"


_DIRECTORY_SYNC_WARNING_CODE = "directory_sync_unconfirmed"
_DIRECTORY_SYNC_WARNING = (
    "atomic replacement committed; directory durability could not be confirmed"
)


@dataclass(frozen=True, slots=True)
class SlotWriteReceipt:
    """Path-free identity and durability of one committed slot replacement."""

    slot_id: str
    replaced: bool
    size_bytes: int
    bundle_sha256: str
    content_root_sha256: str
    durability_status: SaveDurabilityStatus
    warning_code: str = ""
    warning: str = ""


def _is_reparse(metadata: os.stat_result) -> bool:
    flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    return bool(int(getattr(metadata, "st_file_attributes", 0) or 0) & flag)


def _safe_regular_metadata(path: Path) -> os.stat_result:
    try:
        metadata = path.lstat()
    except OSError as exc:
        raise SaveSlotStoreError("save slot is not readable") from exc
    if stat.S_ISLNK(metadata.st_mode) or _is_reparse(metadata):
        raise SaveSlotStoreError("save slot must not be a symlink or reparse point")
    if not stat.S_ISREG(metadata.st_mode):
        raise SaveSlotStoreError("save slot must be a regular file")
    return metadata


def _entry_exists(path: Path) -> bool:
    return os.path.lexists(path)


def _read_bounded_regular_with_digest(path: Path) -> tuple[bytes, str]:
    metadata = _safe_regular_metadata(path)
    if metadata.st_size <= 0 or metadata.st_size > MAX_BUNDLE_BYTES:
        raise SaveSlotStoreError("save slot size is outside the bundle limit")
    try:
        with path.open("rb") as stream:
            opened = os.fstat(stream.fileno())
            if (
                not stat.S_ISREG(opened.st_mode)
                or _is_reparse(opened)
                or (opened.st_dev, opened.st_ino) != (metadata.st_dev, metadata.st_ino)
                or opened.st_size != metadata.st_size
            ):
                raise SaveSlotStoreError("save slot changed while opening")
            payload = stream.read(MAX_BUNDLE_BYTES + 1)
            if len(payload) != metadata.st_size or len(payload) > MAX_BUNDLE_BYTES:
                raise SaveSlotStoreError(
                    "save slot changed or exceeded its limit while reading"
                )
            digest = sha256(payload).hexdigest()
            finished = os.fstat(stream.fileno())
            linked = path.lstat()
            if (
                not stat.S_ISREG(finished.st_mode)
                or _is_reparse(finished)
                or stat.S_ISLNK(linked.st_mode)
                or _is_reparse(linked)
                or not stat.S_ISREG(linked.st_mode)
                or (finished.st_dev, finished.st_ino)
                != (opened.st_dev, opened.st_ino)
                or (linked.st_dev, linked.st_ino)
                != (finished.st_dev, finished.st_ino)
                or finished.st_size != metadata.st_size
                or linked.st_size != finished.st_size
            ):
                raise SaveSlotStoreError("save slot changed while reading")
    except SaveSlotStoreError:
        raise
    except OSError as exc:
        raise SaveSlotStoreError("save slot could not be read") from exc
    return payload, digest


def _read_bounded_regular(path: Path) -> bytes:
    return _read_bounded_regular_with_digest(path)[0]


def _directory_fsync_best_effort(directory: Path) -> SaveDurabilityStatus:
    """Attempt the platform-appropriate post-replace directory barrier.

    The file bytes were flushed and ``os.replace`` already committed before
    this function is called. POSIX can additionally fsync the containing
    directory; Windows has no equivalent portable Python operation, so its
    successful replace is reported explicitly as platform-default durability.
    A POSIX directory-sync failure cannot roll back the committed replacement
    and is therefore returned as a warning status instead of raised.
    """

    if os.name != "posix":
        return SaveDurabilityStatus.REPLACE_COMMITTED_PLATFORM_DEFAULT
    descriptor: int | None = None
    try:
        descriptor = os.open(
            directory,
            os.O_RDONLY | getattr(os, "O_DIRECTORY", 0),
        )
        os.fsync(descriptor)
        return SaveDurabilityStatus.FULLY_SYNCED
    except Exception:
        # ``os.replace`` is the commit point. Directory fsync is explicitly
        # best-effort and can never turn a committed replacement into a
        # reported failure.
        return SaveDurabilityStatus.DIRECTORY_SYNC_UNCONFIRMED
    finally:
        if descriptor is not None:
            try:
                os.close(descriptor)
            except OSError:
                pass


def _open_slot_lock(root: Path, slot: str) -> tuple[int, Path]:
    """Open one fixed, Host-owned lock file without following a link."""

    lock_path = root / _SLOT_LOCK_FILENAMES[slot]
    if lock_path.parent != root:
        raise SaveSlotStoreError("save writer lock escaped the fixed store root")
    flags = os.O_RDWR | os.O_CREAT
    flags |= getattr(os, "O_BINARY", 0)
    flags |= getattr(os, "O_CLOEXEC", 0)
    flags |= getattr(os, "O_NOINHERIT", 0)
    flags |= getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(lock_path, flags, 0o600)
    except OSError as exc:
        raise SaveSlotStoreError("save writer lock could not be opened") from exc

    try:
        opened = os.fstat(descriptor)
        linked = lock_path.lstat()
        if (
            not stat.S_ISREG(opened.st_mode)
            or _is_reparse(opened)
            or stat.S_ISLNK(linked.st_mode)
            or _is_reparse(linked)
            or not stat.S_ISREG(linked.st_mode)
            or opened.st_nlink != 1
            or linked.st_nlink != 1
            or (opened.st_dev, opened.st_ino) != (linked.st_dev, linked.st_ino)
        ):
            raise SaveSlotStoreError(
                "save writer lock must be a stable regular file"
            )
        if opened.st_size == 0:
            os.lseek(descriptor, 0, os.SEEK_SET)
            if os.write(descriptor, b"\0") != 1:
                raise SaveSlotStoreError("save writer lock could not be initialized")
            os.fsync(descriptor)
            opened = os.fstat(descriptor)
        if opened.st_size != 1:
            raise SaveSlotStoreError("save writer lock has an invalid size")
    except SaveSlotStoreError:
        try:
            os.close(descriptor)
        except OSError:
            pass
        raise
    except OSError as exc:
        try:
            os.close(descriptor)
        except OSError:
            pass
        raise SaveSlotStoreError("save writer lock could not be verified") from exc
    return descriptor, lock_path


def _acquire_descriptor_lock(descriptor: int) -> None:
    if os.name == "nt":
        import msvcrt

        os.lseek(descriptor, 0, os.SEEK_SET)
        msvcrt.locking(descriptor, msvcrt.LK_NBLCK, 1)
        return
    if os.name == "posix":
        import fcntl

        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return
    raise SaveSlotStoreError("save writer locking is unsupported on this host")


def _release_descriptor_lock(descriptor: int) -> None:
    if os.name == "nt":
        import msvcrt

        os.lseek(descriptor, 0, os.SEEK_SET)
        msvcrt.locking(descriptor, msvcrt.LK_UNLCK, 1)
        return
    if os.name == "posix":
        import fcntl

        fcntl.flock(descriptor, fcntl.LOCK_UN)


@contextmanager
def _exclusive_slot_process_lock(root: Path, slot: str) -> Iterator[None]:
    """Hold the OS-level writer lock for one fixed root/slot pair.

    The operation owns exactly one descriptor. Explicit unlock is attempted
    first and closing the descriptor is the kernel-backed fallback on every
    success and failure path. Cleanup errors are deliberately suppressed so
    they cannot mask a pre-commit failure or report failure after replace.
    """

    descriptor = -1
    acquired = False
    try:
        descriptor, lock_path = _open_slot_lock(root, slot)
        try:
            _acquire_descriptor_lock(descriptor)
        except OSError as exc:
            if (
                exc.errno in _LOCK_BUSY_ERRNOS
                or getattr(exc, "winerror", None) in _LOCK_BUSY_WINERRORS
            ):
                raise SaveSlotStoreError("save writer is busy") from exc
            raise SaveSlotStoreError("save writer lock could not be acquired") from exc
        acquired = True

        # Recheck after admission. If the pathname was swapped while waiting,
        # another writer could otherwise lock a different file.
        try:
            opened = os.fstat(descriptor)
            linked = lock_path.lstat()
        except OSError as exc:
            raise SaveSlotStoreError("save writer lock changed while waiting") from exc
        if (
            not stat.S_ISREG(opened.st_mode)
            or _is_reparse(opened)
            or stat.S_ISLNK(linked.st_mode)
            or _is_reparse(linked)
            or not stat.S_ISREG(linked.st_mode)
            or opened.st_nlink != 1
            or linked.st_nlink != 1
            or (opened.st_dev, opened.st_ino) != (linked.st_dev, linked.st_ino)
        ):
            raise SaveSlotStoreError("save writer lock changed while waiting")
        yield
    finally:
        if acquired:
            try:
                _release_descriptor_lock(descriptor)
            except OSError:
                pass
        if descriptor >= 0:
            try:
                os.close(descriptor)
            except OSError:
                pass


@contextmanager
def _exclusive_in_process_write_lock() -> Iterator[None]:
    if not _PROCESS_WRITE_LOCK.acquire(blocking=False):
        raise SaveSlotStoreError("save writer is busy")
    try:
        yield
    finally:
        _PROCESS_WRITE_LOCK.release()


class FixedSlotStore:
    """One explicitly owned root containing only three addressable save slots.

    The root is injected once. Public methods accept a fixed slot identifier,
    never an arbitrary path. Writes are synchronous, admit at most one writer
    per process and root/slot, fail fast on contention, and attempt no retry or
    background work.
    """

    def __init__(self, root: Path) -> None:
        if not isinstance(root, Path):
            raise SaveSlotStoreError("save store root must be a pathlib.Path")
        candidate = Path(os.path.abspath(os.fspath(root)))
        if _entry_exists(candidate):
            try:
                initial = candidate.lstat()
            except OSError as exc:
                raise SaveSlotStoreError("save store root is not accessible") from exc
            if stat.S_ISLNK(initial.st_mode) or _is_reparse(initial):
                raise SaveSlotStoreError(
                    "save store root must not be a symlink or reparse point"
                )
            if not stat.S_ISDIR(initial.st_mode):
                raise SaveSlotStoreError("save store root must be a directory")
        else:
            try:
                candidate.mkdir(parents=True, exist_ok=False)
            except OSError as exc:
                raise SaveSlotStoreError("save store root could not be created") from exc
        try:
            metadata = candidate.lstat()
            resolved = candidate.resolve(strict=True)
        except OSError as exc:
            raise SaveSlotStoreError("save store root is not accessible") from exc
        if (
            stat.S_ISLNK(metadata.st_mode)
            or _is_reparse(metadata)
            or not stat.S_ISDIR(metadata.st_mode)
        ):
            raise SaveSlotStoreError("save store root is unsafe")
        self._root = resolved
        self._root_identity = (metadata.st_dev, metadata.st_ino)

    @property
    def root(self) -> Path:
        return self._root

    def _ensure_root(self) -> None:
        try:
            metadata = self._root.lstat()
        except OSError as exc:
            raise SaveSlotStoreError("save store root no longer exists") from exc
        if (
            stat.S_ISLNK(metadata.st_mode)
            or _is_reparse(metadata)
            or not stat.S_ISDIR(metadata.st_mode)
            or (metadata.st_dev, metadata.st_ino) != self._root_identity
        ):
            raise SaveSlotStoreError("save store root changed or became unsafe")

    @staticmethod
    def _validate_slot(slot: str) -> str:
        if type(slot) is not str or slot not in SLOT_IDS:
            raise InvalidSaveSlotError("save slot must be one of slot-1, slot-2, slot-3")
        return slot

    def _slot_path(self, slot: str) -> Path:
        checked = self._validate_slot(slot)
        target = self._root / _SLOT_FILENAMES[checked]
        if target.parent != self._root:
            raise SaveSlotStoreError("save slot escaped the fixed store root")
        return target

    def slot_exists(self, slot: str) -> bool:
        self._ensure_root()
        target = self._slot_path(slot)
        if not _entry_exists(target):
            return False
        _safe_regular_metadata(target)
        return True

    def read_slot_bytes(self, slot: str) -> bytes:
        self._ensure_root()
        target = self._slot_path(slot)
        if not _entry_exists(target):
            raise FileNotFoundError(f"save slot is empty: {slot}")
        return _read_bounded_regular(target)

    def inspect_slot(self, slot: str) -> SaveInspection:
        self._ensure_root()
        target = self._slot_path(slot)
        if not _entry_exists(target):
            raise FileNotFoundError(f"save slot is empty: {slot}")
        try:
            return inspect_mwesave_path(target)
        except SaveContainerError:
            raise
        except OSError as exc:  # pragma: no cover - defensive path wrapper
            raise SaveSlotStoreError("save slot could not be inspected") from exc

    def write_slot(
        self,
        slot: str,
        bundle: bytes,
        confirm_overwrite: bool = False,
    ) -> SlotWriteReceipt:
        """Atomically publish verified bytes to one fixed slot.

        Every error before ``os.replace`` leaves an existing target untouched.
        Nothing after that commit point is allowed to report failure.
        """

        checked_slot = self._validate_slot(slot)
        if type(bundle) is not bytes:
            raise SaveSlotStoreError("save bundle must be exact bytes")
        if type(confirm_overwrite) is not bool:
            raise SaveSlotStoreError("confirm_overwrite must be an exact bool")
        if not bundle or len(bundle) > MAX_BUNDLE_BYTES:
            raise SaveSlotStoreError("save bundle size is outside the limit")
        expected = inspect_mwesave_bytes(bundle)

        # Capture the version this invocation is confirming before admission.
        # A process lock alone is insufficient: two processes can otherwise
        # both confirm the same old bytes and silently publish in succession.
        self._ensure_root()
        target = self._slot_path(checked_slot)
        observed_exists = _entry_exists(target)
        observed_digest: str | None = None
        if observed_exists:
            observed = _read_bounded_regular(target)
            observed_digest = sha256(observed).hexdigest()
            if not confirm_overwrite:
                raise FileExistsError(
                    f"save slot already exists and overwrite was not confirmed: {checked_slot}"
                )

        with _exclusive_in_process_write_lock():
            with _exclusive_slot_process_lock(self._root, checked_slot):
                self._ensure_root()
                current_exists = _entry_exists(target)
                if current_exists != observed_exists:
                    raise SaveSlotStoreError("save slot changed concurrently")
                if current_exists:
                    _, current_digest = _read_bounded_regular_with_digest(target)
                    if current_digest != observed_digest:
                        raise SaveSlotStoreError("save slot changed concurrently")
                replaced = current_exists

                descriptor = -1
                temporary: Path | None = None
                temporary_identity: tuple[int, int] | None = None
                try:
                    descriptor, raw_path = tempfile.mkstemp(
                        prefix=f".{_SLOT_FILENAMES[checked_slot]}.",
                        suffix=".tmp",
                        dir=self._root,
                    )
                    temporary = Path(raw_path)
                    with os.fdopen(descriptor, "wb") as stream:
                        descriptor = -1
                        written = stream.write(bundle)
                        if written != len(bundle):
                            raise OSError("short save-slot write")
                        stream.flush()
                        os.fsync(stream.fileno())
                        written_metadata = os.fstat(stream.fileno())
                        temporary_identity = (
                            written_metadata.st_dev,
                            written_metadata.st_ino,
                        )

                    # The input bundle was fully parsed and validated before
                    # admission. Prove that the flushed temporary file is the
                    # exact same byte string by retaining its open-file
                    # identity, bounded size and SHA-256 through the final
                    # read. Re-parsing those identical bytes here would add a
                    # second semantic inspection without strengthening the
                    # V1 corruption-detection boundary.
                    final_temporary = _safe_regular_metadata(temporary)
                    if (
                        temporary_identity is None
                        or (final_temporary.st_dev, final_temporary.st_ino)
                        != temporary_identity
                        or final_temporary.st_size != len(bundle)
                    ):
                        raise SaveSlotStoreError(
                            "written temporary save changed before commit"
                        )
                    (
                        final_temporary_bytes,
                        final_temporary_digest,
                    ) = _read_bounded_regular_with_digest(temporary)
                    if (
                        final_temporary_bytes != bundle
                        or final_temporary_digest != expected.bundle_sha256
                    ):
                        raise SaveSlotStoreError(
                            "written temporary save differs from validated input"
                        )
                    self._ensure_root()
                    current_exists = _entry_exists(target)
                    if current_exists != replaced:
                        raise SaveSlotStoreError("save slot changed concurrently")
                    if replaced:
                        _, current_digest = _read_bounded_regular_with_digest(target)
                        if current_digest != observed_digest:
                            raise SaveSlotStoreError("save slot changed concurrently")
                    os.replace(temporary, target)
                    temporary = None
                    durability_status = _directory_fsync_best_effort(self._root)
                    directory_sync_unconfirmed = (
                        durability_status
                        is SaveDurabilityStatus.DIRECTORY_SYNC_UNCONFIRMED
                    )
                    return SlotWriteReceipt(
                        slot_id=checked_slot,
                        replaced=replaced,
                        size_bytes=len(bundle),
                        bundle_sha256=expected.bundle_sha256,
                        content_root_sha256=expected.content_root_sha256,
                        durability_status=durability_status,
                        warning_code=(
                            _DIRECTORY_SYNC_WARNING_CODE
                            if directory_sync_unconfirmed
                            else ""
                        ),
                        warning=(
                            _DIRECTORY_SYNC_WARNING
                            if directory_sync_unconfirmed
                            else ""
                        ),
                    )
                finally:
                    if descriptor >= 0:
                        try:
                            os.close(descriptor)
                        except OSError:
                            pass
                    if temporary is not None:
                        try:
                            temporary.unlink(missing_ok=True)
                        except OSError:
                            pass


__all__ = [
    "FixedSlotStore",
    "InvalidSaveSlotError",
    "SLOT_IDS",
    "SaveDurabilityStatus",
    "SaveSlotStoreError",
    "SlotWriteReceipt",
]
