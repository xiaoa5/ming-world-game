"""Region aliases used by content rules and migration adapters."""

from __future__ import annotations

from dataclasses import dataclass


CANONICAL_REGIONS: tuple[str, ...] = (
    "东江/皮岛",
    "辽东/关宁",
    "山海关",
    "蓟镇",
    "宣大",
    "北直隶/京师",
    "山东",
    "山西",
    "陕西",
    "河南",
    "四川",
    "湖广",
    "江淮/淮扬",
    "江南/南直隶",
)
# R7 added two southern Ming administrative provinces after the legacy strategic
# core was established.  Accept them in civil commands without widening the
# legacy core's military-rights/defense-region semantics.
VALID_PROVINCES = set(CANONICAL_REGIONS) | {"福建", "两广"}


@dataclass(frozen=True)
class RegionAlias:
    alias: str
    canonical: str


@dataclass(frozen=True)
class RegionGroup:
    id: str
    members: tuple[str, ...]


REGION_ALIASES: tuple[RegionAlias, ...] = (
    RegionAlias("dongjiang", "东江/皮岛"),
    RegionAlias("东江", "东江/皮岛"),
    RegionAlias("皮岛", "东江/皮岛"),
    RegionAlias("pidao", "东江/皮岛"),
    RegionAlias("liaodong", "辽东/关宁"),
    RegionAlias("辽东", "辽东/关宁"),
    RegionAlias("关宁", "辽东/关宁"),
    RegionAlias("guanning", "辽东/关宁"),
    RegionAlias("shanhaiguan", "山海关"),
    RegionAlias("jizhen", "蓟镇"),
    RegionAlias("xuan_da", "宣大"),
    RegionAlias("xuanda", "宣大"),
    RegionAlias("beizhili", "北直隶/京师"),
    RegionAlias("北直隶", "北直隶/京师"),
    RegionAlias("京师", "北直隶/京师"),
    RegionAlias("capital", "北直隶/京师"),
    RegionAlias("shandong", "山东"),
    RegionAlias("shanxi", "山西"),
    RegionAlias("shaanxi", "陕西"),
    RegionAlias("henan", "河南"),
    RegionAlias("sichuan", "四川"),
    RegionAlias("huguang", "湖广"),
    RegionAlias("jianghuai", "江淮/淮扬"),
    RegionAlias("江淮", "江淮/淮扬"),
    RegionAlias("淮扬", "江淮/淮扬"),
    RegionAlias("江北", "江淮/淮扬"),
    RegionAlias("huaiyang", "江淮/淮扬"),
    RegionAlias("nanzhili", "江南/南直隶"),
    RegionAlias("南直隶", "江南/南直隶"),
    RegionAlias("江南", "江南/南直隶"),
    RegionAlias("江南/浙江", "江南/南直隶"),
    RegionAlias("江浙", "江南/南直隶"),
    RegionAlias("jiangnan", "江南/南直隶"),
)

_ALIAS_TO_CANONICAL = {entry.alias: entry.canonical for entry in REGION_ALIASES}
_ALIAS_TO_CANONICAL.update({region: region for region in CANONICAL_REGIONS})


def canonical_region_id(region_id: str) -> str:
    """Resolve an external region id to the current canonical region name."""

    return _ALIAS_TO_CANONICAL.get(region_id, region_id)


__all__ = [
    "CANONICAL_REGIONS",
    "VALID_PROVINCES",
    "RegionAlias",
    "RegionGroup",
    "REGION_ALIASES",
    "canonical_region_id",
]
