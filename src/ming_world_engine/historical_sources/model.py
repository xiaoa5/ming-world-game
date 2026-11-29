"""Immutable contracts for Ming historical-source loading and retrieval."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from .text_safety import (
    enforce_term_budget,
    normalize_filter_ids,
    normalize_search_terms,
)


SearchBackend = Literal["auto", "python", "ripgrep"]
ResolvedSearchBackend = Literal["python", "ripgrep"]


@dataclass(frozen=True, slots=True)
class HistoricalSourcePackIdentity:
    source_pack_id: str
    source_pack_version: int
    content_sha256: str
    passage_count: int
    work_count: int
    topic_count: int
    policy_count: int


@dataclass(frozen=True, slots=True)
class HistoricalWork:
    work_id: str
    title: str
    authority: str
    source_url: str
    display_url: str
    source_revision: str
    original_work_rights: str
    transcription_license: str
    transcription_script: str
    transcription_status: str


@dataclass(frozen=True, slots=True)
class HistoricalPassage:
    passage_id: str
    source_pack_id: str
    work_id: str
    section: str
    original_text: str
    modern_gloss: str
    keywords: tuple[str, ...]
    topics: tuple[str, ...]
    policy_tags: tuple[str, ...]
    source_url: str
    source_revision: str
    source_accessed_at: str
    source_locator: str
    source_text_sha256: str
    editorial_note: str
    review_status: str
    schema_version: int


@dataclass(frozen=True, slots=True)
class HistoricalSearchBudget:
    queries: int
    results_per_query: int
    passages_to_read: int


@dataclass(frozen=True, slots=True)
class HistoricalOfficeProfile:
    office_id: str
    label: str
    preferred_topics: tuple[str, ...]
    preferred_works: tuple[str, ...]
    search_budget: HistoricalSearchBudget


@dataclass(frozen=True, slots=True)
class HistoricalAliasGroup:
    group_id: str
    modern: tuple[str, ...]
    historical: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class HistoricalSourcePack:
    identity: HistoricalSourcePackIdentity
    title: str
    language: str
    editorial_status: str
    public_release_status: str
    works: tuple[HistoricalWork, ...]
    topics: tuple[tuple[str, str], ...]
    policies: tuple[tuple[str, str], ...]
    aliases: tuple[HistoricalAliasGroup, ...]
    office_profiles: tuple[HistoricalOfficeProfile, ...]
    passages: tuple[HistoricalPassage, ...]
    grep_corpus: str


@dataclass(frozen=True, slots=True)
class HistoricalSearchQuery:
    terms_any: tuple[str, ...]
    terms_all: tuple[str, ...] = ()
    exclude_terms: tuple[str, ...] = ()
    work_ids: tuple[str, ...] = ()
    topic_ids: tuple[str, ...] = ()
    policy_ids: tuple[str, ...] = ()
    expand_aliases: bool = False
    max_results: int = 8

    def __post_init__(self) -> None:
        terms_any = normalize_search_terms(
            self.terms_any,
            field="terms_any",
            minimum=1,
            maximum=8,
        )
        terms_all = normalize_search_terms(
            self.terms_all,
            field="terms_all",
            minimum=0,
            maximum=4,
        )
        exclude_terms = normalize_search_terms(
            self.exclude_terms,
            field="exclude_terms",
            minimum=0,
            maximum=4,
        )
        enforce_term_budget((terms_any, terms_all, exclude_terms))
        object.__setattr__(self, "terms_any", terms_any)
        object.__setattr__(self, "terms_all", terms_all)
        object.__setattr__(self, "exclude_terms", exclude_terms)
        object.__setattr__(
            self,
            "work_ids",
            normalize_filter_ids(self.work_ids, field="work_ids", maximum=6),
        )
        object.__setattr__(
            self,
            "topic_ids",
            normalize_filter_ids(self.topic_ids, field="topic_ids", maximum=6),
        )
        object.__setattr__(
            self,
            "policy_ids",
            normalize_filter_ids(self.policy_ids, field="policy_ids", maximum=4),
        )
        if type(self.expand_aliases) is not bool:
            raise ValueError("expand_aliases must be an exact bool")
        if type(self.max_results) is not int or not 1 <= self.max_results <= 8:
            raise ValueError("max_results must be an exact int in 1..8")


@dataclass(frozen=True, slots=True)
class HistoricalSearchHit:
    passage_id: str
    score: int
    matched_terms: tuple[str, ...]
    matched_fields: tuple[str, ...]
    work_id: str
    work_title: str
    section: str
    authority: str
    source_locator: str
    backend: ResolvedSearchBackend
    snippet: str


@dataclass(frozen=True, slots=True)
class HistoricalPassageView:
    source_pack_id: str
    source_pack_sha256: str
    passage_id: str
    work_id: str
    work_title: str
    authority: str
    section: str
    original_text: str
    modern_gloss: str
    keywords: tuple[str, ...]
    topics: tuple[str, ...]
    policy_tags: tuple[str, ...]
    source_locator: str
    source_url: str
    source_revision: str
    editorial_note: str
    review_status: str


@dataclass(frozen=True, slots=True)
class HistoricalSearchTrace:
    source_pack_id: str
    source_pack_sha256: str
    backend: ResolvedSearchBackend
    terms_any: tuple[str, ...]
    terms_all: tuple[str, ...]
    exclude_terms: tuple[str, ...]
    expanded_terms: tuple[str, ...]
    candidate_passage_ids: tuple[str, ...]
    result_passage_ids: tuple[str, ...]
    query_digest: str
