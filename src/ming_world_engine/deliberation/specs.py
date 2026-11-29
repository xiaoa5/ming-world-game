"""Stable, declarative procedure specifications."""

from __future__ import annotations

from types import MappingProxyType

from ming_world_engine.bureau.model import (
    GrantSpec,
    ProcedureSpec,
    ThresholdMode,
    VoteRule,
)


QINGZHANG_PROCEDURE = ProcedureSpec(
    procedure_id="ming.qingzhang",
    version=1,
    council_order=(
        "office:grand_secretary",
        "office:revenue_minister",
        "office:censor_in_chief",
    ),
    vote_rule=VoteRule(
        quorum=2,
        threshold_mode=ThresholdMode.STRICT_MAJORITY,
        required_present=("office:revenue_minister",),
        veto_if_opposed=("office:revenue_minister",),
    ),
    talks_per_seat=2,
    bypass_allowed=True,
    grant=GrantSpec(
        capability="edict:land_survey",
        ttl_ticks=6,
        max_uses=1,
    ),
)


# Historical WP07A/WP07B facts remain available above.  The product procedure
# is deliberately a new identity: it authorizes the policy itself rather than
# one province-scoped execution of that policy.
LAND_SURVEY_POLICY_PROCEDURE = ProcedureSpec(
    procedure_id="ming.policy.land_survey",
    version=2,
    council_order=QINGZHANG_PROCEDURE.council_order,
    vote_rule=QINGZHANG_PROCEDURE.vote_rule,
    talks_per_seat=QINGZHANG_PROCEDURE.talks_per_seat,
    bypass_allowed=QINGZHANG_PROCEDURE.bypass_allowed,
    grant=GrantSpec(
        capability="policy:land_survey",
        # This is only a conversion token.  The Ming adapter consumes it in
        # the same transaction that installs the persistent policy capability.
        ttl_ticks=1,
        max_uses=1,
    ),
)


AUDIT_EXEMPTION_POLICY_PROCEDURE = ProcedureSpec(
    procedure_id="ming.policy.audit_exemption",
    version=1,
    council_order=QINGZHANG_PROCEDURE.council_order,
    vote_rule=QINGZHANG_PROCEDURE.vote_rule,
    talks_per_seat=QINGZHANG_PROCEDURE.talks_per_seat,
    bypass_allowed=QINGZHANG_PROCEDURE.bypass_allowed,
    grant=GrantSpec(
        capability="policy:audit_exemption",
        # This conversion grant is consumed atomically while installing the
        # persistent policy authorization.
        ttl_ticks=1,
        max_uses=1,
    ),
)


CUT_STIPENDS_POLICY_PROCEDURE = ProcedureSpec(
    procedure_id="ming.policy.cut_stipends",
    version=1,
    council_order=(
        "office:grand_secretary",
        "office:revenue_minister",
        "office:rites_minister",
        "office:censor_in_chief",
    ),
    vote_rule=VoteRule(
        quorum=3,
        threshold_mode=ThresholdMode.STRICT_MAJORITY,
        required_present=(
            "office:revenue_minister",
            "office:rites_minister",
        ),
        veto_if_opposed=("office:rites_minister",),
    ),
    talks_per_seat=2,
    bypass_allowed=True,
    grant=GrantSpec(
        capability="policy:cut_stipends",
        # Like every formal policy grant, this is consumed only while
        # installing the persistent policy authorization.
        ttl_ticks=1,
        max_uses=1,
    ),
)


CENTRAL_PROCEDURES = MappingProxyType(
    {
        (
            QINGZHANG_PROCEDURE.procedure_id,
            QINGZHANG_PROCEDURE.version,
        ): QINGZHANG_PROCEDURE,
        (
            LAND_SURVEY_POLICY_PROCEDURE.procedure_id,
            LAND_SURVEY_POLICY_PROCEDURE.version,
        ): LAND_SURVEY_POLICY_PROCEDURE,
        (
            CUT_STIPENDS_POLICY_PROCEDURE.procedure_id,
            CUT_STIPENDS_POLICY_PROCEDURE.version,
        ): CUT_STIPENDS_POLICY_PROCEDURE,
        (
            AUDIT_EXEMPTION_POLICY_PROCEDURE.procedure_id,
            AUDIT_EXEMPTION_POLICY_PROCEDURE.version,
        ): AUDIT_EXEMPTION_POLICY_PROCEDURE,
    }
)


def get_central_procedure(procedure_id: str, version: int) -> ProcedureSpec:
    """Resolve a locked central procedure without rewriting old histories."""

    try:
        return CENTRAL_PROCEDURES[(procedure_id, version)]
    except KeyError as exc:
        raise ValueError(
            f"unsupported central procedure: {(procedure_id, version)!r}"
        ) from exc


__all__ = [
    "AUDIT_EXEMPTION_POLICY_PROCEDURE",
    "CENTRAL_PROCEDURES",
    "CUT_STIPENDS_POLICY_PROCEDURE",
    "LAND_SURVEY_POLICY_PROCEDURE",
    "QINGZHANG_PROCEDURE",
    "get_central_procedure",
]
