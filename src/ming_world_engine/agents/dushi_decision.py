"""Bounded Dushi planning over backend-owned opaque affordances.

The model never proposes canonical army or region identifiers.  A trusted
caller supplies deterministic ``PowerIntent`` candidates, this module filters
them through the Sprint 08A authority validator, and only opaque affordance
identifiers cross the provider boundary.  Provider output is a choice; world
effects remain owned by the deterministic delegated-command executor.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, MutableMapping, Sequence
from copy import deepcopy
from dataclasses import dataclass, field
from hashlib import sha256
from inspect import getattr_static
from math import isfinite
import json
from typing import Any

from ming_world_engine.agents.deliberation_text_safety import (
    DeliberationTextSafetyError,
    contains_endpoint_or_secret_shape,
    normalize_deliberation_text,
    sanitize_deliberation_metadata,
)
from ming_world_engine.agents.power_agent_intents import (
    PowerIntent,
    power_intent_to_dict,
)
from ming_world_engine.delegation.registry import INTENT_CATEGORY
from ming_world_engine.llm.provider import LLMClient, LLMMessage
from ming_world_engine.rules.delegated_command import (
    execute_delegated_power_intent,
    validate_delegated_power_intent,
)


DUSHI_PLAN_PROMPT_VERSION = "dushi-liaodong-plan-v1"
DUSHI_PLAN_REPORT_FOCUS = (
    "supply",
    "defense",
    "offense",
    "capital_relief",
    "force_preservation",
)
DUSHI_PLAN_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "intents": {
            "type": "array",
            "minItems": 0,
            "maxItems": 2,
            "items": {
                "type": "object",
                "properties": {
                    "intent_id": {"type": "string"},
                    "public_reason": {
                        "type": "string",
                        "minLength": 12,
                        "maxLength": 180,
                    },
                },
                "required": ["intent_id", "public_reason"],
                "additionalProperties": False,
            },
        },
        "report_focus": {
            "type": "string",
            "enum": list(DUSHI_PLAN_REPORT_FOCUS),
        },
        "public_report": {
            "type": "string",
            "minLength": 30,
            "maxLength": 320,
        },
    },
    "required": ["intents", "report_focus", "public_report"],
    "additionalProperties": False,
}

MAX_DUSHI_CONTEXT_CHARS = 12_000
MAX_DUSHI_AFFORDANCES = 32
MAX_DUSHI_PROTECTED_IDENTIFIERS = 2_048
MAX_DUSHI_OUTPUT_TOKENS = 600
_INVALID_JSON_AFTER_RETRY = "LLM returned invalid JSON after retry"
_FALLBACK_REPORT = "情势不足以形成安全行动，本月维持现有部署、保存实力，并继续等待可靠军报。"
_PROVIDER_REPORT = "军报研判暂不可用，本月维持现有部署、保存实力，并继续等待下一轮可靠情报。"

_ACTION_LABELS = {
    "hold": "维持部署",
    "move_army": "调整部署",
    "attack_army": "发起接战",
    "recruit_army": "补充兵员",
    "resupply_army": "补充军需",
}
_ACTION_SUMMARIES = {
    "hold": "保持当前态势，不主动改变军队部署。",
    "move_army": "执行一项已经通过后端权限与范围验证的部署调整。",
    "attack_army": "攻击一项已经由后端接触记录确认的合法目标。",
    "recruit_army": "按后端给定的合法额度补充所属军队兵员。",
    "resupply_army": "按后端给定的合法额度补充所属军队军需。",
}


class DushiDecisionError(ValueError):
    """Stable local validation failure before deterministic application."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = str(code)


@dataclass(frozen=True, slots=True)
class BackendDushiAffordance:
    """Trusted candidate plus public text safe to show to the provider."""

    intent: PowerIntent
    public_label: str = ""
    public_summary: str = ""


@dataclass(frozen=True, slots=True)
class DushiAffordance:
    """One validated candidate with an opaque provider-facing identifier."""

    intent_id: str
    category: str
    formation_alias: str
    action_kind: str
    public_label: str
    public_summary: str
    intent: PowerIntent

    def public_record(self) -> dict[str, str]:
        return {
            "intent_id": self.intent_id,
            "category": self.category,
            "formation_alias": self.formation_alias,
            "action_kind": self.action_kind,
            "label": self.public_label,
            "summary": self.public_summary,
        }


@dataclass(frozen=True, slots=True)
class DushiAffordanceCatalog:
    """Immutable ordered catalog; canonical intents never enter public rows."""

    mandate_id: str
    month: int
    digest: str
    affordances: tuple[DushiAffordance, ...]
    protected_identifiers: tuple[str, ...] = field(repr=False)

    def public_rows(self) -> list[dict[str, str]]:
        return [dict(item.public_record()) for item in self.affordances]

    def resolve(self, intent_id: str) -> DushiAffordance | None:
        return next(
            (item for item in self.affordances if item.intent_id == intent_id),
            None,
        )


@dataclass(frozen=True, slots=True)
class DushiIntentSelection:
    intent_id: str
    public_reason: str


@dataclass(frozen=True, slots=True)
class DushiPlan:
    intents: tuple[DushiIntentSelection, ...]
    report_focus: str
    public_report: str


@dataclass(frozen=True, slots=True)
class DushiPlanningResult:
    """Normalized provider result containing no raw response or mutable world."""

    accepted: bool
    plan: DushiPlan
    fallback: bool
    fallback_reason: str | None
    error_code: str | None
    provider: str
    model: str
    logical_call_made: bool


@dataclass(frozen=True, slots=True)
class DushiApplicationResult:
    """Atomic deterministic application result for one monthly plan."""

    applied: bool
    world_changed: bool
    fallback: bool
    fallback_reason: str | None
    error_code: str | None
    selected_intent_ids: tuple[str, ...]
    receipts: tuple[dict[str, Any], ...]
    report_focus: str
    public_report: str


def _canonical_json(value: Any) -> str:
    try:
        return json.dumps(
            value,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        )
    except (TypeError, ValueError) as exc:
        raise DushiDecisionError("invalid_json_value", "value is not canonical JSON") from exc


def _public_text(
    value: object,
    *,
    label: str,
    minimum: int,
    maximum: int,
    one_line: bool = True,
) -> str:
    if type(value) is not str:
        raise DushiDecisionError("invalid_public_text", f"{label} must be a string")
    try:
        normalized = normalize_deliberation_text(value)
    except DeliberationTextSafetyError as exc:
        raise DushiDecisionError("unsafe_public_text", f"{label} is unsafe") from exc
    if value != value.strip() or normalized != normalized.strip():
        raise DushiDecisionError("invalid_public_text", f"{label} must be trimmed")
    if not minimum <= len(normalized) <= maximum:
        raise DushiDecisionError("invalid_public_text", f"{label} length is invalid")
    if one_line and (
        len(normalized.splitlines()) != 1
        or any(marker in normalized for marker in ("\r", "\n", "\u2028", "\u2029"))
    ):
        raise DushiDecisionError("invalid_public_text", f"{label} must be one paragraph")
    if contains_endpoint_or_secret_shape(normalized):
        raise DushiDecisionError("unsafe_public_text", f"{label} contains unsafe metadata")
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
        sanitize_deliberation_metadata(provider, default="unknown", max_chars=128),
        sanitize_deliberation_metadata(model, default="", max_chars=256),
    )


def _temperature(value: float) -> float:
    parsed = float(value)
    if not isfinite(parsed):
        raise DushiDecisionError("invalid_temperature", "temperature must be finite")
    return max(0.0, min(parsed, 0.2))


def _max_tokens(value: int) -> int:
    if type(value) is not int or value < 1:
        raise DushiDecisionError("invalid_max_tokens", "max_tokens must be positive")
    return min(value, MAX_DUSHI_OUTPUT_TOKENS)


def _intent_record(intent: PowerIntent) -> dict[str, Any]:
    if type(intent) is not PowerIntent:
        raise DushiDecisionError("invalid_affordance", "intent must be a PowerIntent")
    record = power_intent_to_dict(intent)
    _canonical_json(record)
    return record


def _protected_identifiers(catalog: DushiAffordanceCatalog) -> tuple[str, ...]:
    return catalog.protected_identifiers


def _world_protected_identifiers(
    world: Mapping[str, Any],
    *,
    mandate_id: str,
    holder_id: str,
) -> tuple[str, ...]:
    """Collect the complete trusted ID boundary without exposing it publicly."""

    values: set[str] = {mandate_id, holder_id}
    for collection_name in (
        "armies",
        "regions",
        "powers",
        "characters",
        "officials",
        "provinces",
    ):
        collection = world.get(collection_name)
        if isinstance(collection, Mapping):
            values.update(
                key.strip()
                for key in collection
                if isinstance(key, str) and key.strip()
            )

    delegation = world.get("delegated_command")
    if isinstance(delegation, Mapping):
        for collection_name in (
            "mandates",
            "command_assignments",
            "operational_orders",
        ):
            collection = delegation.get(collection_name)
            if not isinstance(collection, Mapping):
                continue
            values.update(
                key.strip()
                for key in collection
                if isinstance(key, str) and key.strip()
            )
            for row in collection.values():
                if not isinstance(row, Mapping):
                    continue
                for field_name in (
                    "mandate_id",
                    "holder_id",
                    "office_id",
                    "formation_id",
                    "order_id",
                ):
                    value = row.get(field_name)
                    if isinstance(value, str) and value.strip():
                        values.add(value.strip())
                for field_name in (
                    "allowed_regions",
                    "cooperating_friendly_formation_ids",
                ):
                    sequence = row.get(field_name)
                    if isinstance(sequence, Sequence) and not isinstance(
                        sequence, (str, bytes)
                    ):
                        values.update(
                            value.strip()
                            for value in sequence
                            if isinstance(value, str) and value.strip()
                        )

    ordered = tuple(sorted(values))
    if len(ordered) > MAX_DUSHI_PROTECTED_IDENTIFIERS:
        raise DushiDecisionError(
            "identifier_boundary_too_large",
            "trusted identifier boundary exceeds the configured limit",
        )
    return ordered


def _assert_no_canonical_identifiers(
    value: Any,
    *,
    protected: Sequence[str],
    code: str,
) -> None:
    encoded = _canonical_json(value)
    folded = encoded.casefold()
    if any(identifier.casefold() in folded for identifier in protected):
        raise DushiDecisionError(code, "canonical identifier crossed the provider boundary")


def build_dushi_affordance_catalog(
    world: Mapping[str, Any],
    *,
    mandate_id: str,
    holder_id: str,
    candidates: Iterable[BackendDushiAffordance | PowerIntent],
) -> DushiAffordanceCatalog:
    """Filter trusted candidates and assign deterministic opaque IDs.

    Invalid candidates are omitted rather than disclosed to the provider.  The
    function is read-only with respect to ``world`` and returns at most 32
    deterministic rows.
    """

    if not isinstance(mandate_id, str) or not mandate_id.strip():
        raise DushiDecisionError("invalid_mandate_id", "mandate_id is required")
    if not isinstance(holder_id, str) or not holder_id.strip():
        raise DushiDecisionError("invalid_holder_id", "holder_id is required")
    if isinstance(candidates, (str, bytes, Mapping)):
        raise DushiDecisionError("invalid_affordances", "candidates must be an iterable")

    before = deepcopy(dict(world))
    accepted: list[tuple[str, BackendDushiAffordance]] = []
    seen: set[str] = set()
    for raw in candidates:
        spec = raw if isinstance(raw, BackendDushiAffordance) else BackendDushiAffordance(raw)
        record = _intent_record(spec.intent)
        canonical = _canonical_json(record)
        if canonical in seen:
            continue
        validation = validate_delegated_power_intent(
            world,
            mandate_id=mandate_id,
            holder_id=holder_id,
            intent=spec.intent,
        )
        if validation.ok:
            seen.add(canonical)
            accepted.append((canonical, spec))
    if dict(world) != before:
        if isinstance(world, MutableMapping):
            world.clear()
            world.update(before)
        raise DushiDecisionError("affordance_probe_mutation", "affordance validation mutated world")

    accepted.sort(key=lambda item: item[0])
    accepted = accepted[:MAX_DUSHI_AFFORDANCES]
    formations = sorted({spec.intent.army_id for _, spec in accepted})
    formation_alias = {
        formation_id: f"FORMATION_{index:02d}"
        for index, formation_id in enumerate(formations, start=1)
    }
    affordances: list[DushiAffordance] = []
    internal_rows: list[dict[str, Any]] = []
    month = int(world.get("month", 0) or 0)
    protected = _world_protected_identifiers(
        world,
        mandate_id=mandate_id,
        holder_id=holder_id,
    )
    for canonical, spec in accepted:
        action_kind = spec.intent.kind
        category = INTENT_CATEGORY.get(action_kind)
        if category is None:
            continue
        label = _public_text(
            spec.public_label or _ACTION_LABELS[action_kind],
            label="affordance label",
            minimum=2,
            maximum=80,
        )
        summary = _public_text(
            spec.public_summary or _ACTION_SUMMARIES[action_kind],
            label="affordance summary",
            minimum=6,
            maximum=180,
        )
        _assert_no_canonical_identifiers(
            {"label": label, "summary": summary},
            protected=protected,
            code="affordance_identifier_leak",
        )
        token_source = _canonical_json(
            {
                "mandate": mandate_id,
                "month": month,
                "intent": json.loads(canonical),
                "label": label,
                "summary": summary,
            }
        )
        intent_id = "affordance:" + sha256(token_source.encode("utf-8")).hexdigest()[:24]
        item = DushiAffordance(
            intent_id=intent_id,
            category=category,
            formation_alias=formation_alias[spec.intent.army_id],
            action_kind=action_kind,
            public_label=label,
            public_summary=summary,
            intent=spec.intent,
        )
        affordances.append(item)
        internal_rows.append(
            {
                "intent_id": intent_id,
                "intent": json.loads(canonical),
                "category": category,
                "formation_alias": item.formation_alias,
                "label": label,
                "summary": summary,
            }
        )
    digest = sha256(_canonical_json(internal_rows).encode("utf-8")).hexdigest()
    return DushiAffordanceCatalog(
        mandate_id=mandate_id,
        month=month,
        digest=digest,
        affordances=tuple(affordances),
        protected_identifiers=protected,
    )


def _context_payload(
    context: Mapping[str, Any],
    catalog: DushiAffordanceCatalog,
) -> dict[str, Any]:
    if not isinstance(context, Mapping) or any(type(key) is not str for key in context):
        raise DushiDecisionError("invalid_context", "context must be an object")
    encoded = _canonical_json(dict(context))
    if len(encoded) > MAX_DUSHI_CONTEXT_CHARS:
        raise DushiDecisionError("context_too_large", "Dushi context exceeds the bound")
    if contains_endpoint_or_secret_shape(encoded):
        raise DushiDecisionError(
            "unsafe_context",
            "Dushi context contains unsafe metadata",
        )
    _assert_no_canonical_identifiers(
        dict(context),
        protected=_protected_identifiers(catalog),
        code="context_identifier_leak",
    )
    return json.loads(encoded)


def build_dushi_plan_messages(
    context: Mapping[str, Any],
    catalog: DushiAffordanceCatalog,
) -> list[LLMMessage]:
    """Build deterministic messages containing public affordances only."""

    payload = {
        "prompt_version": DUSHI_PLAN_PROMPT_VERSION,
        "response_schema": DUSHI_PLAN_JSON_SCHEMA,
        "context": _context_payload(context, catalog),
        "legal_affordances": catalog.public_rows(),
    }
    system = (
        "You are a bounded military office decision adapter. Choose zero to two "
        "intent_id values only from legal_affordances. Never invent an identifier, "
        "target, authority, world effect, or hidden fact. Return exactly one JSON "
        "object matching response_schema and no markdown or reasoning transcript."
    )
    user = "Choose the safest compatible monthly plan.\n" + _canonical_json(payload)
    return [LLMMessage(role="system", content=system), LLMMessage(role="user", content=user)]


def _parse_plan(value: object, catalog: DushiAffordanceCatalog) -> DushiPlan:
    if type(value) is not dict or any(type(key) is not str for key in value):
        raise DushiDecisionError("invalid_semantic_response", "plan must be an object")
    if set(value) != {"intents", "report_focus", "public_report"}:
        raise DushiDecisionError("invalid_semantic_response", "plan fields differ")
    raw_intents = value.get("intents")
    if type(raw_intents) is not list or len(raw_intents) > 2:
        raise DushiDecisionError("invalid_semantic_response", "intent count is invalid")
    selected: list[DushiIntentSelection] = []
    selected_ids: set[str] = set()
    categories: dict[str, set[str]] = {}
    for raw in raw_intents:
        if type(raw) is not dict or set(raw) != {"intent_id", "public_reason"}:
            raise DushiDecisionError("invalid_semantic_response", "intent fields differ")
        intent_id = raw.get("intent_id")
        if type(intent_id) is not str or intent_id in selected_ids:
            raise DushiDecisionError("invalid_semantic_response", "intent id is invalid")
        affordance = catalog.resolve(intent_id)
        if affordance is None:
            raise DushiDecisionError("invalid_affordance_id", "intent id is not registered")
        reason = _public_text(
            raw.get("public_reason"),
            label="public_reason",
            minimum=12,
            maximum=180,
        )
        formation_categories = categories.setdefault(affordance.intent.army_id, set())
        if affordance.category == "hold" and formation_categories:
            raise DushiDecisionError("incompatible_intents", "hold conflicts with another intent")
        if "hold" in formation_categories:
            raise DushiDecisionError("incompatible_intents", "intent conflicts with hold")
        if affordance.category in formation_categories:
            raise DushiDecisionError("incompatible_intents", "intent category budget exceeded")
        formation_categories.add(affordance.category)
        selected_ids.add(intent_id)
        selected.append(DushiIntentSelection(intent_id=intent_id, public_reason=reason))
    focus = value.get("report_focus")
    if type(focus) is not str or focus not in DUSHI_PLAN_REPORT_FOCUS:
        raise DushiDecisionError("invalid_semantic_response", "report focus is invalid")
    report = _public_text(
        value.get("public_report"),
        label="public_report",
        minimum=30,
        maximum=320,
    )
    return DushiPlan(intents=tuple(selected), report_focus=focus, public_report=report)


def fallback_dushi_plan(*, technical: bool) -> DushiPlan:
    return DushiPlan(
        intents=(),
        report_focus="force_preservation",
        public_report=_PROVIDER_REPORT if technical else _FALLBACK_REPORT,
    )


def _planning_fallback(
    client: LLMClient | None,
    *,
    technical: bool,
    reason: str,
    error_code: str,
    logical_call_made: bool,
) -> DushiPlanningResult:
    provider, model = _client_metadata(client) if client is not None else ("unknown", "")
    return DushiPlanningResult(
        accepted=False,
        plan=fallback_dushi_plan(technical=technical),
        fallback=True,
        fallback_reason=reason,
        error_code=error_code,
        provider=provider,
        model=model,
        logical_call_made=logical_call_made,
    )


def run_dushi_planning(
    *,
    client: LLMClient,
    context: Mapping[str, Any],
    catalog: DushiAffordanceCatalog,
    temperature: float = 0.2,
    max_tokens: int = MAX_DUSHI_OUTPUT_TOKENS,
) -> DushiPlanningResult:
    """Make exactly one logical planning call and normalize it safely."""

    try:
        messages = build_dushi_plan_messages(context, catalog)
        bounded_temperature = _temperature(temperature)
        bounded_tokens = _max_tokens(max_tokens)
    except DushiDecisionError as exc:
        return _planning_fallback(
            client,
            technical=False,
            reason=exc.code,
            error_code=exc.code,
            logical_call_made=False,
        )
    try:
        data, response = client.generate_json(
            messages,
            schema=deepcopy(DUSHI_PLAN_JSON_SCHEMA),
            temperature=bounded_temperature,
            max_tokens=bounded_tokens,
        )
    except Exception:
        return _planning_fallback(
            client,
            technical=True,
            reason="provider_exception",
            error_code="llm_provider_error",
            logical_call_made=True,
        )
    response_error = getattr(response, "error", None)
    if isinstance(response_error, str) and response_error and response_error != _INVALID_JSON_AFTER_RETRY:
        return _planning_fallback(
            client,
            technical=True,
            reason="provider_error",
            error_code="llm_provider_error",
            logical_call_made=True,
        )
    if data is None:
        return _planning_fallback(
            client,
            technical=False,
            reason="malformed_json",
            error_code="invalid_semantic_response",
            logical_call_made=True,
        )
    try:
        plan = _parse_plan(data, catalog)
        _assert_no_canonical_identifiers(
            {
                "public_reasons": [row.public_reason for row in plan.intents],
                "public_report": plan.public_report,
            },
            protected=_protected_identifiers(catalog),
            code="response_identifier_leak",
        )
    except DushiDecisionError as exc:
        return _planning_fallback(
            client,
            technical=False,
            reason=exc.code,
            error_code=exc.code,
            logical_call_made=True,
        )
    provider, model = _client_metadata(client)
    return DushiPlanningResult(
        accepted=True,
        plan=plan,
        fallback=False,
        fallback_reason=None,
        error_code=None,
        provider=provider,
        model=model,
        logical_call_made=True,
    )


def run_dushi_planning_with_runtime(
    runtime: Any,
    *,
    context: Mapping[str, Any],
    catalog: DushiAffordanceCatalog,
    temperature: float = 0.2,
    max_tokens: int = MAX_DUSHI_OUTPUT_TOKENS,
) -> DushiPlanningResult:
    """Borrow ``PlayerLLMRuntimeSession.client`` without owning its lifecycle."""

    from ming_world_engine.player.llm_runtime import PlayerLLMRuntimeSession

    if type(runtime) is not PlayerLLMRuntimeSession:
        raise TypeError("runtime must be a PlayerLLMRuntimeSession")
    client = runtime.client
    if (
        runtime.provider != "openai_compatible"
        or not runtime.connected
        or client is None
    ):
        return _planning_fallback(
            None,
            technical=True,
            reason="client_unavailable",
            error_code="delegation_llm_unavailable",
            logical_call_made=False,
        )
    return run_dushi_planning(
        client=client,
        context=context,
        catalog=catalog,
        temperature=temperature,
        max_tokens=max_tokens,
    )


def apply_dushi_plan(
    world: MutableMapping[str, Any],
    *,
    mandate_id: str,
    holder_id: str,
    catalog: DushiAffordanceCatalog,
    planning: DushiPlanningResult,
    command_prefix: str,
) -> DushiApplicationResult:
    """Apply every selected backend intent on one candidate, or hold atomically."""

    if not isinstance(command_prefix, str) or not command_prefix.strip() or len(command_prefix) > 96:
        raise DushiDecisionError("invalid_command_prefix", "command_prefix is invalid")
    plan = planning.plan
    if not plan.intents:
        return DushiApplicationResult(
            applied=True,
            world_changed=False,
            fallback=planning.fallback,
            fallback_reason=planning.fallback_reason,
            error_code=planning.error_code,
            selected_intent_ids=(),
            receipts=(),
            report_focus=plan.report_focus,
            public_report=plan.public_report,
        )

    candidate = deepcopy(dict(world))
    receipts: list[dict[str, Any]] = []
    selected_ids: list[str] = []
    for index, selection in enumerate(plan.intents, start=1):
        affordance = catalog.resolve(selection.intent_id)
        if affordance is None:
            return DushiApplicationResult(
                applied=True,
                world_changed=False,
                fallback=True,
                fallback_reason="stale_affordance_catalog",
                error_code="invalid_affordance_id",
                selected_intent_ids=(),
                receipts=(),
                report_focus="force_preservation",
                public_report=_FALLBACK_REPORT,
            )
        command_hash = sha256(selection.intent_id.encode("utf-8")).hexdigest()[:16]
        result = execute_delegated_power_intent(
            candidate,
            command_id=f"{command_prefix}:{index}:{command_hash}",
            mandate_id=mandate_id,
            holder_id=holder_id,
            intent=affordance.intent,
        )
        if not result.accepted:
            return DushiApplicationResult(
                applied=True,
                world_changed=False,
                fallback=True,
                fallback_reason=result.error_code or "deterministic_apply_error",
                error_code=result.error_code or "deterministic_apply_error",
                selected_intent_ids=(),
                receipts=(),
                report_focus="force_preservation",
                public_report=_FALLBACK_REPORT,
            )
        selected_ids.append(selection.intent_id)
        if result.receipt is not None:
            receipts.append(deepcopy(result.receipt))

    world.clear()
    world.update(candidate)
    return DushiApplicationResult(
        applied=True,
        world_changed=True,
        fallback=False,
        fallback_reason=None,
        error_code=None,
        selected_intent_ids=tuple(selected_ids),
        receipts=tuple(receipts),
        report_focus=plan.report_focus,
        public_report=plan.public_report,
    )


__all__ = [
    "BackendDushiAffordance",
    "DUSHI_PLAN_JSON_SCHEMA",
    "DUSHI_PLAN_PROMPT_VERSION",
    "DUSHI_PLAN_REPORT_FOCUS",
    "DushiAffordance",
    "DushiAffordanceCatalog",
    "DushiApplicationResult",
    "DushiDecisionError",
    "DushiIntentSelection",
    "DushiPlan",
    "DushiPlanningResult",
    "MAX_DUSHI_AFFORDANCES",
    "MAX_DUSHI_CONTEXT_CHARS",
    "apply_dushi_plan",
    "build_dushi_affordance_catalog",
    "build_dushi_plan_messages",
    "fallback_dushi_plan",
    "run_dushi_planning",
    "run_dushi_planning_with_runtime",
]
