"""Deterministic, bounded, read-only-safe ``.mwesave`` V1 containers.

The container owns no live gameplay object and performs no extraction.  Its
input is the eight already-encoded save documents; the ninth member is a
closed manifest generated here.  All archive and JSON limits are checked both
when writing and when inspecting untrusted bytes.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from hashlib import sha256
from io import BytesIO
import json
import math
import os
from pathlib import Path
from collections.abc import Mapping
import stat
from typing import Any
import zipfile

from ming_world_engine import __version__ as ENGINE_PACKAGE_VERSION
from ming_world_engine.config import (
    RULESET_VERSION,
    RUN_CONFIG_SCHEMA_VERSION,
    get_profile,
)
from ming_world_engine.config.run_config import validate_run_config
from ming_world_engine.historical_sources import (
    SOURCE_PACK_CONTENT_SHA256,
    SOURCE_PACK_ID,
    SOURCE_PACK_METADATA_SHA256,
    SOURCE_PACK_VERSION,
)


MANIFEST_PATH = "manifest.json"
DOCUMENT_PATHS = (
    "state/world.json",
    "state/rng.json",
    "state/player_session.json",
    "runtime/court.json",
    "runtime/deliberation.json",
    "runtime/delegation.json",
    "runtime/delegation_month.json",
    "preview.json",
)
ARCHIVE_PATHS = (MANIFEST_PATH, *DOCUMENT_PATHS)
DOCUMENT_SCHEMAS: Mapping[str, Mapping[str, Any]] = {
    "state/world.json": {"name": "mwe.save.world", "version": 1},
    "state/rng.json": {"name": "mwe.save.rng", "version": 1},
    "state/player_session.json": {
        "name": "mwe.save.player_session",
        "version": 1,
    },
    "runtime/court.json": {"name": "mwe.save.court_runtime", "version": 1},
    "runtime/deliberation.json": {
        "name": "mwe.save.deliberation_runtime",
        "version": 1,
    },
    "runtime/delegation.json": {
        "name": "mwe.save.delegation_runtime",
        "version": 1,
    },
    "runtime/delegation_month.json": {
        "name": "mwe.save.delegation_month_runtime",
        "version": 1,
    },
    "preview.json": {"name": "mwe.save.preview", "version": 1},
}

MANIFEST_SCHEMA = {"name": "mwe.save_manifest", "version": 1}
FORMAT_VERSION = 1
CODEC_VERSION = 1
ENGINE_PACKAGE_NAME = "ming-world-engine"
RELEASE_CONTRACT_ID = "ming_first_release_v1"
RELEASE_CONTRACT_SCHEMA = {"name": "mwe.first_release_contract", "version": 1}
RELEASE_CONTRACT_SHA256 = (
    "fa4295b1a129b364d70a6023992c4246c0d76cdd4abe263331ec92989cc6769b"
)
LLM_RUNTIME_RESTORE_POLICY = "reset_offline"
TERMINAL_OUTCOMES = frozenset({"fallen", "southern_ming", "survived"})
SCHEMA_RESOURCE_PATHS: Mapping[str, str] = {
    MANIFEST_PATH: "schemas/save/v1/manifest.schema.json",
    "state/world.json": "schemas/save/v1/world.schema.json",
    "state/rng.json": "schemas/save/v1/rng.schema.json",
    "state/player_session.json": "schemas/save/v1/player_session.schema.json",
    "runtime/court.json": "schemas/save/v1/court.schema.json",
    "runtime/deliberation.json": "schemas/save/v1/deliberation.schema.json",
    "runtime/delegation.json": "schemas/save/v1/delegation.schema.json",
    "runtime/delegation_month.json": (
        "schemas/save/v1/delegation_month.schema.json"
    ),
    "preview.json": "schemas/save/v1/preview.schema.json",
}
# V1 deliberately stays well below the owner ceiling of 32 MiB. Inspection
# materializes canonical JSON and the verified archive, so a 4 MiB hard cap
# keeps the worst-case operation-scoped peak bounded on the desktop Host.
MAX_BUNDLE_BYTES = 4 * 1024 * 1024
MAX_UNCOMPRESSED_BYTES = 4 * 1024 * 1024
MAX_MEMBER_BYTES = 4 * 1024 * 1024
MAX_MANIFEST_BYTES = 64 * 1024
MAX_PREVIEW_BYTES = 64 * 1024
MAX_JSON_DEPTH = 128
MAX_JSON_NODES = 100_000
FIXED_ZIP_DATETIME = (1980, 1, 1, 0, 0, 0)
FIXED_EXTERNAL_ATTR = 0o100644 << 16
FIXED_CREATE_SYSTEM = 3
FIXED_ZIP_VERSION = 20
CONTENT_ROOT_DOMAIN = b"mwe-save-content-root-v1\0"
_HEX_64 = frozenset("0123456789abcdef")
_HEX_40 = frozenset("0123456789abcdef")


class SaveContainerError(ValueError):
    """The save container is malformed, unsafe, or outside its bounds."""


@dataclass(frozen=True, slots=True)
class SaveEntryInspection:
    """Verified identity for one non-manifest save member."""

    path: str
    size_bytes: int
    sha256: str


@dataclass(frozen=True, slots=True)
class SaveInspection:
    """Safe metadata returned after complete offline bundle verification."""

    format_version: int
    codec_version: int
    bundle_sha256: str
    content_root_sha256: str
    bundle_size_bytes: int
    uncompressed_size_bytes: int
    entry_count: int
    entries: tuple[SaveEntryInspection, ...]
    preview: dict[str, Any]


@dataclass(frozen=True, slots=True)
class ValidatedSaveDocuments:
    """Operation-scoped backend documents from one fully checked byte input.

    Never a public projection or a cache. The caller owns this detached graph
    only while preparing a load; no file handles, clients or workers survive.
    """

    inspection: SaveInspection
    documents: dict[str, dict[str, Any]] = field(repr=False)
    source_commit: str | None = None


def _plain_json(
    value: Any,
    *,
    path: str,
    depth: int,
    active: set[int],
    node_count: list[int],
) -> Any:
    if depth > MAX_JSON_DEPTH:
        raise SaveContainerError(f"JSON nesting exceeds {MAX_JSON_DEPTH} at {path}")
    node_count[0] += 1
    if node_count[0] > MAX_JSON_NODES:
        raise SaveContainerError("JSON node count exceeds the save limit")

    value_type = type(value)
    if value is None or value_type in (str, bool, int):
        return value
    if value_type is float:
        if not math.isfinite(value):
            raise SaveContainerError(f"non-finite JSON number at {path}")
        return value
    if value_type is dict:
        identity = id(value)
        if identity in active:
            raise SaveContainerError(f"cyclic JSON object at {path}")
        active.add(identity)
        try:
            result: dict[str, Any] = {}
            for key, child in value.items():
                if type(key) is not str:
                    raise SaveContainerError(f"non-string JSON object key at {path}")
                result[key] = _plain_json(
                    child,
                    path=f"{path}.{key}",
                    depth=depth + 1,
                    active=active,
                    node_count=node_count,
                )
            return result
        finally:
            active.remove(identity)
    if value_type is list:
        identity = id(value)
        if identity in active:
            raise SaveContainerError(f"cyclic JSON array at {path}")
        active.add(identity)
        try:
            return [
                _plain_json(
                    child,
                    path=f"{path}[{index}]",
                    depth=depth + 1,
                    active=active,
                    node_count=node_count,
                )
                for index, child in enumerate(value)
            ]
        finally:
            active.remove(identity)
    raise SaveContainerError(f"unsupported JSON type at {path}: {value_type.__name__}")


def canonical_json_bytes(value: Any) -> bytes:
    """Encode exact plain JSON as compact, stable UTF-8 without a trailing LF."""

    plain = _plain_json(
        value,
        path="$",
        depth=0,
        active=set(),
        node_count=[0],
    )
    try:
        return json.dumps(
            plain,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8", errors="strict")
    except (TypeError, ValueError, UnicodeEncodeError) as exc:
        raise SaveContainerError("value cannot be encoded as canonical UTF-8 JSON") from exc


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise SaveContainerError(f"duplicate JSON key is forbidden: {key}")
        result[key] = value
    return result


def _reject_json_constant(value: str) -> None:
    raise SaveContainerError(f"non-finite JSON constant is forbidden: {value}")


def _reject_excessive_json_structure(payload: bytes, *, path: str) -> None:
    """Reject container/scalar fan-out before ``json.loads`` allocates it.

    Outside strings, every object/array opener, comma, or colon contributes to
    a conservative upper bound on JSON nodes. This keeps a small archive made
    of hundreds of thousands of empty containers from becoming a memory bomb
    before the exact parsed-graph check can run.
    """

    complexity = 1
    in_string = False
    escaped = False
    for byte in payload:
        if in_string:
            if escaped:
                escaped = False
            elif byte == 0x5C:  # backslash
                escaped = True
            elif byte == 0x22:  # double quote
                in_string = False
            continue
        if byte == 0x22:
            in_string = True
        elif byte in (0x7B, 0x5B, 0x2C, 0x3A):  # { [ , :
            complexity += 1
            if complexity > MAX_JSON_NODES:
                raise SaveContainerError(
                    f"{path}: JSON structural complexity exceeds {MAX_JSON_NODES}"
                )


def _decode_canonical_json(payload: bytes, *, path: str) -> dict[str, Any]:
    if payload.startswith(b"\xef\xbb\xbf"):
        raise SaveContainerError(f"{path}: UTF-8 BOM is forbidden")
    _reject_excessive_json_structure(payload, path=path)
    try:
        text = payload.decode("utf-8", errors="strict")
        value = json.loads(
            text,
            object_pairs_hook=_reject_duplicate_keys,
            parse_constant=_reject_json_constant,
        )
    except SaveContainerError:
        raise
    except (UnicodeDecodeError, ValueError, RecursionError) as exc:
        raise SaveContainerError(f"{path}: invalid JSON") from exc
    if type(value) is not dict:
        raise SaveContainerError(f"{path}: document root must be an object")
    if canonical_json_bytes(value) != payload:
        raise SaveContainerError(f"{path}: document is not canonical JSON")
    return value


def _validate_document_schema(value: Mapping[str, Any], *, path: str) -> None:
    schema = value.get("schema")
    expected = DOCUMENT_SCHEMAS[path]
    if (
        type(schema) is not dict
        or set(schema) != {"name", "version"}
        or type(schema.get("name")) is not str
        or schema.get("name") != expected["name"]
        or type(schema.get("version")) is not int
        or schema.get("version") != expected["version"]
    ):
        raise SaveContainerError(f"{path}: unsupported or missing document schema")


def _digest(payload: bytes) -> str:
    return sha256(payload).hexdigest()


def _is_sha256(value: Any) -> bool:
    return (
        type(value) is str
        and len(value) == 64
        and all(character in _HEX_64 for character in value)
    )


def _is_source_commit(value: Any) -> bool:
    return value is None or (
        type(value) is str
        and len(value) == 40
        and all(character in _HEX_40 for character in value)
    )


def manifest_security_declarations() -> dict[str, Any]:
    """Return the exact V1 persistence/security boundary.

    These are declarations of the enforced save contract, not a signature or
    an authentication claim. Keeping the record closed makes any future
    widening of the persistence surface a versioned contract change.
    """

    return {
        "arbitrary_save_path_allowed": False,
        "authentication": "none",
        "debug_restore_policy": "rebuild",
        "domain_and_ledger_authority": "state/world.json",
        "duplicate_ledger_entries": False,
        "encryption": "none",
        "full_prompt_raw_response_or_reasoning_persisted": False,
        "historical_llm_results_rerun": False,
        "in_flight_work_persisted": False,
        "integrity_model": "corruption_detection_not_authentication",
        "observed_state_persisted": True,
        "player_llm_runtime_persisted": False,
        "provider_client_or_transport_persisted": False,
        "provider_endpoint_or_hostname_persisted": False,
        "provider_secrets_persisted": False,
        "signing": "none",
        "unsanitized_provider_error_persisted": False,
    }


def _record_schema(path: str) -> dict[str, Any]:
    schema = MANIFEST_SCHEMA if path == MANIFEST_PATH else DOCUMENT_SCHEMAS[path]
    return {
        "name": schema["name"],
        "version": schema["version"],
        "path": SCHEMA_RESOURCE_PATHS[path],
    }


def _terminal_identity(world: Mapping[str, Any]) -> dict[str, Any]:
    raw = world.get("game_over")
    if raw is None:
        return {"status": "ongoing", "outcome": None, "ended_month": None}
    if type(raw) is not dict:
        raise SaveContainerError("world game_over must be null or an exact object")
    outcome = raw.get("outcome")
    ended_month = raw.get("survival_months")
    if type(outcome) is not str or outcome not in TERMINAL_OUTCOMES:
        raise SaveContainerError("world terminal outcome is unsupported")
    if type(ended_month) is not int or ended_month < 0:
        raise SaveContainerError("world terminal month must be a non-negative integer")
    if ended_month != world.get("month"):
        raise SaveContainerError("world terminal month differs from current month")
    return {
        "status": "terminal",
        "outcome": outcome,
        "ended_month": ended_month,
    }


def _manifest_identity(
    documents: Mapping[str, Mapping[str, Any]],
) -> dict[str, Any]:
    """Derive manifest identity only from canonical entries and frozen owners."""

    try:
        world_document = documents["state/world.json"]
        player = documents["state/player_session.json"]
        preview = documents["preview.json"]
        world = world_document["world"]
    except (KeyError, TypeError) as exc:
        raise SaveContainerError("save identity documents are incomplete") from exc
    if type(world) is not dict or type(player) is not dict or type(preview) is not dict:
        raise SaveContainerError("save identity documents have invalid roots")
    run_config = world.get("run_config")
    if type(run_config) is not dict:
        raise SaveContainerError("world run_config authority is missing")
    try:
        validate_run_config(run_config)
    except (TypeError, ValueError) as exc:
        raise SaveContainerError("world run_config authority is invalid") from exc

    profile_id = run_config["profile_id"]
    try:
        profile = get_profile(profile_id)
    except ValueError as exc:
        raise SaveContainerError("manifest profile is not registered") from exc
    profile_version = run_config["profile_version"]
    if profile_version != profile.version:
        raise SaveContainerError("world profile version differs from its registry")

    scenario_pack_id = run_config["scenario_pack_id"]
    seed = run_config["seed"]
    month = world.get("month")
    chapter_id = player.get("chapter_id")
    view_mode = player.get("view_mode")
    if type(month) is not int or month < 0:
        raise SaveContainerError("world month must be a non-negative integer")
    if type(chapter_id) is not str or not chapter_id:
        raise SaveContainerError("player chapter identity is invalid")
    if type(view_mode) is not str or not view_mode:
        raise SaveContainerError("player view identity is invalid")
    if type(world.get("seed")) is not int or world.get("seed") != seed:
        raise SaveContainerError("world seed differs from run_config authority")
    for field, expected in (
        ("profile_id", profile_id),
        ("scenario_pack_id", scenario_pack_id),
        ("seed", seed),
    ):
        if player.get(field) != expected:
            raise SaveContainerError(
                f"player {field} differs from world run_config authority"
            )
    for field, expected in (
        ("profile_id", profile_id),
        ("month", month),
        ("chapter_id", chapter_id),
    ):
        if preview.get(field) != expected:
            raise SaveContainerError(
                f"preview {field} differs from canonical save identity"
            )

    return {
        "ruleset_version": RULESET_VERSION,
        "run_config_schema_version": RUN_CONFIG_SCHEMA_VERSION,
        "engine_package": {
            "name": ENGINE_PACKAGE_NAME,
            "version": ENGINE_PACKAGE_VERSION,
        },
        "profile_id": profile_id,
        "profile_version": profile_version,
        "scenario_pack_id": scenario_pack_id,
        "seed": seed,
        "month": month,
        "chapter_id": chapter_id,
        "view_mode": view_mode,
        "terminal_state": _terminal_identity(world),
        "historical_source_pack": {
            "source_pack_id": SOURCE_PACK_ID,
            "version": SOURCE_PACK_VERSION,
            "content_sha256": SOURCE_PACK_CONTENT_SHA256,
            "metadata_sha256": SOURCE_PACK_METADATA_SHA256,
        },
        "release_contract": {
            "release_id": RELEASE_CONTRACT_ID,
            "schema": dict(RELEASE_CONTRACT_SCHEMA),
            "sha256": RELEASE_CONTRACT_SHA256,
        },
        "llm_runtime_restore_policy": LLM_RUNTIME_RESTORE_POLICY,
        "security": manifest_security_declarations(),
    }


def _entry_rows(payloads: Mapping[str, bytes]) -> list[dict[str, Any]]:
    return [
        {
            "path": path,
            "size_bytes": len(payloads[path]),
            "sha256": _digest(payloads[path]),
            "record_schema": _record_schema(path),
        }
        for path in DOCUMENT_PATHS
    ]


def _content_root(rows: list[dict[str, Any]]) -> str:
    return _digest(CONTENT_ROOT_DOMAIN + canonical_json_bytes(rows))


def _manifest(
    rows: list[dict[str, Any]],
    documents: Mapping[str, Mapping[str, Any]],
    *,
    source_commit: str | None,
) -> dict[str, Any]:
    if not _is_source_commit(source_commit):
        raise SaveContainerError("source_commit must be null or lowercase 40-hex")
    return {
        "schema": dict(MANIFEST_SCHEMA),
        "record_schema": _record_schema(MANIFEST_PATH),
        "format_version": FORMAT_VERSION,
        "codec_version": CODEC_VERSION,
        "source_commit": source_commit,
        **_manifest_identity(documents),
        "entry_count": len(ARCHIVE_PATHS),
        "entries": rows,
        "content_root": {
            "algorithm": "sha256",
            "value": _content_root(rows),
        },
    }


def _zip_info(path: str) -> zipfile.ZipInfo:
    info = zipfile.ZipInfo(path, date_time=FIXED_ZIP_DATETIME)
    info.compress_type = zipfile.ZIP_STORED
    info.create_system = FIXED_CREATE_SYSTEM
    info.create_version = FIXED_ZIP_VERSION
    info.extract_version = FIXED_ZIP_VERSION
    info.flag_bits = 0
    info.volume = 0
    info.internal_attr = 0
    info.external_attr = FIXED_EXTERNAL_ATTR
    info.extra = b""
    info.comment = b""
    return info


def _assemble_archive(manifest_payload: bytes, payloads: Mapping[str, bytes]) -> bytes:
    """Assemble already-validated payloads using the sole canonical ZIP layout."""

    archive_buffer = BytesIO()
    try:
        with zipfile.ZipFile(
            archive_buffer,
            "w",
            compression=zipfile.ZIP_STORED,
            allowZip64=False,
            strict_timestamps=True,
        ) as archive:
            archive.comment = b""
            archive.writestr(_zip_info(MANIFEST_PATH), manifest_payload)
            for path in DOCUMENT_PATHS:
                archive.writestr(_zip_info(path), payloads[path])
    except (OSError, RuntimeError, ValueError, zipfile.LargeZipFile) as exc:
        raise SaveContainerError("could not build deterministic save container") from exc
    return archive_buffer.getvalue()


def build_mwesave(
    documents: Mapping[str, Any],
    *,
    source_commit: str | None = None,
) -> bytes:
    """Build one deterministic V1 archive from the exact eight save documents."""

    if not isinstance(documents, Mapping):
        raise SaveContainerError("documents must be a mapping")
    if any(type(path) is not str for path in documents):
        raise SaveContainerError("document paths must be exact strings")
    actual_paths = set(documents)
    expected_paths = set(DOCUMENT_PATHS)
    if actual_paths != expected_paths or len(documents) != len(DOCUMENT_PATHS):
        raise SaveContainerError(
            "save document inventory differs from the fixed V1 inventory: "
            f"missing={sorted(expected_paths - actual_paths)}, "
            f"extra={sorted(actual_paths - expected_paths)}"
        )

    payloads: dict[str, bytes] = {}
    total = 0
    for path in DOCUMENT_PATHS:
        document = documents[path]
        if type(document) is not dict:
            raise SaveContainerError(f"{path}: document root must be an exact object")
        _validate_document_schema(document, path=path)
        payload = canonical_json_bytes(document)
        member_limit = MAX_PREVIEW_BYTES if path == "preview.json" else MAX_MEMBER_BYTES
        if len(payload) > member_limit:
            raise SaveContainerError(f"{path}: document exceeds its byte limit")
        total += len(payload)
        if total > MAX_UNCOMPRESSED_BYTES:
            raise SaveContainerError("save payload exceeds the uncompressed byte limit")
        payloads[path] = payload

    rows = _entry_rows(payloads)
    manifest_payload = canonical_json_bytes(
        _manifest(rows, documents, source_commit=source_commit)
    )
    if len(manifest_payload) > MAX_MANIFEST_BYTES:
        raise SaveContainerError("manifest exceeds its byte limit")
    total += len(manifest_payload)
    if total > MAX_UNCOMPRESSED_BYTES:
        raise SaveContainerError("save payload exceeds the uncompressed byte limit")

    bundle = _assemble_archive(manifest_payload, payloads)
    if len(bundle) > MAX_BUNDLE_BYTES:
        raise SaveContainerError("save container exceeds the bundle byte limit")
    # Use the same untrusted-input path before returning writer output.
    inspect_mwesave_bytes(bundle)
    return bundle


def _validate_zip_info(info: zipfile.ZipInfo, *, expected_path: str) -> None:
    if info.filename != expected_path or info.orig_filename != expected_path:
        raise SaveContainerError("save ZIP member path or order is invalid")
    if info.is_dir():
        raise SaveContainerError(f"{expected_path}: directory entries are forbidden")
    if info.compress_type != zipfile.ZIP_STORED:
        raise SaveContainerError(f"{expected_path}: compression is forbidden")
    if info.compress_size != info.file_size:
        raise SaveContainerError(f"{expected_path}: stored member sizes differ")
    if info.file_size < 0 or info.file_size > MAX_MEMBER_BYTES:
        raise SaveContainerError(f"{expected_path}: member size is outside the limit")
    if info.date_time != FIXED_ZIP_DATETIME:
        raise SaveContainerError(f"{expected_path}: timestamp metadata is not canonical")
    if (
        info.create_system != FIXED_CREATE_SYSTEM
        or info.create_version != FIXED_ZIP_VERSION
        or info.extract_version != FIXED_ZIP_VERSION
        or info.flag_bits != 0
        or info.volume != 0
        or info.internal_attr != 0
        or info.external_attr != FIXED_EXTERNAL_ATTR
        or info.extra != b""
        or info.comment != b""
    ):
        raise SaveContainerError(f"{expected_path}: ZIP metadata is not canonical")
    mode = (info.external_attr >> 16) & 0o170000
    if mode != stat.S_IFREG:
        raise SaveContainerError(f"{expected_path}: ZIP member is not a regular file")


def _read_member_bounded(
    archive: zipfile.ZipFile,
    info: zipfile.ZipInfo,
    *,
    remaining: int,
) -> bytes:
    limit = min(MAX_MEMBER_BYTES, remaining)
    with archive.open(info, "r") as stream:
        payload = stream.read(limit + 1)
        if len(payload) > limit or stream.read(1):
            raise SaveContainerError(f"{info.filename}: actual member bytes exceed the limit")
    if len(payload) != info.file_size:
        raise SaveContainerError(f"{info.filename}: actual and declared member sizes differ")
    return payload


def _validate_manifest(
    value: Mapping[str, Any],
    *,
    payloads: Mapping[str, bytes],
) -> tuple[tuple[SaveEntryInspection, ...], str]:
    expected_fields = {
        "schema",
        "record_schema",
        "format_version",
        "codec_version",
        "source_commit",
        "ruleset_version",
        "run_config_schema_version",
        "engine_package",
        "profile_id",
        "profile_version",
        "scenario_pack_id",
        "seed",
        "month",
        "chapter_id",
        "view_mode",
        "terminal_state",
        "historical_source_pack",
        "release_contract",
        "llm_runtime_restore_policy",
        "security",
        "entry_count",
        "entries",
        "content_root",
    }
    if set(value) != expected_fields:
        raise SaveContainerError("manifest fields differ from the V1 contract")
    schema = value.get("schema")
    if (
        type(schema) is not dict
        or set(schema) != {"name", "version"}
        or type(schema.get("name")) is not str
        or schema.get("name") != MANIFEST_SCHEMA["name"]
        or type(schema.get("version")) is not int
        or schema.get("version") != MANIFEST_SCHEMA["version"]
    ):
        raise SaveContainerError("manifest schema is unsupported")
    if value.get("record_schema") != _record_schema(MANIFEST_PATH):
        raise SaveContainerError("manifest record schema is unsupported")
    if (
        type(value.get("format_version")) is not int
        or value.get("format_version") != FORMAT_VERSION
    ):
        raise SaveContainerError("save format version is unsupported")
    if (
        type(value.get("codec_version")) is not int
        or value.get("codec_version") != CODEC_VERSION
    ):
        raise SaveContainerError("save codec version is unsupported")
    if not _is_source_commit(value.get("source_commit")):
        raise SaveContainerError("manifest source_commit is invalid")
    if (
        type(value.get("entry_count")) is not int
        or value.get("entry_count") != len(ARCHIVE_PATHS)
    ):
        raise SaveContainerError("manifest entry_count is invalid")
    rows = value.get("entries")
    if type(rows) is not list or len(rows) != len(DOCUMENT_PATHS):
        raise SaveContainerError("manifest entries are invalid")

    normalized_rows: list[dict[str, Any]] = []
    inspections: list[SaveEntryInspection] = []
    for expected_path, row in zip(DOCUMENT_PATHS, rows, strict=True):
        if type(row) is not dict or set(row) != {
            "path",
            "size_bytes",
            "sha256",
            "record_schema",
        }:
            raise SaveContainerError("manifest entry row is malformed")
        path = row.get("path")
        size = row.get("size_bytes")
        digest = row.get("sha256")
        if path != expected_path:
            raise SaveContainerError("manifest entry order or path is invalid")
        if type(size) is not int or size < 0 or size > MAX_MEMBER_BYTES:
            raise SaveContainerError(f"{expected_path}: manifest size is invalid")
        if not _is_sha256(digest):
            raise SaveContainerError(f"{expected_path}: manifest digest is invalid")
        if row.get("record_schema") != _record_schema(expected_path):
            raise SaveContainerError(
                f"{expected_path}: manifest record schema is invalid"
            )
        payload = payloads[expected_path]
        if size != len(payload):
            raise SaveContainerError(f"{expected_path}: manifest size mismatch")
        if digest != _digest(payload):
            raise SaveContainerError(f"{expected_path}: manifest hash mismatch")
        normalized = {
            "path": path,
            "size_bytes": size,
            "sha256": digest,
            "record_schema": _record_schema(expected_path),
        }
        normalized_rows.append(normalized)
        inspections.append(
            SaveEntryInspection(path=path, size_bytes=size, sha256=digest)
        )

    root = value.get("content_root")
    if type(root) is not dict or set(root) != {"algorithm", "value"}:
        raise SaveContainerError("manifest content_root is malformed")
    expected_root = _content_root(normalized_rows)
    if root.get("algorithm") != "sha256" or root.get("value") != expected_root:
        raise SaveContainerError("manifest content_root mismatch")
    return tuple(inspections), expected_root


def _read_archive_payloads(data: bytes) -> tuple[dict[str, bytes], int]:
    """Shared version-neutral fixed ZIP reader; no extraction or open handles."""

    if type(data) is not bytes:
        raise SaveContainerError("save container must be exact bytes")
    if not data or len(data) > MAX_BUNDLE_BYTES:
        raise SaveContainerError("save container size is outside the bundle limit")

    payloads: dict[str, bytes] = {}
    total = 0
    try:
        with zipfile.ZipFile(BytesIO(data), "r", allowZip64=False) as archive:
            if archive.comment != b"":
                raise SaveContainerError("ZIP archive comment is forbidden")
            infos = archive.infolist()
            names = [info.filename for info in infos]
            if names != list(ARCHIVE_PATHS):
                raise SaveContainerError("save ZIP inventory or order is invalid")
            if len(names) != len(set(names)):
                raise SaveContainerError("duplicate ZIP member is forbidden")
            declared_total = sum(info.file_size for info in infos)
            if declared_total > MAX_UNCOMPRESSED_BYTES:
                raise SaveContainerError("declared uncompressed payload exceeds the limit")
            for expected_path, info in zip(ARCHIVE_PATHS, infos, strict=True):
                _validate_zip_info(info, expected_path=expected_path)
                member_limit = (
                    MAX_MANIFEST_BYTES
                    if expected_path == MANIFEST_PATH
                    else MAX_PREVIEW_BYTES
                    if expected_path == "preview.json"
                    else MAX_MEMBER_BYTES
                )
                if info.file_size > member_limit:
                    raise SaveContainerError(
                        f"{expected_path}: member exceeds its specific byte limit"
                    )
                payload = _read_member_bounded(
                    archive,
                    info,
                    remaining=MAX_UNCOMPRESSED_BYTES - total,
                )
                total += len(payload)
                if total > MAX_UNCOMPRESSED_BYTES:
                    raise SaveContainerError("actual uncompressed payload exceeds the limit")
                payloads[expected_path] = payload
    except SaveContainerError:
        raise
    except (
        OSError,
        RuntimeError,
        EOFError,
        zipfile.BadZipFile,
        zipfile.LargeZipFile,
    ) as exc:
        raise SaveContainerError("invalid or incomplete save ZIP") from exc

    return payloads, total


def validate_mwesave_documents(data: bytes) -> ValidatedSaveDocuments:
    """Verify the frozen V1 format and retain its operation-owned documents."""

    payloads, total = _read_archive_payloads(data)
    documents: dict[str, dict[str, Any]] = {}
    manifest = _decode_canonical_json(payloads[MANIFEST_PATH], path=MANIFEST_PATH)
    entries, content_root = _validate_manifest(manifest, payloads=payloads)
    for path in DOCUMENT_PATHS:
        document = _decode_canonical_json(payloads[path], path=path)
        _validate_document_schema(document, path=path)
        documents[path] = document
    # Imported locally so the low-level canonical-byte module remains acyclic:
    # the codec owns the closed typed-tag/record contract, while this module
    # owns container integrity and resource bounds.
    from .save_codec import SaveCodecError, validate_save_documents

    try:
        validate_save_documents(documents)
    except SaveCodecError as exc:
        raise SaveContainerError("save documents violate the typed codec contract") from exc
    expected_manifest = _manifest(
        _entry_rows(payloads),
        documents,
        source_commit=manifest["source_commit"],
    )
    if manifest != expected_manifest:
        raise SaveContainerError(
            "manifest identity differs from its canonical save entries"
        )
    canonical_bundle = _assemble_archive(payloads[MANIFEST_PATH], payloads)
    if canonical_bundle != data:
        raise SaveContainerError("save ZIP bytes are not in the canonical layout")
    # Detached public preview: it cannot mutate the verified parsed document.
    preview = json.loads(canonical_json_bytes(documents["preview.json"]).decode("utf-8"))
    inspection = SaveInspection(
        format_version=FORMAT_VERSION,
        codec_version=CODEC_VERSION,
        bundle_sha256=_digest(data),
        content_root_sha256=content_root,
        bundle_size_bytes=len(data),
        uncompressed_size_bytes=total,
        entry_count=len(ARCHIVE_PATHS),
        entries=entries,
        preview=preview,
    )
    return ValidatedSaveDocuments(inspection, documents, manifest["source_commit"])


def inspect_mwesave_bytes(data: bytes) -> SaveInspection:
    """Return only safe metadata; complete backend documents are discarded."""

    return validate_mwesave_documents(data).inspection


def _is_reparse(metadata: os.stat_result) -> bool:
    flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    return bool(int(getattr(metadata, "st_file_attributes", 0)) & flag)


def _read_save_path(path: Path) -> bytes:
    """Boundedly read one regular, non-reparse save without version guessing."""

    if not isinstance(path, Path):
        raise SaveContainerError("save path must be a pathlib.Path")
    try:
        metadata = path.lstat()
    except OSError as exc:
        raise SaveContainerError("save path is not readable") from exc
    if stat.S_ISLNK(metadata.st_mode) or _is_reparse(metadata):
        raise SaveContainerError("save path must not be a symlink or reparse point")
    if not stat.S_ISREG(metadata.st_mode):
        raise SaveContainerError("save path must be a regular file")
    if metadata.st_size <= 0 or metadata.st_size > MAX_BUNDLE_BYTES:
        raise SaveContainerError("save file size is outside the bundle limit")
    try:
        with path.open("rb") as stream:
            opened = os.fstat(stream.fileno())
            if (
                not stat.S_ISREG(opened.st_mode)
                or _is_reparse(opened)
                or (opened.st_dev, opened.st_ino) != (metadata.st_dev, metadata.st_ino)
                or opened.st_size != metadata.st_size
            ):
                raise SaveContainerError("save file changed while opening")
            data = stream.read(MAX_BUNDLE_BYTES + 1)
    except SaveContainerError:
        raise
    except OSError as exc:
        raise SaveContainerError("save file could not be read") from exc
    if len(data) != metadata.st_size or len(data) > MAX_BUNDLE_BYTES:
        raise SaveContainerError("save file changed or exceeded its limit while reading")
    try:
        final_metadata = path.lstat()
    except OSError as exc:
        raise SaveContainerError("save path changed after reading") from exc
    if (
        stat.S_ISLNK(final_metadata.st_mode)
        or _is_reparse(final_metadata)
        or not stat.S_ISREG(final_metadata.st_mode)
        or (final_metadata.st_dev, final_metadata.st_ino)
        != (metadata.st_dev, metadata.st_ino)
        or final_metadata.st_size != metadata.st_size
    ):
        raise SaveContainerError("save path changed or became unsafe while reading")
    return data


def inspect_mwesave_path(path: Path) -> SaveInspection:
    """Boundedly read and verify one frozen V1 save file."""
    return inspect_mwesave_bytes(_read_save_path(path))


__all__ = [
    "ARCHIVE_PATHS",
    "CODEC_VERSION",
    "DOCUMENT_PATHS",
    "DOCUMENT_SCHEMAS",
    "ENGINE_PACKAGE_NAME",
    "ENGINE_PACKAGE_VERSION",
    "FORMAT_VERSION",
    "LLM_RUNTIME_RESTORE_POLICY",
    "MANIFEST_PATH",
    "MANIFEST_SCHEMA",
    "MAX_BUNDLE_BYTES",
    "MAX_JSON_DEPTH",
    "MAX_JSON_NODES",
    "MAX_MANIFEST_BYTES",
    "MAX_MEMBER_BYTES",
    "MAX_PREVIEW_BYTES",
    "MAX_UNCOMPRESSED_BYTES",
    "RELEASE_CONTRACT_ID",
    "RELEASE_CONTRACT_SCHEMA",
    "RELEASE_CONTRACT_SHA256",
    "RULESET_VERSION",
    "RUN_CONFIG_SCHEMA_VERSION",
    "SCHEMA_RESOURCE_PATHS",
    "SaveContainerError",
    "SaveEntryInspection",
    "SaveInspection",
    "ValidatedSaveDocuments",
    "build_mwesave",
    "canonical_json_bytes",
    "inspect_mwesave_bytes",
    "inspect_mwesave_path",
    "manifest_security_declarations",
    "validate_mwesave_documents",
]
