"""Campaign scripts for the tactical layer (one module per set-piece).

``CAMPAIGNS`` 注册表 = 每个博弈点的元数据:

- ``command_prompt`` / ``command_options``: day-0 指挥选择节点（``default_history``
  永远是史实选项 id——headless 的 `choose_campaign_decision` 靠它零改动兜底）。
- 备选项可带 ``effects``（朝议决策:选中即当场结算,无日链）。
- ``day_script``: 多日决策链（目前仅己巳）。
"""

from ming_world_engine.tactical.campaigns.court import (
    MAO_WENLONG_CAMPAIGN,
    YUAN_XIALING_CAMPAIGN,
)
from ming_world_engine.tactical.campaigns.jisi import (
    JISI_CAMPAIGN,
    JISI_DAY_SCRIPT,
    JISI_RAIDERS_ID,
    jisi_raider_army,
)

JISI_CAMPAIGN["day_script"] = JISI_DAY_SCRIPT
# R7 E2：本战役专属、即生即灭的偏师——数据驱动声明（campaign.py 的 scoped_army 泛化点
# 读这里，与此前写死 JISI_RAIDERS_ID/jisi_raider_army() 的行为逐字段等价，零行为变化）。
JISI_CAMPAIGN["scoped_army"] = {"army_id": JISI_RAIDERS_ID, "factory": jisi_raider_army}

from ming_world_engine.tactical.campaigns.taiwan import TAIWAN_CAMPAIGN, TAIWAN_DAY_SCRIPT

TAIWAN_CAMPAIGN["day_script"] = TAIWAN_DAY_SCRIPT

CAMPAIGNS: dict[str, dict] = {
    "jisi_lubian": JISI_CAMPAIGN,
    "mao_wenlong": MAO_WENLONG_CAMPAIGN,
    "yuan_xialing": YUAN_XIALING_CAMPAIGN,
    "taiwan_expedition": TAIWAN_CAMPAIGN,
}

__all__ = [
    "CAMPAIGNS",
    "JISI_CAMPAIGN",
    "JISI_DAY_SCRIPT",
    "JISI_RAIDERS_ID",
    "MAO_WENLONG_CAMPAIGN",
    "TAIWAN_CAMPAIGN",
    "TAIWAN_DAY_SCRIPT",
    "YUAN_XIALING_CAMPAIGN",
    "jisi_raider_army",
]
