"""Court message queue helpers for LLM-first communication surfaces.

Messages are simulation state: asking a local official can enqueue or deliver a
report, but it must not mutate fiscal, military, region, or action state.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

from ming_world_engine.domain.regions import canonical_region_id
from ming_world_engine.domain.symbols import to_core_entity_id, to_core_region_id
from ming_world_engine.rules.region_control import is_hostile_controlled_ming_region

from .provenance import (
    SOURCE_REPORTED,
    TRUTH_REPORTED,
    system_verified_for_source,
    truth_status_for_source,
)


@dataclass
class CourtMessage:
    id: str
    created_month: int
    due_month: int
    source: str
    target: str
    channel: str
    region_id: str | None
    title: str
    content: str
    payload: dict[str, Any]
    visible: bool = True
    core_region_id: str | None = None
    core_source_id: str | None = None
    core_target_id: str | None = None
    safe_payload_tags: list[str] | None = None
    source_kind: str | None = None
    truth_status: str | None = None
    system_verified: bool | None = None


REGION_REPORT_DELAY: dict[str, int] = {
    "北直隶/京师": 0,
    "山海关": 0,
    "蓟镇": 0,
    "宣大": 0,
    "山西": 0,
    "山东": 0,
    "河南": 0,
    "陕西": 1,
    "四川": 1,
    "湖广": 1,
    "江南/南直隶": 1,
    "江淮/淮扬": 1,
    "辽东/关宁": 1,
    "东江/皮岛": 1,
}

DEFAULT_REPORT_DELAY = 1
CONTESTED_DELAY_PENALTY = 1
HOSTILE_CONTROLLED_DELAY_PENALTY = 2


def ensure_message_state(world: dict[str, Any]) -> None:
    """Ensure the world has message containers without touching other state."""

    if not isinstance(world.get("message_queue"), list):
        world["message_queue"] = []
    if not isinstance(world.get("message_log"), list):
        world["message_log"] = []


def communication_delay_months(
    world: dict[str, Any],
    source_region: str | None,
    target: str = "court",
) -> int:
    """Return the first-version fixed-table report delay to court.

    Contested and hostile-controlled regions add friction. Hostile-controlled
    reports are treated as stale/late rather than as reliable live telemetry.
    """

    del target
    if not source_region:
        return DEFAULT_REPORT_DELAY

    region_id = canonical_region_id(str(source_region))
    delay = REGION_REPORT_DELAY.get(region_id, DEFAULT_REPORT_DELAY)
    region = world.get("regions", {}).get(region_id, {})
    if isinstance(region, dict) and region.get("mode") == "contested":
        delay += CONTESTED_DELAY_PENALTY
    if is_hostile_controlled_ming_region(world, region_id):
        delay += HOSTILE_CONTROLLED_DELAY_PENALTY
    return max(0, int(delay))


def next_message_id(world: dict[str, Any], prefix: str = "msg") -> str:
    ensure_message_state(world)
    month = int(world.get("month", 0))
    ordinal = len(world["message_queue"]) + len(world["message_log"]) + 1
    return f"{prefix}-{month:04d}-{ordinal:04d}"


def _core_id(value: object) -> str | None:
    core_id, _kind = to_core_entity_id(str(value or ""))
    return core_id


def _safe_payload_tags(message: dict[str, Any]) -> list[str]:
    tags = {str(message.get("channel", "")), f"visible:{bool(message.get('visible', True))}"}
    payload = message.get("payload", {}) if isinstance(message.get("payload"), dict) else {}
    status = payload.get("status") or payload.get("report_status")
    if status:
        tags.add(f"status:{status}")
    if int(message.get("due_month", 0)) > int(message.get("created_month", 0)):
        tags.add("delayed")
    if message.get("region_id"):
        tags.add("regional")
    return sorted(tag for tag in tags if tag)


def _provenance_defaults(data: dict[str, Any]) -> None:
    payload = data.get("payload", {}) if isinstance(data.get("payload"), dict) else {}
    source_kind = data.get("source_kind") or payload.get("source_kind") or SOURCE_REPORTED
    truth_status = data.get("truth_status") or payload.get("truth_status") or truth_status_for_source(
        str(source_kind), "reported"
    )
    if data.get("system_verified") is None:
        data["system_verified"] = bool(system_verified_for_source(str(source_kind), str(truth_status)))
    else:
        data["system_verified"] = bool(data["system_verified"])
    data["source_kind"] = str(source_kind)
    data["truth_status"] = str(truth_status)


def attach_core_ids_to_message(message: CourtMessage | dict[str, Any]) -> dict[str, Any]:
    """Return a message dict enriched with symbolic CoreID fields."""

    data = asdict(message) if isinstance(message, CourtMessage) else dict(message)
    region_id = data.get("region_id")
    if region_id and not data.get("core_region_id"):
        try:
            data["core_region_id"] = to_core_region_id(str(region_id))
        except ValueError:
            data["core_region_id"] = None
    elif "core_region_id" not in data:
        data["core_region_id"] = None
    if not data.get("core_source_id"):
        data["core_source_id"] = _core_id(data.get("source"))
    if not data.get("core_target_id"):
        data["core_target_id"] = _core_id(data.get("target"))
    if not data.get("safe_payload_tags"):
        data["safe_payload_tags"] = _safe_payload_tags(data)
    else:
        data["safe_payload_tags"] = [str(item) for item in data.get("safe_payload_tags", [])]
    _provenance_defaults(data)
    return data


def message_to_dict(message: CourtMessage | dict[str, Any]) -> dict[str, Any]:
    if isinstance(message, CourtMessage):
        data = asdict(message)
    else:
        data = dict(message)
    data["id"] = str(data.get("id", ""))
    data["created_month"] = int(data.get("created_month", 0))
    data["due_month"] = int(data.get("due_month", data["created_month"]))
    data["source"] = str(data.get("source", ""))
    data["target"] = str(data.get("target", "court"))
    data["channel"] = str(data.get("channel", ""))
    region_id = data.get("region_id")
    data["region_id"] = str(region_id) if region_id else None
    data["title"] = str(data.get("title", ""))
    data["content"] = str(data.get("content", ""))
    data["payload"] = dict(data.get("payload") or {})
    data["visible"] = bool(data.get("visible", True))
    return attach_core_ids_to_message(data)


def symbolic_message_payload(message: CourtMessage | dict[str, Any]) -> dict[str, Any]:
    """Return decision-safe message metadata without title/content prose."""

    data = message_to_dict(message)
    return {
        "id": data["id"],
        "created_month": data["created_month"],
        "due_month": data["due_month"],
        "channel": data["channel"],
        "visible": data["visible"],
        "core_region_id": data.get("core_region_id"),
        "core_source_id": data.get("core_source_id"),
        "core_target_id": data.get("core_target_id"),
        "source_kind": data.get("source_kind"),
        "truth_status": data.get("truth_status", TRUTH_REPORTED),
        "system_verified": bool(data.get("system_verified")),
        "safe_payload_tags": list(data.get("safe_payload_tags", [])),
    }


def make_court_message(
    *,
    id: str,
    created_month: int,
    due_month: int,
    source: str,
    target: str = "court",
    channel: str,
    region_id: str | None,
    title: str,
    content: str,
    payload: dict[str, Any] | None = None,
    visible: bool = True,
    core_region_id: str | None = None,
    core_source_id: str | None = None,
    core_target_id: str | None = None,
    safe_payload_tags: list[str] | None = None,
    source_kind: str | None = None,
    truth_status: str | None = None,
    system_verified: bool | None = None,
) -> CourtMessage:
    return CourtMessage(
        id=id,
        created_month=int(created_month),
        due_month=int(due_month),
        source=source,
        target=target,
        channel=channel,
        region_id=region_id,
        title=title,
        content=content,
        payload=dict(payload or {}),
        visible=visible,
        core_region_id=core_region_id,
        core_source_id=core_source_id,
        core_target_id=core_target_id,
        safe_payload_tags=list(safe_payload_tags or []),
        source_kind=source_kind,
        truth_status=truth_status,
        system_verified=system_verified,
    )


def enqueue_message(
    world: dict[str, Any],
    message: CourtMessage | dict[str, Any],
) -> dict[str, Any]:
    """Append a message to the delivery queue and return the stored dict."""

    ensure_message_state(world)
    stored = message_to_dict(message)
    world["message_queue"].append(stored)
    return stored


def deliver_due_messages(world: dict[str, Any], month: int | None = None) -> list[dict[str, Any]]:
    """Move due messages from ``message_queue`` to ``message_log``."""

    ensure_message_state(world)
    current_month = int(world.get("month", 0) if month is None else month)
    delivered: list[dict[str, Any]] = []
    pending: list[dict[str, Any]] = []
    for raw in world["message_queue"]:
        message = message_to_dict(raw)
        if int(message.get("due_month", 0)) <= current_month:
            delivered.append(message)
        else:
            pending.append(message)

    if delivered:
        world["message_log"].extend(delivered)
        from .fact_triples import append_facts, facts_from_delivered_message

        for message in delivered:
            append_facts(world, facts_from_delivered_message(message))
    world["message_queue"] = pending
    return delivered


__all__ = [
    "CONTESTED_DELAY_PENALTY",
    "DEFAULT_REPORT_DELAY",
    "HOSTILE_CONTROLLED_DELAY_PENALTY",
    "REGION_REPORT_DELAY",
    "CourtMessage",
    "attach_core_ids_to_message",
    "communication_delay_months",
    "deliver_due_messages",
    "enqueue_message",
    "ensure_message_state",
    "make_court_message",
    "message_to_dict",
    "next_message_id",
    "symbolic_message_payload",
]
