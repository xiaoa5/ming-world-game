"""Bounded product wrapper for the land-survey historical-source demo."""

from __future__ import annotations

from dataclasses import dataclass
import re
import unicodedata

from .model import HistoricalSearchQuery
from .search import read_historical_passage, search_historical_sources
from .text_safety import contains_endpoint_or_secret_shape


_DRIVE_PREFIX_RE = re.compile(r"(?<![A-Za-z0-9])[A-Za-z]:")
_SHELL_FLAG_RE = re.compile(r"(?<![A-Za-z0-9])-{1,2}[A-Za-z0-9]")
_REGEX_OR_COMMAND_CHARS = frozenset(r".*?[]{}()^$+|&;`><\/")
_UNSAFE_UNICODE_CATEGORIES = frozenset({"Cc", "Cf", "Cs", "Zl", "Zp"})


@dataclass(frozen=True, slots=True)
class DemoSourceHit:
    """Minimal deterministic search result exposed to the demo orchestrator."""

    passage_id: str
    work_title: str
    section: str
    score: int
    snippet: str


@dataclass(frozen=True, slots=True)
class DemoSourceView:
    """Backend-owned passage content used by the source-aware final judge."""

    source_pack_id: str
    source_pack_sha256: str
    passage_id: str
    work_id: str
    work_title: str
    authority: str
    section: str
    original_text: str
    modern_gloss: str
    source_locator: str


def normalize_demo_query(query: str) -> str:
    """Validate and canonicalize one model-proposed fixed-string query.

    The returned value is the sole canonical query form used by the demo plan.
    Caller-selected paths, packs, filters, backends, regex, and shell syntax
    are deliberately outside this surface.
    """

    if type(query) is not str:
        raise TypeError("query must be an exact str")
    if any(
        unicodedata.category(character) in _UNSAFE_UNICODE_CATEGORIES
        for character in query
    ):
        raise ValueError("query contains unsafe Unicode")

    normalized = unicodedata.normalize("NFKC", query).casefold()
    if any(
        unicodedata.category(character) in _UNSAFE_UNICODE_CATEGORIES
        for character in normalized
    ):
        raise ValueError("query contains unsafe Unicode")
    normalized = " ".join(normalized.split())
    if not 1 <= len(normalized) <= 64:
        raise ValueError("query must contain 1..64 characters")
    if contains_endpoint_or_secret_shape(normalized):
        raise ValueError("query contains endpoint or secret-shaped text")
    if (
        ".." in normalized
        or _DRIVE_PREFIX_RE.search(normalized)
        or _SHELL_FLAG_RE.search(normalized)
        or any(character in _REGEX_OR_COMMAND_CHARS for character in normalized)
    ):
        raise ValueError("query contains path, shell or command syntax")

    # Reuse the frozen H1 term boundary as the final validation authority.
    # This also bounds term count/length before a semantic plan is accepted.
    HistoricalSearchQuery(
        terms_any=tuple(normalized.split(" ")),
        terms_all=(),
        exclude_terms=(),
        work_ids=(),
        topic_ids=(),
        policy_ids=(),
        expand_aliases=True,
        max_results=5,
    )
    return normalized


def grep_sources(
    query: str,
    *,
    limit: int = 5,
) -> tuple[DemoSourceHit, ...]:
    """Search the installed locked H1 pack through a deliberately thin API."""

    normalized = normalize_demo_query(query)
    if type(limit) is not int or not 1 <= limit <= 5:
        raise ValueError("limit must be an exact int in 1..5")
    historical_query = HistoricalSearchQuery(
        terms_any=tuple(normalized.split(" ")),
        terms_all=(),
        exclude_terms=(),
        work_ids=(),
        topic_ids=(),
        policy_ids=(),
        expand_aliases=True,
        max_results=limit,
    )
    return tuple(
        DemoSourceHit(
            passage_id=hit.passage_id,
            work_title=hit.work_title,
            section=hit.section,
            score=hit.score,
            snippet=hit.snippet,
        )
        for hit in search_historical_sources(historical_query)
    )


def read_source(passage_id: str) -> DemoSourceView:
    """Read one exact backend-owned passage identifier from the locked H1 pack."""

    view = read_historical_passage(passage_id)
    return DemoSourceView(
        source_pack_id=view.source_pack_id,
        source_pack_sha256=view.source_pack_sha256,
        passage_id=view.passage_id,
        work_id=view.work_id,
        work_title=view.work_title,
        authority=view.authority,
        section=view.section,
        original_text=view.original_text,
        modern_gloss=view.modern_gloss,
        source_locator=view.source_locator,
    )


__all__ = [
    "DemoSourceHit",
    "DemoSourceView",
    "grep_sources",
    "normalize_demo_query",
    "read_source",
]
