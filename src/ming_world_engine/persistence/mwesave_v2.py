"""V2 deterministic container and explicit, offline supported-version dispatch."""
from __future__ import annotations

from typing import Any, Mapping
from pathlib import Path

from . import mwesave as v1
from .save_codec import SaveCodecError
from .save_codec_v2 import ORDER_SEMANTICS, validate_save_documents_v2

FORMAT_VERSION = CODEC_VERSION = 2
CONTENT_ROOT_DOMAIN = b"mwe-save-content-root-v2\0"
V1_LOAD_CODE = "save_v1_continuation_order_missing"
V1_LOAD_MESSAGE = "此旧版快照未记录严格续玩所需的执行顺序；文件未损坏，但不能保证恢复原局。"


class SaveCompatibilityError(v1.SaveContainerError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def record_schema_v2(path: str) -> dict[str, Any]:
    original = v1._record_schema(path)
    return {**original, "version": 2, "path": original["path"].replace("/v1/", "/v2/")}


def _rows(payloads: Mapping[str, bytes]) -> list[dict[str, Any]]:
    return [{"path": path, "size_bytes": len(payloads[path]),
             "sha256": v1._digest(payloads[path]), "record_schema": record_schema_v2(path)}
            for path in v1.DOCUMENT_PATHS]


def _manifest(rows: list[dict[str, Any]], legacy: Mapping[str, Any], source_commit: str | None) -> dict[str, Any]:
    if not v1._is_source_commit(source_commit):
        raise v1.SaveContainerError("source_commit must be null or lowercase 40-hex")
    return {
        "schema": {"name": "mwe.save_manifest", "version": 2},
        "record_schema": record_schema_v2(v1.MANIFEST_PATH),
        "format_version": 2, "codec_version": 2,
        "order_semantics": ORDER_SEMANTICS, "source_commit": source_commit,
        **v1._manifest_identity(legacy),
        "entry_count": 9, "entries": rows,
        "content_root": {"algorithm": "sha256", "value": v1._digest(CONTENT_ROOT_DOMAIN + v1.canonical_json_bytes(rows))},
    }


def build_mwesave_v2(documents: dict[str, Any], *, source_commit: str | None = None) -> bytes:
    legacy = validate_save_documents_v2(documents)
    payloads = {}
    total = 0
    for path in v1.DOCUMENT_PATHS:
        payload = v1.canonical_json_bytes(documents[path])
        limit = v1.MAX_PREVIEW_BYTES if path == "preview.json" else v1.MAX_MEMBER_BYTES
        if len(payload) > limit:
            raise v1.SaveContainerError("V2 member exceeds its byte limit")
        total += len(payload)
        if total > v1.MAX_UNCOMPRESSED_BYTES:
            raise v1.SaveContainerError("V2 payload exceeds aggregate byte limit")
        payloads[path] = payload
    manifest = v1.canonical_json_bytes(_manifest(_rows(payloads), legacy, source_commit))
    if len(manifest) > v1.MAX_MANIFEST_BYTES or total + len(manifest) > v1.MAX_UNCOMPRESSED_BYTES:
        raise v1.SaveContainerError("V2 manifest/aggregate exceeds byte limit")
    bundle = v1._assemble_archive(manifest, payloads)
    if len(bundle) > v1.MAX_BUNDLE_BYTES:
        raise v1.SaveContainerError("V2 archive exceeds byte limit")
    validate_mwesave_v2_documents(bundle)
    return bundle


def _validate(data: bytes, payloads: dict[str, bytes], total: int) -> v1.ValidatedSaveDocuments:
    manifest = v1._decode_canonical_json(payloads[v1.MANIFEST_PATH], path=v1.MANIFEST_PATH)
    if any(type(manifest.get(key)) is not int or manifest[key] != 2 for key in ("format_version", "codec_version")):
        raise SaveCompatibilityError("save_version_unsupported", "不支持此存档版本。")
    documents = {path: v1._decode_canonical_json(payloads[path], path=path) for path in v1.DOCUMENT_PATHS}
    try:
        legacy = validate_save_documents_v2(documents)
    except (SaveCodecError, TypeError, KeyError, AttributeError, OverflowError) as exc:
        raise v1.SaveContainerError("V2 documents violate the typed/semantic contract") from exc
    expected = _manifest(_rows(payloads), legacy, manifest.get("source_commit"))
    # Exact canonical bytes distinguish bool/int, unknown fields and every
    # identity, schema resource, per-entry hash and V2 content-root domain.
    if v1.canonical_json_bytes(manifest) != v1.canonical_json_bytes(expected):
        raise v1.SaveContainerError("V2 manifest identity/hash/schema mismatch")
    if v1._assemble_archive(payloads[v1.MANIFEST_PATH], payloads) != data:
        raise v1.SaveContainerError("V2 ZIP layout is noncanonical")
    rows = expected["entries"]
    inspection = v1.SaveInspection(
        format_version=2, codec_version=2, bundle_sha256=v1._digest(data),
        content_root_sha256=expected["content_root"]["value"],
        bundle_size_bytes=len(data), uncompressed_size_bytes=total,
        entry_count=9,
        entries=tuple(v1.SaveEntryInspection(row["path"], row["size_bytes"], row["sha256"]) for row in rows),
        preview=dict(documents["preview.json"]),
    )
    return v1.ValidatedSaveDocuments(inspection, documents, manifest["source_commit"])


def validate_mwesave_v2_documents(data: bytes) -> v1.ValidatedSaveDocuments:
    payloads, total = v1._read_archive_payloads(data)
    return _validate(data, payloads, total)


def inspect_supported_mwesave_bytes(data: bytes) -> v1.SaveInspection:
    return validate_supported_documents(data).inspection


def inspect_supported_mwesave_path(path: Path) -> v1.SaveInspection:
    return inspect_supported_mwesave_bytes(v1._read_save_path(path))


def validate_supported_documents(data: bytes, *, strict_load: bool = False) -> v1.ValidatedSaveDocuments:
    payloads, total = v1._read_archive_payloads(data)
    manifest = v1._decode_canonical_json(payloads[v1.MANIFEST_PATH], path=v1.MANIFEST_PATH)
    versions = (manifest.get("format_version"), manifest.get("codec_version"))
    if any(type(version) is not int for version in versions):
        raise SaveCompatibilityError("save_version_unsupported", "不支持此存档版本。")
    if versions == (1, 1):
        validated = v1.validate_mwesave_documents(data)
        if strict_load:
            raise SaveCompatibilityError(V1_LOAD_CODE, V1_LOAD_MESSAGE)
        return validated
    if versions == (2, 2):
        return _validate(data, payloads, total)
    raise SaveCompatibilityError("save_version_unsupported", "不支持此存档版本。")
