"""Abstract doctrine for era-blind decision actions.

The entries here are deliberately setting-neutral. Decision models may see
these hints, but they must not receive canonical entity names through them.
"""

from __future__ import annotations

from typing import Any


BLIND_ACTION_DOCTRINE: dict[str, dict[str, Any]] = {
    "relief": {
        "purpose": "reduce acute civilian misery and unrest pressure",
        "use_when": "a controlled region has high misery or unrest and the budget can absorb the cost",
        "tradeoff": "spends treasury and does not fix long-term revenue leakage",
        "amount": "positive integer, usually 20-200",
    },
    "pacify": {
        "purpose": "lower local rebel support through negotiated settlement and reassurance",
        "use_when": "unrest is high but the region is still reachable and a softer response may work",
        "tradeoff": "spends treasury and may need repetition if root causes remain",
        "amount": "positive integer, usually 20-200",
    },
    "suppress_rebels": {
        "purpose": "attack organized unrest inside a reachable controlled region",
        "use_when": "rebel pressure is high and soft measures have not stabilized the area",
        "tradeoff": "spends treasury and can raise local strain if overused",
        "amount": "positive integer, usually 20-200",
    },
    "raise_tax": {
        "purpose": "gain short-term central revenue from a controlled tax base",
        "use_when": "treasury is low and a region with misery_band low or medium can bear more extraction",
        "tradeoff": "yield collapses toward zero as misery_band approaches high (a saturated region is not an ATM); also increases unrest and political resistance",
        "amount": "positive integer, usually 20-200",
    },
    "frontier_pay": {
        "purpose": "stabilize high-pressure frontier pay and force morale",
        "use_when": "frontier pressure or pay arrears are high",
        "tradeoff": "large treasury cost; does not rebuild destroyed forces by itself",
        "amount": "positive integer, usually 20-200",
    },
    "audit": {
        "purpose": "inspect fiscal leakage and hidden diversion in one controlled region",
        "use_when": "treasury is low, leakage is suspected, or repeated spending fails to stabilize",
        "tradeoff": "low direct cost but can create political friction",
        "amount": "do not include amount",
    },
    "fiscal_reform": {
        "purpose": "improve revenue capture and reduce structural leakage in a controlled region",
        "use_when": "treasury is low, reform acceptance is not low, and a region remains controlled",
        "tradeoff": "costs treasury and political capital; benefits are structural rather than immediate",
        "amount": "positive integer, usually 20-200",
    },
    "cut_transport": {
        "purpose": "consume one region's single 30-tael transport savings tranche",
        "use_when": "treasury is critical, emergency savings are needed, and that region remains available",
        "tradeoff": "irreversibly increases misery and unrest; each region can be cut only once per game",
        "amount": "do not include amount",
    },
    "blockade": {
        "purpose": "contain hostile or rebel movement around one reachable region",
        "use_when": "a region is threatened and needs containment before direct attack",
        "tradeoff": "costs treasury and may not solve the underlying threat",
        "amount": "positive integer, usually 20-200",
    },
    "recruit": {
        "purpose": "raise or rebuild manpower in a controlled region",
        "use_when": "friendly armies are destroyed, understrength, or unable to cover key fronts",
        "tradeoff": "new manpower is not automatically trained, equipped, or supplied",
        "amount": "positive integer, usually 20-200",
    },
    "train": {
        "purpose": "raise combat readiness of a commandable active army",
        "use_when": "an army has low or medium training and should fight later",
        "tradeoff": "costs treasury; does not fix supply or equipment",
        "amount": "positive integer, usually 20-200",
    },
    "equip": {
        "purpose": "improve equipment quality of a commandable active army",
        "use_when": "an army has low or medium equipment and must hold or attack",
        "tradeoff": "costs treasury; weak if morale or supply is already failing",
        "amount": "positive integer, usually 20-200",
    },
    "resupply": {
        "purpose": "restore supply for a commandable active army",
        "use_when": "an army has low supply or is about to fight or move",
        "tradeoff": "costs treasury and may need repetition during long campaigns",
        "amount": "positive integer, usually 20-200",
    },
    "march": {
        "purpose": "move a commandable active army to a permitted neighboring region",
        "use_when": "a front must be reinforced, covered, or exploited",
        "tradeoff": "movement without supply/readiness can expose the army",
        "amount": "do not include amount; use army and region aliases",
    },
    "attack": {
        "purpose": "attack a hostile army in the same region",
        "use_when": "a commandable army is ready and a listed hostile target is present",
        "tradeoff": "battle risk; avoid with exhausted, undersupplied, or weak armies",
        "amount": "do not include amount; use actor_army and target_army aliases",
    },
    "land_survey": {
        "purpose": "permanently recover unregistered land into a region's taxable base, raising its tax capacity going forward",
        "use_when": "treasury has been low or strained for several turns despite raise_tax/audit/fiscal_reform; short-term levers only treat one month's symptom and do not fix a standing deficit",
        "tradeoff": "costs treasury upfront and raises local friction with landholding elites; recovery scales with the region's actual unregistered reserve, not with amount alone, so repeating it on an already-surveyed region has diminishing return",
        "amount": "positive integer, usually 20-200",
    },
    "audit_exemption": {
        "purpose": "recover a smaller share of unregistered land while also cutting ongoing revenue leakage in one region, a lasting fix rather than a one-time audit",
        "use_when": "a controlled region has high leakage alongside a persistent fiscal deficit",
        "tradeoff": "costs treasury upfront; recovers less land per unit effort than land_survey but also permanently reduces future leakage",
        "amount": "positive integer, usually 20-200",
    },
    "cut_stipends": {
        "purpose": "permanently reduce the national noble-stipend obligation, which is paid before any other central expense every month whether or not you act",
        "use_when": "treasury is low or persistently declining, especially when stipend arrears exist; this is a national lever, not tied to any one region",
        "tradeoff": "costs no treasury but raises political friction with the imperial clan; needs no region or army target",
        "amount": "positive integer, usually 20-200",
    },
}


BLIND_CRISIS_DOCTRINE: tuple[str, ...] = (
    "If treasury_band is low, combine short-term stabilization with audit or fiscal_reform when controlled regions exist.",
    "If repeated relief or pacify actions do not reduce pressure, shift to root-cause fiscal actions or targeted force.",
    "If key armies are destroyed or very weak, recruit before expecting train, equip, or resupply to solve coverage gaps.",
    "If an army has low supply, resupply before march or attack unless delay is impossible.",
    "If a threatened region is contested, use march or attack only with listed command permissions.",
    "Previously pending or executed actions are historical warnings, not absolute bans; repeat only when the same pressure persists.",
    "If treasury has stayed low or strained across many turns despite repeated raise_tax/audit/fiscal_reform, that is a standing structural deficit: those actions only treat one month at a time. Use land_survey or audit_exemption to permanently grow a region's tax base, or cut_stipends to permanently cut a recurring national expense.",
    "If treasury_band is empty (treasury is 0), only raise_tax and cut_stipends cost no treasury; every other costed action, including audit, land_survey, and audit_exemption, will be rejected outright this turn. Recommend only those two, or a proposal with total cost exactly 0, until treasury recovers.",
    "raise_tax on a region whose misery_band is high yields almost no revenue (a saturated region is not an ATM). If repeated raise_tax on the same region stops helping, rotate to a different allowed region with misery_band low or medium, or use land_survey/audit_exemption to grow the tax base instead of taxing the same saturated region again.",
)


def action_doctrine_for_actions(actions: list[str] | tuple[str, ...]) -> dict[str, Any]:
    """Return compact doctrine entries for the allowed blind actions."""

    return {
        "actions": {
            action: BLIND_ACTION_DOCTRINE[action]
            for action in actions
            if action in BLIND_ACTION_DOCTRINE
        },
        "crisis_rules": list(BLIND_CRISIS_DOCTRINE),
    }


__all__ = [
    "BLIND_ACTION_DOCTRINE",
    "BLIND_CRISIS_DOCTRINE",
    "action_doctrine_for_actions",
]
