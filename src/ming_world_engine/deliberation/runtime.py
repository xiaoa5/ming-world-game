"""World-facing coordinator for separate central and local deliberation flows.

The frozen Bureau kernel owns central voting.  ``local_cooperation`` owns a
different, vote-free state machine.  This module is the narrow world boundary
that sequences them, persists only plain records, and commits changes
atomically.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from copy import deepcopy
from typing import Any, TypeVar

from ming_world_engine.bureau.model import JudgmentOutcome, Stance
from ming_world_engine.config import feature_enabled
from ming_world_engine.domain.symbols import to_core_region_id

from .action_governance import get_local_assistance_spec
from .central_authorization import (
    ACTIVE_CENTRAL_KEY,
    GRANT_CONSUMPTION_LEDGER_KEY,
    apply_central_judgment as _apply_central_judgment,
    bypass_central_procedure as _bypass_central_procedure,
    bypass_policy_authorization as _bypass_policy_authorization,
    convene_central_council as _convene_central_council,
    open_central_lobbying as _open_central_lobbying,
    open_policy_lobbying as _open_policy_lobbying,
    resolve_central_vote as _resolve_central_vote,
    resolve_policy_vote as _resolve_policy_vote,
    select_valid_central_grant,
    shelve_central_deliberation as _shelve_central_deliberation,
    shelve_policy_deliberation as _shelve_policy_deliberation,
    start_central_deliberation as _start_central_deliberation,
    start_policy_deliberation as _start_policy_deliberation,
    validate_active_central_record,
    validate_central_world_state,
)
from .local_cooperation import (
    AbandonLocalCooperation,
    ArchiveLocalAssistanceAfterExecution,
    ApplyLocalJudgment,
    LOCAL_ASSISTANCE_SCHEMA_VERSION,
    LocalCooperationPhase,
    LocalCooperationRejected,
    LocalCooperationSession,
    RequestLocalCooperation,
    StartLocalCooperation,
    TalkToLocalOfficial,
    export_local_cooperation,
    handle_local_cooperation,
    load_local_cooperation,
    local_grant_from_record,
    local_grant_to_record,
    local_session_to_record,
    start_local_cooperation,
)
from .operation_binding import LAND_SURVEY_ACTION_ID, bind_operation
from .policy_authorization import (
    PolicyAuthorizationError,
    get_policy_authorization,
    validate_policy_authorization_world,
)
from .policy_registry import (
    get_active_policy_authorization_spec,
    get_local_cooperation_spec,
)


ACTIVE_LOCAL_KEY = "active_local_cooperation"
LOCAL_HISTORY_KEY = "local_cooperation_history"
LOCAL_GRANTS_KEY = "local_cooperation_grants"
LEGACY_LAND_SURVEY_CAPABILITY = "edict:land_survey"


class MingDeliberationError(ValueError):
    """Stable world-coordinator rejection with a machine-readable code."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def _reject(code: str, message: str) -> None:
    raise MingDeliberationError(code, message)


def _require_enabled(world: Mapping[str, Any]) -> None:
    if not feature_enabled(world, "deliberation"):
        _reject("deliberation_disabled", "deliberation feature is disabled")


def _require_list(value: object, label: str) -> list[Any]:
    if type(value) is not list:
        _reject("invalid_local_world", f"{label} must be a list")
    return value


def _ensure_local_surfaces(world: dict[str, Any]) -> None:
    world.setdefault(ACTIVE_LOCAL_KEY, None)
    world.setdefault(LOCAL_HISTORY_KEY, [])
    world.setdefault(LOCAL_GRANTS_KEY, [])
    world.setdefault(GRANT_CONSUMPTION_LEDGER_KEY, [])
    _require_list(world[LOCAL_HISTORY_KEY], LOCAL_HISTORY_KEY)
    _require_list(world[LOCAL_GRANTS_KEY], LOCAL_GRANTS_KEY)
    _require_list(world[GRANT_CONSUMPTION_LEDGER_KEY], GRANT_CONSUMPTION_LEDGER_KEY)


def _world_month(world: Mapping[str, Any]) -> int:
    value = world.get("month", 0)
    if type(value) is not int or value < 0:
        _reject("invalid_world_month", "world month must be a non-negative integer")
    return value


def _local_consumption_rows(world: Mapping[str, Any]) -> list[dict[str, Any]]:
    raw = world.get(GRANT_CONSUMPTION_LEDGER_KEY, [])
    rows = _require_list(raw, GRANT_CONSUMPTION_LEDGER_KEY)
    expected_v1 = {
        "grant_id",
        "grant_type",
        "holder_id",
        "month",
        "office_id",
        "policy_kind",
        "record_type",
        "record_version",
        "session_id",
        "target_region_core_id",
        "transaction_id",
        "uses_after",
        "uses_before",
    }
    expected_v2 = expected_v1 | {"operation_fingerprint", "policy_id"}
    expected_v3 = {
        "action_id",
        "grant_id",
        "grant_type",
        "holder_id",
        "modifier_channel",
        "modifier_value",
        "month",
        "office_id",
        "operation_fingerprint",
        "record_type",
        "record_version",
        "session_id",
        "target_region_core_id",
        "transaction_id",
        "uses_after",
        "uses_before",
    }
    result: list[dict[str, Any]] = []
    for index, value in enumerate(rows):
        if (
            not isinstance(value, Mapping)
            or value.get("grant_type")
            not in {"local_cooperation", "local_assistance"}
        ):
            continue
        row = dict(value)
        expected = (
            expected_v3
            if row.get("record_version") == LOCAL_ASSISTANCE_SCHEMA_VERSION
            else expected_v2
            if row.get("record_version") == 2
            else expected_v1
        )
        if set(row) != expected:
            _reject("invalid_local_world", f"local consumption[{index}] fields differ")
        if (
            row["record_type"] != "grant_consumption"
            or row["record_version"]
            not in {1, 2, LOCAL_ASSISTANCE_SCHEMA_VERSION}
        ):
            _reject("invalid_local_world", "unsupported local consumption record")
        if (
            row["record_version"] == LOCAL_ASSISTANCE_SCHEMA_VERSION
        ) != (row["grant_type"] == "local_assistance"):
            _reject("invalid_local_world", "local consumption type/version differ")
        text_keys = expected.difference(
            {
                "modifier_value",
                "month",
                "record_version",
                "uses_after",
                "uses_before",
            }
        )
        if any(type(row[key]) is not str or not row[key] for key in text_keys):
            _reject("invalid_local_world", "local consumption text field is invalid")
        if any(type(row[key]) is not int for key in ("month", "uses_before", "uses_after")):
            _reject("invalid_local_world", "local consumption numeric field is invalid")
        if row["uses_after"] != row["uses_before"] - 1:
            _reject("invalid_local_world", "local consumption decrement is invalid")
        if row["record_version"] == LOCAL_ASSISTANCE_SCHEMA_VERSION:
            if (
                row["grant_type"] != "local_assistance"
                or type(row["modifier_value"]) is not float
            ):
                _reject("invalid_local_world", "V3 local consumption modifier is invalid")
            stored_raw = next(
                (
                    item
                    for item in world.get(LOCAL_GRANTS_KEY, [])
                    if isinstance(item, Mapping)
                    and item.get("grant_id") == row["grant_id"]
                ),
                None,
            )
            if not isinstance(stored_raw, Mapping):
                _reject("invalid_local_world", "V3 local consumption has no stored grant")
            stored = local_grant_from_record(stored_raw)
            if (
                stored.schema_version != LOCAL_ASSISTANCE_SCHEMA_VERSION
                or stored.session_id != row["session_id"]
                or stored.action_id != row["action_id"]
                or stored.operation_fingerprint != row["operation_fingerprint"]
                or stored.target_region_core_id != row["target_region_core_id"]
                or stored.office_id != row["office_id"]
                or stored.holder_id != row["holder_id"]
                or stored.modifier_channel != row["modifier_channel"]
                or stored.modifier_value != row["modifier_value"]
                or row["uses_after"] != stored.uses_remaining
                or row["uses_before"] != stored.uses_remaining + 1
                or not stored.issued_month <= row["month"] < stored.expires_month
            ):
                _reject("invalid_local_world", "V3 local consumption differs from grant")
        if row["record_version"] == 2:
            if row["policy_id"] != row["policy_kind"]:
                _reject("invalid_local_world", "local consumption policy aliases differ")
            fingerprint = row["operation_fingerprint"]
            if (
                type(fingerprint) is not str
                or len(fingerprint) != 64
                or any(char not in "0123456789abcdef" for char in fingerprint)
            ):
                _reject("invalid_local_world", "local operation fingerprint is invalid")
            stored_raw = next(
                (
                    item
                    for item in world.get(LOCAL_GRANTS_KEY, [])
                    if isinstance(item, Mapping)
                    and item.get("grant_id") == row["grant_id"]
                ),
                None,
            )
            if not isinstance(stored_raw, Mapping):
                _reject("invalid_local_world", "V2 local consumption has no stored grant")
            stored = local_grant_from_record(stored_raw)
            if (
                stored.session_id != row["session_id"]
                or stored.policy_id != row["policy_id"]
                or stored.policy_kind != row["policy_kind"]
                or stored.operation_fingerprint != row["operation_fingerprint"]
                or stored.target_region_core_id != row["target_region_core_id"]
                or stored.office_id != row["office_id"]
                or stored.holder_id != row["holder_id"]
                or row["uses_after"] != stored.uses_remaining
                or row["uses_before"] != stored.uses_remaining + 1
                or not stored.issued_month <= row["month"] < stored.expires_month
            ):
                _reject("invalid_local_world", "V2 local consumption differs from grant")
        result.append(row)
    transaction_ids = [row["transaction_id"] for row in result]
    if len(transaction_ids) != len(set(transaction_ids)):
        _reject("invalid_local_world", "duplicate local transaction id")
    return result


def validate_shared_grant_consumption_ledger(world: Mapping[str, Any]) -> None:
    """Validate the cross-stream transaction envelope and its pairings."""

    raw = world.get(GRANT_CONSUMPTION_LEDGER_KEY, [])
    rows = _require_list(raw, GRANT_CONSUMPTION_LEDGER_KEY)
    central_keys = {
        "record_type",
        "record_version",
        "grant_type",
        "grant_id",
        "transaction_id",
        "month",
        "capability",
        "scope",
        "uses_before",
        "uses_after",
    }
    local_keys_v1 = {
        "grant_id",
        "grant_type",
        "holder_id",
        "month",
        "office_id",
        "policy_kind",
        "record_type",
        "record_version",
        "session_id",
        "target_region_core_id",
        "transaction_id",
        "uses_after",
        "uses_before",
    }
    local_keys_v2 = local_keys_v1 | {"operation_fingerprint", "policy_id"}
    local_keys_v3 = {
        "action_id",
        "grant_id",
        "grant_type",
        "holder_id",
        "modifier_channel",
        "modifier_value",
        "month",
        "office_id",
        "operation_fingerprint",
        "record_type",
        "record_version",
        "session_id",
        "target_region_core_id",
        "transaction_id",
        "uses_after",
        "uses_before",
    }
    central_grant_ids = {
        value.get("grant_id")
        for value in world.get("central_authorization_grants", [])
        if isinstance(value, Mapping)
    }
    local_grant_records = {
        value.get("grant_id"): value
        for value in world.get(LOCAL_GRANTS_KEY, [])
        if isinstance(value, Mapping)
    }
    local_grant_ids = set(local_grant_records)
    grouped: dict[str, dict[str, dict[str, Any]]] = {}
    seen_grants: set[str] = set()
    for index, value in enumerate(rows):
        if not isinstance(value, Mapping):
            _reject("invalid_grant_consumption", f"consumption[{index}] is not a record")
        row = dict(value)
        grant_type = row.get("grant_type")
        expected = (
            central_keys
            if grant_type == "central_authorization"
            else (
                local_keys_v3
                if row.get("record_version") == LOCAL_ASSISTANCE_SCHEMA_VERSION
                else local_keys_v2
                if row.get("record_version") == 2
                else local_keys_v1
            )
            if grant_type in {"local_cooperation", "local_assistance"}
            else None
        )
        if expected is None or set(row) != expected:
            _reject("invalid_grant_consumption", f"consumption[{index}] has unknown shape")
        allowed_versions = (
            {1, 2, LOCAL_ASSISTANCE_SCHEMA_VERSION}
            if grant_type in {"local_cooperation", "local_assistance"}
            else {1}
        )
        if (
            row["record_type"] != "grant_consumption"
            or row["record_version"] not in allowed_versions
        ):
            _reject("invalid_grant_consumption", "unsupported consumption record")
        if grant_type in {"local_cooperation", "local_assistance"} and (
            row["record_version"] == LOCAL_ASSISTANCE_SCHEMA_VERSION
        ) != (grant_type == "local_assistance"):
            _reject("invalid_grant_consumption", "local consumption type/version differ")
        for key in ("grant_id", "transaction_id"):
            if type(row[key]) is not str or not row[key]:
                _reject("invalid_grant_consumption", f"consumption {key} is invalid")
        if any(type(row[key]) is not int for key in ("month", "uses_before", "uses_after")):
            _reject("invalid_grant_consumption", "consumption numeric field is invalid")
        if row["uses_before"] != 1 or row["uses_after"] != 0:
            _reject("invalid_grant_consumption", "WP07B grants must be consumed once")
        if row["grant_id"] in seen_grants:
            _reject("invalid_grant_consumption", "grant appears in more than one transaction")
        seen_grants.add(row["grant_id"])
        by_type = grouped.setdefault(row["transaction_id"], {})
        bucket_type = (
            "local_cooperation" if grant_type == "local_assistance" else grant_type
        )
        if bucket_type in by_type:
            _reject("invalid_grant_consumption", "transaction repeats one grant type")
        by_type[bucket_type] = row
        known_ids = (
            central_grant_ids
            if grant_type == "central_authorization"
            else local_grant_ids
        )
        if row["grant_id"] not in known_ids:
            _reject("invalid_grant_consumption", "consumption names an unknown stored grant")

    for transaction_id, by_type in grouped.items():
        central = by_type.get("central_authorization")
        local = by_type.get("local_cooperation")
        if central is None:
            if local is None or local.get("record_version") not in {
                2,
                LOCAL_ASSISTANCE_SCHEMA_VERSION,
            }:
                _reject(
                    "invalid_grant_consumption",
                    f"transaction {transaction_id!r} has V1 local cooperation without authority",
                )
            stored = local_grant_records.get(local["grant_id"])
            if not isinstance(stored, Mapping):
                _reject("invalid_grant_consumption", "V2 local grant is not stored")
            grant = local_grant_from_record(stored)
            if local.get("record_version") == LOCAL_ASSISTANCE_SCHEMA_VERSION:
                if (
                    grant.schema_version != LOCAL_ASSISTANCE_SCHEMA_VERSION
                    or grant.session_id != local["session_id"]
                    or local["uses_after"] != grant.uses_remaining
                    or local["uses_before"] != grant.uses_remaining + 1
                    or not grant.issued_month <= local["month"] < grant.expires_month
                    or grant.action_id != local["action_id"]
                    or grant.operation_fingerprint != local["operation_fingerprint"]
                    or grant.target_region_core_id != local["target_region_core_id"]
                    or grant.office_id != local["office_id"]
                    or grant.holder_id != local["holder_id"]
                    or grant.modifier_channel != local["modifier_channel"]
                    or grant.modifier_value != local["modifier_value"]
                ):
                    _reject(
                        "invalid_grant_consumption",
                        "V3 local consumption differs from grant",
                    )
                continue
            if (
                grant.session_id != local["session_id"]
                or local["uses_after"] != grant.uses_remaining
                or local["uses_before"] != grant.uses_remaining + 1
                or not grant.issued_month <= local["month"] < grant.expires_month
                or grant.policy_id != local["policy_id"]
                or grant.policy_kind != local["policy_kind"]
                or grant.operation_fingerprint != local["operation_fingerprint"]
                or grant.target_region_core_id != local["target_region_core_id"]
                or grant.office_id != local["office_id"]
                or grant.holder_id != local["holder_id"]
            ):
                _reject("invalid_grant_consumption", "V2 local consumption differs from grant")
            continue
        if local is None:
            continue
        if local.get("record_version") in {2, LOCAL_ASSISTANCE_SCHEMA_VERSION}:
            _reject(
                "invalid_grant_consumption",
                "V2 local consumption must not consume a central source grant",
            )
        if central["month"] != local["month"]:
            _reject("invalid_grant_consumption", "paired consumption months differ")
        scope = central.get("scope")
        if not isinstance(scope, Mapping) or scope.get("kind") != "province":
            _reject("invalid_grant_consumption", "central consumption scope is invalid")
        targets = scope.get("target_ids")
        if targets != [local["target_region_core_id"]]:
            _reject("invalid_grant_consumption", "paired consumption targets differ")
        spec = get_local_cooperation_spec(local["policy_kind"])
        expected_capability = (
            LEGACY_LAND_SURVEY_CAPABILITY
            if local["policy_kind"] == "land_survey"
            else spec.central_capability
        )
        if central["capability"] != expected_capability:
            _reject("invalid_grant_consumption", "paired policy capability differs")


def validate_local_world_state(world: Mapping[str, Any]) -> None:
    """Strictly replay all stored local records without mutating ``world``."""

    local_keys = {ACTIVE_LOCAL_KEY, LOCAL_HISTORY_KEY, LOCAL_GRANTS_KEY}
    if not local_keys.intersection(world):
        return
    missing = local_keys.difference(world)
    if missing:
        _reject("invalid_local_world", f"partial local surfaces: {sorted(missing)!r}")

    active = world[ACTIVE_LOCAL_KEY]
    if active is not None:
        if not isinstance(active, Mapping):
            _reject("invalid_local_world", "active local session must be a record")
        session = load_local_cooperation(world, active)
        if session.schema_version == 2:
            authorization = get_policy_authorization(world, session.policy_kind)
            started_month = session.events[0].logical_month
            if (
                authorization is None
                or authorization["activated_month"] > started_month
            ):
                _reject(
                    "invalid_local_world",
                    "V2 local session predates its policy authorization",
                )
        if session.phase in {LocalCooperationPhase.ENDORSED, LocalCooperationPhase.REFUSED}:
            _reject("invalid_local_world", "terminal local session cannot remain active")

    history_sessions: list[LocalCooperationSession] = []
    seen_session_ids: set[str] = set()
    histories = _require_list(world[LOCAL_HISTORY_KEY], LOCAL_HISTORY_KEY)
    for value in histories:
        if not isinstance(value, Mapping):
            _reject("invalid_local_world", "local history entry must be a record")
        session = load_local_cooperation(world, value)
        if session.schema_version == 2:
            authorization = get_policy_authorization(world, session.policy_kind)
            started_month = session.events[0].logical_month
            if (
                authorization is None
                or authorization["activated_month"] > started_month
            ):
                _reject(
                    "invalid_local_world",
                    "V2 local history predates its policy authorization",
                )
        if session.phase not in {LocalCooperationPhase.ENDORSED, LocalCooperationPhase.REFUSED}:
            _reject("invalid_local_world", "local history entry is not terminal")
        if session.session_id in seen_session_ids:
            _reject("invalid_local_world", "duplicate local history session")
        seen_session_ids.add(session.session_id)
        history_sessions.append(session)

    history_grants: dict[str, dict[str, Any]] = {}
    for session in history_sessions:
        if session.grant is None:
            continue
        if session.grant.grant_id in history_grants:
            _reject("invalid_local_world", "duplicate local grant provenance")
        history_grants[session.grant.grant_id] = local_grant_to_record(session.grant)
    consumptions = _local_consumption_rows(world)
    consumed_by_grant: dict[str, int] = {}
    for row in consumptions:
        grant_id = row["grant_id"]
        consumed_by_grant[grant_id] = consumed_by_grant.get(grant_id, 0) + 1

    stored_ids: set[str] = set()
    for raw_grant in _require_list(world[LOCAL_GRANTS_KEY], LOCAL_GRANTS_KEY):
        if not isinstance(raw_grant, Mapping):
            _reject("invalid_local_world", "local grant must be a record")
        stored = local_grant_from_record(raw_grant)
        if stored.schema_version == 2:
            authorization = get_policy_authorization(
                world, stored.policy_id or stored.policy_kind
            )
            if (
                authorization is None
                or authorization["activated_month"] > stored.issued_month
            ):
                _reject(
                    "invalid_local_world",
                    "V2 local grant predates its policy authorization",
                )
        if stored.grant_id in stored_ids:
            _reject("invalid_local_world", "duplicate local grant id")
        stored_ids.add(stored.grant_id)
        source = history_grants.get(stored.grant_id)
        if source is None:
            _reject("invalid_local_world", "local grant has no replayable history")
        stored_record = local_grant_to_record(stored)
        for key, value in source.items():
            if key != "uses_remaining" and stored_record.get(key) != value:
                _reject("invalid_local_world", "local grant differs from its history")
        expected_remaining = int(source["uses_remaining"]) - consumed_by_grant.get(
            stored.grant_id, 0
        )
        if expected_remaining < 0 or stored.uses_remaining != expected_remaining:
            _reject("invalid_local_world", "local grant consumption count is inconsistent")
    if set(history_grants).difference(stored_ids):
        _reject("invalid_local_world", "local grant storage is missing replayable history")
    if set(consumed_by_grant).difference(stored_ids):
        _reject("invalid_local_world", "local consumption names an unknown grant")


T = TypeVar("T")


def _atomic(world: dict[str, Any], operation: Callable[[dict[str, Any]], T]) -> T:
    candidate = deepcopy(world)
    try:
        result = operation(candidate)
    except PolicyAuthorizationError as exc:
        raise MingDeliberationError(exc.code, str(exc)) from exc
    world.clear()
    world.update(candidate)
    return deepcopy(result)


def _validate_all_storage(world: Mapping[str, Any]) -> None:
    validate_central_world_state(world)
    validate_policy_authorization_world(world)
    validate_local_world_state(world)
    validate_shared_grant_consumption_ledger(world)


def _require_active_policy_session(
    world: Mapping[str, Any], *, policy_id: str = "land_survey"
) -> None:
    """Reject generic/historical central state at the formal policy boundary."""

    active = world.get(ACTIVE_CENTRAL_KEY)
    if not isinstance(active, Mapping):
        _reject("active_policy_session_required", "no policy deliberation is active")
    try:
        state = validate_active_central_record(active)
        spec = get_active_policy_authorization_spec(policy_id)
    except (TypeError, ValueError) as exc:
        _reject("active_policy_session_required", str(exc))
    if (
        state.procedure_id != spec.procedure_id
        or state.procedure_version != spec.procedure_version
        or state.grant_scope.kind != "policy"
        or state.grant_scope.target_ids != (policy_id,)
    ):
        _reject(
            "active_policy_session_required",
            "active central state is not the requested policy deliberation",
        )


def start_policy_deliberation(
    world: dict[str, Any],
    *,
    policy_id: str = "land_survey",
    stance_seeds: Mapping[str, Stance | int] | None = None,
) -> dict[str, Any]:
    """Start the formal policy-scoped central flow at the world boundary."""

    def operation(candidate: dict[str, Any]) -> dict[str, Any]:
        _require_enabled(candidate)
        _ensure_local_surfaces(candidate)
        _validate_all_storage(candidate)
        result = _start_policy_deliberation(
            candidate,
            policy_id=policy_id,
            stance_seeds=stance_seeds,
        )
        _validate_all_storage(candidate)
        return result

    return _atomic(world, operation)


def start_qingzhang_deliberation(
    world: dict[str, Any],
    *,
    target_region_id: str,
    stance_seeds: Mapping[str, Stance | int] | None = None,
) -> dict[str, Any]:
    def operation(candidate: dict[str, Any]) -> dict[str, Any]:
        _require_enabled(candidate)
        _ensure_local_surfaces(candidate)
        _validate_all_storage(candidate)
        target_core = to_core_region_id(target_region_id)
        return _start_central_deliberation(
            candidate,
            target_region_core_id=target_core,
            stance_seeds=stance_seeds,
        )

    return _atomic(world, operation)


def open_qingzhang_lobbying(world: dict[str, Any]) -> dict[str, Any]:
    return _atomic(
        world,
        lambda candidate: _central_step(candidate, _open_central_lobbying),
    )


def open_policy_lobbying(world: dict[str, Any]) -> dict[str, Any]:
    """Open lobbying for the active formal policy-scoped session."""

    return _atomic(
        world,
        lambda candidate: _central_step(candidate, _open_policy_lobbying),
    )


def apply_central_judgment(
    world: dict[str, Any],
    *,
    seat_id: str,
    outcome: JudgmentOutcome | str,
    reason_code: str,
) -> dict[str, Any]:
    def operation(candidate: dict[str, Any]) -> dict[str, Any]:
        _require_enabled(candidate)
        _validate_all_storage(candidate)
        result = _apply_central_judgment(
            candidate,
            seat_id=seat_id,
            outcome=outcome,
            reason_code=reason_code,
        )
        _validate_all_storage(candidate)
        return result

    return _atomic(world, operation)


def apply_policy_judgment(
    world: dict[str, Any],
    *,
    seat_id: str,
    outcome: JudgmentOutcome | str,
    reason_code: str,
    policy_id: str = "land_survey",
) -> dict[str, Any]:
    """Apply a judgment only to the exact formal policy-scoped session."""

    def operation(candidate: dict[str, Any]) -> dict[str, Any]:
        _require_enabled(candidate)
        _validate_all_storage(candidate)
        _require_active_policy_session(candidate, policy_id=policy_id)
        result = _apply_central_judgment(
            candidate,
            seat_id=seat_id,
            outcome=outcome,
            reason_code=reason_code,
        )
        _validate_all_storage(candidate)
        return result

    return _atomic(world, operation)


def judge_central_official(
    world: dict[str, Any],
    *,
    seat_id: str,
    outcome: JudgmentOutcome | str,
    reason_code: str,
) -> dict[str, Any]:
    """Compatibility name for the coordinated central judgment step."""

    return apply_central_judgment(
        world,
        seat_id=seat_id,
        outcome=outcome,
        reason_code=reason_code,
    )


def _central_step(
    candidate: dict[str, Any], operation: Callable[[dict[str, Any]], dict[str, Any]]
) -> dict[str, Any]:
    _require_enabled(candidate)
    _validate_all_storage(candidate)
    result = operation(candidate)
    _validate_all_storage(candidate)
    return result


def convene_central_council(world: dict[str, Any]) -> dict[str, Any]:
    return _atomic(
        world,
        lambda candidate: _central_step(candidate, _convene_central_council),
    )


def convene_policy_council(
    world: dict[str, Any], *, policy_id: str = "land_survey"
) -> dict[str, Any]:
    """Convene only the exact formal policy-scoped session."""

    def operation(candidate: dict[str, Any]) -> dict[str, Any]:
        _require_enabled(candidate)
        _validate_all_storage(candidate)
        _require_active_policy_session(candidate, policy_id=policy_id)
        result = _convene_central_council(candidate)
        _validate_all_storage(candidate)
        return result

    return _atomic(world, operation)


def convene_qingzhang_council(world: dict[str, Any]) -> dict[str, Any]:
    """Compatibility name for the coordinated central council step."""

    return convene_central_council(world)


def resolve_policy_vote(world: dict[str, Any]) -> dict[str, Any]:
    """Resolve a formal policy vote and atomically install its capability."""

    return _atomic(
        world,
        lambda candidate: _central_step(candidate, _resolve_policy_vote),
    )


def resolve_qingzhang_vote(world: dict[str, Any]) -> dict[str, Any]:
    return _atomic(
        world,
        lambda candidate: _central_step(candidate, _resolve_central_vote),
    )


def bypass_policy_authorization(
    world: dict[str, Any], *, policy_id: str = "land_survey"
) -> dict[str, Any]:
    """Bypass one formal policy session through the world coordinator."""

    def operation(candidate: dict[str, Any]) -> dict[str, Any]:
        _require_enabled(candidate)
        _validate_all_storage(candidate)
        result = _bypass_policy_authorization(candidate, policy_id=policy_id)
        _validate_all_storage(candidate)
        return result

    return _atomic(world, operation)


def bypass_qingzhang(world: dict[str, Any]) -> dict[str, Any]:
    return _atomic(
        world,
        lambda candidate: _central_step(candidate, _bypass_central_procedure),
    )


def shelve_policy_deliberation(world: dict[str, Any]) -> dict[str, Any]:
    """Shelve the active formal policy session through the world coordinator."""

    return _atomic(
        world,
        lambda candidate: _central_step(candidate, _shelve_policy_deliberation),
    )


def shelve_qingzhang(world: dict[str, Any]) -> dict[str, Any]:
    return _atomic(
        world,
        lambda candidate: _central_step(candidate, _shelve_central_deliberation),
    )


def _load_active_local(world: Mapping[str, Any]) -> LocalCooperationSession:
    value = world.get(ACTIVE_LOCAL_KEY)
    if not isinstance(value, Mapping):
        _reject("no_active_local_session", "no local cooperation session is active")
    return load_local_cooperation(world, value)


def _next_local_command_id(session: LocalCooperationSession) -> str:
    return f"cmd:local:{session.session_id[-12:]}:{len(session.processed_command_ids):04d}"


def _archive_or_store_local(
    world: dict[str, Any], session: LocalCooperationSession
) -> dict[str, Any]:
    bundle = export_local_cooperation(session)
    if session.phase in {LocalCooperationPhase.ENDORSED, LocalCooperationPhase.REFUSED}:
        _require_list(world[LOCAL_HISTORY_KEY], LOCAL_HISTORY_KEY).append(bundle)
        world[ACTIVE_LOCAL_KEY] = None
        if session.grant is not None:
            _require_list(world[LOCAL_GRANTS_KEY], LOCAL_GRANTS_KEY).append(
                local_grant_to_record(session.grant)
            )
    else:
        world[ACTIVE_LOCAL_KEY] = bundle
    _validate_all_storage(world)
    return bundle


def start_local_cooperation_session(
    world: dict[str, Any],
    *,
    policy_kind: str,
    target_region_id: str,
    initial_stance: Stance | int = Stance.NEUTRAL,
) -> dict[str, Any]:
    """Compatibility V1 start bound only to a region and source central grant."""

    def operation(candidate: dict[str, Any]) -> dict[str, Any]:
        _require_enabled(candidate)
        _ensure_local_surfaces(candidate)
        _validate_all_storage(candidate)
        if candidate[ACTIVE_LOCAL_KEY] is not None:
            _reject("local_session_active", "a local cooperation session is active")
        spec = get_local_cooperation_spec(policy_kind)
        target_core = to_core_region_id(target_region_id)
        month = _world_month(candidate)
        legacy_capability = (
            LEGACY_LAND_SURVEY_CAPABILITY
            if policy_kind == "land_survey"
            else spec.central_capability
        )
        central = select_valid_central_grant(
            candidate,
            capability=legacy_capability,
            target_region_core_id=target_core,
            current_month=month,
        )
        if central is None:
            _reject(
                "central_authorization_required",
                "local cooperation requires a valid central authorization",
            )
        ordinal = len(_require_list(candidate[LOCAL_HISTORY_KEY], LOCAL_HISTORY_KEY)) + 1
        command = StartLocalCooperation(
            command_id=f"cmd:local:{ordinal:04d}:0000",
            logical_month=month,
            policy_kind=policy_kind,
            target_region_id=target_region_id,
            initial_stance=Stance(initial_stance),
        )
        session, _ = start_local_cooperation(candidate, command)
        return _archive_or_store_local(candidate, session)

    return _atomic(world, operation)


def start_operation_local_cooperation(
    world: dict[str, Any],
    *,
    policy_id: str,
    region: str,
    amount: int,
    initial_stance: Stance | int = Stance.NEUTRAL,
) -> dict[str, Any]:
    """Start formal V2 cooperation for one canonical concrete operation.

    The policy record and local registry are selected server-side.  Only raw
    policy/region/amount inputs cross this boundary; the operation fingerprint
    is derived here and persisted by the local FSM.
    """

    def operation(candidate: dict[str, Any]) -> dict[str, Any]:
        _require_enabled(candidate)
        _ensure_local_surfaces(candidate)
        _validate_all_storage(candidate)
        if candidate[ACTIVE_LOCAL_KEY] is not None:
            _reject("local_session_active", "a local cooperation session is active")
        try:
            spec = get_local_cooperation_spec(policy_id)
        except ValueError as exc:
            _reject("local_cooperation_unavailable", str(exc))
        if spec.binding != "operation_payload":
            _reject("local_cooperation_unavailable", "local cooperation is not operation-bound")
        authorization = get_policy_authorization(candidate, policy_id)
        if authorization is None:
            _reject(
                "policy_authorization_required",
                "local cooperation requires an active policy authorization",
            )
        binding = bind_operation(
            action_id=LAND_SURVEY_ACTION_ID,
            region=region,
            amount=amount,
        )
        ordinal = len(_require_list(candidate[LOCAL_HISTORY_KEY], LOCAL_HISTORY_KEY)) + 1
        command = StartLocalCooperation(
            command_id=f"cmd:local:{ordinal:04d}:0000",
            logical_month=_world_month(candidate),
            policy_kind=policy_id,
            target_region_id=binding.region,
            initial_stance=Stance(initial_stance),
            operation_action_id=binding.action_id,
            operation_amount=binding.amount,
            operation_fingerprint=binding.fingerprint,
        )
        session, _ = start_local_cooperation(candidate, command)
        return _archive_or_store_local(candidate, session)

    return _atomic(world, operation)


def start_local_assistance_session(
    world: dict[str, Any],
    *,
    action_id: str,
    region: str,
    amount: int,
    initial_stance: Stance | int = Stance.NEUTRAL,
) -> dict[str, Any]:
    """Start formal V3 assistance for one exact action, independent of policy."""

    def operation(candidate: dict[str, Any]) -> dict[str, Any]:
        _require_enabled(candidate)
        _ensure_local_surfaces(candidate)
        _validate_all_storage(candidate)
        if candidate[ACTIVE_LOCAL_KEY] is not None:
            _reject("local_session_active", "a local assistance session is active")
        try:
            spec = get_local_assistance_spec(action_id)
            binding = bind_operation(action_id=action_id, region=region, amount=amount)
        except ValueError as exc:
            _reject("local_assistance_unavailable", str(exc))
        if spec.binding != "operation_payload":
            _reject("local_assistance_unavailable", "local assistance is not operation-bound")
        ordinal = len(_require_list(candidate[LOCAL_HISTORY_KEY], LOCAL_HISTORY_KEY)) + 1
        command = StartLocalCooperation(
            command_id=f"cmd:local-assistance:{ordinal:04d}:0000",
            logical_month=_world_month(candidate),
            policy_kind=action_id,
            target_region_id=binding.region,
            initial_stance=Stance(initial_stance),
            operation_action_id=binding.action_id,
            operation_amount=binding.amount,
            operation_fingerprint=binding.fingerprint,
            assistance_schema_version=LOCAL_ASSISTANCE_SCHEMA_VERSION,
        )
        session, _ = start_local_cooperation(candidate, command)
        return _archive_or_store_local(candidate, session)

    return _atomic(world, operation)


def active_local_assistance_matches(
    world: Mapping[str, Any], *, operation_fingerprint: str
) -> bool:
    """Return whether the active pending/consulting session binds this operation."""

    active = world.get(ACTIVE_LOCAL_KEY)
    if not isinstance(active, Mapping):
        return False
    session = load_local_cooperation(world, active)
    return (
        session.phase
        in {LocalCooperationPhase.PENDING, LocalCooperationPhase.CONSULTING}
        and session.operation_fingerprint == operation_fingerprint
    )


def archive_matching_local_assistance_after_execution(
    world: dict[str, Any],
    *,
    operation_fingerprint: str,
    logical_month: int,
) -> dict[str, Any] | None:
    """Archive an exact active session after successful full-price execution."""

    def operation(candidate: dict[str, Any]) -> dict[str, Any] | None:
        _require_enabled(candidate)
        _ensure_local_surfaces(candidate)
        _validate_all_storage(candidate)
        active = candidate.get(ACTIVE_LOCAL_KEY)
        if not isinstance(active, Mapping):
            return None
        session = load_local_cooperation(candidate, active)
        if session.operation_fingerprint != operation_fingerprint:
            return None
        command = ArchiveLocalAssistanceAfterExecution(
            session_id=session.session_id,
            command_id=_next_local_command_id(session),
            logical_month=logical_month,
            expected_holder_id=session.holder_id,
            operation_fingerprint=operation_fingerprint,
        )
        evolved, _ = handle_local_cooperation(candidate, session, command)
        return _archive_or_store_local(candidate, evolved)

    return _atomic(world, operation)


def talk_to_local_official(
    world: dict[str, Any], *, argument_code: str
) -> dict[str, Any]:
    def operation(candidate: dict[str, Any]) -> dict[str, Any]:
        _require_enabled(candidate)
        _ensure_local_surfaces(candidate)
        _validate_all_storage(candidate)
        session = _load_active_local(candidate)
        command = TalkToLocalOfficial(
            session_id=session.session_id,
            command_id=_next_local_command_id(session),
            logical_month=_world_month(candidate),
            expected_holder_id=session.holder_id,
            argument_code=argument_code,
        )
        evolved, _ = handle_local_cooperation(candidate, session, command)
        return _archive_or_store_local(candidate, evolved)

    return _atomic(world, operation)


def apply_local_judgment(
    world: dict[str, Any],
    *,
    outcome: JudgmentOutcome | str,
    concern_code: str,
) -> dict[str, Any]:
    """Apply a validated local judgment without importing any LLM or agent code."""

    def operation(candidate: dict[str, Any]) -> dict[str, Any]:
        _require_enabled(candidate)
        _ensure_local_surfaces(candidate)
        _validate_all_storage(candidate)
        session = _load_active_local(candidate)
        try:
            judged = JudgmentOutcome(outcome)
        except (TypeError, ValueError):
            _reject("invalid_local_judgment", "local judgment outcome is invalid")
        command = ApplyLocalJudgment(
            session_id=session.session_id,
            command_id=_next_local_command_id(session),
            logical_month=_world_month(candidate),
            expected_holder_id=session.holder_id,
            outcome=judged,
            concern_code=concern_code,
        )
        evolved, _ = handle_local_cooperation(candidate, session, command)
        return _archive_or_store_local(candidate, evolved)

    return _atomic(world, operation)


def request_local_cooperation(world: dict[str, Any]) -> dict[str, Any]:
    def operation(candidate: dict[str, Any]) -> dict[str, Any]:
        _require_enabled(candidate)
        _ensure_local_surfaces(candidate)
        _validate_all_storage(candidate)
        session = _load_active_local(candidate)
        command = RequestLocalCooperation(
            session_id=session.session_id,
            command_id=_next_local_command_id(session),
            logical_month=_world_month(candidate),
            expected_holder_id=session.holder_id,
        )
        evolved, _ = handle_local_cooperation(candidate, session, command)
        return _archive_or_store_local(candidate, evolved)

    return _atomic(world, operation)


def abandon_local_cooperation(world: dict[str, Any]) -> dict[str, Any]:
    """Archive the active session, including a stale-holder recovery event."""

    def operation(candidate: dict[str, Any]) -> dict[str, Any]:
        _require_enabled(candidate)
        _ensure_local_surfaces(candidate)
        _validate_all_storage(candidate)
        session = _load_active_local(candidate)
        command = AbandonLocalCooperation(
            session_id=session.session_id,
            command_id=_next_local_command_id(session),
            logical_month=_world_month(candidate),
            expected_holder_id=session.holder_id,
        )
        evolved, _ = handle_local_cooperation(candidate, session, command)
        return _archive_or_store_local(candidate, evolved)

    return _atomic(world, operation)


def execute_deliberation_command(world: dict[str, Any], command: str) -> dict[str, Any]:
    """Parse the backend-only WP07B commands without changing Player/UI schemas."""

    parts = command.strip().split()
    if parts[:3] == ["廷议", "发起", "清丈"] and len(parts) == 4:
        return start_qingzhang_deliberation(world, target_region_id=parts[3])
    if parts == ["廷议", "开放游说"]:
        return open_qingzhang_lobbying(world)
    if parts[:2] == ["廷议", "谈话"] and len(parts) == 5:
        return judge_central_official(
            world,
            seat_id=parts[2],
            outcome=parts[3],
            reason_code=parts[4],
        )
    if parts == ["廷议", "召开"]:
        return convene_qingzhang_council(world)
    if parts == ["廷议", "表决"]:
        return resolve_qingzhang_vote(world)
    if parts == ["廷议", "中旨强推"]:
        return bypass_qingzhang(world)
    if parts == ["廷议", "搁置"]:
        return shelve_qingzhang(world)
    if parts[:3] == ["地方协作", "发起", "清丈"] and len(parts) == 4:
        return start_local_cooperation_session(
            world,
            policy_kind="land_survey",
            target_region_id=parts[3],
        )
    if parts[:2] == ["地方协作", "谈话"] and len(parts) == 3:
        return talk_to_local_official(world, argument_code=parts[2])
    if parts == ["地方协作", "请行"]:
        return request_local_cooperation(world)
    if parts == ["地方协作", "放弃"]:
        return abandon_local_cooperation(world)
    _reject("unknown_deliberation_command", "无法识别廷议/地方协作命令。")


__all__ = [
    "ACTIVE_LOCAL_KEY",
    "LOCAL_GRANTS_KEY",
    "LOCAL_HISTORY_KEY",
    "MingDeliberationError",
    "active_local_assistance_matches",
    "abandon_local_cooperation",
    "archive_matching_local_assistance_after_execution",
    "apply_central_judgment",
    "apply_policy_judgment",
    "apply_local_judgment",
    "bypass_policy_authorization",
    "bypass_qingzhang",
    "convene_central_council",
    "convene_policy_council",
    "convene_qingzhang_council",
    "execute_deliberation_command",
    "judge_central_official",
    "open_policy_lobbying",
    "open_qingzhang_lobbying",
    "request_local_cooperation",
    "resolve_policy_vote",
    "resolve_qingzhang_vote",
    "shelve_policy_deliberation",
    "shelve_qingzhang",
    "start_local_cooperation_session",
    "start_local_assistance_session",
    "start_operation_local_cooperation",
    "start_policy_deliberation",
    "start_qingzhang_deliberation",
    "talk_to_local_official",
    "validate_local_world_state",
    "validate_shared_grant_consumption_ledger",
]
