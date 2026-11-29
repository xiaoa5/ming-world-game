"""Run central coordinator blind ticket drafting through the LLM harness."""

from __future__ import annotations

from dataclasses import dataclass
import json
from typing import Any

from ming_world_engine.agents.blind_alias import alias_army, alias_region
from ming_world_engine.agents.blind_ticketing import (
    BlindProposal,
    BlindProposalAction,
    BlindTicketDraft,
    blind_ticket_to_dict,
    deanonymize_blind_ticket,
    parse_blind_ticket_json,
)
from ming_world_engine.agents.grand_secretary_blind_prompts import (
    BLIND_TICKET_JSON_SCHEMA,
    build_grand_secretary_blind_system_prompt,
    build_grand_secretary_blind_user_prompt,
)
from ming_world_engine.agents.ticketing import TicketDraft
from ming_world_engine.llm.provider import LLMClient, LLMMessage

_REGION_ACTION_KINDS = {
    "relief",
    "suppress_rebels",
    "pacify",
    "raise_tax",
    "frontier_pay",
    "audit",
    "fiscal_reform",
    "blockade",
    "cut_transport",
    "recruit",
    "land_survey",
    "audit_exemption",
}
_ARMY_ACTION_KINDS = {"train", "equip", "resupply"}


@dataclass(frozen=True)
class GrandSecretaryBlindTicketResponse:
    question: str
    blind_ticket: BlindTicketDraft | None
    ticket: TicketDraft | None
    raw_text: str
    provider: str
    model: str
    error: str | None = None


def _first_alias(mapping: dict, key: str) -> str:
    values = mapping.get(key, {})
    if not isinstance(values, dict) or not values:
        raise ValueError(f"alias map missing {key}")
    return sorted(str(alias) for alias in values)[0]


def _mock_blind_ticket(alias_map: dict) -> BlindTicketDraft:
    try:
        interior = alias_region(alias_map, "陕西")
    except ValueError:
        interior = _first_alias(alias_map, "alias_to_region")
    try:
        frontier = alias_region(alias_map, "辽东/关宁")
    except ValueError:
        frontier = _first_alias(alias_map, "alias_to_region")
    try:
        frontier_army = alias_army(alias_map, "guanning_army")
    except ValueError:
        frontier_army = _first_alias(alias_map, "alias_to_army")

    return BlindTicketDraft(
        title="monthly decision package: stabilize interior and frontier",
        strategic_summary="Central resources can address one interior pressure and one frontier pressure.",
        priorities=["reduce interior misery", "stabilize frontier pay", "avoid duplicate pending actions"],
        proposals=[
            BlindProposal(
                title="interior relief and frontier pay",
                rationale="One interior region has elevated misery while one frontier zone has pay pressure.",
                actions=[
                    BlindProposalAction(kind="relief", region=interior, amount=50),
                    BlindProposalAction(kind="frontier_pay", region=frontier, amount=80),
                ],
                expected_benefit="Reduce unrest pressure and support frontier forces.",
                known_risk="Consumes central reserves this month.",
                confidence="medium",
            ),
            BlindProposal(
                title="frontier readiness package",
                rationale="Improve the main frontier force without changing the battle system.",
                actions=[
                    BlindProposalAction(kind="resupply", army=frontier_army, amount=60),
                    BlindProposalAction(kind="train", army=frontier_army, amount=40),
                ],
                expected_benefit="Improve force readiness through existing deterministic actions.",
                known_risk="Costs resources and may compete with civil relief.",
                confidence="medium",
            ),
        ],
        recommended_index=0,
        approval_note="Recommend proposal 1.",
        known_tradeoffs="Proposal 1 spreads resources across civil and frontier pressures.",
        confidence="medium",
    )


def _response_error(
    *,
    question: str,
    provider: str,
    model: str,
    raw_text: str = "",
    error: str,
) -> GrandSecretaryBlindTicketResponse:
    return GrandSecretaryBlindTicketResponse(
        question=question,
        blind_ticket=None,
        ticket=None,
        raw_text=raw_text,
        provider=provider,
        model=model,
        error=error,
    )


def _blind_action_title(raw: Any) -> str:
    if not isinstance(raw, dict):
        return "action"
    kind = str(raw.get("kind", "action")).strip() or "action"
    target = (
        raw.get("region")
        or raw.get("army")
        or raw.get("actor_army")
        or raw.get("target_army")
        or ""
    )
    amount = raw.get("amount")
    parts = [kind]
    if target:
        parts.append(str(target))
    if isinstance(amount, int) and amount > 0:
        parts.append(str(amount))
    return " ".join(parts)


def _repair_remote_blind_ticket_json(data: dict[str, Any]) -> dict[str, Any]:
    """Fill non-executable display fields omitted by remote models.

    The repair deliberately leaves action semantics untouched. Missing action
    kind, aliases, or amount still fail strict blind parsing and validation.
    """

    repaired = dict(data)
    raw_proposals = repaired.get("proposals")
    if not isinstance(raw_proposals, list):
        return repaired

    if not str(repaired.get("title", "")).strip():
        repaired["title"] = "abstract monthly decision package"
    if not str(repaired.get("strategic_summary", "")).strip():
        repaired["strategic_summary"] = "Drafted from the current blind decision context."
    if not isinstance(repaired.get("priorities"), list):
        repaired["priorities"] = ["stabilize the highest current pressure"]
    if "recommended_index" not in repaired:
        repaired["recommended_index"] = 0
    if not str(repaired.get("approval_note", "")).strip():
        repaired["approval_note"] = "Recommend the indexed proposal for review."
    if not str(repaired.get("known_tradeoffs", "")).strip():
        repaired["known_tradeoffs"] = "All actions still require deterministic validation."
    if not str(repaired.get("confidence", "")).strip():
        repaired["confidence"] = "medium"

    proposals: list[Any] = []
    for index, raw in enumerate(raw_proposals, start=1):
        if not isinstance(raw, dict):
            proposals.append(raw)
            continue
        proposal = dict(raw)
        actions = proposal.get("actions")
        action_title = (
            ", ".join(_blind_action_title(item) for item in actions[:2])
            if isinstance(actions, list)
            else "action"
        )
        if not str(proposal.get("title", "")).strip():
            proposal["title"] = f"proposal {index}: {action_title}"
        if not str(proposal.get("rationale", "")).strip():
            proposal["rationale"] = str(repaired["strategic_summary"])
        if not str(proposal.get("expected_benefit", "")).strip():
            proposal["expected_benefit"] = "Reduce the selected pressure through validator-checked actions."
        if not str(proposal.get("known_risk", "")).strip():
            proposal["known_risk"] = str(repaired["known_tradeoffs"])
        if not str(proposal.get("confidence", "")).strip():
            proposal["confidence"] = "medium"
        proposals.append(proposal)
    repaired["proposals"] = proposals
    return repaired


def _affordance_indexes(blind_context_packet: dict[str, Any]) -> dict[str, Any]:
    snapshot = blind_context_packet.get("current_snapshot", {})
    if not isinstance(snapshot, dict):
        return {}
    affordances = snapshot.get("affordances", {})
    if not isinstance(affordances, dict):
        return {}
    admin = affordances.get("administrative_affordances", {})
    military = affordances.get("military_affordances", {})
    if not isinstance(admin, dict) or not isinstance(military, dict):
        return {}

    admin_actions: dict[str, set[str]] = {}
    for row in admin.get("allowed_regions", []):
        if not isinstance(row, dict) or not row.get("region_alias"):
            continue
        admin_actions[str(row["region_alias"])] = {
            str(action) for action in row.get("allowed_actions", []) if str(action)
        }

    army_actions: dict[str, set[str]] = {}
    march_targets: dict[str, set[str]] = {}
    attack_targets: dict[str, set[str]] = {}
    for row in military.get("commandable_armies", []):
        if not isinstance(row, dict) or not row.get("army_alias"):
            continue
        army_alias = str(row["army_alias"])
        army_actions[army_alias] = {
            str(action) for action in row.get("allowed_actions", []) if str(action)
        }
        march_targets[army_alias] = {
            str(region) for region in row.get("reachable_march_targets", []) if str(region)
        }
        attack_targets[army_alias] = {
            str(army) for army in row.get("attack_targets", []) if str(army)
        }

    def amount_actions(rows: Any) -> dict[str, set[int]]:
        indexed: dict[str, set[int]] = {}
        if not isinstance(rows, list):
            return indexed
        for row in rows:
            if not isinstance(row, dict):
                continue
            kind = str(row.get("kind", "")).strip()
            options = row.get("amount_options")
            if not kind or not isinstance(options, list):
                continue
            indexed[kind] = {
                option
                for option in options
                if isinstance(option, int) and not isinstance(option, bool) and option > 0
            }
        return indexed

    frontier_budget_actions = amount_actions(admin.get("frontier_budget_actions"))
    national_admin_actions = amount_actions(admin.get("national_administrative_actions"))
    if (
        not admin_actions
        and not army_actions
        and not frontier_budget_actions
        and not national_admin_actions
    ):
        return {}
    return {
        "admin_actions": admin_actions,
        "army_actions": army_actions,
        "march_targets": march_targets,
        "attack_targets": attack_targets,
        "frontier_budget_actions": frontier_budget_actions,
        "national_admin_actions": national_admin_actions,
    }


def _raw_action_allowed_by_affordance(raw: Any, indexes: dict[str, Any]) -> bool:
    if not isinstance(raw, dict):
        return False
    kind = str(raw.get("kind", "")).strip()
    admin_actions: dict[str, set[str]] = indexes.get("admin_actions", {})
    army_actions: dict[str, set[str]] = indexes.get("army_actions", {})
    march_targets: dict[str, set[str]] = indexes.get("march_targets", {})
    attack_targets: dict[str, set[str]] = indexes.get("attack_targets", {})

    if kind in _REGION_ACTION_KINDS:
        region = str(raw.get("region", "")).strip()
        return bool(region and kind in admin_actions.get(region, set()))
    if kind in _ARMY_ACTION_KINDS:
        army = str(raw.get("army", "")).strip()
        return bool(army and kind in army_actions.get(army, set()))
    if kind == "march":
        army = str(raw.get("army", "")).strip()
        region = str(raw.get("region", "")).strip()
        return bool(army and region and kind in army_actions.get(army, set()) and region in march_targets.get(army, set()))
    if kind == "attack":
        actor = str(raw.get("actor_army", "")).strip()
        target = str(raw.get("target_army", "")).strip()
        return bool(
            actor
            and target
            and kind in army_actions.get(actor, set())
            and target in attack_targets.get(actor, set())
        )
    if kind == "frontier_budget_extra":
        amount = raw.get("amount")
        options = indexes.get("frontier_budget_actions", {}).get(kind, set())
        return isinstance(amount, int) and not isinstance(amount, bool) and amount in options
    if kind in indexes.get("national_admin_actions", {}):
        amount = raw.get("amount")
        options = indexes.get("national_admin_actions", {}).get(kind, set())
        return isinstance(amount, int) and not isinstance(amount, bool) and amount in options
    return False


def _filter_remote_blind_ticket_to_affordances(
    data: dict[str, Any],
    blind_context_packet: dict[str, Any],
) -> dict[str, Any]:
    """Remove action drafts that are outside the current affordance surface.

    This is a deterministic safety repair for remote models that copy aliases
    from descriptive context instead of the action-specific affordance lists.
    It never invents actions; it only keeps LLM actions already present and
    currently selectable.
    """

    indexes = _affordance_indexes(blind_context_packet)
    raw_proposals = data.get("proposals")
    if not indexes or not isinstance(raw_proposals, list):
        return data

    proposals: list[Any] = []
    old_to_new: dict[int, int] = {}
    for old_index, raw in enumerate(raw_proposals):
        if not isinstance(raw, dict):
            continue
        actions = raw.get("actions")
        if not isinstance(actions, list):
            continue
        kept_actions = [action for action in actions if _raw_action_allowed_by_affordance(action, indexes)]
        if not kept_actions:
            continue
        proposal = dict(raw)
        proposal["actions"] = kept_actions
        old_to_new[old_index] = len(proposals)
        proposals.append(proposal)

    if not proposals or len(proposals) == len(raw_proposals) and all(
        isinstance(raw, dict)
        and isinstance(raw.get("actions"), list)
        and len(raw.get("actions", [])) == len(proposals[index].get("actions", []))
        for index, raw in enumerate(raw_proposals)
    ):
        return data

    repaired = dict(data)
    repaired["proposals"] = proposals[:3]
    old_recommended = data.get("recommended_index", 0)
    repaired["recommended_index"] = old_to_new.get(old_recommended, 0) if isinstance(old_recommended, int) else 0
    if repaired["recommended_index"] >= len(repaired["proposals"]):
        repaired["recommended_index"] = 0
    return repaired


def ask_grand_secretary_for_blind_ticket(
    client: LLMClient,
    *,
    world: dict,
    alias_map: dict,
    blind_context_packet: dict,
    question: str,
    temperature: float = 0.2,
    max_tokens: int = 1600,
) -> GrandSecretaryBlindTicketResponse:
    """Draft a blind ticket and de-anonymize it without mutating world."""

    clean_question = question.strip()
    provider_name = getattr(client, "provider_name", "unknown")
    model = getattr(client, "model", "")
    if not clean_question:
        return _response_error(question="", provider=provider_name, model=model, error="question required")

    if provider_name == "mock" and getattr(client, "canned_json", None) is None:
        try:
            blind_ticket = _mock_blind_ticket(alias_map)
            ticket = deanonymize_blind_ticket(alias_map, blind_ticket, world)
        except ValueError as exc:
            return _response_error(
                question=clean_question,
                provider="mock",
                model=model,
                error=f"blind ticket de-anonymization failed: {exc}",
            )
        raw = json.dumps(blind_ticket_to_dict(blind_ticket), ensure_ascii=False)
        return GrandSecretaryBlindTicketResponse(
            question=clean_question,
            blind_ticket=blind_ticket,
            ticket=ticket,
            raw_text=raw,
            provider="mock",
            model=model,
        )

    try:
        system_prompt = build_grand_secretary_blind_system_prompt()
        user_prompt = build_grand_secretary_blind_user_prompt(blind_context_packet, clean_question)
    except AssertionError as exc:
        return _response_error(
            question=clean_question,
            provider=provider_name,
            model=model,
            error=f"blind prompt/context failed forbidden-token check: {exc}",
        )

    messages = [
        LLMMessage(role="system", content=system_prompt),
        LLMMessage(role="user", content=user_prompt),
    ]
    data, response = client.generate_json(
        messages,
        schema=BLIND_TICKET_JSON_SCHEMA,
        temperature=temperature,
        max_tokens=max_tokens,
    )
    if response.error:
        return _response_error(
            question=clean_question,
            provider=response.provider,
            model=response.model,
            raw_text=response.text,
            error=response.error,
        )
    if data is None:
        return _response_error(
            question=clean_question,
            provider=response.provider,
            model=response.model,
            raw_text=response.text,
            error="LLM returned invalid blind JSON",
        )
    try:
        blind_ticket = parse_blind_ticket_json(data)
        ticket = deanonymize_blind_ticket(alias_map, blind_ticket, world)
    except ValueError as exc:
        repair_error: ValueError | None = None
        display_repaired = _repair_remote_blind_ticket_json(data)
        affordance_repaired = _filter_remote_blind_ticket_to_affordances(
            display_repaired,
            blind_context_packet,
        )
        repair_candidates = []
        if display_repaired != data:
            repair_candidates.append(display_repaired)
        if affordance_repaired != display_repaired:
            repair_candidates.append(affordance_repaired)
        for repaired in repair_candidates:
            try:
                blind_ticket = parse_blind_ticket_json(repaired)
                ticket = deanonymize_blind_ticket(alias_map, blind_ticket, world)
            except ValueError as repaired_exc:
                repair_error = repaired_exc
                blind_ticket = None
                ticket = None
                continue
            if blind_ticket is not None and ticket is not None:
                return GrandSecretaryBlindTicketResponse(
                    question=clean_question,
                    blind_ticket=blind_ticket,
                    ticket=ticket,
                    raw_text=response.text or json.dumps(data, ensure_ascii=False),
                    provider=response.provider,
                    model=response.model,
                )
        return _response_error(
            question=clean_question,
            provider=response.provider,
            model=response.model,
            raw_text=response.text or json.dumps(data, ensure_ascii=False),
            error=f"invalid blind ticket JSON: {repair_error or exc}",
        )
    return GrandSecretaryBlindTicketResponse(
        question=clean_question,
        blind_ticket=blind_ticket,
        ticket=ticket,
        raw_text=response.text or json.dumps(data, ensure_ascii=False),
        provider=response.provider,
        model=response.model,
    )


__all__ = ["GrandSecretaryBlindTicketResponse", "ask_grand_secretary_for_blind_ticket"]
