"""Transactional Houjin LLM seam for the formal Player month loop.

The controller is invoked inside ``step`` at the existing power phase.  It
owns no world or session state: callers create one controller per accepted
``execute_month`` event and publish only its bounded summary after the whole
player transaction succeeds.
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
import random
from typing import Any

from ming_world_engine.agents.power_agent_runtime import (
    PowerAgentResult,
    run_houjin_power_agent_turn,
)
from ming_world_engine.llm.provider import LLMClient
from ming_world_engine.player.application import PlayerMonthResult, execute_player_month
from ming_world_engine.player.llm_runtime import PlayerLLMRuntimeSession


_PUBLIC_ACTIONS = {
    "hold": "hold",
    "move_army": "move",
    "attack_army": "attack",
    "recruit_army": "recruit",
    "resupply_army": "resupply",
}


@dataclass(frozen=True, slots=True)
class HoujinTurnSummary:
    """Bounded, transcript-free result suitable for runtime publication."""

    action: str
    fallback: bool
    message: str
    provider: str = ""
    model: str = ""


def _restore_world(world: dict[str, Any], before: dict[str, Any]) -> None:
    world.clear()
    world.update(before)


def _safe_metadata(value: Any, *, limit: int = 128) -> str:
    return str(value or "").strip()[:limit]


def _failed_result(result: PowerAgentResult) -> bool:
    if not result.ok or result.intent_kind == "error":
        return True
    # The existing no-viable-army adapter can represent a provider/parser
    # error as an apparently successful hold.  It is still an external-turn
    # failure and must enter the deterministic Player fallback path.
    return bool(result.fallback and result.original_intent_kind == "error")


class HoujinLLMPowerPhase:
    """Run one external Houjin turn and suppress only its greedy counterpart."""

    def __init__(self, client: LLMClient) -> None:
        self._client = client
        self.last_summary: HoujinTurnSummary | None = None
        self.call_count = 0

    def __call__(self, world: dict[str, Any]) -> frozenset[str]:
        if self.call_count:
            raise RuntimeError("Houjin LLM power phase may run only once per player month")
        self.call_count += 1
        before = deepcopy(world)
        try:
            results = run_houjin_power_agent_turn(world, self._client)
        except Exception:
            _restore_world(world, before)
            self.last_summary = HoujinTurnSummary(
                action="hold",
                fallback=True,
                message="外部统帅暂不可用；本月已改用确定性后金策略。",
            )
            return frozenset()

        if len(results) != 1 or _failed_result(results[0]):
            provider = _safe_metadata(results[0].provider) if results else ""
            model = _safe_metadata(results[0].model) if results else ""
            _restore_world(world, before)
            self.last_summary = HoujinTurnSummary(
                action="hold",
                fallback=True,
                message="外部统帅本月决策无效；已改用确定性后金策略。",
                provider=provider,
                model=model,
            )
            return frozenset()

        result = results[0]
        action = _PUBLIC_ACTIONS.get(result.intent_kind)
        if action is None:
            _restore_world(world, before)
            self.last_summary = HoujinTurnSummary(
                action="hold",
                fallback=True,
                message="外部统帅本月决策无效；已改用确定性后金策略。",
                provider=_safe_metadata(result.provider),
                model=_safe_metadata(result.model),
            )
            return frozenset()

        self.last_summary = HoujinTurnSummary(
            action=action,
            fallback=False,
            message=f"本月后金外部统帅：{action}。",
            provider=_safe_metadata(result.provider),
            model=_safe_metadata(result.model),
        )
        return frozenset({"houjin"})


class PlayerLLMMonthExecutor:
    """Defer public opponent publication until the Player event commits."""

    def __init__(self, runtime: PlayerLLMRuntimeSession) -> None:
        if runtime.client is None:
            raise ValueError("connected Player LLM runtime requires a client")
        self._runtime = runtime
        self._client = runtime.client
        self.pending_summary: HoujinTurnSummary | None = None

    def __call__(
        self,
        world: dict[str, Any],
        rng: random.Random,
        commands: list[str],
    ) -> PlayerMonthResult:
        controller = HoujinLLMPowerPhase(self._client)
        result = execute_player_month(
            world,
            rng,
            commands,
            power_phase_hook=controller,
        )
        self.pending_summary = controller.last_summary if result.succeeded else None
        return result

    def commit(self) -> None:
        summary = self.pending_summary
        self.pending_summary = None
        if summary is None:
            return
        self._runtime.publish_opponent_summary(
            action=summary.action,
            fallback=summary.fallback,
            message=summary.message,
        )


__all__ = [
    "HoujinLLMPowerPhase",
    "HoujinTurnSummary",
    "PlayerLLMMonthExecutor",
]
