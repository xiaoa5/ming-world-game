"""Strict, read-only loader for the locked Ming normative source pack."""

from __future__ import annotations

from collections.abc import Mapping
from functools import lru_cache
import csv
import hashlib
from importlib import resources
import io
import json
import re
import unicodedata
from urllib.parse import urlsplit

from .model import (
    HistoricalAliasGroup,
    HistoricalOfficeProfile,
    HistoricalPassage,
    HistoricalSearchBudget,
    HistoricalSourcePack,
    HistoricalSourcePackIdentity,
    HistoricalWork,
)


SOURCE_PACK_ID = "ming-normative-grep-v1"
SOURCE_PACK_VERSION = 1
SOURCE_PACK_CONTENT_SHA256 = (
    "04470f518ca1aec0bf72e9cecf8cf0593fccb9ce5fb25ab460e38b24f91143dd"
)
SOURCE_PACK_METADATA_SHA256 = (
    "408ecedafee956943b35c201fd21b95f2a0ad06b636e41ec9b2358933d445651"
)
SOURCE_PACK_RESOURCE_DIR = ("packs", "ming_normative_v1")
SOURCE_PACK_RESOURCE_FILES = frozenset(
    {
        "source_pack.json",
        "works.json",
        "topics.json",
        "policies.json",
        "aliases.json",
        "office_profiles.json",
        "passages.jsonl",
        "grep_corpus.tsv",
    }
)
ALLOWED_SOURCE_HOSTS = frozenset({"zh.wikisource.org"})
EXPECTED_PASSAGE_COUNT = 44
EXPECTED_WORK_COUNT = 6
EXPECTED_TOPIC_COUNT = 18
EXPECTED_POLICY_COUNT = 6
_ID_RE = re.compile(r"[a-z][a-z0-9_:-]{0,63}\Z")
_PASSAGE_ID_RE = re.compile(r"[A-Z0-9]+(?:-[A-Z0-9]+)+\Z")
_SHA256_RE = re.compile(r"[0-9a-f]{64}\Z")
_GREP_COLUMNS = (
    "passage_id",
    "work_id",
    "work_title",
    "authority",
    "section",
    "topics",
    "policy_tags",
    "keywords",
    "original_text",
    "modern_gloss",
)


class HistoricalSourcePackError(ValueError):
    """Raised when the installed immutable pack violates its lock."""


def _reject_json_constant(value: str) -> None:
    raise HistoricalSourcePackError(f"non-finite JSON constant: {value}")


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise HistoricalSourcePackError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def _load_json_bytes(payload: bytes, *, source: str) -> object:
    try:
        text = payload.decode("utf-8")
        return json.loads(
            text,
            object_pairs_hook=_unique_object,
            parse_constant=_reject_json_constant,
        )
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise HistoricalSourcePackError(f"invalid JSON in {source}") from exc


def _load_json_lines(payload: bytes, *, source: str) -> list[object]:
    try:
        text = payload.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise HistoricalSourcePackError(f"invalid UTF-8 in {source}") from exc
    rows: list[object] = []
    for line_number, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            raise HistoricalSourcePackError(
                f"blank JSONL row in {source}:{line_number}"
            )
        try:
            rows.append(
                json.loads(
                    line,
                    object_pairs_hook=_unique_object,
                    parse_constant=_reject_json_constant,
                )
            )
        except json.JSONDecodeError as exc:
            raise HistoricalSourcePackError(
                f"invalid JSON in {source}:{line_number}"
            ) from exc
    return rows


def _mapping(value: object, *, field: str) -> dict[str, object]:
    if type(value) is not dict:
        raise HistoricalSourcePackError(f"{field} must be an object")
    return value


def _list(value: object, *, field: str) -> list[object]:
    if type(value) is not list:
        raise HistoricalSourcePackError(f"{field} must be an array")
    return value


def _exact_keys(
    value: dict[str, object],
    expected: frozenset[str],
    *,
    field: str,
) -> None:
    actual = frozenset(value)
    if actual != expected:
        missing = sorted(expected - actual)
        extra = sorted(actual - expected)
        raise HistoricalSourcePackError(
            f"{field} keys mismatch; missing={missing}, extra={extra}"
        )


def _text(value: object, *, field: str, allow_empty: bool = False) -> str:
    if type(value) is not str:
        raise HistoricalSourcePackError(f"{field} must be an exact str")
    if not allow_empty and not value.strip():
        raise HistoricalSourcePackError(f"{field} cannot be blank")
    if any(
        unicodedata.category(char) in {"Cc", "Cf", "Cs", "Zl", "Zp"}
        for char in value
    ):
        raise HistoricalSourcePackError(f"{field} contains an unsafe control")
    return value


def _integer(value: object, *, field: str, minimum: int = 0) -> int:
    if type(value) is not int or value < minimum:
        raise HistoricalSourcePackError(
            f"{field} must be an exact int >= {minimum}"
        )
    return value


def _string_tuple(
    value: object,
    *,
    field: str,
    allow_empty: bool = False,
) -> tuple[str, ...]:
    rows = _list(value, field=field)
    if not allow_empty and not rows:
        raise HistoricalSourcePackError(f"{field} cannot be empty")
    result = tuple(_text(row, field=f"{field}[]") for row in rows)
    if len(set(result)) != len(result):
        raise HistoricalSourcePackError(f"{field} contains duplicates")
    return result


def _identifier(value: object, *, field: str) -> str:
    result = _text(value, field=field)
    if not _ID_RE.fullmatch(result):
        raise HistoricalSourcePackError(f"{field} is not a valid identifier")
    return result


def _https_url(value: object, *, field: str) -> str:
    result = _text(value, field=field)
    if any(char.isspace() for char in result):
        raise HistoricalSourcePackError(f"{field} is outside the source allowlist")
    try:
        parsed = urlsplit(result)
        port = parsed.port
    except ValueError as exc:
        raise HistoricalSourcePackError(
            f"{field} is outside the source allowlist"
        ) from exc
    if (
        parsed.scheme != "https"
        or parsed.hostname is None
        or parsed.hostname.casefold() not in ALLOWED_SOURCE_HOSTS
        or parsed.username is not None
        or parsed.password is not None
        or port not in (None, 443)
    ):
        raise HistoricalSourcePackError(f"{field} is outside the source allowlist")
    return result


def _sha256(value: object, *, field: str) -> str:
    result = _text(value, field=field)
    if not _SHA256_RE.fullmatch(result):
        raise HistoricalSourcePackError(f"{field} must be lowercase SHA-256")
    return result


def _read_pack_payloads() -> dict[str, bytes]:
    """Read only the locked runtime resources through importlib.resources."""

    root = resources.files("ming_world_engine.historical_sources")
    for segment in SOURCE_PACK_RESOURCE_DIR:
        root = root.joinpath(segment)
    try:
        actual = frozenset(child.name for child in root.iterdir())
    except (FileNotFoundError, NotADirectoryError) as exc:
        raise HistoricalSourcePackError("historical source pack is not installed") from exc
    if actual != SOURCE_PACK_RESOURCE_FILES:
        raise HistoricalSourcePackError(
            "runtime source-pack inventory mismatch; "
            f"missing={sorted(SOURCE_PACK_RESOURCE_FILES - actual)}, "
            f"extra={sorted(actual - SOURCE_PACK_RESOURCE_FILES)}"
        )
    return {
        name: root.joinpath(name).read_bytes()
        for name in sorted(SOURCE_PACK_RESOURCE_FILES)
    }


def _parse_registry(
    document: object,
    *,
    kind: str,
) -> tuple[tuple[str, str], ...]:
    id_key = f"{kind}_id"
    rows = _list(document, field=f"{kind}s")
    result: list[tuple[str, str]] = []
    for index, raw in enumerate(rows):
        row = _mapping(raw, field=f"{kind}s[{index}]")
        _exact_keys(
            row,
            frozenset({id_key, "label"}),
            field=f"{kind}s[{index}]",
        )
        result.append(
            (
                _identifier(row[id_key], field=f"{kind}s[{index}].{id_key}"),
                _text(row["label"], field=f"{kind}s[{index}].label"),
            )
        )
    ids = [item[0] for item in result]
    if len(set(ids)) != len(ids):
        raise HistoricalSourcePackError(f"duplicate {id_key}")
    return tuple(result)


def _parse_works(document: object) -> tuple[HistoricalWork, ...]:
    rows = _list(document, field="works")
    expected = frozenset(
        {
            "work_id",
            "title",
            "authority",
            "source_url",
            "display_url",
            "source_revision",
            "original_work_rights",
            "transcription_license",
            "transcription_script",
            "transcription_status",
        }
    )
    works: list[HistoricalWork] = []
    for index, raw in enumerate(rows):
        row = _mapping(raw, field=f"works[{index}]")
        _exact_keys(row, expected, field=f"works[{index}]")
        authority = _text(row["authority"], field=f"works[{index}].authority")
        if authority not in {"ancestral", "statutory", "administrative"}:
            raise HistoricalSourcePackError("unknown work authority")
        works.append(
            HistoricalWork(
                work_id=_identifier(
                    row["work_id"], field=f"works[{index}].work_id"
                ),
                title=_text(row["title"], field=f"works[{index}].title"),
                authority=authority,
                source_url=_https_url(
                    row["source_url"], field=f"works[{index}].source_url"
                ),
                display_url=_https_url(
                    row["display_url"], field=f"works[{index}].display_url"
                ),
                source_revision=_text(
                    row["source_revision"],
                    field=f"works[{index}].source_revision",
                ),
                original_work_rights=_text(
                    row["original_work_rights"],
                    field=f"works[{index}].original_work_rights",
                ),
                transcription_license=_text(
                    row["transcription_license"],
                    field=f"works[{index}].transcription_license",
                ),
                transcription_script=_text(
                    row["transcription_script"],
                    field=f"works[{index}].transcription_script",
                ),
                transcription_status=_text(
                    row["transcription_status"],
                    field=f"works[{index}].transcription_status",
                ),
            )
        )
    ids = [work.work_id for work in works]
    if len(set(ids)) != len(ids):
        raise HistoricalSourcePackError("duplicate work_id")
    return tuple(works)


def _parse_aliases(
    document: object,
    *,
    allowed_group_ids: frozenset[str],
) -> tuple[HistoricalAliasGroup, ...]:
    raw_groups = _mapping(document, field="aliases")
    groups: list[HistoricalAliasGroup] = []
    for group_id in sorted(raw_groups):
        if group_id not in allowed_group_ids:
            raise HistoricalSourcePackError(f"unknown alias group: {group_id}")
        row = _mapping(raw_groups[group_id], field=f"aliases.{group_id}")
        _exact_keys(
            row,
            frozenset({"modern", "historical"}),
            field=f"aliases.{group_id}",
        )
        modern = _string_tuple(row["modern"], field=f"aliases.{group_id}.modern")
        historical = _string_tuple(
            row["historical"], field=f"aliases.{group_id}.historical"
        )
        if set(modern) & set(historical):
            raise HistoricalSourcePackError(
                f"alias group overlaps modern/historical: {group_id}"
            )
        groups.append(
            HistoricalAliasGroup(
                group_id=group_id,
                modern=modern,
                historical=historical,
            )
        )
    return tuple(groups)


def _parse_office_profiles(
    document: object,
    *,
    work_ids: frozenset[str],
    topic_ids: frozenset[str],
) -> tuple[HistoricalOfficeProfile, ...]:
    rows = _list(document, field="office_profiles")
    expected = frozenset(
        {
            "office_id",
            "label",
            "preferred_topics",
            "preferred_works",
            "search_budget",
        }
    )
    profiles: list[HistoricalOfficeProfile] = []
    for index, raw in enumerate(rows):
        row = _mapping(raw, field=f"office_profiles[{index}]")
        _exact_keys(row, expected, field=f"office_profiles[{index}]")
        preferred_topics = _string_tuple(
            row["preferred_topics"],
            field=f"office_profiles[{index}].preferred_topics",
        )
        preferred_works = _string_tuple(
            row["preferred_works"],
            field=f"office_profiles[{index}].preferred_works",
        )
        if not set(preferred_topics) <= topic_ids:
            raise HistoricalSourcePackError("office profile references unknown topic")
        if not set(preferred_works) <= work_ids:
            raise HistoricalSourcePackError("office profile references unknown work")
        budget = _mapping(
            row["search_budget"],
            field=f"office_profiles[{index}].search_budget",
        )
        _exact_keys(
            budget,
            frozenset({"queries", "results_per_query", "passages_to_read"}),
            field=f"office_profiles[{index}].search_budget",
        )
        profile = HistoricalOfficeProfile(
            office_id=_identifier(
                row["office_id"], field=f"office_profiles[{index}].office_id"
            ),
            label=_text(row["label"], field=f"office_profiles[{index}].label"),
            preferred_topics=preferred_topics,
            preferred_works=preferred_works,
            search_budget=HistoricalSearchBudget(
                queries=_integer(
                    budget["queries"],
                    field=f"office_profiles[{index}].search_budget.queries",
                    minimum=1,
                ),
                results_per_query=_integer(
                    budget["results_per_query"],
                    field=(
                        f"office_profiles[{index}]."
                        "search_budget.results_per_query"
                    ),
                    minimum=1,
                ),
                passages_to_read=_integer(
                    budget["passages_to_read"],
                    field=(
                        f"office_profiles[{index}]."
                        "search_budget.passages_to_read"
                    ),
                    minimum=1,
                ),
            ),
        )
        if (
            profile.search_budget.queries > 2
            or profile.search_budget.results_per_query > 8
            or profile.search_budget.passages_to_read > 3
        ):
            raise HistoricalSourcePackError("office profile exceeds search budget")
        profiles.append(profile)
    ids = [profile.office_id for profile in profiles]
    if len(set(ids)) != len(ids):
        raise HistoricalSourcePackError("duplicate office_id")
    return tuple(profiles)


def _parse_passages(
    rows: list[object],
    *,
    work_ids: frozenset[str],
    topic_ids: frozenset[str],
    policy_ids: frozenset[str],
) -> tuple[HistoricalPassage, ...]:
    expected = frozenset(
        {
            "passage_id",
            "source_pack_id",
            "work_id",
            "section",
            "original_text",
            "modern_gloss",
            "keywords",
            "topics",
            "policy_tags",
            "source_url",
            "source_revision",
            "source_accessed_at",
            "source_locator",
            "source_text_sha256",
            "editorial_note",
            "review_status",
            "schema_version",
        }
    )
    passages: list[HistoricalPassage] = []
    for index, raw in enumerate(rows):
        row = _mapping(raw, field=f"passages[{index}]")
        _exact_keys(row, expected, field=f"passages[{index}]")
        passage_id = _text(
            row["passage_id"], field=f"passages[{index}].passage_id"
        )
        if not _PASSAGE_ID_RE.fullmatch(passage_id):
            raise HistoricalSourcePackError("invalid passage_id")
        source_pack_id = _text(
            row["source_pack_id"],
            field=f"passages[{index}].source_pack_id",
        )
        if source_pack_id != SOURCE_PACK_ID:
            raise HistoricalSourcePackError("passage source_pack_id mismatch")
        work_id = _identifier(row["work_id"], field=f"passages[{index}].work_id")
        if work_id not in work_ids:
            raise HistoricalSourcePackError("passage references unknown work")
        topics = _string_tuple(
            row["topics"],
            field=f"passages[{index}].topics",
            allow_empty=True,
        )
        policies = _string_tuple(
            row["policy_tags"],
            field=f"passages[{index}].policy_tags",
            allow_empty=True,
        )
        if not set(topics) <= topic_ids:
            raise HistoricalSourcePackError("passage references unknown topic")
        if not set(policies) <= policy_ids:
            raise HistoricalSourcePackError("passage references unknown policy")
        original_text = _text(
            row["original_text"], field=f"passages[{index}].original_text"
        )
        text_hash = hashlib.sha256(
            unicodedata.normalize("NFKC", original_text)
            .strip()
            .encode("utf-8")
        ).hexdigest()
        source_text_sha256 = _sha256(
            row["source_text_sha256"],
            field=f"passages[{index}].source_text_sha256",
        )
        if text_hash != source_text_sha256:
            raise HistoricalSourcePackError(
                f"{passage_id}: source text hash mismatch"
            )
        passages.append(
            HistoricalPassage(
                passage_id=passage_id,
                source_pack_id=source_pack_id,
                work_id=work_id,
                section=_text(
                    row["section"], field=f"passages[{index}].section"
                ),
                original_text=original_text,
                modern_gloss=_text(
                    row["modern_gloss"],
                    field=f"passages[{index}].modern_gloss",
                ),
                keywords=_string_tuple(
                    row["keywords"], field=f"passages[{index}].keywords"
                ),
                topics=topics,
                policy_tags=policies,
                source_url=_https_url(
                    row["source_url"], field=f"passages[{index}].source_url"
                ),
                source_revision=_text(
                    row["source_revision"],
                    field=f"passages[{index}].source_revision",
                ),
                source_accessed_at=_text(
                    row["source_accessed_at"],
                    field=f"passages[{index}].source_accessed_at",
                ),
                source_locator=_text(
                    row["source_locator"],
                    field=f"passages[{index}].source_locator",
                ),
                source_text_sha256=source_text_sha256,
                editorial_note=_text(
                    row["editorial_note"],
                    field=f"passages[{index}].editorial_note",
                    allow_empty=True,
                ),
                review_status=_text(
                    row["review_status"],
                    field=f"passages[{index}].review_status",
                ),
                schema_version=_integer(
                    row["schema_version"],
                    field=f"passages[{index}].schema_version",
                    minimum=1,
                ),
            )
        )
        if passages[-1].schema_version != 1:
            raise HistoricalSourcePackError(
                f"{passage_id}: passage schema_version mismatch"
            )
    ids = [passage.passage_id for passage in passages]
    if len(set(ids)) != len(ids):
        raise HistoricalSourcePackError("duplicate passage_id")
    return tuple(passages)


def _validate_grep_corpus(
    payload: bytes,
    *,
    passages: tuple[HistoricalPassage, ...],
    works: tuple[HistoricalWork, ...],
) -> str:
    try:
        text = payload.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise HistoricalSourcePackError("grep_corpus.tsv is not UTF-8") from exc
    if (
        "\r" in text
        or "\x85" in text
        or "\u2028" in text
        or "\u2029" in text
        or not text.endswith("\n")
        or text.count("\n") != len(passages) + 1
    ):
        raise HistoricalSourcePackError("grep corpus physical line lock mismatch")
    reader = csv.reader(io.StringIO(text), delimiter="\t", strict=True)
    rows = list(reader)
    if not rows or tuple(rows[0]) != _GREP_COLUMNS:
        raise HistoricalSourcePackError("grep corpus header mismatch")
    if len(rows) != len(passages) + 1:
        raise HistoricalSourcePackError("grep corpus row count mismatch")
    work_map = {work.work_id: work for work in works}
    expected_rows = {
        passage.passage_id: (
            passage.passage_id,
            passage.work_id,
            work_map[passage.work_id].title,
            work_map[passage.work_id].authority,
            passage.section,
            "|".join(passage.topics),
            "|".join(passage.policy_tags),
            "|".join(passage.keywords),
            passage.original_text,
            passage.modern_gloss,
        )
        for passage in passages
    }
    seen: set[str] = set()
    for row in rows[1:]:
        if len(row) != len(_GREP_COLUMNS):
            raise HistoricalSourcePackError("grep corpus column count mismatch")
        passage_id = row[0]
        if passage_id in seen or tuple(row) != expected_rows.get(passage_id):
            raise HistoricalSourcePackError(
                f"grep corpus row mismatch: {passage_id}"
            )
        seen.add(passage_id)
    if seen != set(expected_rows):
        raise HistoricalSourcePackError("grep corpus inventory mismatch")
    return text


def _load_pack_from_payloads(payloads: Mapping[str, bytes]) -> HistoricalSourcePack:
    """Validate an in-memory runtime pack; kept private for tamper tests."""

    if type(payloads) not in (dict,):
        payloads = dict(payloads)
    actual = frozenset(payloads)
    if actual != SOURCE_PACK_RESOURCE_FILES:
        raise HistoricalSourcePackError("runtime source-pack payload mismatch")
    for name, payload in payloads.items():
        if type(name) is not str or type(payload) is not bytes:
            raise HistoricalSourcePackError("pack payloads must be bytes by name")

    source_pack = _mapping(
        _load_json_bytes(payloads["source_pack.json"], source="source_pack.json"),
        field="source_pack",
    )
    _exact_keys(
        source_pack,
        frozenset(
            {
                "schema",
                "source_pack_id",
                "source_pack_version",
                "title",
                "language",
                "created_at",
                "editorial_status",
                "public_release_status",
                "search_design",
                "passage_count",
                "work_count",
                "topic_count",
                "policy_count",
                "content_sha256",
                "notes",
            }
        ),
        field="source_pack",
    )
    schema = _mapping(source_pack["schema"], field="source_pack.schema")
    _exact_keys(
        schema,
        frozenset({"name", "version"}),
        field="source_pack.schema",
    )
    if (
        _text(schema["name"], field="source_pack.schema.name")
        != "mwe.historical_source_pack"
        or _integer(
            schema["version"],
            field="source_pack.schema.version",
            minimum=1,
        )
        != 1
    ):
        raise HistoricalSourcePackError("source pack schema mismatch")
    if (
        _text(
            source_pack["source_pack_id"],
            field="source_pack.source_pack_id",
        )
        != SOURCE_PACK_ID
        or _integer(
            source_pack["source_pack_version"],
            field="source_pack.source_pack_version",
            minimum=1,
        )
        != SOURCE_PACK_VERSION
    ):
        raise HistoricalSourcePackError("source pack identity mismatch")

    works_document = _load_json_bytes(payloads["works.json"], source="works.json")
    topics_document = _load_json_bytes(
        payloads["topics.json"], source="topics.json"
    )
    policies_document = _load_json_bytes(
        payloads["policies.json"], source="policies.json"
    )
    aliases_document = _load_json_bytes(
        payloads["aliases.json"], source="aliases.json"
    )
    offices_document = _load_json_bytes(
        payloads["office_profiles.json"], source="office_profiles.json"
    )
    passage_documents = _load_json_lines(
        payloads["passages.jsonl"], source="passages.jsonl"
    )

    canonical_document = {
        "works": works_document,
        "topics": topics_document,
        "policies": policies_document,
        "aliases": aliases_document,
        "office_profiles": offices_document,
        "passages": passage_documents,
    }
    canonical_payload = json.dumps(
        canonical_document,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    content_sha256 = hashlib.sha256(canonical_payload).hexdigest()
    declared_content_sha256 = _sha256(
        source_pack["content_sha256"],
        field="source_pack.content_sha256",
    )
    if (
        content_sha256 != SOURCE_PACK_CONTENT_SHA256
        or declared_content_sha256 != SOURCE_PACK_CONTENT_SHA256
    ):
        raise HistoricalSourcePackError("runtime content SHA-256 mismatch")

    works = _parse_works(works_document)
    topics = _parse_registry(topics_document, kind="topic")
    policies = _parse_registry(policies_document, kind="policy")
    work_ids = frozenset(work.work_id for work in works)
    topic_ids = frozenset(item[0] for item in topics)
    policy_ids = frozenset(item[0] for item in policies)
    aliases = _parse_aliases(
        aliases_document,
        allowed_group_ids=topic_ids | policy_ids,
    )
    office_profiles = _parse_office_profiles(
        offices_document,
        work_ids=work_ids,
        topic_ids=topic_ids,
    )
    passages = _parse_passages(
        passage_documents,
        work_ids=work_ids,
        topic_ids=topic_ids,
        policy_ids=policy_ids,
    )
    work_map = {work.work_id: work for work in works}
    for passage in passages:
        work = work_map[passage.work_id]
        if (
            passage.source_url != work.source_url
            or passage.source_revision != work.source_revision
        ):
            raise HistoricalSourcePackError(
                f"{passage.passage_id}: source provenance disagrees with work"
            )
    grep_corpus = _validate_grep_corpus(
        payloads["grep_corpus.tsv"],
        passages=passages,
        works=works,
    )

    actual_counts = (
        len(passages),
        len(works),
        len(topics),
        len(policies),
    )
    expected_counts = (
        EXPECTED_PASSAGE_COUNT,
        EXPECTED_WORK_COUNT,
        EXPECTED_TOPIC_COUNT,
        EXPECTED_POLICY_COUNT,
    )
    declared_counts = (
        _integer(source_pack["passage_count"], field="source_pack.passage_count"),
        _integer(source_pack["work_count"], field="source_pack.work_count"),
        _integer(source_pack["topic_count"], field="source_pack.topic_count"),
        _integer(source_pack["policy_count"], field="source_pack.policy_count"),
    )
    if actual_counts != expected_counts or declared_counts != expected_counts:
        raise HistoricalSourcePackError("source pack count lock mismatch")

    _string_tuple(source_pack["notes"], field="source_pack.notes")
    if (
        hashlib.sha256(payloads["source_pack.json"]).hexdigest()
        != SOURCE_PACK_METADATA_SHA256
    ):
        raise HistoricalSourcePackError("source pack metadata SHA-256 mismatch")
    identity = HistoricalSourcePackIdentity(
        source_pack_id=SOURCE_PACK_ID,
        source_pack_version=SOURCE_PACK_VERSION,
        content_sha256=SOURCE_PACK_CONTENT_SHA256,
        passage_count=EXPECTED_PASSAGE_COUNT,
        work_count=EXPECTED_WORK_COUNT,
        topic_count=EXPECTED_TOPIC_COUNT,
        policy_count=EXPECTED_POLICY_COUNT,
    )
    return HistoricalSourcePack(
        identity=identity,
        title=_text(source_pack["title"], field="source_pack.title"),
        language=_text(source_pack["language"], field="source_pack.language"),
        editorial_status=_text(
            source_pack["editorial_status"],
            field="source_pack.editorial_status",
        ),
        public_release_status=_text(
            source_pack["public_release_status"],
            field="source_pack.public_release_status",
        ),
        works=works,
        topics=topics,
        policies=policies,
        aliases=aliases,
        office_profiles=office_profiles,
        passages=passages,
        grep_corpus=grep_corpus,
    )


@lru_cache(maxsize=1)
def load_historical_source_pack() -> HistoricalSourcePack:
    """Load and validate the single production source pack."""

    return _load_pack_from_payloads(_read_pack_payloads())


def clear_historical_source_pack_cache() -> None:
    """Clear only the immutable loader cache (primarily for isolated tests)."""

    load_historical_source_pack.cache_clear()
