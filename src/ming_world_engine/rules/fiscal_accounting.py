from __future__ import annotations

from typing import Any


FISCAL_ACTION_EFFECT_RECORD = "action_effect"
FISCAL_TREASURY_FLOW_RECORD = "treasury_flow"


def _ledger_add(world: dict, key: str, amount: float) -> None:
    """Accumulate a named fiscal bucket without losing post-economy effects.

    Normal player actions run while ``step`` owns ``_fiscal_work``. Campaign
    decisions, however, happen after ``run_economy`` has finalized and removed
    that workspace. In that phase the same named amount belongs in
    ``last_fiscal`` rather than in a new orphan workspace that the next step
    would overwrite.
    """

    work = world.get("_fiscal_work")
    if isinstance(work, dict):
        work[key] = float(work.get(key, 0.0)) + float(amount)
        return
    fiscal = world.setdefault("last_fiscal", {})
    fiscal[key] = float(fiscal.get(key, 0.0)) + float(amount)


def _account_balance(world: dict[str, Any], account: str) -> float:
    if account == "ming":
        return float(world.get("treasury", 0.0))
    prefix = "power:"
    if account.startswith(prefix):
        power_id = account[len(prefix) :]
        power = world.get("powers", {}).get(power_id)
        if isinstance(power, dict):
            return float(power.get("treasury", 0.0))
    raise ValueError(f"unknown fiscal account: {account}")


def _next_transfer_id(world: dict[str, Any], channel: str) -> str:
    """Return a deterministic per-month transfer id without clocks or UUIDs."""

    month = int(world.get("month", 0))
    ordinal = 1 + sum(
        1
        for entry in world.get("fiscal_effect_log", []) or []
        if isinstance(entry, dict)
        and entry.get("record_kind") == FISCAL_TREASURY_FLOW_RECORD
        and entry.get("channel") == channel
        and int(entry.get("month", -1)) == month
        and entry.get("transfer_id")
    )
    return f"{channel}:{month}:{ordinal}"


def _record_treasury_flow(
    world: dict[str, Any],
    *,
    account: str,
    channel: str,
    delta: float,
    source_kind: str,
    source_id: str,
    transfer_id: str | None = None,
    counterparty_account: str | None = None,
    counterparty_delta: float | None = None,
    region_id: str | None = None,
    route_id: str | None = None,
    campaign_id: str | None = None,
    day: int | None = None,
    choice: str | None = None,
    ledger_key: str | None = None,
) -> dict[str, Any] | None:
    """Append one named, JSON-serializable treasury-flow record.

    The stock mutation is deliberately performed by the owning rule first;
    this helper records the actual resulting delta and updates the named
    monthly/finalized fiscal bucket. Zero-value paths do not create fake rows.
    """

    delta = float(delta)
    if abs(delta) <= 1e-12:
        return None

    account_after = _account_balance(world, account)
    account_before = account_after - delta
    central_after = float(world.get("treasury", 0.0))
    central_delta = delta if account == "ming" else 0.0
    central_before = central_after - central_delta
    if ledger_key:
        _ledger_add(world, ledger_key, abs(delta))
        if not isinstance(world.get("_fiscal_work"), dict):
            world.setdefault("last_fiscal", {})["ending_treasury"] = central_after

    rounded_delta = round(delta, 4)
    entry: dict[str, Any] = {
        "record_kind": FISCAL_TREASURY_FLOW_RECORD,
        "month": int(world.get("month", 0)),
        "account": account,
        "channel": str(channel),
        "delta": rounded_delta,
        "account_balance_before": round(account_before, 4),
        "account_balance_after": round(account_after, 4),
        "source_kind": str(source_kind),
        "source_id": str(source_id),
        "transfer_id": transfer_id,
        "counterparty_account": counterparty_account,
        "counterparty_delta": (
            round(float(counterparty_delta), 4) if counterparty_delta is not None else None
        ),
        "campaign_id": campaign_id,
        "day": int(day) if day is not None else None,
        "choice": choice,
        "region_id": region_id,
        "route_id": route_id,
        # Compatibility with the established fiscal-effect telemetry shape.
        "action_kind": str(channel),
        "target_region": region_id,
        "treasury_before": round(central_before, 4),
        "treasury_after": round(central_after, 4),
        "tax_base_before": None,
        "tax_base_after": None,
        "leakage_before": None,
        "leakage_after": None,
        "unrest_before": None,
        "unrest_after": None,
        "delta_treasury": round(central_delta, 4),
        "delta_tax_base": None,
        "delta_leakage": None,
        "delta_unrest": None,
    }
    world.setdefault("fiscal_effect_log", []).append(entry)
    return entry


def _account_rule_fiscal_deltas(world: dict, treasury_before: float) -> None:
    """Record treasury changes caused after the monthly fiscal ledger was finalized."""

    delta = world["treasury"] - treasury_before
    fiscal = world.setdefault("last_fiscal", {})
    fiscal["rule_effects"] = fiscal.get("rule_effects", 0.0) + delta
    fiscal["ending_treasury"] = world["treasury"]


__all__ = [
    "FISCAL_ACTION_EFFECT_RECORD",
    "FISCAL_TREASURY_FLOW_RECORD",
    "_account_rule_fiscal_deltas",
    "_ledger_add",
    "_next_transfer_id",
    "_record_treasury_flow",
]
