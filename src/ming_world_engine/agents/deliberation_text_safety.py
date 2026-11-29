"""Shared Unicode and metadata safety helpers for bounded deliberation text."""

from __future__ import annotations

import re
import unicodedata


MAX_DELIBERATION_ARGUMENT_CHARS = 600
_PROMPT_COMPAT_COMMA = "\uff0c"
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
    r"(?<![a-z0-9])(?:api[\s_-]*key|access[\s_-]*token|client[\s_-]*secret|secret)"
    r"\s*[:=]\s*\S+|"
    r"(?<![a-z0-9])api[\s_-]*key\b"
    r")"
)


class DeliberationTextSafetyError(ValueError):
    """A bounded text validation failure with a stable public error code."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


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

    return any(
        _is_unsafe_unicode_character(
            character,
            allow_whitespace_controls=allow_whitespace_controls,
        )
        for character in value
    )


def contains_unsafe_format_controls(value: str) -> bool:
    """Backward-compatible name for the unified unsafe-Unicode predicate."""

    return contains_unsafe_unicode(value)


def normalize_deliberation_text(
    value: object,
    *,
    allow_whitespace_controls: bool = True,
) -> str:
    """Return exact-string NFKC text after unified unsafe-Unicode rejection."""

    if type(value) is not str:
        raise DeliberationTextSafetyError(
            "text_type_invalid",
            "deliberation text must be an exact string",
        )
    normalized = unicodedata.normalize("NFKC", value)
    if contains_unsafe_unicode(
        normalized,
        allow_whitespace_controls=allow_whitespace_controls,
    ):
        raise DeliberationTextSafetyError(
            "text_unsafe_unicode",
            "deliberation text contains unsafe Unicode controls",
        )
    return normalized


def canonicalize_deliberation_argument(value: object) -> str:
    """Validate and canonicalize one bounded player argument without truncation."""

    try:
        normalized = normalize_deliberation_text(value)
    except DeliberationTextSafetyError as exc:
        code = (
            "argument_type_invalid"
            if exc.code == "text_type_invalid"
            else "argument_unsafe_unicode"
        )
        raise DeliberationTextSafetyError(code, str(exc)) from exc
    canonical = " ".join(normalized.split())
    if not canonical:
        raise DeliberationTextSafetyError(
            "argument_required",
            "player argument must not be empty",
        )
    if len(canonical) > MAX_DELIBERATION_ARGUMENT_CHARS:
        raise DeliberationTextSafetyError(
            "argument_too_long",
            "player argument exceeds the bounded character limit",
        )
    return canonical


def render_deliberation_argument_for_prompt(canonical_argument: str) -> str:
    """Render a canonical argument with the locked WP07C-v1 comma bytes."""

    if type(canonical_argument) is not str:
        raise TypeError("canonical argument must be an exact string")
    return canonical_argument.replace(",", _PROMPT_COMPAT_COMMA)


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


def sanitize_deliberation_metadata(
    value: object,
    *,
    default: str,
    max_chars: int,
) -> str:
    """Return bounded public metadata or a caller-selected safe default."""

    try:
        normalized = normalize_deliberation_text(
            value,
            allow_whitespace_controls=False,
        )
    except DeliberationTextSafetyError:
        return default
    if any(character in {"\u2028", "\u2029"} for character in normalized):
        return default
    clean = normalized.strip()
    if not clean or contains_endpoint_or_secret_shape(clean):
        return default
    return clean[:max_chars]


def redact_deliberation_unsafe_text(value: object, *, limit: int = 600) -> str:
    """Return bounded evidence text with unsafe Unicode and metadata redacted."""

    if type(value) is not str:
        return ""
    normalized = unicodedata.normalize("NFKC", value).translate(_DOT_TRANSLATION)
    unicode_safe = "".join(
        "[REDACTED_UNICODE]"
        if _is_unsafe_unicode_character(
            character,
            allow_whitespace_controls=True,
        )
        else character
        for character in normalized
    )
    clean = _EMAIL_RE.sub("[REDACTED_EMAIL]", unicode_safe)
    clean = _URL_OR_HOST_RE.sub("[REDACTED_ENDPOINT]", clean)
    clean = _SECRET_RE.sub("[REDACTED_SECRET]", clean)
    return clean[:limit]


__all__ = [
    "DeliberationTextSafetyError",
    "MAX_DELIBERATION_ARGUMENT_CHARS",
    "canonicalize_deliberation_argument",
    "contains_endpoint_or_secret_shape",
    "contains_unsafe_format_controls",
    "contains_unsafe_unicode",
    "normalize_deliberation_text",
    "redact_deliberation_unsafe_text",
    "render_deliberation_argument_for_prompt",
    "sanitize_deliberation_metadata",
]
