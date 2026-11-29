from __future__ import annotations


# 刀4b 设施：每种挂一个已有系统（科技前置 / 成本 / 效果）。市舶司·钞关的商业税效果在 4a 已接
# （_commercial_facility_mult）；城防·关隘=守城/补给（battles+logistics）、炮厂=红夷大炮产地（募兵）、屯田=军屯补给。
FACILITY_SPECS: dict[str, dict] = {
    "城防": {"tech": "棱堡筑城", "cost": 40.0, "desc": "守城加成（守方战力↑）"},
    "关隘": {"tech": "棱堡筑城", "cost": 35.0, "desc": "补给/机动节点（驻军补给↑ + 小守加成）"},
    "炮厂": {"tech": "西洋火器", "cost": 50.0, "desc": "红夷大炮产地（募兵得火炮、军械↑）"},
    "屯田": {"tech": "农政", "cost": 30.0, "desc": "军屯（驻军补给↑）"},
    "市舶司": {"tech": "海贸", "cost": 35.0, "desc": "海贸商业税↑", "coastal": True},
    "钞关": {"tech": None, "cost": 30.0, "desc": "内陆商税↑（运河/商道节点）"},
    # 刀6 海路：造船所(仅不冻港 山东/江南/江淮)→ 该省募兵得水师(可走海路/登岛)。后金无 → 困陆地。
    "造船所": {"tech": "海贸", "cost": 45.0, "desc": "造船：该省募兵得水师(可走海路/登岛)", "shipyard": True},
    # 刀5a 训练设施：军营给训练；军校 = 军营升级、需军营 + 够数火炮（"激发"），驻防满 1 年出协同 skill。
    "军营": {"tech": None, "cost": 35.0, "desc": "驻军每月 +5 训练"},
    "军校": {"tech": None, "cost": 60.0, "desc": "联合训练：驻防满 1 年得协同 skill（combined-arms）",
             "requires_facility": "军营", "requires_cannon": 5.0},
}

# 刀5b 单位升级树（Civ what-if、tech-gated）：研发 → per-power world["unit_tier"][势力][兵种]=1。
# 走出 1644 历史窗口（燧发枪/近代骑兵/法国炮 = 后面的东西）；事件层回头管"何时解锁"。
UNIT_UPGRADES: dict[str, dict] = {
    "燧发枪": {"tech": "火器", "cost": 80.0, "boosts": ("火器", "步兵"), "desc": "线列步兵：火器/步兵战力↑"},
    "近代骑兵": {"tech": "骑兵", "cost": 80.0, "boosts": ("骑兵",), "desc": "近代骑兵：骑兵战力/机动↑"},
    "法国炮": {"tech": "西洋火器", "cost": 100.0, "boosts": ("火炮",), "desc": "新式法国炮：跟得上步兵(消到场延迟)+战力↑"},
}

__all__ = [
    "FACILITY_SPECS",
    "UNIT_UPGRADES",
]
