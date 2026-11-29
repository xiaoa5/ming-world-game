"""Pure row builders for Debug UI tables.

These helpers must not mutate world state, call Streamlit, call LLM providers,
or execute simulation rules.
"""

from __future__ import annotations

from typing import Any


def build_month_execution_raw(
    due_commands: list[str],
    pending_orders: list[str],
    order_text: str,
) -> str:
    """Build the command string for one manual month execution."""

    commands = [
        *(command.strip() for command in due_commands if command.strip()),
        *(command.strip() for command in pending_orders if command.strip()),
    ]
    if order_text.strip():
        commands.append(order_text.strip())
    return "; ".join(commands) if commands else "空过"


def build_proposal_history_rows(history: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Format proposal history newest-first for display/tests."""

    rows: list[dict[str, Any]] = []
    for item in reversed(history):
        rows.append(
            {
                "month": item.get("month", ""),
                "advisor": item.get("advisor", ""),
                "question": item.get("question", ""),
                "title": item.get("title", ""),
                "actions": "；".join(item.get("actions", [])),
                "status": item.get("status", ""),
                "provider": item.get("provider", ""),
                "model": item.get("model", ""),
                "error": item.get("error", ""),
            }
        )
    return rows


def build_ticket_history_rows(history: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Format Grand Secretary ticket history newest-first for display/tests."""

    rows: list[dict[str, Any]] = []
    for item in reversed(history):
        rows.append(
            {
                "month": item.get("month", ""),
                "title": item.get("title", ""),
                "question": item.get("question", ""),
                "recommended": "；".join(item.get("recommended_actions", [])),
                "status": item.get("status", ""),
                "approval_path": item.get("approval_path", ""),
                "provider": item.get("provider", ""),
                "model": item.get("model", ""),
                "error": item.get("error", ""),
            }
        )
    return rows


def build_local_official_history_rows(history: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Format local official Q&A history newest-first for display/tests."""

    rows: list[dict[str, Any]] = []
    for item in reversed(history):
        rows.append(
            {
                "month": item.get("month", ""),
                "official": item.get("official", ""),
                "region": item.get("region", ""),
                "question": item.get("question", ""),
                "due_month": item.get("due_month", ""),
                "delay": item.get("delay", ""),
                "status": item.get("status", ""),
                "provider": item.get("provider", ""),
                "model": item.get("model", ""),
                "error": item.get("error", ""),
            }
        )
    return rows


def build_message_rows(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Format court messages for display/tests without provider imports."""

    rows: list[dict[str, Any]] = []
    for message in sorted(
        messages,
        key=lambda item: (item.get("due_month", 0), item.get("id", "")),
    ):
        payload = message.get("payload", {}) if isinstance(message.get("payload"), dict) else {}
        rows.append(
            {
                "id": message.get("id", ""),
                "created": message.get("created_month", ""),
                "due": message.get("due_month", ""),
                "source": message.get("source", ""),
                "channel": message.get("channel", ""),
                "region": message.get("region_id", ""),
                "title": message.get("title", ""),
                "status": payload.get("report_status", ""),
                "provider": payload.get("provider", ""),
                "visible": bool(message.get("visible", True)),
            }
        )
    return rows


def build_edict_rows(edicts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Format edict delivery records for Debug UI tables."""

    rows: list[dict[str, Any]] = []
    for edict in sorted(
        edicts,
        key=lambda item: (int(item.get("due_month", 0)), str(item.get("id", ""))),
    ):
        rows.append(
            {
                "id": edict.get("id", ""),
                "issued": edict.get("issued_month", ""),
                "due": edict.get("due_month", ""),
                "executed": edict.get("executed_month", ""),
                "command": edict.get("command", ""),
                "target": edict.get("target_region", ""),
                "source": edict.get("source", ""),
                "approval_path": edict.get("approval_path", ""),
                "status": edict.get("status", ""),
                "title": edict.get("title", ""),
            }
        )
    return rows


def build_power_agent_log_rows(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Format power-agent runtime logs newest-first."""

    rows: list[dict[str, Any]] = []
    for item in reversed(items):
        rows.append(
            {
                "month": item.get("month", ""),
                "agent": item.get("agent_id", ""),
                "policy": item.get("policy", ""),
                "intent": item.get("intent_kind", ""),
                "army": item.get("army_id", ""),
                "target_region": item.get("target_region_id", ""),
                "target_army": item.get("target_army_id", ""),
                "ok": bool(item.get("ok", False)),
                "executed": bool(item.get("executed", False)),
                "message": item.get("message", ""),
                "errors": "; ".join(item.get("errors", []) or []),
                "warnings": "; ".join(item.get("warnings", []) or []),
                "risk": item.get("risk", ""),
                "tags": "; ".join(item.get("rationale_tags", []) or []),
                "provider": item.get("provider", ""),
                "model": item.get("model", ""),
            }
        )
    return rows


def build_observer_log_rows(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Format observer month summaries newest-first."""

    rows: list[dict[str, Any]] = []
    for item in reversed(items):
        rows.append(
            {
                "month": f"{item.get('month_start', '')}->{item.get('month_end', '')}",
                "ming_ticket": "ok" if item.get("ming_ticket_ok") else "no",
                "issued": item.get("ming_issued_edict_count", 0),
                "executed_edicts": item.get("ming_executed_edict_count", 0),
                "houjin": item.get("houjin_intent_kind") or "",
                "houjin_ok": "yes" if item.get("houjin_ok") else "no",
                "houjin_executed": "yes" if item.get("houjin_executed") else "no",
                "treasury": item.get("treasury", ""),
                "frontier_pressure": item.get("frontier_pressure", ""),
                "rebel_peak": item.get("rebel_peak", ""),
                "notes": "；".join(item.get("notes", []) or []),
            }
        )
    return rows


def build_dialogue_rows(dialogues: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Format dialogue records newest-first for display/tests."""

    rows: list[dict[str, Any]] = []
    for item in reversed(dialogues):
        rows.append(
            {
                "id": item.get("id", ""),
                "month": item.get("month", ""),
                "scene": item.get("scene_kind", ""),
                "speaker": item.get("speaker_name", ""),
                "speaker_id": item.get("speaker_id", ""),
                "subject": item.get("subject_id", "") or item.get("region_id", ""),
                "channel": item.get("channel", ""),
                "question": item.get("question", ""),
                "answer": item.get("answer", ""),
                "provider": item.get("provider", ""),
                "error": item.get("error", ""),
            }
        )
    return rows


def build_memory_rows(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Format memory items newest-first for display/tests."""

    rows: list[dict[str, Any]] = []
    for item in reversed(items):
        rows.append(
            {
                "id": item.get("id", ""),
                "month": item.get("month", ""),
                "kind": item.get("kind", ""),
                "subject": item.get("subject", ""),
                "speaker_id": item.get("speaker_id", ""),
                "summary": item.get("summary", ""),
                "confidence": item.get("confidence", ""),
                "status": item.get("status", ""),
                "source_dialogue_id": item.get("source_dialogue_id", ""),
            }
        )
    return rows


__all__ = [
    "build_dialogue_rows",
    "build_edict_rows",
    "build_local_official_history_rows",
    "build_memory_rows",
    "build_message_rows",
    "build_month_execution_raw",
    "build_observer_log_rows",
    "build_power_agent_log_rows",
    "build_proposal_history_rows",
    "build_ticket_history_rows",
]
