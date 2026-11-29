"""Small JSON extraction helpers for provider outputs."""

from __future__ import annotations

import json
import re
from typing import Any

_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.IGNORECASE | re.DOTALL)


def _loads_object(candidate: str) -> dict[str, Any] | None:
    try:
        data = json.loads(candidate)
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


def _balanced_object_slice(text: str) -> str | None:
    start = text.find("{")
    if start < 0:
        return None
    depth = 0
    in_string = False
    escaped = False
    for index in range(start, len(text)):
        char = text[index]
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return text[start : index + 1]
    return None


def extract_json_object(text: str) -> dict[str, Any] | None:
    """Extract a single JSON object from plain, fenced, or surrounding text."""

    stripped = text.strip()
    if not stripped:
        return None

    direct = _loads_object(stripped)
    if direct is not None:
        return direct

    fenced = _JSON_FENCE_RE.search(stripped)
    if fenced:
        parsed = _loads_object(fenced.group(1).strip())
        if parsed is not None:
            return parsed

    balanced = _balanced_object_slice(stripped)
    if balanced is None:
        return None
    return _loads_object(balanced)


def validate_required_keys(data: dict[str, Any], required: list[str]) -> tuple[bool, list[str]]:
    """Return whether all required top-level keys are present and which are missing."""

    missing = [key for key in required if key not in data]
    return not missing, missing
