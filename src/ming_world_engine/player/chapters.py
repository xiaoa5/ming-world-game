"""Read-only player chapter checkpoints and summaries.

Chapters are presentation checkpoints over the existing deterministic world.
They do not set ``game_over``, stop a step, or introduce new win/loss rules.
The full-game terminal contract remains owned by
``ming_world_engine.rules.terminal``.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import math
from types import MappingProxyType
from typing import Any, Literal

from ming_world_engine.observation.visibility import public_liaodong_debt_view
from ming_world_engine.rules.terminal import MING_CAPITAL_SEAT, run_summary


ChapterStatus = Literal["active", "completed", "failed"]

DEFAULT_CHAPTER_ID = "chongzhen_first_36m_v0"
ACTIVE_OUTCOME_LABEL = "初政仍在进行"
COMPLETED_OUTCOME_LABEL = "初政得以维系"
SOUTHERN_OUTCOME_LABEL = "南渡中继续"
FAILED_OUTCOME_LABEL = "社稷已倾覆"
MAJOR_OUTCOME_LABELS = frozenset(
    {
        ACTIVE_OUTCOME_LABEL,
        COMPLETED_OUTCOME_LABEL,
        SOUTHERN_OUTCOME_LABEL,
        FAILED_OUTCOME_LABEL,
    }
)
_PUBLIC_GAME_OVER_FIELDS = (
    "outcome",
    "survival_months",
    "reason",
    "capital",
    "capital_held",
    "treasury",
    "houjin_occupied",
    "ming_manpower",
    "rebel_peak",
    "dushi_arrears",
    "zonglu_arrears",
    "frontier_mutiny",
    "leader",
)


@dataclass(frozen=True, slots=True)
class ChapterSpec:
    """Versioned player-facing description of a chapter checkpoint."""

    id: str
    version: int
    title: str
    subtitle: str
    target_month: int
    goal_text: tuple[str, ...]


CHONGZHEN_FIRST_36M_V0 = ChapterSpec(
    id=DEFAULT_CHAPTER_ID,
    version=1,
    title="崇祯初政三年",
    subtitle="守住朝局，并让重要抉择留下可追溯的结果",
    target_month=36,
    goal_text=(
        "撑过崇祯初政三年。",
        "保住大明政权与在位君主。",
        "跟踪辽东压力、流寇与财政状况。",
        "让重要决策和战役留下可追溯结果。",
    ),
)

CHAPTER_SPECS: Mapping[str, ChapterSpec] = MappingProxyType(
    {CHONGZHEN_FIRST_36M_V0.id: CHONGZHEN_FIRST_36M_V0}
)


def get_chapter_spec(chapter_id: str = DEFAULT_CHAPTER_ID) -> ChapterSpec:
    """Return a registered chapter or reject an unknown identifier."""

    try:
        return CHAPTER_SPECS[chapter_id]
    except (KeyError, TypeError) as exc:
        raise ValueError(f"unknown chapter id: {chapter_id!r}") from exc


def _json_safe_copy(value: Any) -> Any:
    """Detach a value while enforcing the plain finite JSON value set."""

    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("chapter summary contains a non-finite number")
        return value
    if isinstance(value, Mapping):
        result: dict[str, Any] = {}
        for key, item in value.items():
            if not isinstance(key, str):
                raise TypeError("chapter summary mapping keys must be strings")
            result[key] = _json_safe_copy(item)
        return result
    if isinstance(value, (list, tuple)):
        return [_json_safe_copy(item) for item in value]
    raise TypeError(f"chapter summary contains unsupported value: {type(value).__name__}")


@dataclass(frozen=True, slots=True)
class ChapterSummaryV1:
    """Detached summary of one chapter checkpoint."""

    chapter_id: str
    status: ChapterStatus
    month_reached: int
    capital: str
    capital_held: bool
    leader: str
    treasury: float
    liao_pressure: float
    dushi_arrears: float | None
    accounting_relationship: str
    central_dushi_budget_claim: dict[str, float | None]
    frontier_army_operational_arrears: float | None
    zonglu_arrears: float
    rebel_peak: float
    houjin_occupied: int
    ming_manpower: float
    frontier_mutiny: bool
    campaign_count: int
    campaign_titles: tuple[str, ...]
    major_outcome_label: str
    continue_available: bool
    game_over: dict[str, Any] | None

    def to_dict(self) -> dict[str, Any]:
        """Return a detached JSON-safe public representation."""

        data = {
            "chapter_id": self.chapter_id,
            "status": self.status,
            "month_reached": self.month_reached,
            "capital": self.capital,
            "capital_held": self.capital_held,
            "leader": self.leader,
            "treasury": self.treasury,
            "liao_pressure": self.liao_pressure,
            "dushi_arrears": self.dushi_arrears,
            "accounting_relationship": self.accounting_relationship,
            "central_dushi_budget_claim": self.central_dushi_budget_claim,
            "frontier_army_operational_arrears": (
                self.frontier_army_operational_arrears
            ),
            "zonglu_arrears": self.zonglu_arrears,
            "rebel_peak": self.rebel_peak,
            "houjin_occupied": self.houjin_occupied,
            "ming_manpower": self.ming_manpower,
            "frontier_mutiny": self.frontier_mutiny,
            "campaign_count": self.campaign_count,
            "campaign_titles": list(self.campaign_titles),
            "major_outcome_label": self.major_outcome_label,
            "continue_available": self.continue_available,
            "game_over": self.game_over,
        }
        return _json_safe_copy(data)


def chapter_status(
    world: Mapping[str, Any],
    *,
    chapter_id: str = DEFAULT_CHAPTER_ID,
) -> ChapterStatus:
    """Classify a chapter without running or mutating terminal logic."""

    spec = get_chapter_spec(chapter_id)
    game_over = world.get("game_over")
    if isinstance(game_over, Mapping) and game_over.get("outcome") == "fallen":
        return "failed"
    if int(world.get("month", 0) or 0) >= spec.target_month:
        return "completed"
    return "active"


def _campaign_evidence(world: Mapping[str, Any]) -> tuple[int, tuple[str, ...]]:
    # Canonical durable campaign records are written by tactical.campaign to
    # ``campaign_log``.  Keep the old spelling as a read-only compatibility
    # fallback for detached historical fixtures.
    history = world.get("campaign_log")
    if not isinstance(history, (list, tuple)):
        history = world.get("campaign_history")
    if not isinstance(history, (list, tuple)):
        return 0, ()
    records = tuple(item for item in history if isinstance(item, Mapping))
    titles = tuple(
        str(item["title"])
        for item in records
        if item.get("title") not in (None, "")
    )
    return len(records), titles


def _major_outcome_label(status: ChapterStatus, capital_held: bool) -> str:
    if status == "failed":
        return FAILED_OUTCOME_LABEL
    if status == "active":
        return ACTIVE_OUTCOME_LABEL
    if not capital_held:
        return SOUTHERN_OUTCOME_LABEL
    return COMPLETED_OUTCOME_LABEL


def _public_game_over(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, Mapping):
        return None
    strings = {"outcome", "reason", "capital", "leader"}
    integers = {"survival_months", "houjin_occupied"}
    booleans = {"capital_held", "frontier_mutiny"}
    result: dict[str, Any] = {}
    for field in _PUBLIC_GAME_OVER_FIELDS:
        if field not in raw:
            continue
        value = raw[field]
        if field in strings:
            result[field] = str(value or "")
        elif field in integers:
            result[field] = int(value or 0)
        elif field in booleans:
            result[field] = bool(value)
        else:
            result[field] = float(value or 0.0)
    return _json_safe_copy(result)


def summarize_chapter_v1(
    world: dict[str, Any],
    *,
    chapter_id: str = DEFAULT_CHAPTER_ID,
) -> ChapterSummaryV1:
    """Build a read-only chapter summary from existing world truth."""

    spec = get_chapter_spec(chapter_id)
    status = chapter_status(world, chapter_id=spec.id)
    existing = run_summary(world)
    capital = str(existing.get("capital") or MING_CAPITAL_SEAT)
    capital_held = bool(existing.get("capital_held", capital == MING_CAPITAL_SEAT))
    campaign_count, campaign_titles = _campaign_evidence(world)
    liao = world.get("liao")
    if not isinstance(liao, Mapping):
        liao = {}
    raw_game_over = world.get("game_over")
    game_over = _public_game_over(raw_game_over)
    debt = public_liaodong_debt_view(world)
    central_claim = debt["central_dushi_budget_claim"]

    return ChapterSummaryV1(
        chapter_id=spec.id,
        status=status,
        month_reached=int(world.get("month", 0) or 0),
        capital=capital,
        capital_held=capital_held,
        leader=str(existing.get("leader") or ""),
        treasury=float(existing.get("treasury", 0.0) or 0.0),
        liao_pressure=round(float(liao.get("pressure", 0.0) or 0.0), 1),
        dushi_arrears=central_claim["arrears"],
        accounting_relationship=str(debt["accounting_relationship"]),
        central_dushi_budget_claim=dict(central_claim),
        frontier_army_operational_arrears=debt[
            "frontier_army_operational_arrears"
        ],
        zonglu_arrears=float(existing.get("zonglu_arrears", 0.0) or 0.0),
        rebel_peak=float(existing.get("rebel_peak", 0.0) or 0.0),
        houjin_occupied=int(existing.get("houjin_occupied", 0) or 0),
        ming_manpower=float(existing.get("ming_manpower", 0.0) or 0.0),
        frontier_mutiny=bool(existing.get("frontier_mutiny", False)),
        campaign_count=campaign_count,
        campaign_titles=campaign_titles,
        major_outcome_label=_major_outcome_label(status, capital_held),
        continue_available=not bool(raw_game_over),
        game_over=game_over,
    )


def build_chapter_summary_v1(
    world: dict[str, Any],
    *,
    chapter_id: str = DEFAULT_CHAPTER_ID,
) -> dict[str, Any]:
    """Return the version-one chapter summary as a JSON-safe dictionary."""

    return summarize_chapter_v1(world, chapter_id=chapter_id).to_dict()


__all__ = [
    "ACTIVE_OUTCOME_LABEL",
    "CHAPTER_SPECS",
    "CHONGZHEN_FIRST_36M_V0",
    "ChapterSpec",
    "ChapterStatus",
    "ChapterSummaryV1",
    "COMPLETED_OUTCOME_LABEL",
    "DEFAULT_CHAPTER_ID",
    "FAILED_OUTCOME_LABEL",
    "MAJOR_OUTCOME_LABELS",
    "SOUTHERN_OUTCOME_LABEL",
    "build_chapter_summary_v1",
    "chapter_status",
    "get_chapter_spec",
    "summarize_chapter_v1",
]
