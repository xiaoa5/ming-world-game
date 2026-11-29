"""LLM 督师 runner: answer campaign/court pending_decision nodes via an LLM.

This is the concrete ``llm_dushi`` implementation that ``choose_campaign_decision``
(the deterministic C3 seam in ``tactical/campaign.py``) always anticipated as a
future provider. It lives here, not in ``tactical/``, so the tactical layer
never imports LLM machinery — the orchestration direction is agents -> tactical,
never the reverse.

``drive_campaign_with_llm`` is the safe entry point for callers (Observer Mode,
app_debug): bounded loop, and on any LLM failure (network error, invalid JSON,
option id that doesn't exist) it falls back to that node's *own* historical
option via ``choose_campaign_decision(..., provider="default_history")`` — so a
flaky/small local model can never leave ``active_campaign`` stuck.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import json
from typing import Any

from ming_world_engine.agents.campaign_dushi_prompts import (
    CAMPAIGN_DECISION_JSON_SCHEMA,
    build_campaign_dushi_system_prompt,
    build_campaign_dushi_user_prompt,
)
from ming_world_engine.llm.provider import LLMClient, LLMMessage
from ming_world_engine.tactical import campaign_step, campaign_view, choose_campaign_decision
from ming_world_engine.tactical.campaign import CAMPAIGN_DECISION_META_KEY

DEFAULT_MAX_CAMPAIGN_STEPS = 8
DEFAULT_REQUESTED_CAMPAIGN_PROVIDER = "llm_dushi"
DETERMINISTIC_CAMPAIGN_PROVIDERS = frozenset({"auto", "default_history", "mock"})
MAX_DIAGNOSTIC_TEXT_LENGTH = 320


@dataclass(frozen=True)
class CampaignDecisionResponse:
    choice: str | None
    reasoning: str
    raw_text: str
    provider: str
    model: str
    error: str | None = None
    error_code: str | None = None


def _diagnostic_text(value: Any) -> str:
    """Return a bounded one-line diagnostic without persisting it to world."""

    clean = " ".join(str(value or "").split())
    if len(clean) <= MAX_DIAGNOSTIC_TEXT_LENGTH:
        return clean
    return clean[: MAX_DIAGNOSTIC_TEXT_LENGTH - 1] + "…"


def _option_id_lookup(view: Mapping[str, Any]) -> dict[str, str]:
    """Map both option id and label (as the LLM might echo either) -> id."""

    pending = view.get("pending_decision") if isinstance(view, Mapping) else None
    options = pending.get("options") if isinstance(pending, Mapping) else None
    lookup: dict[str, str] = {}
    for option in options or ():
        if not isinstance(option, Mapping):
            continue
        option_id = str(option.get("id", "")).strip()
        if not option_id:
            continue
        lookup[option_id] = option_id
        label = str(option.get("label", "")).strip()
        if label:
            lookup[label] = option_id
    return lookup


def ask_llm_campaign_decision(
    client: LLMClient,
    view: Mapping[str, Any],
    *,
    context: Mapping[str, Any] | None = None,
    temperature: float = 0.3,
    max_tokens: int = 300,
) -> CampaignDecisionResponse:
    """Ask the LLM to pick one option id for ``view``'s pending decision.

    Never mutates ``world``; the caller applies the result via ``campaign_step``.
    """

    provider_name = getattr(client, "provider_name", "unknown")
    model = getattr(client, "model", "")
    option_lookup = _option_id_lookup(view)
    if not option_lookup:
        return CampaignDecisionResponse(
            choice=None,
            reasoning="",
            raw_text="",
            provider=provider_name,
            model=model,
            error="no pending decision options to choose from",
            error_code="no_options",
        )

    messages = [
        LLMMessage(role="system", content=build_campaign_dushi_system_prompt()),
        LLMMessage(role="user", content=build_campaign_dushi_user_prompt(view, context=context)),
    ]
    data, response = client.generate_json(
        messages,
        schema=CAMPAIGN_DECISION_JSON_SCHEMA,
        temperature=temperature,
        max_tokens=max_tokens,
    )
    if response.error:
        return CampaignDecisionResponse(
            choice=None,
            reasoning="",
            raw_text=response.text,
            provider=response.provider,
            model=response.model,
            error=response.error,
            error_code="provider_error",
        )
    if data is None:
        return CampaignDecisionResponse(
            choice=None,
            reasoning="",
            raw_text=response.text,
            provider=response.provider,
            model=response.model,
            error="LLM returned invalid decision JSON",
            error_code="invalid_json",
        )

    raw_choice = str(data.get("choice", "")).strip()
    reasoning = str(data.get("reasoning", "")).strip()
    raw_text = response.text or json.dumps(data, ensure_ascii=False)
    resolved = option_lookup.get(raw_choice)
    if resolved is None:
        return CampaignDecisionResponse(
            choice=None,
            reasoning=reasoning,
            raw_text=raw_text,
            provider=response.provider,
            model=response.model,
            error=f"LLM chose an option not in the current list: {raw_choice!r}",
            error_code="invalid_choice",
        )
    return CampaignDecisionResponse(
        choice=resolved,
        reasoning=reasoning,
        raw_text=raw_text,
        provider=response.provider,
        model=response.model,
    )


def drive_campaign_one_step(
    world: dict,
    client: LLMClient | None,
    *,
    requested_provider: str = DEFAULT_REQUESTED_CAMPAIGN_PROVIDER,
    context: Mapping[str, Any] | None = None,
    temperature: float = 0.3,
    max_tokens: int = 300,
) -> dict[str, Any]:
    """Safely resolve exactly one pending campaign decision.

    Provider failures never pass unvalidated text to ``campaign_step``. They
    select the current node's deterministic historical option instead. The
    raw/model diagnostics returned here are intentionally bounded and are not
    written into ``world``; the tactical layer persists only compact decision
    provenance supplied through ``CAMPAIGN_DECISION_META_KEY``.
    """

    view = campaign_view(world)
    campaign_id = str(view.get("campaign_id", ""))
    pending = view.get("pending_decision") if isinstance(view, Mapping) else None
    day = int(pending.get("day", view.get("day", 0)) or 0) if isinstance(pending, Mapping) else 0
    clean_requested_provider = str(requested_provider or DEFAULT_REQUESTED_CAMPAIGN_PROVIDER).strip()
    fallback_decision = choose_campaign_decision(view, provider="default_history")

    if not isinstance(world.get("active_campaign"), dict):
        result = campaign_step(world, None)
        return {
            "campaign_id": campaign_id,
            "day": day,
            "requested_provider": clean_requested_provider,
            "response_provider": "",
            "accepted_provider": "",
            "raw_response_summary": "",
            "accepted_choice": "",
            "choice": "",
            "reasoning": "",
            "llm_error": None,
            "fallback_to_default_history": False,
            "fallback_reason": None,
            "campaign_step_result": result,
            "status": result.get("status"),
        }

    response_provider = ""
    raw_response_summary = ""
    reasoning = ""
    llm_error: str | None = None
    fallback = False
    fallback_reason: str | None = None
    applied_provider = clean_requested_provider
    decision: Mapping[str, Any] | None = None

    if clean_requested_provider in DETERMINISTIC_CAMPAIGN_PROVIDERS:
        decision = fallback_decision
        applied_provider = "default_history"
    elif client is None:
        decision = fallback_decision
        applied_provider = "default_history"
        fallback = True
        fallback_reason = "missing_client"
        llm_error = "campaign provider client is unavailable"
    else:
        try:
            response = ask_llm_campaign_decision(
                client,
                view,
                context=context,
                temperature=temperature,
                max_tokens=max_tokens,
            )
        except Exception as exc:  # Provider boundary: deterministic fallback must still advance.
            decision = fallback_decision
            applied_provider = "default_history"
            fallback = True
            fallback_reason = "provider_exception"
            llm_error = _diagnostic_text(exc)
        else:
            response_provider = str(response.provider or "")
            raw_response_summary = _diagnostic_text(response.raw_text)
            reasoning = response.reasoning
            if response.choice is not None:
                decision = {"choice": response.choice}
                applied_provider = response_provider or clean_requested_provider
            else:
                decision = fallback_decision
                applied_provider = "default_history"
                fallback = True
                fallback_reason = response.error_code or "invalid_response"
                llm_error = _diagnostic_text(response.error)

    if not isinstance(decision, Mapping) or not str(decision.get("choice", "")).strip():
        result = {
            "status": "error",
            "resolved": False,
            "error": "no deterministic campaign fallback is available for the current node",
        }
        accepted_choice = ""
        fallback = True
        fallback_reason = fallback_reason or "no_fallback_option"
    else:
        accepted_choice = str(decision.get("choice", ""))
        validated_decision = {
            "choice": accepted_choice,
            CAMPAIGN_DECISION_META_KEY: {
                "requested_provider": clean_requested_provider,
                "provider": applied_provider,
                "fallback": fallback,
                "fallback_reason": fallback_reason,
            },
        }
        result = campaign_step(world, validated_decision)

    return {
        "campaign_id": campaign_id,
        "day": day,
        "requested_provider": clean_requested_provider,
        "response_provider": response_provider,
        "accepted_provider": applied_provider,
        "raw_response_summary": raw_response_summary,
        "accepted_choice": accepted_choice,
        # Compatibility aliases used by existing observer/debug presentation.
        "choice": accepted_choice,
        "reasoning": reasoning,
        "llm_error": llm_error,
        "fallback_to_default_history": fallback,
        "fallback_reason": fallback_reason,
        "campaign_step_result": result,
        "status": result.get("status"),
    }


def drive_campaign_with_llm(
    world: dict,
    client: LLMClient | None,
    *,
    max_steps: int = DEFAULT_MAX_CAMPAIGN_STEPS,
    requested_provider: str = DEFAULT_REQUESTED_CAMPAIGN_PROVIDER,
    context: Mapping[str, Any] | None = None,
    temperature: float = 0.3,
    max_tokens: int = 300,
) -> list[dict]:
    """Drive an in-progress ``active_campaign`` to completion.

    Every iteration delegates to ``drive_campaign_one_step`` so automatic and
    manual callers share the same validation and fallback semantics. Returns a
    per-step diagnostic log.
    """

    log: list[dict] = []
    for _ in range(max_steps):
        if not isinstance(world.get("active_campaign"), dict):
            break
        diagnostic = drive_campaign_one_step(
            world,
            client,
            requested_provider=requested_provider,
            context=context,
            temperature=temperature,
            max_tokens=max_tokens,
        )
        log.append(diagnostic)
        result = diagnostic["campaign_step_result"]
        if result.get("status") == "error":
            # The deterministic fallback is always valid for the current node,
            # so this should not happen; stop rather than loop on a stuck error.
            break
    return log


__all__ = [
    "DEFAULT_MAX_CAMPAIGN_STEPS",
    "DEFAULT_REQUESTED_CAMPAIGN_PROVIDER",
    "CampaignDecisionResponse",
    "ask_llm_campaign_decision",
    "drive_campaign_one_step",
    "drive_campaign_with_llm",
]
