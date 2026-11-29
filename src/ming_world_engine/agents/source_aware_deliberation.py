"""Optional source-aware client decorator for three narrow policy demos.

The decorator borrows an already-created :class:`LLMClient`.  It never owns,
closes, retries, pools or replaces the underlying transport.  Eligible central
policy judgments use exactly two sequential provider calls:

1. one bounded source-query plan;
2. one existing three-field judgment response.

All other calls are delegated byte-for-byte to the borrowed client.  A
``ContextVar`` carries one transient source attachment to the existing Player
deliberation transaction.  The attachment becomes session state only when the
Host later records an applied exchange.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from contextvars import ContextVar
from copy import copy
from dataclasses import dataclass
from inspect import getattr_static
import json
import re
from types import MappingProxyType
import unicodedata
from typing import Any

from ming_world_engine.agents.deliberation_prompts import (
    DELIBERATION_JUDGE_PROMPT_VERSION,
    build_deliberation_judge_system_prompt,
    build_deliberation_llm_messages,
    deliberation_judgment_json_schema,
)
from ming_world_engine.historical_sources.demo_hook import (
    DemoSourceView,
    grep_sources,
    normalize_demo_query,
    read_source,
)
from ming_world_engine.historical_sources.pack import (
    SOURCE_PACK_CONTENT_SHA256,
    SOURCE_PACK_ID,
)
from ming_world_engine.llm.provider import LLMClient, LLMMessage, LLMResponse
from ming_world_engine.llm.json_utils import extract_json_object
from ming_world_engine.llm.text_utils import strip_reasoning_blocks
from ming_world_engine.player.llm_runtime import PlayerLLMRuntimeSession


SOURCE_QUERY_PROMPT_VERSION = "land-survey-source-query-v1"
SOURCE_JUDGE_PROMPT_VERSION = "wp07c-source-demo-v1"
CUT_STIPENDS_SOURCE_QUERY_PROMPT_VERSION = "cut-stipends-source-query-v1"
CUT_STIPENDS_SOURCE_JUDGE_PROMPT_VERSION = "wp07c-cut-stipends-source-demo-v1"
AUDIT_EXEMPTION_SOURCE_QUERY_PROMPT_VERSION = "audit-exemption-source-query-v1"
AUDIT_EXEMPTION_SOURCE_JUDGE_PROMPT_VERSION = (
    "wp07c-audit-exemption-source-demo-v1"
)

LAND_SURVEY_ISSUE_ID = "land_survey"
LAND_SURVEY_POLICY_CODE = "POLICY01"
CUT_STIPENDS_ISSUE_ID = "cut_stipends"
CUT_STIPENDS_POLICY_CODE = "POLICY02"
AUDIT_EXEMPTION_ISSUE_ID = "audit_exemption"
AUDIT_EXEMPTION_POLICY_CODE = "POLICY03"
LAND_SURVEY_CONTEXT_SCHEMA = {
    "name": "mwe.policy_deliberation_judgment_context",
    "version": 1,
}
SOURCE_AWARE_OFFICE_IDS: tuple[str, ...] = (
    "office:grand_secretary",
    "office:revenue_minister",
    "office:censor_in_chief",
)
CUT_STIPENDS_SOURCE_AWARE_OFFICE_IDS: tuple[str, ...] = (
    "office:grand_secretary",
    "office:revenue_minister",
    "office:rites_minister",
    "office:censor_in_chief",
)
AUDIT_EXEMPTION_SOURCE_AWARE_OFFICE_IDS: tuple[str, ...] = (
    "office:grand_secretary",
    "office:revenue_minister",
    "office:censor_in_chief",
)


@dataclass(frozen=True, slots=True)
class SourceAwarePolicyProfile:
    """Immutable recognition and prompt identity for one policy hook."""

    issue_id: str
    policy_code: str
    eligible_office_ids: tuple[str, ...]
    query_prompt_version: str
    judge_prompt_version: str

    def __post_init__(self) -> None:
        for field in (
            "issue_id",
            "policy_code",
            "query_prompt_version",
            "judge_prompt_version",
        ):
            value = getattr(self, field)
            if type(value) is not str or not value or value.strip() != value:
                raise ValueError(f"source-aware {field} is invalid")
        if (
            type(self.eligible_office_ids) is not tuple
            or not self.eligible_office_ids
            or len(set(self.eligible_office_ids))
            != len(self.eligible_office_ids)
            or any(
                type(office_id) is not str
                or not office_id
                or office_id.strip() != office_id
                for office_id in self.eligible_office_ids
            )
        ):
            raise ValueError("source-aware eligible office IDs are invalid")


LAND_SURVEY_SOURCE_AWARE_PROFILE = SourceAwarePolicyProfile(
    issue_id=LAND_SURVEY_ISSUE_ID,
    policy_code=LAND_SURVEY_POLICY_CODE,
    eligible_office_ids=SOURCE_AWARE_OFFICE_IDS,
    query_prompt_version=SOURCE_QUERY_PROMPT_VERSION,
    judge_prompt_version=SOURCE_JUDGE_PROMPT_VERSION,
)
CUT_STIPENDS_SOURCE_AWARE_PROFILE = SourceAwarePolicyProfile(
    issue_id=CUT_STIPENDS_ISSUE_ID,
    policy_code=CUT_STIPENDS_POLICY_CODE,
    eligible_office_ids=CUT_STIPENDS_SOURCE_AWARE_OFFICE_IDS,
    query_prompt_version=CUT_STIPENDS_SOURCE_QUERY_PROMPT_VERSION,
    judge_prompt_version=CUT_STIPENDS_SOURCE_JUDGE_PROMPT_VERSION,
)
AUDIT_EXEMPTION_SOURCE_AWARE_PROFILE = SourceAwarePolicyProfile(
    issue_id=AUDIT_EXEMPTION_ISSUE_ID,
    policy_code=AUDIT_EXEMPTION_POLICY_CODE,
    eligible_office_ids=AUDIT_EXEMPTION_SOURCE_AWARE_OFFICE_IDS,
    query_prompt_version=AUDIT_EXEMPTION_SOURCE_QUERY_PROMPT_VERSION,
    judge_prompt_version=AUDIT_EXEMPTION_SOURCE_JUDGE_PROMPT_VERSION,
)
SOURCE_AWARE_POLICY_PROFILES: Mapping[str, SourceAwarePolicyProfile] = (
    MappingProxyType(
        {
            LAND_SURVEY_POLICY_CODE: LAND_SURVEY_SOURCE_AWARE_PROFILE,
            CUT_STIPENDS_POLICY_CODE: CUT_STIPENDS_SOURCE_AWARE_PROFILE,
            AUDIT_EXEMPTION_POLICY_CODE: AUDIT_EXEMPTION_SOURCE_AWARE_PROFILE,
        }
    )
)

SOURCE_LOOKUP_PLAN_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "queries": {
            "type": "array",
            "items": {"type": "string", "minLength": 1, "maxLength": 64},
            "minItems": 0,
            "maxItems": 2,
            "uniqueItems": True,
        }
    },
    "required": ["queries"],
    "additionalProperties": False,
}

_PLAN_MAX_TOKENS = 192
_JUDGE_MAX_TOKENS = 320
_PLAN_TEMPERATURE = 0.0
_JUDGE_TEMPERATURE = 0.2
_PROVIDER_ERROR = "source-aware deliberation provider call failed"
_RETRIEVAL_ERROR = "source-aware historical retrieval failed"
_PASSAGE_ID_QUERY_RE = re.compile(
    r"(?<![a-z0-9-])[a-z0-9]+(?:-[a-z0-9]+){2,}(?![a-z0-9-])",
    flags=re.IGNORECASE,
)


def _query_contains_passage_id(query: str) -> bool:
    return _PASSAGE_ID_QUERY_RE.search(query) is not None


@dataclass(frozen=True, slots=True)
class OfficialSourceTrace:
    """Bounded source provenance retained only in the Player runtime."""

    issue_id: str
    office_id: str
    queries: tuple[str, ...]
    hit_passage_ids: tuple[str, ...]
    read_passage_ids: tuple[str, ...]
    search_status: str
    source_pack_id: str
    source_pack_sha256: str
    plan_fallback: bool

    def __post_init__(self) -> None:
        profiles = tuple(SOURCE_AWARE_POLICY_PROFILES.values())
        profile = next(
            (item for item in profiles if item.issue_id == self.issue_id),
            None,
        )
        if profile is None:
            raise ValueError("source trace issue_id is invalid")
        if self.office_id not in profile.eligible_office_ids:
            raise ValueError("source trace office_id is invalid")
        if self.source_pack_id != SOURCE_PACK_ID:
            raise ValueError("source trace pack id is invalid")
        if self.source_pack_sha256 != SOURCE_PACK_CONTENT_SHA256:
            raise ValueError("source trace pack hash is invalid")
        if type(self.plan_fallback) is not bool:
            raise ValueError("source trace plan_fallback must be an exact bool")
        if self.search_status not in {"not_searched", "no_hit", "hit"}:
            raise ValueError("source trace search_status is invalid")
        if not 0 <= len(self.queries) <= 2:
            raise ValueError("source trace query budget exceeded")
        if not 0 <= len(self.hit_passage_ids) <= 10:
            raise ValueError("source trace hit budget exceeded")
        if not 0 <= len(self.read_passage_ids) <= 2:
            raise ValueError("source trace read budget exceeded")
        for label, values in (
            ("queries", self.queries),
            ("hit_passage_ids", self.hit_passage_ids),
            ("read_passage_ids", self.read_passage_ids),
        ):
            if type(values) is not tuple or any(
                type(value) is not str or not value for value in values
            ):
                raise ValueError(f"source trace {label} must be exact strings")
            if len(set(values)) != len(values):
                raise ValueError(f"source trace {label} must be unique")
        if any(len(query) > 64 for query in self.queries):
            raise ValueError("source trace query length exceeded")
        try:
            canonical_queries = tuple(
                normalize_demo_query(query) for query in self.queries
            )
        except (TypeError, ValueError) as exc:
            raise ValueError("source trace query is invalid") from exc
        if canonical_queries != self.queries:
            raise ValueError("source trace queries must be canonical")
        if any(_query_contains_passage_id(query) for query in self.queries):
            raise ValueError("source trace query cannot contain a passage ID")
        if any(
            re.fullmatch(r"[A-Z0-9]+(?:-[A-Z0-9]+)+", passage_id) is None
            for passage_id in (*self.hit_passage_ids, *self.read_passage_ids)
        ):
            raise ValueError("source trace passage ID is invalid")
        if not set(self.read_passage_ids).issubset(self.hit_passage_ids):
            raise ValueError("source trace reads must be drawn from hits")
        expected_status = (
            "not_searched"
            if not self.queries
            else "hit"
            if self.hit_passage_ids
            else "no_hit"
        )
        if self.search_status != expected_status:
            raise ValueError("source trace status is inconsistent")


@dataclass(frozen=True, slots=True)
class PendingSourceExchange:
    """One transient attachment awaiting the Host's applied transaction."""

    trace: OfficialSourceTrace
    passage_views: tuple[DemoSourceView, ...]

    def __post_init__(self) -> None:
        if type(self.passage_views) is not tuple:
            raise ValueError("passage_views must be a tuple")
        if tuple(view.passage_id for view in self.passage_views) != (
            self.trace.read_passage_ids
        ):
            raise ValueError("citation views must correspond to actual reads")
        if any(
            type(view) is not DemoSourceView
            or view.source_pack_id != SOURCE_PACK_ID
            or view.source_pack_sha256 != SOURCE_PACK_CONTENT_SHA256
            for view in self.passage_views
        ):
            raise ValueError("citation views must come from the locked source pack")

    @property
    def citation_labels(self) -> tuple[str, ...]:
        """Derive labels only from backend-owned views of actual read IDs."""

        return _ordered_unique_citation_labels(
            tuple(_citation_label(view) for view in self.passage_views)
        )


_PENDING_SOURCE_EXCHANGE: ContextVar[PendingSourceExchange | None] = ContextVar(
    "mwe_pending_source_exchange",
    default=None,
)


def consume_pending_source_exchange() -> PendingSourceExchange | None:
    """Return and clear the current transient attachment."""

    pending = _PENDING_SOURCE_EXCHANGE.get()
    _PENDING_SOURCE_EXCHANGE.set(None)
    return pending


def clear_pending_source_exchange() -> None:
    """Discard any stale attachment before a new provider call."""

    _PENDING_SOURCE_EXCHANGE.set(None)


def _safe_client_metadata(client: LLMClient) -> tuple[str, str]:
    try:
        provider = getattr_static(client, "provider_name", "unknown")
    except Exception:
        provider = "unknown"
    try:
        model = getattr_static(client, "model", "")
    except Exception:
        model = ""
    return (
        provider if type(provider) is str and provider else "unknown",
        model if type(model) is str else "",
    )


def _technical_response(
    client: LLMClient,
    *,
    error: str,
) -> LLMResponse:
    provider, model = _safe_client_metadata(client)
    return LLMResponse(
        text="",
        provider=provider,
        model=model,
        raw=None,
        usage=None,
        error=error,
    )


def _response_error(response: object) -> str | None:
    try:
        value = getattr_static(response, "error", None)
    except Exception:
        return _PROVIDER_ERROR
    if value is None or value == "":
        return None
    return value if type(value) is str else _PROVIDER_ERROR


def _response_text(response: object) -> str | None:
    try:
        value = getattr(response, "text")
    except Exception:
        return None
    return value if type(value) is str else None


def _mapping(value: object) -> Mapping[str, Any] | None:
    if not isinstance(value, Mapping) or any(type(key) is not str for key in value):
        return None
    return value


def _eligible_context(
    messages: object,
    schema: object,
) -> tuple[SourceAwarePolicyProfile, str, Mapping[str, Any]] | None:
    """Recognize only the exact existing central policy judgment envelope."""

    if type(messages) is not list or len(messages) != 2:
        return None
    if any(type(message) is not LLMMessage for message in messages):
        return None
    if type(schema) is not dict or schema != deliberation_judgment_json_schema(
        "central"
    ):
        return None
    system_message, user_message = messages
    if system_message.role != "system" or user_message.role != "user":
        return None
    payload = extract_json_object(user_message.content)
    payload_map = _mapping(payload)
    if payload_map is None or set(payload_map) != {
        "prompt_version",
        "response_schema",
        "context",
    }:
        return None
    if payload_map.get("prompt_version") != DELIBERATION_JUDGE_PROMPT_VERSION:
        return None
    if payload_map.get("response_schema") != deliberation_judgment_json_schema(
        "central"
    ):
        return None
    context = _mapping(payload_map.get("context"))
    if context is None:
        return None
    if context.get("schema") != LAND_SURVEY_CONTEXT_SCHEMA:
        return None
    official = _mapping(context.get("official"))
    procedure = _mapping(context.get("procedure"))
    safety = _mapping(context.get("safety"))
    if official is None or procedure is None or safety is None:
        return None
    seat_id = official.get("seat_id")
    policy_code = procedure.get("policy_code")
    profile = (
        SOURCE_AWARE_POLICY_PROFILES.get(policy_code)
        if type(policy_code) is str
        else None
    )
    if (
        profile is None
        or seat_id not in profile.eligible_office_ids
        or official.get("scope") != "central"
        or safety.get("may_only_judge_argument_effect") is not True
        or safety.get("may_not_vote") is not True
        or safety.get("may_not_authorize") is not True
        or safety.get("may_not_execute") is not True
        or type(context.get("player_argument")) is not str
        or type(official.get("office_alias")) is not str
    ):
        return None
    if messages != build_deliberation_llm_messages(context):
        return None
    return profile, str(seat_id), context


def _parse_lookup_plan(value: object) -> tuple[str, ...]:
    plan = _mapping(value)
    if plan is None or set(plan) != {"queries"}:
        raise ValueError("source lookup plan fields differ")
    raw_queries = plan.get("queries")
    if type(raw_queries) is not list or not 0 <= len(raw_queries) <= 2:
        raise ValueError("source lookup plan query count is invalid")
    normalized = tuple(normalize_demo_query(query) for query in raw_queries)
    if len(set(normalized)) != len(normalized):
        raise ValueError("source lookup plan queries must be unique")
    if any(_query_contains_passage_id(query) for query in normalized):
        raise ValueError("source lookup plan cannot contain a passage ID")
    return normalized


def _count_top_level_json_objects(text: str) -> int:
    """Count complete top-level JSON objects without counting nested objects."""

    count = 0
    start: int | None = None
    depth = 0
    in_string = False
    escaped = False
    for index, character in enumerate(text):
        if depth == 0:
            if character == "{":
                start = index
                depth = 1
            continue
        if in_string:
            if escaped:
                escaped = False
            elif character == "\\":
                escaped = True
            elif character == '"':
                in_string = False
            continue
        if character == '"':
            in_string = True
        elif character == "{":
            depth += 1
        elif character == "}":
            depth -= 1
            if depth == 0 and start is not None:
                try:
                    candidate = json.loads(text[start : index + 1])
                except (json.JSONDecodeError, TypeError, ValueError):
                    candidate = None
                if type(candidate) is dict:
                    count += 1
                start = None
    return count


def _plan_messages(
    *,
    profile: SourceAwarePolicyProfile,
    seat_id: str,
    context: Mapping[str, Any],
) -> list[LLMMessage]:
    from ming_world_engine.deliberation.issue_context import (
        get_office_issue_lens,
        get_policy_issue_context,
    )

    issue = get_policy_issue_context(profile.issue_id)
    lens = get_office_issue_lens(seat_id, issue_id=profile.issue_id)
    official = _mapping(context.get("official"))
    if official is None:
        raise ValueError("blind official context is unavailable")
    payload = {
        "prompt_version": profile.query_prompt_version,
        "issue_id": issue.issue_id,
        "official_brief": issue.official_brief,
        "office_lens": {
            "responsibility": lens.responsibility,
            "likely_questions": list(lens.likely_questions),
            "suggested_queries": list(lens.suggested_queries),
        },
        "blind_office_role": official["office_alias"],
        "player_argument": context["player_argument"],
        "search_contract": {
            "queries_min": 0,
            "queries_max": 2,
            "query_chars_min": 1,
            "query_chars_max": 64,
            "no_hit_is_legal": True,
            "no_paths_shell_regex_filters_or_passage_ids": True,
        },
        "response_schema": SOURCE_LOOKUP_PLAN_JSON_SCHEMA,
    }
    return [
        LLMMessage(
            role="system",
            content=(
                "你只为当前官员拟定可选的固定字符串史料检索词。"
                "最多两条，也可返回空数组。不得返回路径、命令、正则、过滤器、"
                "passage ID、史料原文或其他字段。只返回 exact JSON object。"
            ),
        ),
        LLMMessage(
            role="user",
            content=json.dumps(
                payload,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            ),
        ),
    ]


def _passage_prompt_view(view: DemoSourceView) -> dict[str, str]:
    """Return text context without exposing an ID, score, URL or hash."""

    return {
        "work_title": view.work_title,
        "section": view.section,
        "original_text": view.original_text,
        "modern_gloss": view.modern_gloss,
        "source_locator": view.source_locator,
    }


def _judgment_messages(
    *,
    profile: SourceAwarePolicyProfile,
    seat_id: str,
    context: Mapping[str, Any],
    search_status: str,
    passage_views: Sequence[DemoSourceView],
) -> list[LLMMessage]:
    from ming_world_engine.deliberation.issue_context import (
        get_office_issue_lens,
        get_policy_issue_context,
    )

    issue = get_policy_issue_context(profile.issue_id)
    lens = get_office_issue_lens(seat_id, issue_id=profile.issue_id)
    payload = {
        "prompt_version": profile.judge_prompt_version,
        "response_schema": deliberation_judgment_json_schema("central"),
        "blind_context": dict(context),
        "issue_context": {
            "official_brief": issue.official_brief,
            "what_it_is": list(issue.what_it_is),
            "what_it_is_not": list(issue.what_it_is_not),
            "intended_goals": list(issue.intended_goals),
            "implementation_risks": list(issue.implementation_risks),
        },
        "office_lens": {
            "responsibility": lens.responsibility,
            "likely_questions": list(lens.likely_questions),
        },
        "search_status": search_status,
        "passages": [_passage_prompt_view(view) for view in passage_views],
        "source_rules": {
            "sources_are_optional_context": True,
            "no_hit_is_legal": True,
            "may_not_emit_passage_id_or_source_text": True,
            "may_not_vote_authorize_or_execute": True,
            "public_reason_must_not_contain_a_citation": True,
        },
    }
    system = (
        build_deliberation_judge_system_prompt("central")
        + "\n史料仅是可选上下文；零命中时仍须从官员本职作出判断。"
        "不得在 public_reason 中抄录原文、书名、章节、来源定位或 passage ID；"
        "引用标签由后端在判断完成后生成。"
    )
    return [
        LLMMessage(role="system", content=system),
        LLMMessage(
            role="user",
            content=json.dumps(
                payload,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            ),
        ),
    ]


def _call_text_once(
    client: LLMClient,
    messages: list[LLMMessage],
    *,
    temperature: float,
    max_tokens: int,
) -> LLMResponse:
    try:
        response = client.generate_text(
            messages,
            temperature=temperature,
            max_tokens=max_tokens,
        )
    except Exception:
        return _technical_response(client, error=_PROVIDER_ERROR)
    if not isinstance(response, LLMResponse):
        return _technical_response(client, error=_PROVIDER_ERROR)
    return response


def _ordered_retrieval(
    queries: tuple[str, ...],
) -> tuple[tuple[str, ...], tuple[DemoSourceView, ...], str]:
    hit_ids: list[str] = []
    read_ids: set[str] = set()
    views: list[DemoSourceView] = []
    for query in queries:
        hits = grep_sources(query, limit=5)
        for hit in hits:
            if hit.passage_id not in hit_ids:
                hit_ids.append(hit.passage_id)
        selected = next(
            (hit for hit in hits if hit.passage_id not in read_ids),
            None,
        )
        if selected is not None and len(views) < 2:
            view = read_source(selected.passage_id)
            read_ids.add(view.passage_id)
            views.append(view)
    status = "not_searched" if not queries else "hit" if hit_ids else "no_hit"
    return tuple(hit_ids), tuple(views), status


def _citation_label(view: DemoSourceView) -> str:
    return f"所据：《{view.work_title}》·{view.section}"


def _ordered_unique_citation_labels(labels: Sequence[str]) -> tuple[str, ...]:
    """Keep the first public label while retaining every underlying read."""

    seen: set[str] = set()
    unique: list[str] = []
    for label in labels:
        if label not in seen:
            seen.add(label)
            unique.append(label)
    return tuple(unique)


def backend_citation_labels(trace: OfficialSourceTrace) -> tuple[str, ...]:
    """Rebuild public labels only from backend-validated actual read IDs."""

    if type(trace) is not OfficialSourceTrace:
        raise TypeError("trace must be an OfficialSourceTrace")
    labels: list[str] = []
    for passage_id in trace.read_passage_ids:
        view = read_source(passage_id)
        if (
            view.source_pack_id != SOURCE_PACK_ID
            or view.source_pack_sha256 != SOURCE_PACK_CONTENT_SHA256
        ):
            raise ValueError("citation view differs from the locked source pack")
        labels.append(_citation_label(view))
    return _ordered_unique_citation_labels(labels)


def _compact_source_text(value: str) -> str:
    """Canonicalize text for conservative source-echo detection."""

    normalized = unicodedata.normalize("NFKC", value).casefold()
    return "".join(character for character in normalized if character.isalnum())


def _public_reason_claims_or_echoes_sources(
    final_data: object,
    passage_views: Sequence[DemoSourceView],
) -> bool:
    """Reject model-owned citations, identifiers, and substantial source echo.

    The existing judgment parser remains the semantic authority.  This extra
    boundary only prevents source provenance from being supplied by the model;
    backend-owned labels are appended later from actual read IDs.
    """

    result = _mapping(final_data)
    if result is None:
        return False
    reason = result.get("public_reason")
    if type(reason) is not str:
        return False
    normalized_reason = unicodedata.normalize("NFKC", reason).casefold()
    compact_reason = _compact_source_text(reason)
    if (
        "所据" in normalized_reason
        or "引自" in normalized_reason
        or "据《" in normalized_reason
        or "《" in normalized_reason
        or "》" in normalized_reason
        or "来源" in normalized_reason
        or "出自" in normalized_reason
        or "援引" in normalized_reason
        or re.search(r"参考(?:《|史料|文献|记载|上述|所读)", normalized_reason)
        or re.search(
            r"(?:史料|史册|史书|旧志|旧典|古籍|文献|典籍|律文|会典|祖训|大明律)"
            r".{0,8}(?:称|载|记|据|显示|表明|指出|证明|有据)",
            normalized_reason,
        )
        or re.search(
            r"(?:据|依照|根据)(?:史料|史册|史书|旧志|旧典|古籍|文献|典籍|"
            r"律文|会典|祖训|大明律)",
            normalized_reason,
        )
        or re.search(
            r"\b(?:according\s+to|as\s+(?:stated|recorded|shown)\s+in|"
            r"cited\s+in)\s+(?:(?:an?|the)\s+)?(?:(?:old|historical)\s+)?"
            r"(?:chronicle|record|source|text|classic|law|code|document)s?\b",
            normalized_reason,
        )
        or re.search(
            r"\b(?:chronicle|historical\s+record|source|citation)s?\s+"
            r"(?:states?|records?|shows?|proves?|supports?)\b",
            normalized_reason,
        )
        or re.search(
            r"\b[A-Z][A-Z0-9]*(?:-[A-Z0-9]+){2,}\b",
            reason,
            flags=re.IGNORECASE,
        )
    ):
        return True
    for view in passage_views:
        for backend_label in (
            view.passage_id,
            view.work_title,
            view.section,
            view.source_locator,
        ):
            normalized_label = unicodedata.normalize(
                "NFKC",
                backend_label,
            ).casefold()
            if normalized_label and normalized_label in normalized_reason:
                return True
        for source_text in (view.original_text, view.modern_gloss):
            compact_source = _compact_source_text(source_text)
            if len(compact_source) < 12:
                continue
            if any(
                compact_source[offset : offset + 12] in compact_reason
                for offset in range(len(compact_source) - 11)
            ):
                return True
    return False


class SourceAwareDeliberationClient:
    """Non-owning decorator for the three locked policy judgment profiles."""

    def __init__(self, delegate: LLMClient) -> None:
        if isinstance(delegate, SourceAwareDeliberationClient):
            delegate = delegate.delegate
        self.delegate = delegate
        self.provider_name, self.model = _safe_client_metadata(delegate)

    def generate_text(
        self,
        messages: list[LLMMessage],
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> LLMResponse:
        return self.delegate.generate_text(
            messages,
            temperature=temperature,
            max_tokens=max_tokens,
        )

    def generate_json(
        self,
        messages: list[LLMMessage],
        *,
        schema: dict[str, Any] | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> tuple[dict[str, Any] | None, LLMResponse]:
        clear_pending_source_exchange()
        eligible = _eligible_context(messages, schema)
        if eligible is None:
            return self.delegate.generate_json(
                messages,
                schema=schema,
                temperature=temperature,
                max_tokens=max_tokens,
            )
        profile, seat_id, context = eligible

        try:
            plan_messages = _plan_messages(
                profile=profile,
                seat_id=seat_id,
                context=context,
            )
        except Exception:
            return None, _technical_response(self.delegate, error=_RETRIEVAL_ERROR)
        plan_response = _call_text_once(
            self.delegate,
            plan_messages,
            temperature=_PLAN_TEMPERATURE,
            max_tokens=_PLAN_MAX_TOKENS,
        )
        if _response_error(plan_response):
            return None, plan_response
        plan_text = _response_text(plan_response)
        try:
            cleaned_plan_text = (
                strip_reasoning_blocks(plan_text) if plan_text is not None else ""
            )
            plan_data = extract_json_object(cleaned_plan_text)
            if _count_top_level_json_objects(cleaned_plan_text) != 1:
                plan_data = None
        except (TypeError, ValueError):
            plan_data = None
        try:
            queries = _parse_lookup_plan(plan_data)
            plan_fallback = False
        except (TypeError, ValueError):
            queries = ()
            plan_fallback = True

        try:
            hit_ids, views, search_status = _ordered_retrieval(queries)
            judgment_messages = _judgment_messages(
                profile=profile,
                seat_id=seat_id,
                context=context,
                search_status=search_status,
                passage_views=views,
            )
        except Exception:
            return None, _technical_response(self.delegate, error=_RETRIEVAL_ERROR)

        final_response = _call_text_once(
            self.delegate,
            judgment_messages,
            temperature=(
                _JUDGE_TEMPERATURE
                if temperature is None
                else max(0.0, min(float(temperature), _JUDGE_TEMPERATURE))
            ),
            max_tokens=(
                _JUDGE_MAX_TOKENS
                if max_tokens is None
                else min(int(max_tokens), _JUDGE_MAX_TOKENS)
            ),
        )
        if _response_error(final_response):
            return None, final_response
        final_text = _response_text(final_response)
        final_data = (
            extract_json_object(strip_reasoning_blocks(final_text))
            if final_text is not None
            else None
        )
        if _public_reason_claims_or_echoes_sources(final_data, views):
            final_data = None

        read_ids = tuple(view.passage_id for view in views)
        trace = OfficialSourceTrace(
            issue_id=profile.issue_id,
            office_id=seat_id,
            queries=queries,
            hit_passage_ids=hit_ids,
            read_passage_ids=read_ids,
            search_status=search_status,
            source_pack_id=SOURCE_PACK_ID,
            source_pack_sha256=SOURCE_PACK_CONTENT_SHA256,
            plan_fallback=plan_fallback,
        )
        _PENDING_SOURCE_EXCHANGE.set(
            PendingSourceExchange(
                trace=trace,
                passage_views=views,
            )
        )
        return final_data, final_response


def configure_source_aware_client(
    client: LLMClient | None,
    *,
    enabled: bool,
) -> LLMClient | None:
    """Return an idempotently decorated borrowed client when enabled."""

    if type(enabled) is not bool:
        raise ValueError("enabled must be an exact bool")
    if client is None:
        return None
    if not enabled:
        return (
            client.delegate
            if isinstance(client, SourceAwareDeliberationClient)
            else client
        )
    return (
        client
        if isinstance(client, SourceAwareDeliberationClient)
        else SourceAwareDeliberationClient(client)
    )


def source_aware_runtime_view(
    runtime: PlayerLLMRuntimeSession,
    *,
    enabled: bool,
) -> PlayerLLMRuntimeSession:
    """Return a shallow, non-owning runtime view for one dispatch.

    The original runtime and underlying client remain authoritative.  Only the
    borrowed ``client`` attribute of the detached view may differ.
    """

    if type(runtime) is not PlayerLLMRuntimeSession:
        raise TypeError("runtime must be a PlayerLLMRuntimeSession")
    if type(enabled) is not bool:
        raise ValueError("enabled must be an exact bool")
    if not enabled:
        return runtime
    view = copy(runtime)
    view.client = configure_source_aware_client(runtime.client, enabled=True)
    return view


__all__ = [
    "AUDIT_EXEMPTION_ISSUE_ID",
    "AUDIT_EXEMPTION_POLICY_CODE",
    "AUDIT_EXEMPTION_SOURCE_AWARE_OFFICE_IDS",
    "AUDIT_EXEMPTION_SOURCE_AWARE_PROFILE",
    "AUDIT_EXEMPTION_SOURCE_JUDGE_PROMPT_VERSION",
    "AUDIT_EXEMPTION_SOURCE_QUERY_PROMPT_VERSION",
    "CUT_STIPENDS_ISSUE_ID",
    "CUT_STIPENDS_POLICY_CODE",
    "CUT_STIPENDS_SOURCE_AWARE_OFFICE_IDS",
    "CUT_STIPENDS_SOURCE_AWARE_PROFILE",
    "CUT_STIPENDS_SOURCE_JUDGE_PROMPT_VERSION",
    "CUT_STIPENDS_SOURCE_QUERY_PROMPT_VERSION",
    "LAND_SURVEY_ISSUE_ID",
    "LAND_SURVEY_SOURCE_AWARE_PROFILE",
    "OfficialSourceTrace",
    "PendingSourceExchange",
    "SOURCE_AWARE_OFFICE_IDS",
    "SOURCE_AWARE_POLICY_PROFILES",
    "SOURCE_JUDGE_PROMPT_VERSION",
    "SOURCE_LOOKUP_PLAN_JSON_SCHEMA",
    "SOURCE_QUERY_PROMPT_VERSION",
    "SourceAwareDeliberationClient",
    "SourceAwarePolicyProfile",
    "backend_citation_labels",
    "clear_pending_source_exchange",
    "configure_source_aware_client",
    "consume_pending_source_exchange",
    "source_aware_runtime_view",
]
