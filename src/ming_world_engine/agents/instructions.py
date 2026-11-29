"""Instruction profiles for LLM-facing agents.

Profiles describe role, boundaries, retrieval needs, and output contracts. They
are deterministic metadata; they do not authorize world mutation or execution.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any


@dataclass(frozen=True)
class InstructionProfile:
    id: str
    role: str
    scene_kind: str
    hard_boundaries: list[str]
    allowed_tools: list[str]
    retrieval_queries: list[str]
    output_contract: str
    allowed_outputs: dict[str, Any]


DEFAULT_BOUNDARIES: list[str] = [
    "LLM is not the world judge.",
    "LLM must not mutate world state.",
    "LLM must not execute PlayerAction.",
    "LLM must not claim actions or edicts have already been executed.",
    "Use only filtered or retrieved context, not raw full debug truth.",
    "Executable drafts require deterministic validators and player approval.",
]


def _outputs(
    *,
    text: bool = True,
    proposal_json: bool = False,
    ticket_json: bool = False,
    blind_ticket_json: bool = False,
) -> dict[str, Any]:
    return {
        "text": text,
        "proposal_json": proposal_json,
        "ticket_json": ticket_json,
        "blind_ticket_json": blind_ticket_json,
        "direct_player_action": False,
        "world_mutation": False,
    }


PROFILES: dict[str, InstructionProfile] = {
    "court_advisor_hubu": InstructionProfile(
        id="court_advisor_hubu",
        role="户部尚书",
        scene_kind="court_audience",
        hard_boundaries=list(DEFAULT_BOUNDARIES),
        allowed_tools=["grep_retrieval"],
        retrieval_queries=["府库", "税源", "宗禄", "辽饷", "陕西", "江南"],
        output_contract="human-readable advisor analysis only",
        allowed_outputs=_outputs(text=True),
    ),
    "court_advisor_bingbu": InstructionProfile(
        id="court_advisor_bingbu",
        role="兵部尚书",
        scene_kind="court_audience",
        hard_boundaries=list(DEFAULT_BOUNDARIES),
        allowed_tools=["grep_retrieval"],
        retrieval_queries=["辽东", "关宁", "军队", "战斗", "补给", "后金"],
        output_contract="human-readable advisor analysis only",
        allowed_outputs=_outputs(text=True),
    ),
    "court_advisor_neige": InstructionProfile(
        id="court_advisor_neige",
        role="内阁首辅",
        scene_kind="court_audience",
        hard_boundaries=list(DEFAULT_BOUNDARIES),
        allowed_tools=["grep_retrieval"],
        retrieval_queries=["本月旨意", "地方奏报", "府库", "辽东", "陕西", "朝议"],
        output_contract="human-readable advisor analysis only",
        allowed_outputs=_outputs(text=True),
    ),
    "court_advisor_silijian": InstructionProfile(
        id="court_advisor_silijian",
        role="司礼监秉笔",
        scene_kind="court_audience",
        hard_boundaries=list(DEFAULT_BOUNDARIES),
        allowed_tools=["grep_retrieval"],
        retrieval_queries=["内廷", "司礼监", "太监", "非常手段", "朝议"],
        output_contract="human-readable advisor analysis only",
        allowed_outputs=_outputs(text=True),
    ),
    "grand_secretary_ticketing": InstructionProfile(
        id="grand_secretary_ticketing",
        role="内阁首辅",
        scene_kind="grand_secretary_ticketing",
        hard_boundaries=list(DEFAULT_BOUNDARIES),
        allowed_tools=["grep_retrieval"],
        retrieval_queries=[
            "辽东",
            "关宁",
            "陕西",
            "府库",
            "辽饷",
            "本月旨意",
            "已到达旨意",
            "已执行旨意",
            "地方奏报",
        ],
        output_contract="strict TicketDraft JSON only; no prose outside JSON",
        allowed_outputs=_outputs(text=False, proposal_json=True, ticket_json=True),
    ),
    "grand_secretary_blind_ticketing": InstructionProfile(
        id="grand_secretary_blind_ticketing",
        role="central coordinator",
        scene_kind="grand_secretary_blind_ticketing",
        hard_boundaries=[
            "Use aliases only.",
            "Do not infer historical identity.",
            "Do not mutate world.",
            "Return strict blind ticket JSON only.",
        ],
        allowed_tools=["grep_retrieval"],
        retrieval_queries=[
            "frontier army supply",
            "interior unrest misery",
            "central budget",
            "action doctrine fiscal reform audit",
            "army rebuilding recruitment doctrine",
            "edict due pending",
            "military pay pressure",
            "local report",
        ],
        output_contract="strict BlindTicketDraft JSON only",
        allowed_outputs=_outputs(text=False, blind_ticket_json=True),
    ),
    "local_official_reply": InstructionProfile(
        id="local_official_reply",
        role="地方官",
        scene_kind="letter_reply",
        hard_boundaries=list(DEFAULT_BOUNDARIES),
        allowed_tools=["grep_retrieval"],
        retrieval_queries=["self", "own region", "recent edicts", "recent messages", "local battle", "local control"],
        output_contract="human-readable local reply only",
        allowed_outputs=_outputs(text=True),
    ),
    "fanzhen_decision_stub": InstructionProfile(
        id="fanzhen_decision_stub",
        role="藩镇势力代理",
        scene_kind="power_decision",
        hard_boundaries=list(DEFAULT_BOUNDARIES),
        allowed_tools=["grep_retrieval"],
        retrieval_queries=["皇帝旨意", "补贴", "欠饷", "本镇军队", "宗主关系", "敌军压力"],
        output_contract="stub metadata only; no LLM call in PR-031",
        allowed_outputs=_outputs(text=False),
    ),
    "power_decision_stub": InstructionProfile(
        id="power_decision_stub",
        role="势力代理",
        scene_kind="power_decision",
        hard_boundaries=list(DEFAULT_BOUNDARIES),
        allowed_tools=["grep_retrieval"],
        retrieval_queries=["势力", "军队", "粮饷", "控制区", "敌军压力", "皇帝旨意"],
        output_contract="stub metadata only; no LLM call in PR-031",
        allowed_outputs=_outputs(text=False),
    ),
}


AGENT_PROFILE_MAP: dict[tuple[str, str], str] = {
    ("advisor:hubu", "court_audience"): "court_advisor_hubu",
    ("advisor:bingbu", "court_audience"): "court_advisor_bingbu",
    ("advisor:neige", "court_audience"): "court_advisor_neige",
    ("advisor:silijian", "court_audience"): "court_advisor_silijian",
    ("advisor:neige", "grand_secretary_ticketing"): "grand_secretary_ticketing",
    ("advisor:neige", "grand_secretary_blind_ticketing"): "grand_secretary_blind_ticketing",
}


def instruction_profile_to_dict(profile: InstructionProfile | dict[str, Any]) -> dict[str, Any]:
    data = asdict(profile) if isinstance(profile, InstructionProfile) else dict(profile)
    return {
        "id": str(data.get("id", "")),
        "role": str(data.get("role", "")),
        "scene_kind": str(data.get("scene_kind", "")),
        "hard_boundaries": [str(item) for item in data.get("hard_boundaries", [])],
        "allowed_tools": [str(item) for item in data.get("allowed_tools", [])],
        "retrieval_queries": [str(item) for item in data.get("retrieval_queries", [])],
        "output_contract": str(data.get("output_contract", "")),
        "allowed_outputs": dict(data.get("allowed_outputs") or {}),
    }


def get_instruction_profile(profile_id: str) -> dict:
    try:
        return instruction_profile_to_dict(PROFILES[profile_id])
    except KeyError as exc:
        raise ValueError(f"unknown instruction profile: {profile_id}") from exc


def instruction_profile_for_agent(agent_id: str, scene_kind: str) -> dict:
    profile_id = AGENT_PROFILE_MAP.get((str(agent_id), str(scene_kind)))
    if profile_id is None and str(agent_id).startswith("official:"):
        profile_id = "local_official_reply"
    if profile_id is None and str(agent_id).startswith("power:"):
        profile_id = "fanzhen_decision_stub" if "guanning" in str(agent_id) else "power_decision_stub"
    if profile_id is None:
        profile_id = "court_advisor_neige"
    return get_instruction_profile(profile_id)


__all__ = [
    "DEFAULT_BOUNDARIES",
    "InstructionProfile",
    "get_instruction_profile",
    "instruction_profile_for_agent",
    "instruction_profile_to_dict",
]
