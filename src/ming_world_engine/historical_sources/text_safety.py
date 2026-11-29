"""Text validation for the bounded historical-source search surface."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable


MAX_TERM_LENGTH = 32
MAX_TERM_BUDGET = 256
_FILTER_ID_RE = re.compile(r"[a-z][a-z0-9_:-]{0,63}\Z")
_DRIVE_PREFIX_RE = re.compile(r"[A-Za-z]:")
_REGEX_OR_SHELL_CHARS = frozenset(".*?[]{}()^$+|&;`><")
_FULLWIDTH_COMMAND_CHARS = frozenset("＊？［］｛｝（）＾＄＋｜＆；｀＞＜")
_DOT_TRANSLATION = str.maketrans({"\u3002": ".", "\uff0e": ".", "\uff61": "."})
_DEFAULT_IGNORABLE_RANGES: tuple[tuple[int, int], ...] = (
    (0x034F, 0x034F),
    (0x115F, 0x1160),
    (0x17B4, 0x17B5),
    (0x180B, 0x180F),
    (0x200B, 0x200F),
    (0x202A, 0x202E),
    (0x2060, 0x206F),
    (0x3164, 0x3164),
    (0xFE00, 0xFE0F),
    (0xFEFF, 0xFEFF),
    (0xFFA0, 0xFFA0),
    (0xFFF0, 0xFFF8),
    (0x1BCA0, 0x1BCA3),
    (0x1D173, 0x1D17A),
    (0xE0000, 0xE0FFF),
)
_URL_OR_HOST_RE = re.compile(
    r"(?i)(?:https?://|www\.)\S+|"
    r"\b(?:[a-z0-9](?:[a-z0-9-]{0,62})\.)+[a-z]{2,63}\b|"
    r"\b(?:\d{1,3}\.){3}\d{1,3}(?::\d{1,5})?\b|"
    r"\blocalhost(?::\d{1,5})?\b|"
    r"\b[a-z0-9](?:[a-z0-9-]{0,62}):\d{1,5}\b|"
    r"\[[0-9a-f:]+\](?::\d{1,5})?|"
    r"(?<![0-9a-f:])(?:[0-9a-f]{0,4}:){2,}[0-9a-f]{0,4}(?![0-9a-f:])"
)
_EMAIL_RE = re.compile(r"(?i)\b[^\s@]+@[^\s@]+\.[^\s@]+\b")
_SECRET_RE = re.compile(
    r"(?i)(?:"
    r"\bauthorization\s*:\s*\S+(?:\s+\S+)?|"
    r"\bbearer\s+\S+|"
    r"(?<![a-z0-9])sk-[a-z0-9_-]+|"
    r"(?<![a-z0-9])gh[opusr]_[a-z0-9]+|"
    r"(?<![a-z0-9])(?:"
    r"api[\s_-]*key|access[\s_-]*token|client[\s_-]*secret|"
    r"secret|key|token|password|passwd"
    r")\s*[:=]\s*\S+|"
    r"(?<![a-z0-9])api[\s_-]*key\b"
    r")"
)


class HistoricalTextSafetyError(ValueError):
    """Raised when model-controllable search text is outside the contract."""


def _is_default_ignorable(character: str) -> bool:
    codepoint = ord(character)
    return any(start <= codepoint <= end for start, end in _DEFAULT_IGNORABLE_RANGES)


def _is_unsafe_unicode_character(
    character: str,
    *,
    allow_whitespace_controls: bool,
) -> bool:
    category = unicodedata.category(character)
    if category in {"Cf", "Cs"} or _is_default_ignorable(character):
        return True
    return category == "Cc" and not (
        allow_whitespace_controls and character.isspace()
    )


def contains_unsafe_unicode(
    value: str,
    *,
    allow_whitespace_controls: bool = True,
) -> bool:
    """Return whether text has controls or default-ignorable separators."""

    if type(value) is not str:
        return True
    return any(
        _is_unsafe_unicode_character(
            character,
            allow_whitespace_controls=allow_whitespace_controls,
        )
        for character in value
    )


def contains_endpoint_or_secret_shape(value: object) -> bool:
    """Conservatively detect endpoint, credential and token-shaped text."""

    if type(value) is not str:
        return True
    normalized = unicodedata.normalize("NFKC", value).translate(_DOT_TRANSLATION)
    if contains_unsafe_unicode(normalized):
        return True
    searchable = " ".join(normalized.split())
    return bool(
        _URL_OR_HOST_RE.search(searchable)
        or _EMAIL_RE.search(searchable)
        or _SECRET_RE.search(searchable)
    )


def normalize_text(value: str) -> str:
    """Return the stable comparison form used by pack validation and search."""

    if type(value) is not str:
        raise HistoricalTextSafetyError("text must be an exact str")
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def normalize_search_term(value: str) -> str:
    """Validate and normalize one fixed-string query term."""

    if type(value) is not str:
        raise HistoricalTextSafetyError("search term must be an exact str")
    if any(
        unicodedata.category(character) == "Cc" and character != "\t"
        for character in value
    ):
        raise HistoricalTextSafetyError("search term contains a control character")
    if any(unicodedata.category(character) == "Cf" for character in value):
        raise HistoricalTextSafetyError("search term contains a format control")
    if any(
        character in "\x00\r\n"
        or unicodedata.category(character) in {"Zl", "Zp"}
        for character in value
    ):
        raise HistoricalTextSafetyError("search term contains a line or NUL control")

    normalized = normalize_text(value)
    if not 1 <= len(normalized) <= MAX_TERM_LENGTH:
        raise HistoricalTextSafetyError(
            f"search term length must be 1..{MAX_TERM_LENGTH}"
        )
    if "/" in normalized or "\\" in normalized:
        raise HistoricalTextSafetyError("search term contains a path separator")
    if ".." in normalized or _DRIVE_PREFIX_RE.match(normalized):
        raise HistoricalTextSafetyError("search term contains path authority")
    if normalized.startswith("-"):
        raise HistoricalTextSafetyError("search term cannot be a shell flag")
    if any(
        character in _REGEX_OR_SHELL_CHARS
        or character in _FULLWIDTH_COMMAND_CHARS
        for character in normalized
    ):
        raise HistoricalTextSafetyError(
            "search term contains regex or command syntax"
        )
    if any(
        unicodedata.category(character) in {"Cc", "Cs", "Co"}
        for character in normalized
    ):
        raise HistoricalTextSafetyError("search term contains a control character")
    return normalized


def normalize_search_terms(
    values: tuple[str, ...],
    *,
    field: str,
    minimum: int,
    maximum: int,
) -> tuple[str, ...]:
    """Validate one exact tuple of query terms and reject canonical duplicates."""

    if type(values) is not tuple:
        raise HistoricalTextSafetyError(f"{field} must be an exact tuple")
    if not minimum <= len(values) <= maximum:
        raise HistoricalTextSafetyError(
            f"{field} must contain {minimum}..{maximum} terms"
        )
    normalized = tuple(normalize_search_term(value) for value in values)
    if len(set(normalized)) != len(normalized):
        raise HistoricalTextSafetyError(f"{field} contains duplicate terms")
    return normalized


def enforce_term_budget(groups: Iterable[tuple[str, ...]]) -> None:
    """Enforce the aggregate bounded-input character budget."""

    total = sum(len(term) for group in groups for term in group)
    if total > MAX_TERM_BUDGET:
        raise HistoricalTextSafetyError(
            f"search term budget exceeds {MAX_TERM_BUDGET} characters"
        )


def normalize_filter_ids(
    values: tuple[str, ...],
    *,
    field: str,
    maximum: int,
) -> tuple[str, ...]:
    """Validate one tuple of declarative registry identifiers."""

    if type(values) is not tuple:
        raise HistoricalTextSafetyError(f"{field} must be an exact tuple")
    if len(values) > maximum:
        raise HistoricalTextSafetyError(
            f"{field} cannot contain more than {maximum} identifiers"
        )
    normalized: list[str] = []
    for value in values:
        if type(value) is not str:
            raise HistoricalTextSafetyError(f"{field} values must be exact str")
        candidate = unicodedata.normalize("NFKC", value).strip()
        if not _FILTER_ID_RE.fullmatch(candidate):
            raise HistoricalTextSafetyError(f"{field} contains an invalid identifier")
        normalized.append(candidate)
    if len(set(normalized)) != len(normalized):
        raise HistoricalTextSafetyError(f"{field} contains duplicate identifiers")
    return tuple(normalized)


def validate_passage_id(value: str) -> str:
    """Validate a backend-owned passage identifier without accepting a path."""

    if type(value) is not str:
        raise HistoricalTextSafetyError("passage_id must be an exact str")
    if not re.fullmatch(r"[A-Z0-9]+(?:-[A-Z0-9]+)+", value):
        raise HistoricalTextSafetyError("invalid passage_id")
    return value
