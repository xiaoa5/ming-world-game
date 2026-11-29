"""Static V2 continuation bindings; never current action availability.

All checks observe detached decoded owners. Existing ledger validators replay
into temporary check values only; their canonicalized returns never replace
saved maps, grant state or history. No judgment/command is applied to the game.
"""
from __future__ import annotations

import re
from typing import Any

from ming_world_engine.domain.action_parser import parse_action
from ming_world_engine.domain.symbols import CORE_ACTION_IDS, ACTION_CORE_IDS
from ming_world_engine.player.actions import required_action_fields
from ming_world_engine.ui.click_edicts import ALLOWED_CLICK_KINDS
from ming_world_engine.court.personnel import PERSONNEL_ACTION_IDS
from ming_world_engine.delegation.reducer import validate_delegation_state
from ming_world_engine.deliberation.central_authorization import validate_central_world_state
from ming_world_engine.deliberation.runtime import (
    validate_local_world_state, validate_shared_grant_consumption_ledger,
)
from .save_codec import SaveCodecError


def _counter(next_value: int, values: list[str], prefix: str, width: int, *, opaque_ids: bool = False) -> None:
    numbers = []
    for value in values:
        if type(value) is not str or not re.fullmatch(re.escape(prefix) + r"[0-9]+", value):
            if opaque_ids and type(value) is str and value:
                continue  # An explicit caller-supplied ticket ID cannot collide.
            raise SaveCodecError("saved continuation identifier is invalid")
        number = int(value[len(prefix):])
        if number < 1 or value != f"{prefix}{number:0{width}d}":
            raise SaveCodecError("saved continuation identifier is noncanonical")
        numbers.append(number)
    if len(set(values)) != len(values) or (numbers and next_value <= max(numbers)):
        raise SaveCodecError("saved continuation counter would reuse a retained identifier")


def validate_decoded_continuation(values: dict[str, Any]) -> None:
    world = values["state/world.json"]["world"]
    player = values["state/player_session.json"]
    if "delegated_command" in world:
        validate_delegation_state(world["delegated_command"])
    validate_central_world_state(world)
    validate_local_world_state(world)
    validate_shared_grant_consumption_ledger(world)
    rows = player["pending_orders"]
    _counter(player["next_queue_number"], [row["queue_id"] for row in rows], "q-", 4)
    for row in rows:
        kind = CORE_ACTION_IDS.get(row["action_id"])
        parsed = parse_action(row["canonical_command"])
        payload = row["structured_payload"]
        fields = required_action_fields(kind) if kind is not None else ()
        if (kind is None or (kind not in ALLOWED_CLICK_KINDS and row["action_id"] not in PERSONNEL_ACTION_IDS)
                or ACTION_CORE_IDS.get(parsed.kind) != row["action_id"] or row["label"] != kind or set(payload) != set(fields)):
            raise SaveCodecError("queued action identity differs from its saved command/payload")
        for key in fields:
            value = payload[key]
            if key == "amount":
                if type(value) is not int or value != parsed.amount:
                    raise SaveCodecError("queued amount differs from its command")
            elif key == "region" and value != parsed.province:
                raise SaveCodecError("queued region differs from its command")
            elif key in {"army", "target"}:
                reference = parsed.actor if key == "army" else parsed.target
                if reference != value:
                    army = world.get("armies", {}).get(value)
                    # A removed army can leave a valid historical pending row.
                    # Do not invent its past display alias or recheck reach.
                    if army is not None and reference != str(army.get("name") or army.get("id", "")):
                        raise SaveCodecError("queued army identity differs from its command")
    court = values["runtime/court.json"]
    court_turns = [turn for turns in court["conversations"].values() for turn in turns]
    _counter(court["next_turn_number"], [turn["turn_id"] for turn in court_turns], "court-turn-", 6)
    ticket_ids = [row["ticket_id"] for row in court["ticket_history"]]
    if court["ticket_private"] is not None:
        ticket_ids.append(court["ticket_private"].ticket_id)
    _counter(court["next_ticket_number"], list(dict.fromkeys(ticket_ids)), "court-ticket-", 6, opaque_ids=True)
    deliberation = values["runtime/deliberation.json"]
    turns = [turn for field in ("central_conversations", "local_conversations")
             for thread in deliberation[field].values() for turn in thread]
    _counter(deliberation["next_turn_number"], [turn["turn_id"] for turn in turns], "deliberation-turn-", 6)
    by_id = {turn["turn_id"]: turn for turn in turns}
    central_records = list(world.get("central_deliberation_history", []))
    if world.get("active_central_deliberation") is not None:
        central_records.append(world["active_central_deliberation"])
    policies = {record["session_id"]: record["state"]["grant_scope"]["target_ids"][0]
        for record in central_records
        if record["state"]["grant_scope"]["kind"] == "policy"
        and len(record["state"]["grant_scope"]["target_ids"]) == 1}
    for turn_id, trace in deliberation["source_traces"].items():
        turn = by_id[turn_id]
        if turn["seat_id"] is None or trace.office_id != turn["seat_id"]:
            raise SaveCodecError("saved source trace differs from its central official turn")
        if turn["session_id"] in policies and trace.issue_id != policies[turn["session_id"]]:
            raise SaveCodecError("saved source trace differs from its retained policy session")
    delegation = values["runtime/delegation.json"]
    numbers = [turn["turn_number"] for thread in delegation["conversations"].values() for turn in thread]
    if len(set(numbers)) != len(numbers) or (numbers and delegation["next_turn_number"] <= max(numbers)):
        raise SaveCodecError("delegation continuation counter would reuse a retained turn")
