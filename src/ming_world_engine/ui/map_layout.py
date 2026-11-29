"""Coordinate layout for the Ming strategic debug map."""

from __future__ import annotations

from pathlib import Path

VIEW_ADMIN = "admin"
VIEW_MILITARY = "military"
VIEW_POLITICAL = "political"
VIEW_LOGISTICS = "logistics"
MAP_VIEWS = (VIEW_ADMIN, VIEW_MILITARY, VIEW_POLITICAL, VIEW_LOGISTICS)

VIEW_LABELS = {
    VIEW_ADMIN: "ADMIN",
    VIEW_MILITARY: "MIL",
    VIEW_POLITICAL: "POL",
    VIEW_LOGISTICS: "LOG",
}

REGION_POS: dict[str, tuple[float, float]] = {
    # 大体按真实相对经纬度归一化（x=东西, y=南北, 数值越大越靠东/南）；边镇一簇
    # 额外摊开、减少节点重叠。原点位仅在此处调整——一改全局同步（形势图/指挥台
    # 地图共用同一份坐标）。
    "赫图阿拉/建州": (84.0, 32.0),  # 新宾：在沈阳东南、深山老林，非其正北
    "沈阳/盛京": (74.0, 20.0),
    "东江/皮岛": (80.0, 46.0),
    "辽东/关宁": (66.0, 33.0),
    "山海关": (58.0, 39.0),
    "蓟镇": (50.0, 36.0),
    "宣大": (37.0, 33.0),  # 大同显著偏西，原坐标与蓟镇挤在一起
    "北直隶/京师": (52.0, 46.0),
    "山东": (64.0, 58.0),
    "山西": (40.0, 48.0),
    "陕西": (27.0, 55.0),  # 关中偏西，原坐标偏东挤压了四川/宣大的空间
    "河南": (47.0, 63.0),
    "四川": (19.0, 73.0),  # 成都极西，原坐标偏东与陕西/湖广挤在一条线上
    "湖广": (42.0, 79.0),
    "江淮/淮扬": (60.0, 71.0),
    "江南/南直隶": (66.0, 82.0),
    "福建": (60.0, 92.0),   # R7 E2：江南以南，攻台跳板（泉州）
    "两广": (40.0, 92.0),   # R7 E2：湖广以南，福建以西
    "台湾/大员": (74.0, 100.0),  # E1：福建东南海上（跨海孤岛，随 E2 改挂福建）
}

# 节点显示短名（画在图标下方；地理短名比完整省份/军镇全名更易读，不参与命令
# 解析——命令/邻接仍用完整 region_id）。
REGION_SHORT_LABELS: dict[str, str] = {
    "赫图阿拉/建州": "建州",
    "沈阳/盛京": "盛京",
    "东江/皮岛": "东江",
    "辽东/关宁": "辽东",
    "山海关": "山海关",
    "蓟镇": "蓟镇",
    "宣大": "宣大",
    "北直隶/京师": "京师",
    "山东": "山东",
    "山西": "山西",
    "陕西": "陕西",
    "河南": "河南",
    "四川": "四川",
    "湖广": "湖广",
    "江淮/淮扬": "淮扬",
    "江南/南直隶": "江南",
    "福建": "福建",
    "两广": "两广",
    "台湾/大员": "大员",
}

REPO_ROOT = Path(__file__).resolve().parents[3]
BASE_MAP_PATH = REPO_ROOT / "assets" / "maps" / "late_ming_base_map.png"
PARCHMENT_COLOR = "#d8c49a"


def view_from_label(label: str) -> str:
    normalized = label.strip().lower()
    for view, view_label in VIEW_LABELS.items():
        if normalized in {view, view_label.lower()}:
            return view
    raise ValueError(f"Unknown map view: {label}")
