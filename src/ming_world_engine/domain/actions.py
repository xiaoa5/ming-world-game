from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class PlayerAction:
    kind: str
    province: str | None = None
    amount: int = 0
    actor: str | None = None
    target: str | None = None  # PR-017：攻击的敌军（旧 __iter__ 仍只返回 3 元组，兼容旧代码）
    role: str | None = None    # 刀8b：派将的指挥组职位（__iter__ 仍只返 3 元组，无影响）

    def __iter__(self):
        yield self.kind
        yield self.province
        yield self.amount

    def __getitem__(self, index: int) -> str | int | None:
        return (self.kind, self.province, self.amount)[index]


# PR-002b：一个月可对同一省下多道旨意，但效力按道次递减（成本照全收），最多 5 道。
SLOT_FACTORS = (1.00, 0.85, 0.70, 0.55, 0.40)
MAX_SLOTS = len(SLOT_FACTORS)
NON_SLOT_ACTIONS = {"空过", "派官", "调任", "督师", "任命", "罢免", "召回", "派将", "卸将", "募兵", "练兵", "配械", "补给", "进军", "攻击", "裁宗禄", "拨饷", "分兵", "合兵", "迁都", "建造", "升级"}
# PR-017d 玩家军事命令（不走民政 slot / 共识；由 apply_military_action 转发到 rules/army_actions）。
MILITARY_ACTIONS = {"募兵", "练兵", "配械", "补给", "进军", "攻击", "分兵", "合兵"}


__all__ = [
    "PlayerAction",
    "SLOT_FACTORS",
    "MAX_SLOTS",
    "NON_SLOT_ACTIONS",
    "MILITARY_ACTIONS",
]
