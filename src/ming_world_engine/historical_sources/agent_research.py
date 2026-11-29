"""Bounded two-call official research over the locked historical-source pack.

The orchestrator accepts no world, player, session, grant, memory, or mutable
game object.  Provider output can propose search terms and an interpretation;
all pack identity, search results, passage text, provenance, budgets, and
digests remain backend-owned.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from hashlib import sha256
from inspect import getattr_static
import ipaddress
import json
import re
from typing import Any, Mapping, Sequence
import unicodedata

from ming_world_engine.llm.provider import LLMClient, LLMMessage, LLMResponse
from .agent_context import (
    HistoricalResearchRequest,
    build_historical_research_request,
)
from .agent_prompts import (
    build_historical_argument_messages,
    build_historical_search_plan_messages,
    historical_argument_json_schema,
    historical_prompt_identity,
    historical_search_plan_json_schema,
)
from .model import (
    HistoricalPassageView,
    HistoricalSearchHit,
    HistoricalSearchQuery,
    SearchBackend,
)
from .pack import SOURCE_PACK_CONTENT_SHA256, load_historical_source_pack
from .search import (
    HistoricalSearchError,
    read_historical_passage,
    search_historical_sources_with_trace,
)
from .text_safety import (
    contains_endpoint_or_secret_shape,
    contains_unsafe_unicode,
)


SEARCH_PURPOSES = ("primary_basis", "counter_basis")
POSITIONS = frozenset({"supports", "opposes", "mixed", "insufficient"})
INTERPRETATION_CODES = frozenset(
    {
        "ancestral_constraint",
        "qualified_change",
        "statutory_support",
        "procedural_support",
        "fiscal_support",
        "accountability_support",
        "countervailing_precedent",
        "insufficient_evidence",
    }
)
MAX_EVIDENCE_CHARS = 2500

_PLAN_QUERY_FIELDS = frozenset(
    {
        "purpose",
        "terms_any",
        "terms_all",
        "exclude_terms",
        "work_ids",
        "topic_ids",
        "policy_ids",
        "expand_aliases",
        "max_results",
    }
)
_ARGUMENT_FIELDS = frozenset(
    {
        "position",
        "selected_passage_ids",
        "counter_passage_ids",
        "interpretation_code",
        "public_argument",
    }
)
_DIRECT_QUOTE_RE = re.compile(
    r'''(?:["'“”‘’「」『』«»‹›]|原文\s*(?:曰|云|说|称)|史载|据原文|逐字引述)''',
    re.IGNORECASE,
)
_AUTHORITY_CLAIM_RE = re.compile(
    r"(?i)(?:(?:已经|现已|已由|本官|朝廷|会议|皇帝|本议|此议|该议|议案|提案|决议)"
    r".{0,12}(?:批准|表决通过|投票通过|授权|准予|签发|执行|施行|颁行|生效)|"
    r"(?:表决|投票).{0,4}(?:通过|批准)|"
    r"(?:批准|授权|准予|签发).{0,6}(?:执行|施行|颁行|生效)|"
    r"(?:本次|当前|该|此)?(?:方案|政策|安排|事项|提案|议案).{0,10}"
    r"(?:获批|获准|批准|通过|执行完毕|实施完毕|完成落实)|"
    r"(?:获批|获准|执行完毕|实施完毕|完成落实)|"
    r"\b(?:approved|authorized|authorised|granted|executed|voted)\b)"
)
_REASONING_OR_MODEL_RE = re.compile(
    r"(?i)(?:```|<\s*/?\s*(?:think|analysis|reasoning)\s*>|"
    r"chain[ _-]?of[ _-]?thought|"
    r"\b(?:analysis|reasoning|thought|rationale)\s*:|"
    r"(?:思考|分析|推理|理由)\s*[:：]|思维链|推理过程|"
    r"\b(?:LLM|AI|model|provider|backend|Gemma|Gemini|ChatGPT|"
    r"GPT(?:-[A-Za-z0-9.]+)?|OpenAI|Anthropic|Claude|DeepSeek|Qwen|"
    r"Llama|Mistral|Ollama)\b|语言模型|人工智能|模型|提供商)"
)
_ENDPOINT_OR_SECRET_RE = re.compile(
    r"(?i)(?:https?://|www\.|localhost(?::\d+)?|"
    r"\b(?:\d{1,3}\.){3}\d{1,3}(?::\d{1,5})?\b|"
    r"\[(?:[0-9a-f]*:){2,}[0-9a-f:]*\](?::\d{1,5})?|"
    r"\b(?:[a-z0-9-]+\.)+[a-z]{2,}\b|"
    r"\b(?:api[\s_-]*key|access[\s_-]*token|client[\s_-]*secret|secret|"
    r"key|token|password|passwd|authorization)"
    r"\s*[:=]|(?<![a-z0-9])sk-[a-z0-9_-]+|"
    r"(?<![a-z0-9])gh[opusr]_[a-z0-9]+|bearer\s+\S+)"
)
_TECHNICAL_ID_RE = re.compile(r"\b[A-Z]{2,}(?:-[A-Z0-9]+){2,}\b")
_MISSING = object()
_MIN_SOURCE_ECHO_CHARS = 16


class HistoricalResearchError(ValueError):
    """An exact-contract research validation failure."""


@dataclass(frozen=True, slots=True)
class PlannedHistoricalSearch:
    purpose: str
    query: HistoricalSearchQuery


@dataclass(frozen=True, slots=True)
class HistoricalSearchPlan:
    queries: tuple[PlannedHistoricalSearch, PlannedHistoricalSearch]


@dataclass(frozen=True, slots=True)
class OfficialEvidenceArgument:
    position: str
    selected_passage_ids: tuple[str, ...]
    counter_passage_ids: tuple[str, ...]
    interpretation_code: str
    public_argument: str


@dataclass(frozen=True, slots=True)
class OfficialEvidenceBrief:
    source_pack_id: str
    source_pack_sha256: str
    office_id: str
    issue_code: str
    position: str
    selected_passage_ids: tuple[str, ...]
    counter_passage_ids: tuple[str, ...]
    interpretation_code: str
    public_argument: str
    search_trace_digest: str
    evidence_digest: str
    provider: str
    model: str


@dataclass(frozen=True, slots=True)
class OfficialResearchTrace:
    search_plan_prompt_sha256: str
    search_plan_response_sha256: str
    argument_prompt_sha256: str
    argument_response_sha256: str
    primary_hit_ids: tuple[str, ...]
    counter_hit_ids: tuple[str, ...]
    primary_read_ids: tuple[str, ...]
    counter_read_ids: tuple[str, ...]
    evidence_chars: int
    search_trace_digest: str


@dataclass(frozen=True, slots=True)
class OfficialResearchResult:
    accepted: bool
    brief: OfficialEvidenceBrief | None
    error_code: str | None
    provider: str
    model: str
    logical_calls: int
    trace: OfficialResearchTrace | None


def _canonical_json_bytes(value: object) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def _digest(value: object) -> str:
    return sha256(_canonical_json_bytes(value)).hexdigest()


def _response_digest(
    data: Mapping[str, Any] | None,
    response: LLMResponse | None,
) -> str:
    response_fields = _validated_response_fields(response)
    if response_fields is not None:
        return sha256(response_fields[0].encode("utf-8")).hexdigest()
    if type(data) is dict:
        try:
            return _digest(data)
        except Exception:
            pass
    return sha256(b"").hexdigest()


def _validated_response_fields(
    response: object,
) -> tuple[str, str | None] | None:
    if type(response) is not LLMResponse:
        return None
    try:
        text = getattr_static(response, "text", _MISSING)
        error = getattr_static(response, "error", _MISSING)
    except Exception:
        return None
    if type(text) is not str:
        return None
    if any(unicodedata.category(char) == "Cs" for char in text):
        return None
    if error is not None and type(error) is not str:
        return None
    return text, error


def _contains_ip_address(value: str) -> bool:
    candidates = re.findall(
        r"(?<![0-9A-Fa-f:.])(?:\[[0-9A-Fa-f:.%]+\]|[0-9A-Fa-f]*:[0-9A-Fa-f:.%]+)"
        r"(?![0-9A-Fa-f:.])",
        value,
    )
    for raw in candidates:
        candidate = raw.strip("[]")
        if "%" in candidate:
            candidate = candidate.split("%", 1)[0]
        try:
            ipaddress.ip_address(candidate)
        except ValueError:
            continue
        return True
    return False


def _contains_endpoint_or_secret(value: str) -> bool:
    return bool(
        contains_endpoint_or_secret_shape(value)
        or _ENDPOINT_OR_SECRET_RE.search(value)
        or _contains_ip_address(value)
    )


def _safe_metadata(value: object, *, default: str, limit: int) -> str:
    if type(value) is not str:
        return default
    normalized = unicodedata.normalize("NFKC", value).strip()
    if (
        not normalized
        or len(normalized) > limit
        or contains_unsafe_unicode(
            normalized,
            allow_whitespace_controls=False,
        )
        or _contains_endpoint_or_secret(normalized)
    ):
        return default
    return normalized


def _client_metadata(client: LLMClient) -> tuple[str, str]:
    try:
        provider = getattr_static(client, "provider_name", "unknown")
    except Exception:
        provider = "unknown"
    try:
        model = getattr_static(client, "model", "")
    except Exception:
        model = ""
    return (
        _safe_metadata(provider, default="unknown", limit=128),
        _safe_metadata(model, default="", limit=256),
    )


def _result_error(
    client: LLMClient,
    *,
    error_code: str,
    logical_calls: int,
    trace: OfficialResearchTrace | None = None,
) -> OfficialResearchResult:
    provider, model = _client_metadata(client)
    return OfficialResearchResult(
        accepted=False,
        brief=None,
        error_code=error_code,
        provider=provider,
        model=model,
        logical_calls=logical_calls,
        trace=trace,
    )


def _string_list(value: object, *, field: str) -> tuple[str, ...]:
    if type(value) is not list or any(type(item) is not str for item in value):
        raise HistoricalResearchError(f"{field} must be an array of exact strings")
    return tuple(value)


def _parse_search_plan(
    value: object,
    *,
    available_work_ids: frozenset[str],
    available_topic_ids: frozenset[str],
    available_policy_ids: frozenset[str],
) -> HistoricalSearchPlan:
    if type(value) is not dict or set(value) != {"queries"}:
        raise HistoricalResearchError("search plan must contain only queries")
    raw_queries = value["queries"]
    if type(raw_queries) is not list or len(raw_queries) != 2:
        raise HistoricalResearchError("search plan must contain exactly two queries")
    parsed: list[PlannedHistoricalSearch] = []
    for index, raw in enumerate(raw_queries):
        if type(raw) is not dict or set(raw) != _PLAN_QUERY_FIELDS:
            raise HistoricalResearchError("search query fields are not exact")
        purpose = raw["purpose"]
        if type(purpose) is not str or purpose != SEARCH_PURPOSES[index]:
            raise HistoricalResearchError("search purposes are missing or out of order")
        query = HistoricalSearchQuery(
            terms_any=_string_list(raw["terms_any"], field="terms_any"),
            terms_all=_string_list(raw["terms_all"], field="terms_all"),
            exclude_terms=_string_list(
                raw["exclude_terms"], field="exclude_terms"
            ),
            work_ids=_string_list(raw["work_ids"], field="work_ids"),
            topic_ids=_string_list(raw["topic_ids"], field="topic_ids"),
            policy_ids=_string_list(raw["policy_ids"], field="policy_ids"),
            expand_aliases=raw["expand_aliases"],
            max_results=raw["max_results"],
        )
        if not set(query.work_ids) <= available_work_ids:
            raise HistoricalResearchError("search plan references unknown work")
        if not set(query.topic_ids) <= available_topic_ids:
            raise HistoricalResearchError("search plan references unknown topic")
        if not set(query.policy_ids) <= available_policy_ids:
            raise HistoricalResearchError("search plan references unknown policy")
        parsed.append(PlannedHistoricalSearch(purpose=purpose, query=query))
    return HistoricalSearchPlan(queries=(parsed[0], parsed[1]))


def _validate_request(
    request: HistoricalResearchRequest,
) -> tuple[
    HistoricalResearchRequest,
    dict[str, Any],
    frozenset[str],
    frozenset[str],
    frozenset[str],
]:
    if type(request) is not HistoricalResearchRequest:
        raise HistoricalResearchError(
            "request must be an exact HistoricalResearchRequest"
        )
    try:
        canonical_request = build_historical_research_request(
            request.case_id,
            position_band=request.position_band,
        )
    except (AttributeError, TypeError, ValueError) as exc:
        raise HistoricalResearchError("request is not registry-backed") from exc
    try:
        is_canonical = request == canonical_request
    except Exception as exc:
        raise HistoricalResearchError("request is not registry-backed") from exc
    if not is_canonical:
        raise HistoricalResearchError("request is not registry-backed")
    request = canonical_request
    pack = load_historical_source_pack()
    work_ids = frozenset(work.work_id for work in pack.works)
    topic_ids = frozenset(topic_id for topic_id, _ in pack.topics)
    policy_ids = frozenset(policy_id for policy_id, _ in pack.policies)
    if not set(request.issue_topic_ids) <= topic_ids:
        raise HistoricalResearchError("request references an unknown topic")
    if not set(request.policy_ids) <= policy_ids:
        raise HistoricalResearchError("request references an unknown policy")
    profile = next(
        (
            candidate
            for candidate in pack.office_profiles
            if candidate.office_id == request.office_id
        ),
        None,
    )
    if profile is None:
        raise HistoricalResearchError("request references an unknown office")
    if (
        profile.search_budget.queries != 2
        or profile.search_budget.results_per_query > 8
        or profile.search_budget.passages_to_read > 3
    ):
        raise HistoricalResearchError("office profile exceeds research budgets")
    context = {
        "issue_code": request.issue_code,
        "issue_topics": list(request.issue_topic_ids),
        "neutral_summary": request.neutral_summary,
        "office_role_code": request.office_role_code,
        "office_responsibility_profile": {
            "preferred_work_ids": list(profile.preferred_works),
            "preferred_topic_ids": list(profile.preferred_topics),
        },
        "current_position_band": request.position_band,
        "available_work_ids": [work.work_id for work in pack.works],
        "available_topic_ids": [topic_id for topic_id, _ in pack.topics],
        "available_policy_ids": [policy_id for policy_id, _ in pack.policies],
        "search_budgets": {
            "queries": 2,
            "hits_per_query": min(profile.search_budget.results_per_query, 8),
            "passages_to_read": min(profile.search_budget.passages_to_read, 3),
            "evidence_chars": MAX_EVIDENCE_CHARS,
        },
    }
    return request, context, work_ids, topic_ids, policy_ids


def _query_projection(query: HistoricalSearchQuery) -> dict[str, Any]:
    return {
        "terms_any": list(query.terms_any),
        "terms_all": list(query.terms_all),
        "exclude_terms": list(query.exclude_terms),
        "work_ids": list(query.work_ids),
        "topic_ids": list(query.topic_ids),
        "policy_ids": list(query.policy_ids),
        "expand_aliases": query.expand_aliases,
        "max_results": query.max_results,
    }


def _hit_projection(hit: HistoricalSearchHit) -> dict[str, Any]:
    return {
        "passage_id": hit.passage_id,
        "score": hit.score,
        "matched_terms": list(hit.matched_terms),
        "matched_fields": list(hit.matched_fields),
        "work_id": hit.work_id,
    }


def _passage_projection(view: HistoricalPassageView) -> dict[str, Any]:
    return {
        "passage_id": view.passage_id,
        "work_id": view.work_id,
        "work_title": view.work_title,
        "authority": view.authority,
        "section": view.section,
        "original_text": view.original_text,
        "modern_gloss": view.modern_gloss,
        "source_locator": view.source_locator,
    }


def _projection_chars(value: Mapping[str, Any]) -> int:
    return sum(len(item) for item in value.values() if type(item) is str)


def _bounded_reads(
    primary_hits: Sequence[HistoricalSearchHit],
    counter_hits: Sequence[HistoricalSearchHit],
) -> tuple[
    tuple[HistoricalPassageView, ...],
    tuple[HistoricalPassageView, ...],
    int,
]:
    selected: list[HistoricalPassageView] = []
    counter: list[HistoricalPassageView] = []
    evidence_chars = 0
    for hit in primary_hits[:2]:
        view = read_historical_passage(hit.passage_id)
        chars = _projection_chars(_passage_projection(view))
        if evidence_chars + chars <= MAX_EVIDENCE_CHARS:
            selected.append(view)
            evidence_chars += chars
    selected_ids = {view.passage_id for view in selected}
    for hit in counter_hits:
        if hit.passage_id in selected_ids:
            continue
        view = read_historical_passage(hit.passage_id)
        chars = _projection_chars(_passage_projection(view))
        if evidence_chars + chars <= MAX_EVIDENCE_CHARS:
            counter.append(view)
            evidence_chars += chars
        break
    return tuple(selected), tuple(counter), evidence_chars


def _source_echo_comparison_text(value: str) -> str:
    normalized = unicodedata.normalize("NFKC", value).casefold()
    return "".join(
        char
        for char in normalized
        if not unicodedata.category(char).startswith(("P", "Z"))
    )


def _contains_source_text_echo(
    public_argument: str,
    source_passages: Sequence[HistoricalPassageView],
) -> bool:
    argument = _source_echo_comparison_text(public_argument)
    if len(argument) < _MIN_SOURCE_ECHO_CHARS:
        return False
    for passage in source_passages:
        source = _source_echo_comparison_text(passage.original_text)
        for start in range(0, len(source) - _MIN_SOURCE_ECHO_CHARS + 1):
            if source[start : start + _MIN_SOURCE_ECHO_CHARS] in argument:
                return True
    return False


def _normalize_public_argument(
    value: object,
    *,
    source_passages: Sequence[HistoricalPassageView],
) -> str:
    if type(value) is not str:
        raise HistoricalResearchError("public_argument must be an exact string")
    if contains_unsafe_unicode(value, allow_whitespace_controls=False):
        raise HistoricalResearchError("public_argument contains unsafe Unicode")
    normalized = unicodedata.normalize("NFKC", value)
    if normalized != normalized.strip() or len(normalized.splitlines()) != 1:
        raise HistoricalResearchError("public_argument must be one trimmed paragraph")
    if not 30 <= len(normalized) <= 400:
        raise HistoricalResearchError("public_argument must contain 30..400 chars")
    if (
        _DIRECT_QUOTE_RE.search(normalized)
        or _AUTHORITY_CLAIM_RE.search(normalized)
        or _REASONING_OR_MODEL_RE.search(normalized)
        or _contains_endpoint_or_secret(normalized)
        or _TECHNICAL_ID_RE.search(normalized)
        or _contains_source_text_echo(normalized, source_passages)
    ):
        raise HistoricalResearchError("public_argument violates the safety contract")
    return normalized


def _parse_argument(
    value: object,
    *,
    primary_ids: frozenset[str],
    counter_ids: frozenset[str],
    source_passages: Sequence[HistoricalPassageView],
) -> OfficialEvidenceArgument:
    if type(value) is not dict or set(value) != _ARGUMENT_FIELDS:
        raise HistoricalResearchError("argument response fields are not exact")
    position = value["position"]
    if type(position) is not str or position not in POSITIONS:
        raise HistoricalResearchError("argument position is not registered")
    selected = _string_list(
        value["selected_passage_ids"], field="selected_passage_ids"
    )
    counters = _string_list(
        value["counter_passage_ids"], field="counter_passage_ids"
    )
    if len(selected) > 2 or (position != "insufficient" and len(selected) < 1):
        raise HistoricalResearchError("selected passage budget is invalid")
    if len(counters) > 1:
        raise HistoricalResearchError("counter passage budget is invalid")
    if len(set((*selected, *counters))) != len((*selected, *counters)):
        raise HistoricalResearchError("passage IDs must be globally unique")
    if not set(selected) <= primary_ids:
        raise HistoricalResearchError("selected passage was not a primary read")
    if not set(counters) <= counter_ids:
        raise HistoricalResearchError("counter passage was not a counter read")
    interpretation = value["interpretation_code"]
    if type(interpretation) is not str or interpretation not in INTERPRETATION_CODES:
        raise HistoricalResearchError("interpretation_code is not registered")
    if (position == "insufficient") != (
        interpretation == "insufficient_evidence"
    ):
        raise HistoricalResearchError(
            "insufficient position and interpretation must agree"
        )
    return OfficialEvidenceArgument(
        position=position,
        selected_passage_ids=selected,
        counter_passage_ids=counters,
        interpretation_code=interpretation,
        public_argument=_normalize_public_argument(
            value["public_argument"],
            source_passages=source_passages,
        ),
    )


def _message_values(
    messages: Sequence[object],
) -> tuple[tuple[str, str], ...] | None:
    values: list[tuple[str, str]] = []
    for message in messages:
        if type(message) is not LLMMessage:
            return None
        try:
            role = getattr_static(message, "role", _MISSING)
            content = getattr_static(message, "content", _MISSING)
        except Exception:
            return None
        if type(role) is not str or type(content) is not str:
            return None
        values.append((role, content))
    return tuple(values)


def _call_json(
    client: LLMClient,
    messages: list[LLMMessage],
    *,
    schema: dict[str, Any],
    max_tokens: int,
) -> tuple[dict[str, Any] | None, LLMResponse | None, bool]:
    try:
        call_messages = [
            LLMMessage(message.role, message.content) for message in messages
        ]
        call_schema = json.loads(json.dumps(schema))
        messages_before = _message_values(call_messages)
        schema_before = _canonical_json_bytes(call_schema)
    except Exception:
        return None, None, False
    if messages_before is None:
        return None, None, False
    try:
        data, response = client.generate_json(
            call_messages,
            schema=call_schema,
            temperature=0.0,
            max_tokens=max_tokens,
        )
    except Exception:
        try:
            unmutated = (
                _message_values(call_messages) == messages_before
                and _canonical_json_bytes(call_schema) == schema_before
            )
        except Exception:
            unmutated = False
        return None, None, unmutated
    try:
        unmutated = (
            _message_values(call_messages) == messages_before
            and _canonical_json_bytes(call_schema) == schema_before
        )
    except Exception:
        unmutated = False
    if type(data) is not dict:
        data = None
    if _validated_response_fields(response) is None:
        response = None
    return data, response, unmutated


def research_official_evidence(
    request: HistoricalResearchRequest,
    *,
    client: LLMClient,
    backend: SearchBackend = "auto",
) -> OfficialResearchResult:
    """Run the exact two-call read-only research loop without gameplay state."""

    try:
        (
            request_snapshot,
            context,
            work_ids,
            topic_ids,
            policy_ids,
        ) = _validate_request(request)
    except (HistoricalResearchError, ValueError, TypeError, AttributeError):
        return _result_error(client, error_code="invalid_request", logical_calls=0)

    plan_messages = build_historical_search_plan_messages(context)
    plan_prompt_hash = historical_prompt_identity(plan_messages)
    plan_data, plan_response, plan_unmutated = _call_json(
        client,
        plan_messages,
        schema=historical_search_plan_json_schema(),
        max_tokens=900,
    )
    plan_response_hash = _response_digest(plan_data, plan_response)
    plan_response_fields = _validated_response_fields(plan_response)
    if not plan_unmutated:
        return _result_error(
            client, error_code="llm_client_mutation", logical_calls=1
        )
    if (
        plan_response_fields is None
        or plan_response_fields[1] is not None
        or plan_data is None
    ):
        return _result_error(
            client, error_code="search_plan_provider_error", logical_calls=1
        )
    try:
        plan = _parse_search_plan(
            plan_data,
            available_work_ids=work_ids,
            available_topic_ids=topic_ids,
            available_policy_ids=policy_ids,
        )
    except Exception:
        return _result_error(
            client, error_code="search_plan_invalid", logical_calls=1
        )

    try:
        primary_hits, primary_trace = search_historical_sources_with_trace(
            plan.queries[0].query,
            backend=backend,
        )
        counter_hits, counter_trace = search_historical_sources_with_trace(
            plan.queries[1].query,
            backend=backend,
        )
        primary_reads, counter_reads, evidence_chars = _bounded_reads(
            primary_hits,
            counter_hits,
        )
    except (HistoricalSearchError, ValueError, TypeError):
        return _result_error(client, error_code="historical_search_failed", logical_calls=1)

    search_summary = {
        "primary_basis": {
            "query": _query_projection(plan.queries[0].query),
            "hit_ids": [hit.passage_id for hit in primary_hits],
        },
        "counter_basis": {
            "query": _query_projection(plan.queries[1].query),
            "hit_ids": [hit.passage_id for hit in counter_hits],
        },
    }
    trace_payload = {
        "source_pack_id": primary_trace.source_pack_id,
        "source_pack_sha256": primary_trace.source_pack_sha256,
        "plan": [
            {
                "purpose": item.purpose,
                **_query_projection(item.query),
            }
            for item in plan.queries
        ],
        "primary_hits": [_hit_projection(hit) for hit in primary_hits],
        "counter_hits": [_hit_projection(hit) for hit in counter_hits],
        "primary_read_ids": [view.passage_id for view in primary_reads],
        "counter_read_ids": [view.passage_id for view in counter_reads],
    }
    search_trace_digest = _digest(trace_payload)
    argument_messages = build_historical_argument_messages(
        context,
        search_summary=search_summary,
        primary_passages=[_passage_projection(view) for view in primary_reads],
        counter_passages=[_passage_projection(view) for view in counter_reads],
    )
    argument_prompt_hash = historical_prompt_identity(argument_messages)
    argument_data, argument_response, argument_unmutated = _call_json(
        client,
        argument_messages,
        schema=historical_argument_json_schema(),
        max_tokens=700,
    )
    argument_response_hash = _response_digest(argument_data, argument_response)
    argument_response_fields = _validated_response_fields(argument_response)
    trace = OfficialResearchTrace(
        search_plan_prompt_sha256=plan_prompt_hash,
        search_plan_response_sha256=plan_response_hash,
        argument_prompt_sha256=argument_prompt_hash,
        argument_response_sha256=argument_response_hash,
        primary_hit_ids=tuple(hit.passage_id for hit in primary_hits),
        counter_hit_ids=tuple(hit.passage_id for hit in counter_hits),
        primary_read_ids=tuple(view.passage_id for view in primary_reads),
        counter_read_ids=tuple(view.passage_id for view in counter_reads),
        evidence_chars=evidence_chars,
        search_trace_digest=search_trace_digest,
    )
    if not argument_unmutated:
        return _result_error(
            client,
            error_code="llm_client_mutation",
            logical_calls=2,
            trace=trace,
        )
    if (
        argument_response_fields is None
        or argument_response_fields[1] is not None
        or argument_data is None
    ):
        return _result_error(
            client,
            error_code="argument_provider_error",
            logical_calls=2,
            trace=trace,
        )
    try:
        argument = _parse_argument(
            argument_data,
            primary_ids=frozenset(view.passage_id for view in primary_reads),
            counter_ids=frozenset(view.passage_id for view in counter_reads),
            source_passages=(*primary_reads, *counter_reads),
        )
    except Exception:
        return _result_error(
            client,
            error_code="argument_invalid",
            logical_calls=2,
            trace=trace,
        )

    pack = load_historical_source_pack()
    passage_map = {passage.passage_id: passage for passage in pack.passages}
    evidence_payload = {
        "source_pack_id": pack.identity.source_pack_id,
        "source_pack_sha256": pack.identity.content_sha256,
        "office_id": request_snapshot.office_id,
        "issue_code": request_snapshot.issue_code,
        "position": argument.position,
        "selected_passage_ids": argument.selected_passage_ids,
        "counter_passage_ids": argument.counter_passage_ids,
        "source_text_sha256": {
            passage_id: passage_map[passage_id].source_text_sha256
            for passage_id in (
                *argument.selected_passage_ids,
                *argument.counter_passage_ids,
            )
        },
        "interpretation_code": argument.interpretation_code,
        "public_argument": argument.public_argument,
        "search_trace_digest": search_trace_digest,
    }
    evidence_digest = _digest(evidence_payload)
    provider, model = _client_metadata(client)
    brief = OfficialEvidenceBrief(
        source_pack_id=pack.identity.source_pack_id,
        source_pack_sha256=SOURCE_PACK_CONTENT_SHA256,
        office_id=request_snapshot.office_id,
        issue_code=request_snapshot.issue_code,
        position=argument.position,
        selected_passage_ids=argument.selected_passage_ids,
        counter_passage_ids=argument.counter_passage_ids,
        interpretation_code=argument.interpretation_code,
        public_argument=argument.public_argument,
        search_trace_digest=search_trace_digest,
        evidence_digest=evidence_digest,
        provider=provider,
        model=model,
    )
    return OfficialResearchResult(
        accepted=True,
        brief=brief,
        error_code=None,
        provider=provider,
        model=model,
        logical_calls=2,
        trace=trace,
    )


def official_research_result_payload(
    result: OfficialResearchResult,
) -> dict[str, Any]:
    """Return a canonical-JSON-safe public projection without raw responses."""

    return {
        "accepted": result.accepted,
        "brief": asdict(result.brief) if result.brief is not None else None,
        "error_code": result.error_code,
        "provider": result.provider,
        "model": result.model,
        "logical_calls": result.logical_calls,
        "trace": asdict(result.trace) if result.trace is not None else None,
    }


__all__ = [
    "HistoricalResearchError",
    "HistoricalSearchPlan",
    "INTERPRETATION_CODES",
    "MAX_EVIDENCE_CHARS",
    "OfficialEvidenceArgument",
    "OfficialEvidenceBrief",
    "OfficialResearchResult",
    "OfficialResearchTrace",
    "POSITIONS",
    "PlannedHistoricalSearch",
    "official_research_result_payload",
    "research_official_evidence",
]
