"""Shared provenance vocabulary for agent-facing symbolic stores."""

from __future__ import annotations

SOURCE_SYSTEM_TRUTH = "system_truth"
SOURCE_OBSERVED = "observed"
SOURCE_REPORTED = "reported"
SOURCE_PLAYER_CLAIM = "player_claim"
SOURCE_LLM_CLAIM = "llm_claim"
SOURCE_VALIDATED_EDICT = "validated_edict"

TRUTH_VERIFIED = "verified"
TRUTH_REPORTED = "reported"
TRUTH_UNVERIFIED = "unverified"
TRUTH_PLAYER_CLAIM = "player_claim"


def source_kind_from_confidence(confidence: str) -> str:
    clean = str(confidence or "").strip()
    if clean in {"truth", "deterministic"}:
        return SOURCE_SYSTEM_TRUTH
    if clean == "observed":
        return SOURCE_OBSERVED
    if clean == SOURCE_PLAYER_CLAIM:
        return SOURCE_PLAYER_CLAIM
    if clean in {"narrative", "rumor"}:
        return SOURCE_LLM_CLAIM
    return SOURCE_REPORTED


def truth_status_for_source(source_kind: str, confidence: str = "") -> str:
    source = str(source_kind or "").strip()
    clean_confidence = str(confidence or "").strip()
    if source == SOURCE_PLAYER_CLAIM:
        return TRUTH_PLAYER_CLAIM
    if source in {SOURCE_SYSTEM_TRUTH, SOURCE_OBSERVED, SOURCE_VALIDATED_EDICT}:
        return TRUTH_VERIFIED
    if source == SOURCE_REPORTED or clean_confidence == "reported":
        return TRUTH_REPORTED
    return TRUTH_UNVERIFIED


def system_verified_for_source(source_kind: str, truth_status: str = "") -> bool:
    source = str(source_kind or "").strip()
    status = str(truth_status or "").strip()
    if source == SOURCE_PLAYER_CLAIM or status == TRUTH_PLAYER_CLAIM:
        return False
    return source in {SOURCE_SYSTEM_TRUTH, SOURCE_OBSERVED, SOURCE_VALIDATED_EDICT} and status == TRUTH_VERIFIED


__all__ = [
    "SOURCE_LLM_CLAIM",
    "SOURCE_OBSERVED",
    "SOURCE_PLAYER_CLAIM",
    "SOURCE_REPORTED",
    "SOURCE_SYSTEM_TRUTH",
    "SOURCE_VALIDATED_EDICT",
    "TRUTH_PLAYER_CLAIM",
    "TRUTH_REPORTED",
    "TRUTH_UNVERIFIED",
    "TRUTH_VERIFIED",
    "source_kind_from_confidence",
    "system_verified_for_source",
    "truth_status_for_source",
]
