"""Action-level policy gates and optional local implementation assistance."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Literal, TypeAlias

from .policy_registry import (
    POLICY_AUTHORIZATION_REGISTRY,
    PolicyAuthorizationSpec,
)


LocalAssistanceBinding: TypeAlias = Literal["operation_payload"]
ModifierChannel: TypeAlias = Literal[
    "implementation_cost_multiplier",
    "effect_multiplier",
    "leakage_multiplier",
    "risk_multiplier",
]

_IMPLEMENTED_MODIFIER_CHANNELS = frozenset({"implementation_cost_multiplier"})


@dataclass(frozen=True, slots=True)
class LocalAssistanceSpec:
    """A modifier available only for one exact action operation."""

    action_id: str
    office_resolver: str
    binding: LocalAssistanceBinding
    modifier_channel: ModifierChannel
    modifier_value: float
    ttl_months: int
    max_uses: int

    @property
    def action_kind(self) -> str:
        """Deprecated R2 spelling used only by frozen compatibility callers."""

        return get_action_governance_spec(self.action_id).action_kind

    @property
    def policy_kind(self) -> str:
        """Deprecated R2 identifier; it is not authorization provenance."""

        return self.action_id

    @property
    def central_capability(self) -> str:
        """Deprecated R2 province-grant metadata, never a policy gate."""

        if self.action_id != "land_survey":
            raise AttributeError("central_capability is available only to the R2 adapter")
        return "edict:land_survey"

    @property
    def local_office_resolver(self) -> str:
        """Deprecated R2 spelling for ``office_resolver``."""

        return self.office_resolver

    @property
    def discountable_cost_component(self) -> str:
        """Deprecated R2 spelling for the implemented modifier channel."""

        return "implementation"

    @property
    def cost_multiplier(self) -> float:
        """Deprecated R2 spelling for ``modifier_value``."""

        return self.modifier_value

    @property
    def cooperation_multiplier(self) -> float:
        """Deprecated R2 spelling for ``modifier_value``."""

        return self.modifier_value


@dataclass(frozen=True, slots=True)
class ActionGovernanceSpec:
    """Policy and local-assistance declarations for one canonical action."""

    action_id: str
    action_kind: str
    required_policy_id: str | None
    local_assistance: LocalAssistanceSpec | None


LAND_SURVEY_LOCAL_ASSISTANCE = LocalAssistanceSpec(
    action_id="land_survey",
    office_resolver="region_to_civil_office",
    binding="operation_payload",
    modifier_channel="implementation_cost_multiplier",
    modifier_value=0.50,
    ttl_months=3,
    max_uses=1,
)

FISCAL_REFORM_LOCAL_ASSISTANCE = LocalAssistanceSpec(
    action_id="fiscal_reform",
    office_resolver="region_to_civil_office",
    binding="operation_payload",
    modifier_channel="implementation_cost_multiplier",
    modifier_value=0.75,
    ttl_months=3,
    max_uses=1,
)

AUDIT_EXEMPTION_LOCAL_ASSISTANCE = LocalAssistanceSpec(
    action_id="audit_exemption",
    office_resolver="region_to_civil_office",
    binding="operation_payload",
    modifier_channel="implementation_cost_multiplier",
    modifier_value=0.50,
    ttl_months=3,
    max_uses=1,
)

LAND_SURVEY_ACTION_GOVERNANCE = ActionGovernanceSpec(
    action_id="land_survey",
    action_kind="清丈",
    required_policy_id="land_survey",
    local_assistance=LAND_SURVEY_LOCAL_ASSISTANCE,
)

FISCAL_REFORM_ACTION_GOVERNANCE = ActionGovernanceSpec(
    action_id="fiscal_reform",
    action_kind="整顿财税",
    required_policy_id=None,
    local_assistance=FISCAL_REFORM_LOCAL_ASSISTANCE,
)

AUDIT_EXEMPTION_ACTION_GOVERNANCE = ActionGovernanceSpec(
    action_id="audit_exemption",
    action_kind="核优免",
    required_policy_id="audit_exemption",
    local_assistance=AUDIT_EXEMPTION_LOCAL_ASSISTANCE,
)

CUT_STIPENDS_ACTION_GOVERNANCE = ActionGovernanceSpec(
    action_id="cut_stipends",
    action_kind="裁宗禄",
    required_policy_id="cut_stipends",
    local_assistance=None,
)


def validate_local_assistance_spec(spec: LocalAssistanceSpec) -> None:
    """Reject malformed or not-yet-implemented assistance declarations."""

    if type(spec) is not LocalAssistanceSpec:
        raise TypeError("local assistance must be LocalAssistanceSpec")
    if not spec.action_id or spec.action_id.strip() != spec.action_id:
        raise ValueError("local assistance action_id must be non-empty and trimmed")
    if not spec.office_resolver or spec.office_resolver.strip() != spec.office_resolver:
        raise ValueError("local assistance office_resolver must be non-empty and trimmed")
    if spec.binding != "operation_payload":
        raise ValueError(f"unsupported local assistance binding: {spec.binding!r}")
    if spec.modifier_channel not in _IMPLEMENTED_MODIFIER_CHANNELS:
        raise ValueError(
            f"local assistance modifier is not implemented: {spec.modifier_channel!r}"
        )
    if type(spec.modifier_value) is not float or not 0.0 < spec.modifier_value <= 1.0:
        raise ValueError("local assistance multiplier must be a float in (0, 1]")
    if type(spec.ttl_months) is not int or spec.ttl_months <= 0:
        raise ValueError("local assistance ttl_months must be a positive integer")
    if type(spec.max_uses) is not int or spec.max_uses <= 0:
        raise ValueError("local assistance max_uses must be a positive integer")


def validate_action_governance_specs(
    specs: Iterable[ActionGovernanceSpec],
    *,
    policy_registry: Mapping[str, PolicyAuthorizationSpec] = (
        POLICY_AUTHORIZATION_REGISTRY
    ),
) -> None:
    """Validate action identities, policy references and reverse unlocks."""

    rows = tuple(specs)
    seen: set[str] = set()
    for spec in rows:
        if type(spec) is not ActionGovernanceSpec:
            raise TypeError("action registry values must be ActionGovernanceSpec")
        if not spec.action_id or spec.action_id.strip() != spec.action_id:
            raise ValueError("action_id must be a non-empty trimmed string")
        if spec.action_id in seen:
            raise ValueError(f"duplicate action_id: {spec.action_id!r}")
        seen.add(spec.action_id)
        if not spec.action_kind or spec.action_kind.strip() != spec.action_kind:
            raise ValueError(f"action_kind is invalid: {spec.action_id!r}")
        if spec.required_policy_id is not None:
            if spec.required_policy_id not in policy_registry:
                raise ValueError(
                    f"required policy is not registered: {spec.required_policy_id!r}"
                )
            policy = policy_registry[spec.required_policy_id]
            if spec.action_id not in policy.unlocked_action_ids:
                raise ValueError(
                    "action required_policy_id is missing its policy unlock reference: "
                    f"{spec.action_id!r}"
                )
        if spec.local_assistance is not None:
            validate_local_assistance_spec(spec.local_assistance)
            if spec.local_assistance.action_id != spec.action_id:
                raise ValueError(
                    f"local assistance action mismatch: {spec.action_id!r}"
                )

    reverse = {
        policy_id: tuple(
            spec.action_id for spec in rows if spec.required_policy_id == policy_id
        )
        for policy_id in policy_registry
    }
    for policy_id, policy in policy_registry.items():
        if set(policy.unlocked_action_ids) != set(reverse[policy_id]):
            raise ValueError(
                f"policy/action reverse references differ: {policy_id!r}"
            )


_ACTION_GOVERNANCE_SPECS = (
    LAND_SURVEY_ACTION_GOVERNANCE,
    FISCAL_REFORM_ACTION_GOVERNANCE,
    AUDIT_EXEMPTION_ACTION_GOVERNANCE,
    CUT_STIPENDS_ACTION_GOVERNANCE,
)
validate_action_governance_specs(_ACTION_GOVERNANCE_SPECS)

ACTION_GOVERNANCE_REGISTRY: Mapping[str, ActionGovernanceSpec] = MappingProxyType(
    {spec.action_id: spec for spec in _ACTION_GOVERNANCE_SPECS}
)

LOCAL_ASSISTANCE_REGISTRY: Mapping[str, LocalAssistanceSpec] = MappingProxyType(
    {
        spec.action_id: spec.local_assistance
        for spec in _ACTION_GOVERNANCE_SPECS
        if spec.local_assistance is not None
    }
)


def validate_action_governance_registry(
    action_registry: Mapping[str, ActionGovernanceSpec] = ACTION_GOVERNANCE_REGISTRY,
    *,
    policy_registry: Mapping[str, PolicyAuthorizationSpec] = (
        POLICY_AUTHORIZATION_REGISTRY
    ),
) -> None:
    """Validate a keyed governance registry and all cross references."""

    validate_action_governance_specs(
        action_registry.values(), policy_registry=policy_registry
    )
    if any(key != spec.action_id for key, spec in action_registry.items()):
        raise ValueError("action governance registry key differs from action_id")


validate_action_governance_registry()


def get_action_governance_spec(action_id: str) -> ActionGovernanceSpec:
    """Return governance for one canonical action ID."""

    try:
        return ACTION_GOVERNANCE_REGISTRY[action_id]
    except KeyError as exc:
        raise ValueError(f"unsupported governed action: {action_id!r}") from exc


def get_optional_local_assistance_spec(
    action_id: str,
) -> LocalAssistanceSpec | None:
    """Return a declared assistance modifier, or ``None`` for a known action."""

    return get_action_governance_spec(action_id).local_assistance


def get_local_assistance_spec(action_id: str) -> LocalAssistanceSpec:
    """Return action-bound assistance or reject an action without that surface."""

    spec = get_optional_local_assistance_spec(action_id)
    if spec is None:
        raise ValueError(f"local assistance is not declared: {action_id!r}")
    return spec


def validate_declared_local_modifier(
    *, action_id: str, modifier_channel: str, modifier_value: float
) -> LocalAssistanceSpec:
    """Prove that an applied modifier exactly matches its action declaration."""

    spec = get_local_assistance_spec(action_id)
    if (
        modifier_channel != spec.modifier_channel
        or type(modifier_value) is not float
        or modifier_value != spec.modifier_value
    ):
        raise ValueError(f"undeclared local assistance modifier: {action_id!r}")
    return spec


# Frozen R2 consumers expect a policy-keyed, land-survey-only view.  New code
# must use ACTION_GOVERNANCE_REGISTRY / LOCAL_ASSISTANCE_REGISTRY instead.
LEGACY_LOCAL_COOPERATION_REGISTRY: Mapping[str, LocalAssistanceSpec] = (
    MappingProxyType({"land_survey": LAND_SURVEY_LOCAL_ASSISTANCE})
)


def get_legacy_local_cooperation_spec(policy_kind: str) -> LocalAssistanceSpec:
    """Deprecated read-only adapter for the R2 land-survey path."""

    try:
        return LEGACY_LOCAL_COOPERATION_REGISTRY[policy_kind]
    except KeyError as exc:
        raise ValueError(
            f"unsupported local-cooperation policy: {policy_kind!r}"
        ) from exc


__all__ = [
    "ACTION_GOVERNANCE_REGISTRY",
    "AUDIT_EXEMPTION_ACTION_GOVERNANCE",
    "AUDIT_EXEMPTION_LOCAL_ASSISTANCE",
    "ActionGovernanceSpec",
    "CUT_STIPENDS_ACTION_GOVERNANCE",
    "FISCAL_REFORM_ACTION_GOVERNANCE",
    "FISCAL_REFORM_LOCAL_ASSISTANCE",
    "LAND_SURVEY_ACTION_GOVERNANCE",
    "LAND_SURVEY_LOCAL_ASSISTANCE",
    "LOCAL_ASSISTANCE_REGISTRY",
    "LocalAssistanceBinding",
    "LocalAssistanceSpec",
    "ModifierChannel",
    "get_action_governance_spec",
    "get_local_assistance_spec",
    "get_optional_local_assistance_spec",
    "validate_action_governance_registry",
    "validate_action_governance_specs",
    "validate_declared_local_modifier",
    "validate_local_assistance_spec",
]
