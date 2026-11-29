"""Text cleanup helpers for provider outputs."""

from __future__ import annotations

import re

_THINK_BLOCK_RE = re.compile(r"<think\b[^>]*>.*?</think\s*>", re.IGNORECASE | re.DOTALL)
_UNTERMINATED_THINK_RE = re.compile(r"<think\b[^>]*>.*$", re.IGNORECASE | re.DOTALL)
_THINK_TAG_RE = re.compile(r"</?think\b[^>]*>", re.IGNORECASE)


def strip_reasoning_blocks(text: str) -> str:
    """Remove provider-visible reasoning tags such as Qwen ``<think>`` blocks."""

    without_blocks = _THINK_BLOCK_RE.sub("", text)
    without_unterminated = _UNTERMINATED_THINK_RE.sub("", without_blocks)
    without_tags = _THINK_TAG_RE.sub("", without_unterminated)
    return without_tags.strip()
