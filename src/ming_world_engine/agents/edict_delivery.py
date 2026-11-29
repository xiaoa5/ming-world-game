"""Deterministic edict delivery queue for approved court commands.

Delivery records are simulation communication state. Issuing an edict records
that the court approved a command and calculates when it reaches its target; it
does not execute the command or mutate fiscal, military, region, or action
state.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

from ming_world_engine.domain.regions import canonical_region_id
from ming_world_engine.domain.symbols import to_core_action_kind, to_core_army_id, to_core_region_id
from ming_world_engine.rules.army_actions import find_army_id
from ming_world_engine.rules.region_control import is_hostile_controlled_ming_region

from .messages import (
    CONTESTED_DELAY_PENALTY,
    HOSTILE_CONTROLLED_DELAY_PENALTY,
    REGION_REPORT_DELAY,
)
from .provenance import SOURCE_VALIDATED_EDICT, TRUTH_VERIFIED


@dataclass(frozen=True)
class EdictDeliveryRecord:
    id: str
    issued_month: int
    due_month: int
    command: str
    target_region: str | None
    source: str
    approval_path: str
    status: str
    title: str
    source_dialogue_id: str | None
    payload: dict[str, Any]
    core_action_kind: str | None = None
    core_target_id: str | None = None
    core_actor_id: str | None = None
    core_command: dict[str, Any] | None = None
    source_kind: str | None = None
    truth_status: str | None = None
    system_verified: bool | None = None


def ensure_edict_delivery_state(world: dict[str, Any]) -> None:
    """Ensure delivery containers exist without touching other world state."""

    if not isinstance(world.get("edict_queue"), list):
        world["edict_queue"] = []
    if not isinstance(world.get("edict_log"), list):
        world["edict_log"] = []


def _core_army_or_none(value: str | None) -> str | None:
    if not value:
        return None
    try:
        return to_core_army_id(str(value))
    except ValueError:
        return None


def _core_region_or_none(value: str | None) -> str | None:
    if not value:
        return None
    try:
        return to_core_region_id(str(value))
    except ValueError:
        return None


def command_to_core_command(command: str, world: dict[str, Any] | None = None) -> dict[str, Any]:
    """Translate an existing command string into symbolic CoreID command data."""

    del world
    from ming_sketch import parse_action

    action = parse_action(str(command))
    core_action_kind = to_core_action_kind(action.kind)
    core_actor_id = _core_army_or_none(action.actor)
    core_region_id = _core_region_or_none(action.province)
    core_target_army_id = _core_army_or_none(action.target)
    core_target_id = core_region_id or core_target_army_id or core_actor_id
    core_command: dict[str, Any] = {
        "kind": core_action_kind,
        "target": core_target_id,
        "action_kind": core_action_kind,
        "core_target_id": core_target_id,
    }
    if core_region_id:
        core_command["core_region_id"] = core_region_id
    if core_actor_id:
        core_command["core_actor_id"] = core_actor_id
    if core_target_army_id:
        core_command["core_target_army_id"] = core_target_army_id
    if int(action.amount or 0):
        core_command["amount"] = int(action.amount)
    return core_command


def edict_to_dict(edict: EdictDeliveryRecord | dict[str, Any]) -> dict[str, Any]:
    if isinstance(edict, EdictDeliveryRecord):
        data = asdict(edict)
    else:
        data = dict(edict)
    data["id"] = str(data.get("id", ""))
    data["issued_month"] = int(data.get("issued_month", 0))
    data["due_month"] = int(data.get("due_month", data["issued_month"]))
    data["command"] = str(data.get("command", ""))
    target_region = data.get("target_region")
    data["target_region"] = str(target_region) if target_region else None
    data["source"] = str(data.get("source", ""))
    data["approval_path"] = str(data.get("approval_path", ""))
    data["status"] = str(data.get("status", "pending"))
    data["title"] = str(data.get("title", ""))
    source_dialogue_id = data.get("source_dialogue_id")
    data["source_dialogue_id"] = str(source_dialogue_id) if source_dialogue_id else None
    data["payload"] = dict(data.get("payload") or {})
    if "executed_month" in data and data["executed_month"] is not None:
        data["executed_month"] = int(data["executed_month"])
    if not data.get("core_command"):
        try:
            data["core_command"] = command_to_core_command(data["command"])
        except (TypeError, ValueError):
            data["core_command"] = None
    if isinstance(data.get("core_command"), dict):
        core_command = dict(data["core_command"])
        data["core_action_kind"] = data.get("core_action_kind") or core_command.get("action_kind") or core_command.get("kind")
        data["core_target_id"] = data.get("core_target_id") or core_command.get("core_target_id") or core_command.get("target")
        data["core_actor_id"] = data.get("core_actor_id") or core_command.get("core_actor_id")
        data["core_command"] = core_command
    else:
        data["core_action_kind"] = data.get("core_action_kind")
        data["core_target_id"] = data.get("core_target_id")
        data["core_actor_id"] = data.get("core_actor_id")
    data["source_kind"] = str(data.get("source_kind") or SOURCE_VALIDATED_EDICT)
    data["truth_status"] = str(data.get("truth_status") or TRUTH_VERIFIED)
    data["system_verified"] = bool(True if data.get("system_verified") is None else data["system_verified"])
    return data


def attach_core_ids_to_edict(edict: EdictDeliveryRecord | dict[str, Any], world: dict[str, Any] | None = None) -> dict[str, Any]:
    """Return an edict record enriched with symbolic CoreID fields."""

    del world
    return edict_to_dict(edict)


def symbolic_edict_payload(edict: EdictDeliveryRecord | dict[str, Any]) -> dict[str, Any]:
    """Return decision-safe edict metadata without the canonical command string."""

    data = edict_to_dict(edict)
    core_command = dict(data.get("core_command") or {})
    action: dict[str, Any] = {"kind": data.get("core_action_kind")}
    if core_command.get("core_region_id"):
        action["region"] = core_command["core_region_id"]
    if core_command.get("core_actor_id"):
        action["army"] = core_command["core_actor_id"]
        action["actor_army"] = core_command["core_actor_id"]
    if core_command.get("core_target_army_id"):
        action["target_army"] = core_command["core_target_army_id"]
    if "amount" in core_command:
        action["amount"] = int(core_command["amount"])
    payload = {
        "id": data["id"],
        "issued_month": data["issued_month"],
        "due_month": data["due_month"],
        "status": data["status"],
        "source_kind": data.get("source_kind") or SOURCE_VALIDATED_EDICT,
        "truth_status": data.get("truth_status") or TRUTH_VERIFIED,
        "system_verified": bool(data.get("system_verified")),
        "approval_path_kind": "court_approval",
        "core_action_kind": data.get("core_action_kind"),
        "core_target_id": data.get("core_target_id"),
        "core_actor_id": data.get("core_actor_id"),
        "core_command": core_command,
        "action": {key: value for key, value in action.items() if value not in (None, "")},
    }
    if "amount" in core_command:
        payload["amount"] = int(core_command["amount"])
    return payload


def next_edict_id(world: dict[str, Any], prefix: str = "edict") -> str:
    ensure_edict_delivery_state(world)
    month = int(world.get("month", 0))
    ordinal = len(world["edict_queue"]) + len(world["edict_log"]) + 1
    return f"{prefix}-{month:04d}-{ordinal:04d}"


def _army_location(world: dict[str, Any], name_or_id: str | None) -> str | None:
    if not name_or_id:
        return None
    try:
        army_id = find_army_id(world, name_or_id)
    except ValueError:
        return None
    army = world.get("armies", {}).get(army_id, {})
    if not isinstance(army, dict):
        return None
    location = army.get("location")
    return canonical_region_id(str(location)) if location else None


def target_region_for_command(world: dict[str, Any], command: str) -> str | None:
    """Detect the likely delivery target for an existing command string."""

    from ming_sketch import parse_action

    try:
        action = parse_action(command)
    except ValueError:
        return None

    if action.kind in {"空过", "help", "quit"}:
        return None
    if action.kind in {"练兵", "配械", "补给"}:
        return _army_location(world, action.actor)
    if action.kind == "攻击":
        attacker_location = _army_location(world, action.actor)
        defender_location = _army_location(world, action.target)
        if attacker_location and attacker_location == defender_location:
            return attacker_location
        return attacker_location or defender_location
    if action.province:
        return canonical_region_id(action.province)
    return None


def edict_delivery_delay_months(world: dict[str, Any], target_region: str | None) -> int:
    """Return deterministic first-version court-to-target delivery delay."""

    if not target_region:
        return 0
    region_id = canonical_region_id(str(target_region))
    delay = REGION_REPORT_DELAY.get(region_id, 1)
    region = world.get("regions", {}).get(region_id, {})
    if isinstance(region, dict) and region.get("mode") == "contested":
        delay += CONTESTED_DELAY_PENALTY
    if is_hostile_controlled_ming_region(world, region_id):
        delay += HOSTILE_CONTROLLED_DELAY_PENALTY
    return max(0, int(delay))


def issue_edict_commands(
    world: dict[str, Any],
    commands: list[str],
    *,
    source: str,
    approval_path: str,
    title: str = "",
    source_dialogue_id: str | None = None,
    payload: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Record approved commands as delivery records without executing them."""

    ensure_edict_delivery_state(world)
    clean_commands = [command.strip() for command in commands if command.strip()]
    if not clean_commands:
        raise ValueError("cannot issue empty edict commands")

    issued: list[dict[str, Any]] = []
    month = int(world.get("month", 0))
    for command in clean_commands:
        target_region = target_region_for_command(world, command)
        delay = edict_delivery_delay_months(world, target_region)
        record = edict_to_dict(
            EdictDeliveryRecord(
                id=next_edict_id(world),
                issued_month=month,
                due_month=month + delay,
                command=command,
                target_region=target_region,
                source=source,
                approval_path=approval_path,
                status="pending",
                title=title,
                source_dialogue_id=source_dialogue_id,
                payload=dict(payload or {}),
                source_kind=SOURCE_VALIDATED_EDICT,
                truth_status=TRUTH_VERIFIED,
                system_verified=True,
            )
        )
        world["edict_queue"].append(record)
        issued.append(record)

    if issued:
        from .fact_triples import append_facts, facts_from_issued_edict

        for edict in issued:
            append_facts(world, facts_from_issued_edict(edict))
    return issued


def due_edicts(world: dict[str, Any], month: int | None = None) -> list[dict[str, Any]]:
    """Return due edicts without mutating the queue."""

    ensure_edict_delivery_state(world)
    current_month = int(world.get("month", 0) if month is None else month)
    return [
        edict_to_dict(raw)
        for raw in world["edict_queue"]
        if str(edict_to_dict(raw).get("status", "pending")) == "pending"
        and int(edict_to_dict(raw).get("due_month", 0)) <= current_month
    ]


def consume_due_edicts(
    world: dict[str, Any],
    edict_ids: list[str],
    month: int | None = None,
) -> list[dict[str, Any]]:
    """Move selected due edicts into the execution log after step succeeds."""

    ensure_edict_delivery_state(world)
    current_month = int(world.get("month", 0) if month is None else month)
    wanted = {str(item) for item in edict_ids}
    consumed: list[dict[str, Any]] = []
    pending: list[dict[str, Any]] = []
    for raw in world["edict_queue"]:
        edict = edict_to_dict(raw)
        if (
            edict["id"] in wanted
            and edict["status"] == "pending"
            and int(edict["due_month"]) <= current_month
        ):
            edict["status"] = "executed"
            edict["executed_month"] = current_month
            consumed.append(edict)
        else:
            pending.append(edict)

    if consumed:
        world["edict_log"].extend(consumed)
        from .fact_triples import append_facts, facts_from_executed_edict

        for edict in consumed:
            append_facts(world, facts_from_executed_edict(edict))
    world["edict_queue"] = pending
    return consumed


__all__ = [
    "EdictDeliveryRecord",
    "attach_core_ids_to_edict",
    "command_to_core_command",
    "consume_due_edicts",
    "due_edicts",
    "edict_delivery_delay_months",
    "edict_to_dict",
    "ensure_edict_delivery_state",
    "issue_edict_commands",
    "next_edict_id",
    "symbolic_edict_payload",
    "target_region_for_command",
]
