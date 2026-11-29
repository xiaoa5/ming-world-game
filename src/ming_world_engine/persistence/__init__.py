"""Versioned save-container and fixed-slot persistence primitives."""

from .mwesave import (
    ARCHIVE_PATHS,
    DOCUMENT_PATHS,
    DOCUMENT_SCHEMAS,
    SaveContainerError,
    SaveEntryInspection,
    SaveInspection,
    build_mwesave,
    canonical_json_bytes,
    inspect_mwesave_bytes,
    inspect_mwesave_path,
)
from .slot_store import (
    FixedSlotStore,
    InvalidSaveSlotError,
    SLOT_IDS,
    SaveSlotStoreError,
    SlotWriteReceipt,
)

__all__ = [
    "ARCHIVE_PATHS",
    "DOCUMENT_PATHS",
    "DOCUMENT_SCHEMAS",
    "FixedSlotStore",
    "InvalidSaveSlotError",
    "SLOT_IDS",
    "SaveContainerError",
    "SaveEntryInspection",
    "SaveInspection",
    "SaveSlotStoreError",
    "SlotWriteReceipt",
    "build_mwesave",
    "canonical_json_bytes",
    "inspect_mwesave_bytes",
    "inspect_mwesave_path",
]
