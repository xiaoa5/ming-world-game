"""Canonical declarations for central policy authorization.

Policy authorization answers only whether a high-level action is legally
available.  Concrete operation parameters and local implementation assistance
belong to the action-governance registry, not to this module.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Literal, TypeAlias


PolicyStatus: TypeAlias = Literal["active", "planned"]
AuthorizationLifecycle: TypeAlias = Literal["persistent", "timed", "one_shot"]

# Frozen R2 catalog rows used truthiness only to label planned future local
# surfaces.  This sentinel is projection compatibility, not an action grant or
# a formal local-assistance declaration.
_R2_PLANNED_LOCAL_SURFACE = object()


@dataclass(frozen=True, slots=True)
class PolicyAuthorizationSpec:
    """A region- and operation-independent central authorization contract."""

    policy_id: str
    title: str
    summary: str
    status: PolicyStatus
    central_required: bool
    authorization_lifecycle: AuthorizationLifecycle
    central_capability: str
    procedure_id: str | None
    procedure_version: int | None
    unlocked_action_ids: tuple[str, ...]

    @property
    def local_cooperation(self) -> object | None:
        """Deprecated R2 projection adapter; never use as authorization truth.

        The frozen R2 UI reads this property while Sprint 01 remains backend
        only.  New runtime code must resolve assistance from an action ID via
        :mod:`action_governance` instead.
        """

        if self.policy_id in {"audit_exemption", "maritime_customs"}:
            return _R2_PLANNED_LOCAL_SURFACE
        if len(self.unlocked_action_ids) != 1:
            return None
        from .action_governance import get_optional_local_assistance_spec

        return get_optional_local_assistance_spec(self.unlocked_action_ids[0])


LAND_SURVEY_POLICY = PolicyAuthorizationSpec(
    policy_id="land_survey",
    title="清丈",
    summary="核清隐田并重整在册田赋。",
    status="active",
    central_required=True,
    authorization_lifecycle="persistent",
    central_capability="policy:land_survey",
    procedure_id="ming.policy.land_survey",
    procedure_version=2,
    unlocked_action_ids=("land_survey",),
)

CUT_STIPENDS_POLICY = PolicyAuthorizationSpec(
    policy_id="cut_stipends",
    title="裁宗禄",
    summary="裁减宗室固定禄额，属于中央直接执行的国策。",
    status="active",
    central_required=True,
    authorization_lifecycle="persistent",
    central_capability="policy:cut_stipends",
    procedure_id="ming.policy.cut_stipends",
    procedure_version=1,
    unlocked_action_ids=("cut_stipends",),
)

AUDIT_EXEMPTION_POLICY = PolicyAuthorizationSpec(
    policy_id="audit_exemption",
    title="核优免",
    summary="核查地方优免与投献漏失。",
    status="active",
    central_required=True,
    authorization_lifecycle="persistent",
    central_capability="policy:audit_exemption",
    procedure_id="ming.policy.audit_exemption",
    procedure_version=1,
    unlocked_action_ids=("audit_exemption",),
)

MARITIME_CUSTOMS_POLICY = PolicyAuthorizationSpec(
    policy_id="maritime_customs",
    title="开市舶司",
    summary="筹议沿海市舶与商税机关。",
    status="planned",
    central_required=True,
    authorization_lifecycle="persistent",
    central_capability="policy:maritime_customs",
    procedure_id=None,
    procedure_version=None,
    # Catalog-only: no standalone canonical action or effect exists yet.
    unlocked_action_ids=(),
)


def validate_policy_authorization_specs(
    specs: Iterable[PolicyAuthorizationSpec],
) -> None:
    """Validate policy identities and active/planned procedure invariants."""

    seen: set[str] = set()
    for spec in specs:
        if type(spec) is not PolicyAuthorizationSpec:
            raise TypeError("policy registry values must be PolicyAuthorizationSpec")
        if not spec.policy_id or spec.policy_id.strip() != spec.policy_id:
            raise ValueError("policy_id must be a non-empty trimmed string")
        if spec.policy_id in seen:
            raise ValueError(f"duplicate policy_id: {spec.policy_id!r}")
        seen.add(spec.policy_id)
        if not spec.title or not spec.summary:
            raise ValueError(f"policy metadata is incomplete: {spec.policy_id!r}")
        if spec.status not in {"active", "planned"}:
            raise ValueError(f"unsupported policy status: {spec.status!r}")
        if type(spec.central_required) is not bool:
            raise TypeError("central_required must be bool")
        if spec.authorization_lifecycle not in {"persistent", "timed", "one_shot"}:
            raise ValueError(
                f"unsupported authorization lifecycle: {spec.authorization_lifecycle!r}"
            )
        if not spec.central_capability:
            raise ValueError(f"central capability is missing: {spec.policy_id!r}")
        if (spec.procedure_id is None) != (spec.procedure_version is None):
            raise ValueError(
                f"procedure id/version must be declared together: {spec.policy_id!r}"
            )
        if spec.status == "active":
            if spec.procedure_id is None or type(spec.procedure_version) is not int:
                raise ValueError(
                    f"active policy requires an implemented procedure: {spec.policy_id!r}"
                )
            if spec.procedure_version <= 0:
                raise ValueError("procedure_version must be a positive integer")
        elif spec.procedure_id is not None or spec.procedure_version is not None:
            raise ValueError(
                f"planned policy cannot declare an implemented procedure: {spec.policy_id!r}"
            )
        if len(set(spec.unlocked_action_ids)) != len(spec.unlocked_action_ids):
            raise ValueError(
                f"policy unlock list contains duplicates: {spec.policy_id!r}"
            )
        if any(
            type(action_id) is not str
            or not action_id
            or action_id.strip() != action_id
            for action_id in spec.unlocked_action_ids
        ):
            raise ValueError(
                f"policy unlock list contains an invalid action ID: {spec.policy_id!r}"
            )


_POLICY_SPECS = (
    LAND_SURVEY_POLICY,
    CUT_STIPENDS_POLICY,
    AUDIT_EXEMPTION_POLICY,
    MARITIME_CUSTOMS_POLICY,
)
validate_policy_authorization_specs(_POLICY_SPECS)

POLICY_AUTHORIZATION_REGISTRY: Mapping[str, PolicyAuthorizationSpec] = (
    MappingProxyType({spec.policy_id: spec for spec in _POLICY_SPECS})
)


def validate_policy_authorization_registry(
    registry: Mapping[str, PolicyAuthorizationSpec] = POLICY_AUTHORIZATION_REGISTRY,
) -> None:
    """Validate a keyed policy registry without accepting key/spec drift."""

    validate_policy_authorization_specs(registry.values())
    if any(key != spec.policy_id for key, spec in registry.items()):
        raise ValueError("policy registry key differs from policy_id")


validate_policy_authorization_registry()


def get_policy_authorization_spec(policy_id: str) -> PolicyAuthorizationSpec:
    """Return one declared policy, including non-clickable planned entries."""

    try:
        return POLICY_AUTHORIZATION_REGISTRY[policy_id]
    except KeyError as exc:
        raise ValueError(f"unsupported policy authorization: {policy_id!r}") from exc


def get_active_policy_authorization_spec(policy_id: str) -> PolicyAuthorizationSpec:
    """Return an implemented policy or reject a catalog-only declaration."""

    spec = get_policy_authorization_spec(policy_id)
    if (
        spec.status != "active"
        or spec.procedure_id is None
        or spec.procedure_version is None
    ):
        raise ValueError(f"policy authorization is not implemented: {policy_id!r}")
    return spec


# Narrow, read-only R2 compatibility names.  They are resolved lazily so the
# formal policy registry has no construction-time dependency on assistance.
_DEPRECATED_ASSISTANCE_EXPORTS = {
    "LAND_SURVEY_COOPERATION": "LAND_SURVEY_LOCAL_ASSISTANCE",
    "LOCAL_COOPERATION_REGISTRY": "LEGACY_LOCAL_COOPERATION_REGISTRY",
    "LocalCooperationSpec": "LocalAssistanceSpec",
}


def get_local_cooperation_spec(policy_kind: str) -> object:
    """Deprecated R2 adapter; new code must use get_local_assistance_spec."""

    from .action_governance import get_legacy_local_cooperation_spec

    return get_legacy_local_cooperation_spec(policy_kind)


def __getattr__(name: str) -> object:
    target = _DEPRECATED_ASSISTANCE_EXPORTS.get(name)
    if target is None:
        raise AttributeError(name)
    from . import action_governance

    return getattr(action_governance, target)


__all__ = [
    "AUDIT_EXEMPTION_POLICY",
    "AuthorizationLifecycle",
    "CUT_STIPENDS_POLICY",
    "LAND_SURVEY_POLICY",
    "MARITIME_CUSTOMS_POLICY",
    "POLICY_AUTHORIZATION_REGISTRY",
    "PolicyAuthorizationSpec",
    "PolicyStatus",
    "get_active_policy_authorization_spec",
    "get_policy_authorization_spec",
    "validate_policy_authorization_registry",
    "validate_policy_authorization_specs",
    # Deprecated R2 adapters.
    "LAND_SURVEY_COOPERATION",
    "LOCAL_COOPERATION_REGISTRY",
    "LocalCooperationSpec",
    "get_local_cooperation_spec",
]
