"""Deterministic Historical Renderer v0 (PR-LR1).

Decision stays blind/symbolic. This renderer is EXPRESSION ONLY: it converts
locked, validated command bundles into short late-Ming-style player-facing prose.

Hard boundary:

- it never mutates input,
- it never validates or executes a command,
- it never calls a provider,
- it never changes a command's kind, target, or amount,
- it never adds or removes commands.

Renderer output is player-facing expression, not decision context. Historical
prose must not be fed back into agent decision prompts unless it first passes
through the Surface Airlock / symbolic translation. The renderer *input* stays
locked symbolic/alias command data.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from typing import Any


@dataclass(frozen=True)
class LockedCommandBundle:
    """A locked, already-validated set of symbolic command cards to render."""

    bundle_id: str
    source: str  # grand_secretary_ticket / observer_summary / battle_result / edict_log
    commands: tuple[dict[str, Any], ...]
    validation_id: str = ""
    trace_only: bool = True


@dataclass(frozen=True)
class RenderedText:
    """Player-facing historical prose plus the immutable hash of its source."""

    text: str
    renderer_kind: str  # deterministic_template
    immutable_command_hash: str
    source: str


_RENDERER_KIND = "deterministic_template"
_EMPTY_TEXT = "（无可奏之事）"
_FALLBACK_CARD = "奉旨办理一应事宜，照例咨行有司施行。"

_CN_DIGITS = "〇一二三四五六七八九"
_CN_UNITS = ("", "十", "百", "千")


def _int_to_chinese(value: int) -> str:
    """Render a small non-negative integer as late-Ming style numerals."""

    if value < 0:
        return "负" + _int_to_chinese(-value)
    if value == 0:
        return "〇"
    if value >= 10000:
        return str(value)
    text = str(value)
    length = len(text)
    out = ""
    zero_pending = False
    for index, char in enumerate(text):
        digit = int(char)
        unit = _CN_UNITS[length - 1 - index]
        if digit == 0:
            zero_pending = True
            continue
        if zero_pending:
            out += _CN_DIGITS[0]
            zero_pending = False
        out += _CN_DIGITS[digit] + unit
    if out.startswith("一十"):
        out = out[1:]
    return out


def _amount_text(command: dict[str, Any], *, default: str = "若干") -> str:
    amount = command.get("amount")
    if isinstance(amount, bool):
        return default
    if isinstance(amount, (int, float)) and amount > 0:
        return _int_to_chinese(int(amount))
    return default


# Templates use generic late-Ming terms ("一方", "该军", "指定之地"); the symbolic
# alias targets stay in the source command and are not echoed into the prose.
_TEMPLATES: dict[str, Any] = {
    "audit": lambda c: "命清核一方钱粮簿册，查隐漏浮冒，以裕度支。",
    "fiscal_reform": lambda c: "厘正一方赋则，清丈田亩，核实优免，以足国用。",
    "raise_tax": lambda c: f"议加一方科派{_amount_text(c)}，以充军国之需，然恐滋民怨。",
    "relief": lambda c: f"拟发帑{_amount_text(c)}，暂济一方饥困，以安流离。",
    "pacify": lambda c: "遣官安抚一方，宣谕弭乱，以靖地方。",
    "suppress_rebels": lambda c: "调兵进剿一方乱民，务在荡平，以复地方。",
    "cut_transport": lambda c: "裁省一方转运冗费，量入为出，以纾国计。",
    "recruit": lambda c: f"募兵{_amount_text(c)}，补伍练卒，以实行间。",
    "frontier_pay": lambda c: f"拨发边饷{_amount_text(c)}，以纾戍卒匮乏，安其心。",
    "resupply": lambda c: f"拨给军需{_amount_text(c)}，以续行营粮械。",
    "train": lambda c: "令该军勤加操练，整饬队伍，以振士气。",
    "equip": lambda c: "令该军修缮器械，以利戎行。",
    "march": lambda c: "令该军移驻指定之地，以备缓急。",
    "attack": lambda c: "令该军乘机击敌，务审形势而进。",
    "hold": lambda c: "令该军暂驻整饬，蓄锐待机。",
    "frontier_budget_extra": lambda c: f"酌拨边饷{_amount_text(c)}，以补前线欠支并续军需。",
}


def _commands_of(bundle: LockedCommandBundle | dict[str, Any]) -> list[dict[str, Any]]:
    """Read commands as defensive copies so rendering never mutates the input."""

    if isinstance(bundle, LockedCommandBundle):
        raw = bundle.commands
    elif isinstance(bundle, dict):
        raw = bundle.get("commands", ())
    else:
        raw = ()
    return [dict(command) for command in raw if isinstance(command, dict)]


def _source_of(bundle: LockedCommandBundle | dict[str, Any]) -> str:
    if isinstance(bundle, LockedCommandBundle):
        return bundle.source
    if isinstance(bundle, dict):
        return str(bundle.get("source", ""))
    return ""


def command_bundle_hash(bundle: LockedCommandBundle | dict[str, Any]) -> str:
    """Stable hash of the bundle's commands only.

    The hash is canonical (sorted keys) and depends only on command content
    (kind/target/amount/...). It does not depend on bundle metadata or on any
    rendered text, so it can prove the source commands were not altered.
    """

    commands = _commands_of(bundle)
    canonical = json.dumps(commands, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def render_command_card(command: dict[str, Any], *, skin: str = "late_ming") -> str:
    """Render a single locked command card as deterministic historical prose."""

    del skin  # v0 supports the late_ming skin only; the parameter is a seam.
    if not isinstance(command, dict):
        return _FALLBACK_CARD
    kind = str(command.get("kind", "")).strip()
    template = _TEMPLATES.get(kind)
    if template is None:
        return _FALLBACK_CARD
    return template(command)


def render_historical_text(
    bundle: LockedCommandBundle | dict[str, Any], *, skin: str = "late_ming"
) -> RenderedText:
    """Render a locked command bundle as player-facing historical prose.

    Pure and read-only: it copies the commands, renders each card, and reports
    the immutable command hash. It does not mutate ``bundle`` and does not call
    any validator, executor, or provider.
    """

    commands = _commands_of(bundle)
    cards = [render_command_card(command, skin=skin) for command in commands]
    text = "\n".join(cards) if cards else _EMPTY_TEXT
    return RenderedText(
        text=text,
        renderer_kind=_RENDERER_KIND,
        immutable_command_hash=command_bundle_hash(bundle),
        source=_source_of(bundle),
    )


__all__ = [
    "LockedCommandBundle",
    "RenderedText",
    "command_bundle_hash",
    "render_command_card",
    "render_historical_text",
]
