"""Deterministic fixed-string retrieval over the locked source pack."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
from importlib import resources
import json
import shutil
import subprocess
from typing import Literal

from .model import (
    HistoricalPassage,
    HistoricalPassageView,
    HistoricalSearchHit,
    HistoricalSearchQuery,
    HistoricalSearchTrace,
    HistoricalSourcePack,
    HistoricalWork,
    ResolvedSearchBackend,
    SearchBackend,
)
from .pack import load_historical_source_pack
from .text_safety import normalize_text, validate_passage_id


MAX_EXPANDED_TERMS = 32
RG_TIMEOUT_SECONDS = 3.0
_GREP_CORPUS_RESOURCE = ("packs", "ming_normative_v1", "grep_corpus.tsv")
_NFKC_COMPATIBILITY_QUERY_CHARS = frozenset(",;!:()")
_FIELD_ORDER = (
    "original_text",
    "modern_gloss",
    "keywords",
    "topics",
    "policy_tags",
)


class HistoricalSearchError(ValueError):
    """Raised for invalid filters or a bounded search backend failure."""


class HistoricalSearchBackendUnavailable(HistoricalSearchError):
    """Raised when the explicitly requested optional backend is absent."""


@dataclass(frozen=True, slots=True)
class _ExpansionPlan:
    any_groups: tuple[tuple[str, ...], ...]
    all_groups: tuple[tuple[str, ...], ...]
    exclude_groups: tuple[tuple[str, ...], ...]
    positive_terms: tuple[str, ...]


def _stable_unique(values: tuple[str, ...] | list[str]) -> tuple[str, ...]:
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        if value not in seen:
            seen.add(value)
            result.append(value)
    return tuple(result)


def _alias_variants(
    pack: HistoricalSourcePack,
    term: str,
    *,
    enabled: bool,
) -> tuple[str, ...]:
    if not enabled:
        return (term,)
    variants: list[str] = [term]
    for group in pack.aliases:
        normalized = tuple(
            normalize_text(value) for value in group.modern + group.historical
        )
        if term in normalized:
            variants.extend(normalized)
    return _stable_unique(variants)


def _build_expansion_plan(
    pack: HistoricalSourcePack,
    query: HistoricalSearchQuery,
) -> _ExpansionPlan:
    def groups(terms: tuple[str, ...]) -> tuple[tuple[str, ...], ...]:
        return tuple(
            _alias_variants(
                pack,
                term,
                enabled=query.expand_aliases,
            )
            for term in terms
        )

    any_groups = groups(query.terms_any)
    all_groups = groups(query.terms_all)
    exclude_groups = groups(query.exclude_terms)
    all_expanded = _stable_unique(
        [
            term
            for group in (*any_groups, *all_groups, *exclude_groups)
            for term in group
        ]
    )
    if len(all_expanded) > MAX_EXPANDED_TERMS:
        raise HistoricalSearchError(
            f"alias expansion exceeds {MAX_EXPANDED_TERMS} unique terms"
        )
    positive_terms = _stable_unique(
        [term for group in (*any_groups, *all_groups) for term in group]
    )
    return _ExpansionPlan(
        any_groups=any_groups,
        all_groups=all_groups,
        exclude_groups=exclude_groups,
        positive_terms=positive_terms,
    )


def _validate_registry_filters(
    pack: HistoricalSourcePack,
    query: HistoricalSearchQuery,
) -> None:
    work_ids = {work.work_id for work in pack.works}
    topic_ids = {topic_id for topic_id, _ in pack.topics}
    policy_ids = {policy_id for policy_id, _ in pack.policies}
    unknown_works = set(query.work_ids) - work_ids
    unknown_topics = set(query.topic_ids) - topic_ids
    unknown_policies = set(query.policy_ids) - policy_ids
    if unknown_works:
        raise HistoricalSearchError(
            f"unknown work_ids: {sorted(unknown_works)}"
        )
    if unknown_topics:
        raise HistoricalSearchError(
            f"unknown topic_ids: {sorted(unknown_topics)}"
        )
    if unknown_policies:
        raise HistoricalSearchError(
            f"unknown policy_ids: {sorted(unknown_policies)}"
        )


def _normalized_fields(passage: HistoricalPassage) -> dict[str, object]:
    return {
        "original_text": normalize_text(passage.original_text),
        "modern_gloss": normalize_text(passage.modern_gloss),
        "keywords": tuple(normalize_text(value) for value in passage.keywords),
        "topics": tuple(normalize_text(value) for value in passage.topics),
        "policy_tags": tuple(
            normalize_text(value) for value in passage.policy_tags
        ),
    }


def _term_fields(term: str, fields: dict[str, object]) -> tuple[str, ...]:
    matched: list[str] = []
    if term in fields["original_text"]:
        matched.append("original_text")
    if term in fields["modern_gloss"]:
        matched.append("modern_gloss")
    for field in ("keywords", "topics", "policy_tags"):
        if any(term in value for value in fields[field]):
            matched.append(field)
    return tuple(matched)


def _concept_matches(
    variants: tuple[str, ...],
    fields: dict[str, object],
) -> bool:
    return any(_term_fields(variant, fields) for variant in variants)


def _passes_filters(
    passage: HistoricalPassage,
    fields: dict[str, object],
    query: HistoricalSearchQuery,
    expansion: _ExpansionPlan,
) -> bool:
    if query.work_ids and passage.work_id not in query.work_ids:
        return False
    if query.topic_ids and not set(query.topic_ids).intersection(passage.topics):
        return False
    if query.policy_ids and not set(query.policy_ids).intersection(
        passage.policy_tags
    ):
        return False
    if not any(
        _concept_matches(group, fields)
        for group in expansion.any_groups
    ):
        return False
    if not all(
        _concept_matches(group, fields)
        for group in expansion.all_groups
    ):
        return False
    if any(
        _concept_matches(group, fields)
        for group in expansion.exclude_groups
    ):
        return False
    return True


def _score_passage(
    passage: HistoricalPassage,
    fields: dict[str, object],
    *,
    query_phrase: str,
    expanded_terms: tuple[str, ...],
) -> tuple[int, tuple[str, ...], tuple[str, ...]]:
    score = 0
    matched_terms: list[str] = []
    matched_fields: set[str] = set()
    if query_phrase and query_phrase in fields["original_text"]:
        score += 12
        matched_fields.add("original_text")
    if query_phrase and query_phrase in fields["modern_gloss"]:
        score += 5
        matched_fields.add("modern_gloss")
    for term in expanded_terms:
        term_fields = _term_fields(term, fields)
        if not term_fields:
            continue
        matched_terms.append(term)
        matched_fields.update(term_fields)
        if "original_text" in term_fields:
            score += 8
        if "keywords" in term_fields:
            score += 6
        if "topics" in term_fields or "policy_tags" in term_fields:
            score += 5
        if "modern_gloss" in term_fields:
            score += 3
    return (
        score,
        tuple(matched_terms),
        tuple(field for field in _FIELD_ORDER if field in matched_fields),
    )


def _snippet(
    passage: HistoricalPassage,
    expanded_terms: tuple[str, ...],
) -> str:
    text = " ".join(passage.original_text.split())
    if len(text) <= 240:
        return text
    normalized = normalize_text(text)
    positions = [
        position
        for term in expanded_terms
        if (position := normalized.find(term)) >= 0
    ]
    start = max(0, (min(positions) if positions else 0) - 80)
    prefix = "…" if start else ""
    available = 240 - len(prefix)
    suffix = "…" if start + available < len(text) else ""
    available -= len(suffix)
    return prefix + text[start : start + available] + suffix


def _resolve_backend(backend: SearchBackend) -> ResolvedSearchBackend:
    if type(backend) is not str or backend not in {"auto", "python", "ripgrep"}:
        raise HistoricalSearchError("backend must be auto, python, or ripgrep")
    rg = shutil.which("rg")
    if backend == "python":
        return "python"
    if backend == "ripgrep":
        if rg is None:
            raise HistoricalSearchBackendUnavailable("ripgrep is not installed")
        return "ripgrep"
    return "ripgrep" if rg is not None else "python"


def _ripgrep_candidates(
    pack: HistoricalSourcePack,
    terms: tuple[str, ...],
) -> frozenset[str]:
    executable = shutil.which("rg")
    if executable is None:
        raise HistoricalSearchBackendUnavailable("ripgrep is not installed")
    command = [
        executable,
        "--line-number",
        "--fixed-strings",
        "--ignore-case",
        "--no-filename",
        "--no-heading",
        "--color=never",
    ]
    for term in terms:
        command.extend(("-e", term))
    corpus = resources.files("ming_world_engine.historical_sources")
    for segment in _GREP_CORPUS_RESOURCE:
        corpus = corpus.joinpath(segment)
    try:
        with resources.as_file(corpus) as corpus_path:
            completed = subprocess.run(
                [*command, str(corpus_path)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="strict",
                timeout=RG_TIMEOUT_SECONDS,
                shell=False,
                check=False,
            )
    except (OSError, subprocess.SubprocessError) as exc:
        raise HistoricalSearchError("ripgrep candidate search failed") from exc
    if completed.returncode not in (0, 1):
        raise HistoricalSearchError("ripgrep candidate search failed")
    candidates: set[str] = set()
    for output_line in completed.stdout.splitlines():
        line_number_text, separator, payload = output_line.partition(":")
        if not separator or not line_number_text.isdecimal():
            raise HistoricalSearchError("ripgrep returned an invalid line")
        if int(line_number_text) == 1:
            continue
        passage_id, separator, _ = payload.partition("\t")
        if not separator:
            raise HistoricalSearchError("ripgrep returned an invalid corpus row")
        candidates.add(passage_id)
    compatibility_terms = tuple(
        term
        for term in terms
        if any(char in _NFKC_COMPATIBILITY_QUERY_CHARS for char in term)
    )
    if compatibility_terms:
        for raw_line in pack.grep_corpus.splitlines()[1:]:
            passage_id, separator, rest = raw_line.partition("\t")
            if not separator:
                raise HistoricalSearchError("invalid canonical grep corpus")
            normalized_rest = normalize_text(rest)
            if any(term in normalized_rest for term in compatibility_terms):
                candidates.add(passage_id)
    known = {passage.passage_id for passage in pack.passages}
    if not candidates <= known:
        raise HistoricalSearchError("ripgrep returned an unknown passage")
    return frozenset(candidates)


def _query_digest(
    pack: HistoricalSourcePack,
    query: HistoricalSearchQuery,
    *,
    backend: ResolvedSearchBackend,
) -> str:
    payload = {
        "source_pack_id": pack.identity.source_pack_id,
        "source_pack_sha256": pack.identity.content_sha256,
        "backend": backend,
        "terms_any": query.terms_any,
        "terms_all": query.terms_all,
        "exclude_terms": query.exclude_terms,
        "work_ids": query.work_ids,
        "topic_ids": query.topic_ids,
        "policy_ids": query.policy_ids,
        "expand_aliases": query.expand_aliases,
        "max_results": query.max_results,
    }
    encoded = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def search_historical_sources_with_trace(
    query: HistoricalSearchQuery,
    *,
    backend: SearchBackend = "auto",
) -> tuple[tuple[HistoricalSearchHit, ...], HistoricalSearchTrace]:
    """Search the locked pack and return hits plus a bounded deterministic trace."""

    if type(query) is not HistoricalSearchQuery:
        raise HistoricalSearchError("query must be HistoricalSearchQuery")
    pack = load_historical_source_pack()
    _validate_registry_filters(pack, query)
    resolved_backend = _resolve_backend(backend)
    expansion = _build_expansion_plan(pack, query)
    positive_terms = expansion.positive_terms
    if resolved_backend == "ripgrep":
        candidate_set = _ripgrep_candidates(pack, positive_terms)
    else:
        candidate_set = frozenset(
            passage.passage_id for passage in pack.passages
        )
    candidate_ids = tuple(
        passage.passage_id
        for passage in pack.passages
        if passage.passage_id in candidate_set
    )
    work_map: dict[str, HistoricalWork] = {
        work.work_id: work for work in pack.works
    }
    query_phrase = " ".join(query.terms_any + query.terms_all)
    scored: list[tuple[int, str, HistoricalSearchHit]] = []
    for passage in pack.passages:
        if passage.passage_id not in candidate_set:
            continue
        fields = _normalized_fields(passage)
        if not _passes_filters(passage, fields, query, expansion):
            continue
        score, matched_terms, matched_fields = _score_passage(
            passage,
            fields,
            query_phrase=query_phrase,
            expanded_terms=positive_terms,
        )
        if score <= 0:
            continue
        work = work_map[passage.work_id]
        hit = HistoricalSearchHit(
            passage_id=passage.passage_id,
            score=score,
            matched_terms=matched_terms,
            matched_fields=matched_fields,
            work_id=passage.work_id,
            work_title=work.title,
            section=passage.section,
            authority=work.authority,
            source_locator=passage.source_locator,
            backend=resolved_backend,
            snippet=_snippet(passage, positive_terms),
        )
        scored.append((score, passage.passage_id, hit))
    scored.sort(key=lambda item: (-item[0], item[1]))
    hits = tuple(item[2] for item in scored[: query.max_results])
    trace = HistoricalSearchTrace(
        source_pack_id=pack.identity.source_pack_id,
        source_pack_sha256=pack.identity.content_sha256,
        backend=resolved_backend,
        terms_any=query.terms_any,
        terms_all=query.terms_all,
        exclude_terms=query.exclude_terms,
        expanded_terms=positive_terms,
        candidate_passage_ids=candidate_ids,
        result_passage_ids=tuple(hit.passage_id for hit in hits),
        query_digest=_query_digest(pack, query, backend=resolved_backend),
    )
    return hits, trace


def search_historical_sources(
    query: HistoricalSearchQuery,
    *,
    backend: SearchBackend = "auto",
) -> tuple[HistoricalSearchHit, ...]:
    """Return deterministic fixed-string search hits."""

    hits, _ = search_historical_sources_with_trace(query, backend=backend)
    return hits


def read_historical_passage(passage_id: str) -> HistoricalPassageView:
    """Read one backend-owned passage by exact identifier."""

    passage_id = validate_passage_id(passage_id)
    pack = load_historical_source_pack()
    passage = next(
        (
            candidate
            for candidate in pack.passages
            if candidate.passage_id == passage_id
        ),
        None,
    )
    if passage is None:
        raise HistoricalSearchError("unknown passage_id")
    work = next(work for work in pack.works if work.work_id == passage.work_id)
    return HistoricalPassageView(
        source_pack_id=pack.identity.source_pack_id,
        source_pack_sha256=pack.identity.content_sha256,
        passage_id=passage.passage_id,
        work_id=passage.work_id,
        work_title=work.title,
        authority=work.authority,
        section=passage.section,
        original_text=passage.original_text,
        modern_gloss=passage.modern_gloss,
        keywords=passage.keywords,
        topics=passage.topics,
        policy_tags=passage.policy_tags,
        source_locator=passage.source_locator,
        source_url=passage.source_url,
        source_revision=passage.source_revision,
        editorial_note=passage.editorial_note,
        review_status=passage.review_status,
    )
