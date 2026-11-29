"""Social group anchors for deterministic event rules."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class SocialGroupState:
    id: str
    class_type: str
    region_id: str
    satisfaction: float = 50.0
    leverage: float = 50.0
    resistance: float = 50.0
