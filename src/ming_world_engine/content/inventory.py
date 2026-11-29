"""Inventory migrated content from the upstream ``ming-salvage-sim`` prototype.

This module is intentionally small: PR001 should not rewrite gameplay yet. Its job is
to make the old prototype's external data visible, checkable, and easy to discuss
before we port simulation logic.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
from typing import Any, Iterable

EXPECTED_UPSTREAM_CONTENT: tuple[str, ...] = (
    "armies.json",
    "buildings.json",
    "characters.json",
    "classes.json",
    "events.json",
    "opening_crises.json",
    "opening_gazette.md",
    "powers.json",
    "regions.json",
    "seed_events.json",
    "skill_tools.json",
    "skills.json",
    "prompts/",
)


class ContentInventoryError(ValueError):
    """Raised when a content file cannot be inspected."""


@dataclass(frozen=True)
class ContentFileSummary:
    """Small schema fingerprint for one upstream content file."""

    relative_path: str
    kind: str
    item_count: int | None = None
    top_level_keys: tuple[str, ...] = ()
    item_keys: tuple[str, ...] = ()


@dataclass(frozen=True)
class ContentInventory:
    """Summary of a content directory prepared for migration review."""

    root: Path
    files: tuple[ContentFileSummary, ...]
    missing_expected: tuple[str, ...]

    @property
    def has_all_expected(self) -> bool:
        """Return whether all expected upstream content entries are present."""

        return not self.missing_expected


def summarize_json_file(path: Path, root: Path | None = None) -> ContentFileSummary:
    """Return a deterministic schema fingerprint for a JSON content file.

    The fingerprint avoids validating game semantics prematurely. It records only
    the top-level shape, count, and commonly available keys so later PRs can add
    explicit adapters and schema rules based on observed upstream data.
    """

    try:
        raw = path.read_text(encoding="utf-8")
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ContentInventoryError(f"Invalid JSON in {path}: {exc.msg}") from exc
    except OSError as exc:
        raise ContentInventoryError(f"Cannot read {path}: {exc}") from exc

    relative_path = _relative_path(path, root)
    if isinstance(data, list):
        return ContentFileSummary(
            relative_path=relative_path,
            kind="json:list",
            item_count=len(data),
            item_keys=_common_mapping_keys(data),
        )
    if isinstance(data, dict):
        item_count, item_keys = _dict_item_shape(data)
        return ContentFileSummary(
            relative_path=relative_path,
            kind="json:object",
            item_count=item_count,
            top_level_keys=tuple(sorted(str(key) for key in data.keys())),
            item_keys=item_keys,
        )
    return ContentFileSummary(
        relative_path=relative_path,
        kind=f"json:{type(data).__name__}",
    )


def inventory_content(
    root: Path | str,
    expected_entries: Iterable[str] = EXPECTED_UPSTREAM_CONTENT,
) -> ContentInventory:
    """Inspect a migrated upstream ``content/`` directory.

    Markdown files and prompt directories are tracked for presence. JSON files get
    schema fingerprints. Missing expected entries are reported rather than raised
    because this repo may start with an empty ``content/`` directory.
    """

    root_path = Path(root)
    json_files = sorted(root_path.rglob("*.json")) if root_path.exists() else []
    files = tuple(summarize_json_file(path, root_path) for path in json_files)
    missing_expected = tuple(
        entry for entry in expected_entries if not _expected_entry_exists(root_path, entry)
    )
    return ContentInventory(root=root_path, files=files, missing_expected=missing_expected)


def _relative_path(path: Path, root: Path | None) -> str:
    if root is None:
        return path.name
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return path.as_posix()


def _common_mapping_keys(items: list[Any]) -> tuple[str, ...]:
    mappings = [item for item in items if isinstance(item, dict)]
    if not mappings:
        return ()
    common_keys = set(str(key) for key in mappings[0].keys())
    for item in mappings[1:]:
        common_keys &= {str(key) for key in item.keys()}
    return tuple(sorted(common_keys))


def _dict_item_shape(data: dict[Any, Any]) -> tuple[int | None, tuple[str, ...]]:
    for value in data.values():
        if isinstance(value, list):
            return len(value), _common_mapping_keys(value)
        if isinstance(value, dict):
            return len(value), _common_mapping_keys(list(value.values()))
    return None, ()


def _expected_entry_exists(root: Path, entry: str) -> bool:
    path = root / entry.rstrip("/")
    return path.is_dir() if entry.endswith("/") else path.is_file()
