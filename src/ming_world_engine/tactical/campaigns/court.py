"""朝议决策锚点（court decisions）：斩毛文龙 / 袁崇焕下狱。

与己巳战役不同,这两个博弈点是**单节点朝廷决断**——day-0 的指挥选择节点
本身就是决策:「默认历史」走 `rules/historical_events.py` 的史实结算包
(headless 回归路径,parity 锁死);备选项自带 effects,选中即当场结算。
没有日链、没有战役作用域军队。

what-if 量级设计对齐己巳备选项的口径(可比、不翻盘、留代价):
- 留毛牵制:牵制线得保(后金 leverage↓)但督师权威受挫、骄帅难制;
- 力保督师:关宁军心得稳但反间流言半成、圣意合法性大跌(正统 -4 >
  史实下狱的 -2 = 顶着朝议保人的政治代价)。
"""

from __future__ import annotations

from ming_world_engine.rules.events import (
    ModifyConsensusEffect,
    ModifyPowerEffect,
    ModifyRegionEffect,
    SetFlagEffect,
)

MAO_WENLONG_CAMPAIGN = {
    "campaign_id": "mao_wenlong",
    "title": "袁崇焕请斩毛文龙",
    "command_prompt": "督师袁崇焕持尚方剑，以十二罪请斩东江总兵毛文龙。朝廷如何处置？",
    "command_options": (
        {
            "id": "default_history",
            "label": "准督师所为",
            "summary": "史实：毛文龙伏诛。东江失帅震动，后金战略余地上升，督师得以立威。",
            "historical": True,
        },
        {
            "id": "spare_mao",
            "label": "留毛牵制",
            "summary": "驳回请斩，留毛文龙镇东江。牵制线得保，但督师权威受挫、将帅自此不和。",
            "effects": (
                ModifyPowerEffect("dongjiang_command", {"cohesion": 3.0}),
                ModifyPowerEffect("guanning", {"cohesion": -4.0}),
                ModifyPowerEffect("houjin", {"leverage": -2.0}),
                ModifyRegionEffect("东江/皮岛", {"unrest": 3.0}),
                ModifyConsensusEffect({"orthodoxy": -1.0}),
                SetFlagEffect("mao_wenlong_spared"),
            ),
        },
    ),
}

YUAN_XIALING_CAMPAIGN = {
    "campaign_id": "yuan_xialing",
    "title": "袁崇焕下狱之议",
    "command_prompt": "己巳之后朝野汹汹，言官交章劾督师通敌纵敌。是否逮问袁崇焕下狱？",
    "command_options": (
        {
            "id": "default_history",
            "label": "逮问下狱",
            "summary": "史实：袁崇焕下诏狱。关宁军心受挫，朝廷合法性再损。",
            "historical": True,
        },
        {
            "id": "spare_yuan",
            "label": "力保督师",
            "summary": "顶住朝议保全督师。关宁军心得稳，但反间流言半成，圣意合法性大跌。",
            "effects": (
                ModifyConsensusEffect({"orthodoxy": -4.0}),
                ModifyPowerEffect("guanning", {"cohesion": 3.0}),
                ModifyPowerEffect("houjin", {"leverage": 2.0}),
                ModifyRegionEffect("北直隶/京师", {"unrest": 3.0}),
                SetFlagEffect("yuan_chonghuan_spared"),
            ),
        },
    ),
}
