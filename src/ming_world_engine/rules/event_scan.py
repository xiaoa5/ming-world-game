from __future__ import annotations

from ming_world_engine.rules.anchors import ensure_minimal_event_anchors
from ming_world_engine.rules.default_events import DEFAULT_EVENT_RULES
from ming_world_engine.rules.default_issues import DEFAULT_ISSUE_RULES
from ming_world_engine.rules.events import EventLogEntry, scan_event_rules
from ming_world_engine.rules.fiscal_accounting import _account_rule_fiscal_deltas
from ming_world_engine.rules.issues import scan_issue_rules
from ming_world_engine.rules.rebellion import _account_event_rebel_deltas
from ming_world_engine.rules.whatif_events import taiwan_expedition_event_scan_flags


def scan_default_rule_layers(world: dict) -> list[EventLogEntry]:
    """Scan live event and issue rules and account rule-driven rebel changes."""

    ensure_minimal_event_anchors(world)
    before_rebel_power = {
        name: province["rebel_power"] for name, province in world["provinces"].items()
    }
    treasury_before = world["treasury"]
    with taiwan_expedition_event_scan_flags(world):
        fired_events = scan_event_rules(world, DEFAULT_EVENT_RULES)
    fired_events.extend(scan_issue_rules(world, DEFAULT_ISSUE_RULES))
    _account_event_rebel_deltas(world, before_rebel_power)
    _account_rule_fiscal_deltas(world, treasury_before)
    return fired_events


__all__ = [
    "scan_default_rule_layers",
]
