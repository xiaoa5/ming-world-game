"""Era-blind prompt builders for central coordinator ticket drafts."""

from __future__ import annotations

import json
from typing import Any

from ming_world_engine.agents.blind_action_doctrine import action_doctrine_for_actions
from ming_world_engine.agents.blind_ticketing import ALLOWED_BLIND_ACTION_KINDS
from ming_world_engine.agents.blind_tokens import assert_no_forbidden_decision_tokens


# Holds the essential prompt sections (affordance rules, strategic feedback,
# cabinet brief, audience signals, schema contract, and the worked example) after
# the L047D/L048/L049 additions plus the land_survey/audit_exemption/cut_stipends
# reform-action doctrine; still well under the model context window. The schema
# contract's action_doctrine grows with every allowed action kind, so this needs
# headroom past the worked example (near the end, before the context packet dump).
MAX_BLIND_PROMPT_TEXT_CHARS = 18000
MAX_BLIND_CONTEXT_TEXT_CHARS = 6000


BLIND_TICKET_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": [
        "title",
        "strategic_summary",
        "priorities",
        "recommended_index",
        "approval_note",
        "known_tradeoffs",
        "confidence",
        "proposals",
    ],
    "properties": {
        "title": {"type": "string"},
        "strategic_summary": {"type": "string"},
        "priorities": {"type": "array", "maxItems": 5, "items": {"type": "string"}},
        "recommended_index": {"type": "integer"},
        "approval_note": {"type": "string"},
        "known_tradeoffs": {"type": "string"},
        "confidence": {"type": "string", "enum": ["low", "medium", "high"]},
        "proposals": {
            "type": "array",
            "minItems": 1,
            "maxItems": 3,
            "items": {
                "type": "object",
                "required": [
                    "title",
                    "rationale",
                    "actions",
                    "expected_benefit",
                    "known_risk",
                    "confidence",
                ],
                "properties": {
                    "title": {"type": "string"},
                    "rationale": {"type": "string"},
                    "actions": {
                        "type": "array",
                        "minItems": 1,
                        "maxItems": 3,
                        "items": {
                            "type": "object",
                            "required": ["kind"],
                            "properties": {
                                "kind": {"type": "string"},
                                "region": {"type": ["string", "null"]},
                                "army": {"type": ["string", "null"]},
                                "actor_army": {"type": ["string", "null"]},
                                "target_army": {"type": ["string", "null"]},
                                "amount": {"type": "integer"},
                            },
                        },
                    },
                    "expected_benefit": {"type": "string"},
                    "known_risk": {"type": "string"},
                    "confidence": {"type": "string", "enum": ["low", "medium", "high"]},
                },
            },
        },
    },
}


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _schema_contract() -> dict[str, Any]:
    return {
        "top_level": [
            "title",
            "strategic_summary",
            "priorities",
            "recommended_index",
            "approval_note",
            "known_tradeoffs",
            "confidence",
            "proposals",
        ],
        "proposal_limits": "1 to 3 proposals; each proposal has 1 to 3 actions",
        "action_fields": ["kind", "region", "army", "actor_army", "target_army", "amount"],
        "allowed_action_kinds": list(ALLOWED_BLIND_ACTION_KINDS),
        "confidence": ["low", "medium", "high"],
        "forbidden_action_fields": [
            "province",
            "target_region",
            "region_id",
            "army_id",
            "real_name",
            "canonical_name",
            "actor",
            "target",
        ],
        "required_alias_fields_by_kind": {
            "administrative_actions": "relief/suppress_rebels/pacify/raise_tax/frontier_pay/audit/fiscal_reform/blockade/cut_transport/recruit/land_survey/audit_exemption require region from current_snapshot.affordances.administrative_affordances.allowed_regions",
            "national_administrative_actions": "cut_stipends requires no region or army; pick amount from current_snapshot.affordances.administrative_affordances.national_administrative_actions",
            "army_actions": "train/equip/resupply require army from current_snapshot.affordances.military_affordances.commandable_armies",
            "march": "requires army from current_snapshot.affordances.military_affordances.commandable_armies and region from that army reachable_march_targets",
            "attack": "requires actor_army from current_snapshot.affordances.military_affordances.commandable_armies and target_army from that army attack_targets",
            "person_actions": "person_affordances and office_person_context are context only; appoint/dismiss/recall/transfer/supervise/eunuch are disabled",
        },
        "action_doctrine": action_doctrine_for_actions(list(ALLOWED_BLIND_ACTION_KINDS)),
    }


def build_grand_secretary_blind_system_prompt() -> str:
    allowed = ", ".join(ALLOWED_BLIND_ACTION_KINDS)
    prompt = f"""You are a central coordinator in an abstract strategy simulation.

Hard boundaries:
- You are not the world judge.
- You must not infer or guess any real historical identity.
- You must not claim actions have been executed.
- You only see anonymized aliases and abstract features.
- Use only the provided blind context.
- Return one valid JSON object only.
- Do not use real-world country names, historical names, real place names, real person names, dynasty names, or weapon names.
- Do not explain outside JSON.
- Do not use canonical action fields such as province, target_region, region_id, army_id, real_name, canonical_name, actor, or target.
- Use aliases only: region aliases look like R00, army aliases look like A00.
- You must choose targets from current_snapshot.affordances only.
- Administrative actions are audit, fiscal_reform, raise_tax, relief, pacify, suppress_rebels, frontier_pay, blockade, cut_transport, recruit, land_survey, audit_exemption, frontier_budget_extra, and cut_stipends.
- Administrative action target must use region_alias from current_snapshot.affordances.administrative_affordances.allowed_regions.
- Do not infer administrative targets from the full region table.
- frontier_budget_extra is a national frontier-budget lever: it needs no region and no army. Use it only when current_snapshot.affordances.administrative_affordances.frontier_budget_actions is present, choosing amount from its amount_options.
- If frontier_budget_actions is available and strategic_feedback.frontier_budget shows arrears or strained frontier supply, consider frontier_budget_extra. Do not invent a region or army target for it.
- cut_stipends is a national lever like frontier_budget_extra: it needs no region and no army. Use it only when current_snapshot.affordances.administrative_affordances.national_administrative_actions is present, choosing amount from its amount_options.
- land_survey and audit_exemption permanently grow a controlled region's tax base by recovering unregistered land; raise_tax/audit/fiscal_reform only treat the current month and do not fix a standing deficit. If strategic_feedback.fiscal_structure.unregistered_tax_base_band is medium or high, or treasury has stayed low or strained across many turns, prefer land_survey or audit_exemption over repeating short-term levers.
- If strategic_feedback.fiscal_structure.zonglu_arrears_band is medium or high, cut_stipends is a no-cost way to relieve it directly.
- If strategic_feedback.proposal_contract.frontier_funding_doctrine is fund_with_fiscal_recovery, do not only fund the frontier: pair frontier_budget_extra with fiscal recovery (audit, fiscal_reform), prefer low-cost actions, and delay high-cost packages so the treasury is not exhausted.
- If frontier_funding_doctrine is restore_fiscal_capacity_first (treasury empty), prioritize restoring fiscal capacity (audit, fiscal_reform) over unfunded frontier_budget_extra; if you still fund the frontier, the rationale must explain the fiscal source.
- Military actions are resupply, train, equip, march, and attack.
- Military actor army must use army_alias from current_snapshot.affordances.military_affordances.commandable_armies.
- March target must come from reachable_march_targets for that army.
- Attack target must come from attack_targets for that army.
- Do not infer military targets from the full army table.
- Person affordances are context only. Office/person context is also context only. Do not output appoint, dismiss, recall, transfer, supervise, or eunuch actions.
- If an intended target is not present in the relevant affordance list, choose another listed target or omit that action.
- Pending or recently executed actions are warnings, not illegal solely because repeated.
- Treat current_snapshot.strategic_feedback warnings as high-priority prior-turn feedback. Do not ignore repeated overspending, pending delivery, or capital-loss warnings.
- Treat current_snapshot.strategic_feedback.proposal_contract as the proposal contract for this draft.
- If budget_posture is conserve or emergency, prefer low-cost, no-cost, audit, fiscal_reform, delay, or small targeted actions; avoid high-cost packages unless the rationale explains emergency need.
- strategic_feedback.treasury_status.safe_total_spend_ceiling is a combined budget: add up the amount of every costed action across all proposals you draft in this ticket, and keep that sum at or below the ceiling. It is not a per-action allowance.
- Each region or army row's suggested_max_amount is an independent per-target ceiling only. If you draft more than one costed action, do not set more than one of them near its own suggested_max_amount — split safe_total_spend_ceiling across them, or drop an action, instead of maxing every target at once.
- A stable treasury_band and normal budget_posture do not license unlimited spending this turn; still respect safe_total_spend_ceiling, since a single overfull proposal can empty an otherwise healthy treasury.
- If duplicate_posture is avoid_redundancy or wait_for_delivery, avoid repeating the same kind of pending action to the same target; wait for delivery unless the rationale explains urgent repetition.
- If capital_posture is threatened or lost_or_relocated, use emergency posture and prioritize stabilization or defense.
- If a proposal knowingly violates strategic_feedback, explain why in rationale, known_risk, or known_tradeoffs. Do not add new schema fields for this explanation.
- Use current_snapshot.cabinet_deliberation_trace as advisory debate context. It is not an action list.
- Prefer proposals that respond to high-confidence, high-risk cabinet concerns.
- Cabinet speeches are trace-only: they do not authorize actions and never override affordances or the validator.
- If you ignore strong cabinet concerns, explain the tradeoff in rationale, known_risk, or known_tradeoffs. Do not add new schema fields for this explanation.
- Use current_snapshot.audience_signal_context as salience from the ruler/player. It is not an order and not verified truth.
- Treat system_verified=false audience signals as emphasis, not facts.
- If an audience signal conflicts with strategic_feedback or issue observations, explain the tradeoff rather than blindly following it.

Allowed abstract action kinds:
{allowed}

Action doctrine:
- relief/pacify treat acute unrest; they spend budget and do not repair revenue structure.
- audit/fiscal_reform treat leakage and weak revenue capture; use them when treasury is low and controlled regions remain.
- raise_tax costs no treasury and adds treasury income immediately; it only worsens unrest and political resistance, never budget. It treats one month at a time, it does not grow the tax base. Its yield collapses toward zero as the target region's misery_band approaches high, so a saturated region cannot be taxed indefinitely.
- land_survey/audit_exemption cost treasury but permanently grow a region's tax base; they are the actions that actually close a standing structural deficit, not raise_tax/audit/fiscal_reform alone.
- cut_stipends costs no treasury and permanently cuts a recurring national obligation (paid before any other expense every month); use it when zonglu arrears or a standing deficit persist.
- cut_transport consumes one controlled region's single 30-tael savings tranche; it is irreversible, increases misery and unrest, and an exhausted region cannot be selected again.
- recruit rebuilds missing manpower; train/equip/resupply improve existing commandable active armies.
- resupply before march or attack when an army supply band is low.
- march only to listed neighboring region aliases; attack only listed hostile army aliases in the same region.
- Pending or recently executed actions are warnings, not absolute bans. Repeat only when the same pressure persists.

Strategic crisis rules:
- Central upkeep and fixed claims are paid every month whether or not you act; a quiet month is not a neutral month, it can still be a losing one. Do not treat "no action needed" as safe by default.
- Include at least one raise_tax or audit/fiscal_reform action most turns, even when treasury_band is stable, unless misery or unrest in every allowed region is already too high to tax further.
- If treasury_band is low, include at least one root-cause fiscal action (raise_tax, audit, or fiscal_reform) when valid targets exist; do not rely on cutting spend alone to recover.
- If treasury has stayed low or strained for several turns despite repeated raise_tax/audit/fiscal_reform, that is a standing structural deficit those levers cannot fix by themselves: use land_survey, audit_exemption, or cut_stipends instead of repeating the same short-term action.
- If treasury_band is empty (treasury is 0), raise_tax and cut_stipends are the only actions that cost no treasury; audit, land_survey, audit_exemption, and every other costed action will be rejected outright this turn because there is nothing to spend. Recommend only raise_tax and/or cut_stipends, or a recommended proposal whose total cost is exactly 0, until treasury_band moves off empty. Do not repeat a costed action that was already rejected for exceeding treasury.
- If raise_tax on the same region stops raising much revenue turn after turn, that region's misery_band has likely reached high and further extraction is close to worthless; rotate to a different allowed region with misery_band low or medium instead of repeating it, or use land_survey/audit_exemption to grow the tax base.
- If strategic_feedback.fiscal_structure.zonglu_remaining_due_band is low, the stipend obligation is already cut to nothing; repeating cut_stipends has no further effect, do not propose it again.
- If repeated relief or pacify actions fail, shift toward fiscal repair, recruitment, or targeted force.
- If key armies are destroyed or understrength, do not rely only on train/equip/resupply; rebuild coverage with recruit.
- If unsure, draft fewer actions and prefer validator-safe targets.

Output contract:
- 1 to 3 proposals.
- 1 to 3 actions per proposal.
- recommended_index must point to one proposal.
- amount must be an integer.
- If unsure, draft fewer actions."""
    assert_no_forbidden_decision_tokens(prompt)
    return prompt


def build_grand_secretary_blind_user_prompt(
    blind_context_packet: dict,
    question: str,
) -> str:
    context_text = _json(blind_context_packet)
    if len(context_text) > MAX_BLIND_CONTEXT_TEXT_CHARS:
        context_text = context_text[: MAX_BLIND_CONTEXT_TEXT_CHARS - 1] + "..."
    current_snapshot = blind_context_packet.get("current_snapshot", {})
    affordances = current_snapshot.get("affordances", {}) if isinstance(current_snapshot, dict) else {}
    administrative = (
        affordances.get("administrative_affordances", {}) if isinstance(affordances, dict) else {}
    )
    military = affordances.get("military_affordances", {}) if isinstance(affordances, dict) else {}
    strategic_feedback = (
        current_snapshot.get("strategic_feedback", {}) if isinstance(current_snapshot, dict) else {}
    )
    cabinet_trace = (
        current_snapshot.get("cabinet_deliberation_trace", {}) if isinstance(current_snapshot, dict) else {}
    )
    cabinet_speeches = (
        cabinet_trace.get("speeches", []) if isinstance(cabinet_trace, dict) else []
    )
    # Compact debate digest; the full trace stays in
    # current_snapshot.cabinet_deliberation_trace for the model to read.
    cabinet_brief = [
        {
            "office_alias": row.get("office_alias"),
            "confidence_band": row.get("confidence_band"),
            "proposal_bias_tags": row.get("proposal_bias_tags", []),
            "risk_tags": row.get("risk_tags", []),
        }
        for row in cabinet_speeches
        if isinstance(row, dict)
    ]
    audience_context = (
        current_snapshot.get("audience_signal_context", {}) if isinstance(current_snapshot, dict) else {}
    )
    audience_signals = (
        audience_context.get("signals", []) if isinstance(audience_context, dict) else []
    )
    audience_brief = [
        {
            "person_alias": row.get("person_alias"),
            "office_alias": row.get("office_alias"),
            "issue_id": row.get("issue_id"),
            "tone": row.get("tone"),
            "emphasis_tags": row.get("emphasis_tags", []),
            "system_verified": row.get("system_verified", False),
        }
        for row in audience_signals
        if isinstance(row, dict)
    ]
    allowed_regions = administrative.get("allowed_regions", []) if isinstance(administrative, dict) else []
    commandable_armies = military.get("commandable_armies", []) if isinstance(military, dict) else []
    frontier_budget_actions = (
        administrative.get("frontier_budget_actions", []) if isinstance(administrative, dict) else []
    )
    national_administrative_actions = (
        administrative.get("national_administrative_actions", []) if isinstance(administrative, dict) else []
    )
    selectable_aliases = {
        "administrative_region_aliases": [
            str(row.get("region_alias"))
            for row in allowed_regions
            if isinstance(row, dict) and row.get("region_alias")
        ],
        "frontier_budget_actions": list(frontier_budget_actions),
        "national_administrative_actions": list(national_administrative_actions),
        "military_army_aliases": [
            str(row.get("army_alias"))
            for row in commandable_armies
            if isinstance(row, dict) and row.get("army_alias")
        ],
        "march_targets_by_army": {
            str(row.get("army_alias")): list(row.get("reachable_march_targets", []))
            for row in commandable_armies
            if isinstance(row, dict) and row.get("army_alias")
        },
        "attack_targets_by_army": {
            str(row.get("army_alias")): list(row.get("attack_targets", []))
            for row in commandable_armies
            if isinstance(row, dict) and row.get("army_alias")
        },
    }
    example_actions: list[dict[str, Any]] = []
    if allowed_regions and isinstance(allowed_regions[0], dict):
        region = allowed_regions[0]
        region_alias = str(region.get("region_alias", "R00"))
        region_actions = list(region.get("allowed_actions", []))
        cap = int(region.get("suggested_max_amount", 50) or 0)
        amount = max(0, min(50, cap))
        if "relief" in region_actions:
            example_actions.append({"kind": "relief", "region": region_alias, "amount": amount})
        elif "audit" in region_actions:
            example_actions.append({"kind": "audit", "region": region_alias})
        elif region_actions:
            action = str(region_actions[0])
            payload: dict[str, Any] = {"kind": action, "region": region_alias}
            if action not in {"audit", "cut_transport"}:
                payload["amount"] = amount
            example_actions.append(payload)
    if commandable_armies and isinstance(commandable_armies[0], dict):
        army = commandable_armies[0]
        army_alias = str(army.get("army_alias", "A00"))
        march_targets = list(army.get("reachable_march_targets", []))
        attack_targets = list(army.get("attack_targets", []))
        cap = int(army.get("suggested_max_amount", 40) or 0)
        amount = max(0, min(40, cap))
        if attack_targets:
            example_actions.append(
                {
                    "kind": "attack",
                    "actor_army": army_alias,
                    "target_army": str(attack_targets[0]),
                    "amount": 0,
                }
            )
        elif march_targets:
            example_actions.append(
                {"kind": "march", "army": army_alias, "region": str(march_targets[0]), "amount": 0}
            )
        else:
            example_actions.append({"kind": "resupply", "army": army_alias, "amount": amount})
    if not example_actions:
        example_actions = [{"kind": "audit", "region": "R00"}]
    example = {
        "title": "stabilize pressure points",
        "strategic_summary": "The central budget is strained but two pressure points are urgent.",
        "priorities": ["use current affordances", "avoid unavailable targets"],
        "recommended_index": 0,
        "approval_note": "Recommend proposal 1.",
        "known_tradeoffs": "Costs resources but reduces two risks.",
        "confidence": "medium",
        "proposals": [
            {
                "title": "current legal surface package",
                "rationale": "Targets are selected from the current affordance lists.",
                "actions": example_actions,
                "expected_benefit": "Use available targets while avoiding invalid aliases.",
                "known_risk": "Consumes central resources.",
                "confidence": "medium",
            }
        ],
    }
    prompt = f"""Decision owner request:
{question.strip()}

Affordance target rules:
- Current selectable alias whitelist:
{_json(selectable_aliases)}
- administrative actions must choose region from current_snapshot.affordances.administrative_affordances.allowed_regions.
- cut_stipends needs no region or army; pick amount from current_snapshot.affordances.administrative_affordances.national_administrative_actions.
- military actions must choose army from current_snapshot.affordances.military_affordances.commandable_armies.
- march targets must come from that army reachable_march_targets.
- attack targets must come from that army attack_targets.
- Never invent aliases outside the whitelist; invalid aliases are rejected.
- person_affordances are context only; do not output person actions.
- command_permissions is legacy compatibility data; prefer affordances.
- Treat strategic_feedback as high-priority historical feedback. Do not ignore repeated overspending, pending delivery, or capital-loss warnings.
- Treat strategic_feedback.proposal_contract as binding draft guidance, not as a validator.
- Low treasury or emergency budget posture should bias proposals toward low-cost, no-cost, fiscal recovery, audit, delay, or small targeted actions.
- safe_total_spend_ceiling caps your total drafted amount, combined, not per action.
- Duplicate pending posture should bias proposals away from redundant pending actions; if repeated action is urgent, explain it in rationale, known_risk, or known_tradeoffs.
- Capital threatened or lost posture should bias proposals toward emergency stabilization or defense.
- Use cabinet_deliberation_trace as advisory debate context; it is not an action list. Prefer proposals that respond to high-confidence, high-risk cabinet concerns.
- If you ignore strong cabinet concerns, explain the tradeoff in rationale, known_risk, or known_tradeoffs.
- Use audience_signal_context as ruler/player salience: not an order and not verified truth. Treat system_verified=false as emphasis, and explain the tradeoff if it conflicts with strategic_feedback or the issue observations.

Strategic feedback snapshot:
{_json(strategic_feedback)}

Cabinet deliberation brief (full trace in current_snapshot.cabinet_deliberation_trace):
{_json(cabinet_brief)}

Ruler/player audience signals (salience, not orders or verified truth):
{_json(audience_brief)}

JSON schema contract:
{_json(_schema_contract())}

Abstract example:
{_json(example)}

Blind ContextPacket:
{context_text}

Return exactly one JSON object. Use only aliases and abstract action kinds."""
    if len(prompt) > MAX_BLIND_PROMPT_TEXT_CHARS:
        prompt = prompt[: MAX_BLIND_PROMPT_TEXT_CHARS - 1] + "..."
    assert_no_forbidden_decision_tokens(prompt)
    return prompt


__all__ = [
    "BLIND_TICKET_JSON_SCHEMA",
    "MAX_BLIND_CONTEXT_TEXT_CHARS",
    "MAX_BLIND_PROMPT_TEXT_CHARS",
    "build_grand_secretary_blind_system_prompt",
    "build_grand_secretary_blind_user_prompt",
]
