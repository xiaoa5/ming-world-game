"""Player-visible observation and visibility projections."""

from __future__ import annotations

from collections.abc import Mapping
import math

from ming_world_engine.rules._shared import (
    consensus_band,
    devastation_band,
    misery_band,
    rebel_band,
    unrest_band,
)
from ming_world_engine.rules.dushi import liaodong_debt_accounts
from ming_world_engine.rules.personnel import capable_agent, province_official
from ming_world_engine.rules.region_control import is_hostile_controlled_ming_region
from ming_world_engine.scenarios.default import PROVINCE_ORDER


LIAODONG_ACCOUNTING_RELATIONSHIP = "linked_non_additive_views"


def _public_account_amount(value: object) -> float | None:
    """Return one finite public account amount without manufacturing zero."""

    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    amount = float(value)
    if not math.isfinite(amount) or amount < 0.0:
        return None
    return round(amount, 3)


def public_liaodong_debt_view(world: Mapping[str, object]) -> dict[str, object]:
    """Project the two linked Liaodong payroll views without internal IDs.

    The sanctioned rules helper owns account aggregation.  This public layer
    only validates and renames its values; absent or malformed producers remain
    ``None`` so Player surfaces can never turn missing truth into a false zero.
    """

    raw = liaodong_debt_accounts(world)
    central = raw.get("central_dushi") if isinstance(raw, Mapping) else None
    frontier = raw.get("frontier_army") if isinstance(raw, Mapping) else None
    central = central if isinstance(central, Mapping) else {}
    frontier = frontier if isinstance(frontier, Mapping) else {}
    return {
        "accounting_relationship": LIAODONG_ACCOUNTING_RELATIONSHIP,
        "central_dushi_budget_claim": {
            "monthly_due": _public_account_amount(central.get("due")),
            "actual_paid": _public_account_amount(central.get("paid")),
            "arrears": _public_account_amount(central.get("arrears")),
        },
        "frontier_army_operational_arrears": _public_account_amount(
            frontier.get("arrears")
        ),
    }


def reset_observer(world: dict) -> None:
    world["last_seen"] = {
        name: province["unrest"] for name, province in world["provinces"].items()
    }


def observe(world: dict) -> dict[str, int]:
    report: dict[str, int] = {}
    for name, province in world["provinces"].items():
        if is_hostile_controlled_ming_region(world, name):
            report[name] = round(world["last_seen"].get(name, province["unrest"]))
            continue

        mode = world.get("regions", {}).get(name, {}).get("mode")
        agent = capable_agent(world, name)
        if agent in {"官", "太监"}:
            seen = province["unrest"]  # 得力经手人：当月实情，无延迟、无瞒报
        elif agent == "吏":  # A7 常规胥吏：当月实情与上月旧报的混合，高隐流下略压（半瞎不全瞎）
            seen = 0.65 * province["unrest"] + 0.35 * world["last_seen"][name]
            if province["dark_flow"] > 0.30:
                seen *= 0.85
        else:  # 无人替你看：滞后一月 + 高隐流瞒报
            seen = world["last_seen"][name]
            if province["dark_flow"] > 0.30:
                seen *= 0.70
        if mode == "contested":
            seen = 0.55 * seen + 0.45 * world["last_seen"][name]
        report[name] = round(seen)
        world["last_seen"][name] = province["unrest"]
    return report


def visible_active_issue_titles(world: dict) -> list[str]:
    titles: list[str] = []
    for issue_id, issue in sorted(world.get("active_issues", {}).items()):
        if not isinstance(issue, dict):
            continue
        if issue.get("visible", True):
            title = str(issue.get("title", issue_id))
            if issue.get("status") == "failed":
                title += "（失控）"
            titles.append(title)
    return titles


def crisis_windows(world: dict, observed: bool = False) -> list[str]:
    """当前激活的危机窗口。

    debug 模式（observed=False）：辽饷 / 府库 / 流寇——直接读 truth 阈值，
        与 render_debug_report 同口径（辽饷: pressure>60；府库: treasury<80；流寇: 任一省 rebel_power>50）。
    observed 模式（observed=True）：辽饷危殆 / 府库将罄可直接显示（与 render_observed_report 同）；
        流寇只有在"有眼的省"（官/太监）已看出某地流寇成势时才显示——没经手人的省看不见流寇成势。
    """
    liao_pressure = world["liao"]["pressure"]
    treasury = world["treasury"]
    windows: list[str] = []
    if observed:
        if liao_pressure > 60:
            windows.append("辽饷危殆")
        if treasury < 80:
            windows.append("府库将罄")
        if any(
            province["rebel_power"] > 50 and capable_agent(world, name) != "无"
            for name, province in world["provinces"].items()
        ):
            windows.append("流寇蜂起")
    else:
        if liao_pressure > 60:
            windows.append("辽饷")
        if treasury < 80:
            windows.append("府库")
        if any(p["rebel_power"] > 50 for p in world["provinces"].values()):
            windows.append("流寇")
    return windows


def observed_snapshot(world: dict) -> dict:
    """玩家可见信息的结构化快照——只露 observed，绝不泄露 truth 数值。

    C1 可见性契约见 docs/r6_c1_visibility_contract.md。
    与 render_observed_report 同源：内部调用 observe()，因此【会推进观测者记忆 last_seen】，
    和 CLI 每月渲染一次奏报是一回事。==> 每月只应调用一次（app_debug 在 init 与每次 step 后
    各调一次并缓存，渲染只读缓存，不在每次 Streamlit rerun 时重算）。

    没有得力经手人（官/太监）的省：奏报滞后/失实，且看不清流寇与民困（band 记 "未明"）。
    """
    report = observe(world)  # {省: 观测民情指数}；同时推进 last_seen
    regions: dict[str, dict] = {}
    for name in PROVINCE_ORDER:
        province = world["provinces"][name]
        agent = capable_agent(world, name)
        seen = report[name]
        meta = world.get("regions", {}).get(name, {})
        mode = meta.get("mode", "administered")
        region = {
            "observed_unrest": seen,
            "unrest_band": unrest_band(seen),
            "agent": agent,
            "mode": mode,
            "controller_id": meta.get("controller_id", ""),
            "control_note": "",
            "neighbors": list(province.get("neighbors", meta.get("neighbors", ()))),
        }
        if is_hostile_controlled_ming_region(world, name):
            region.update(
                {
                    "reporter": None,
                    "rebel_band": "未明",
                    "misery_band": "未明",
                    "devastation_band": "未明",
                    "note": "该地已失控，政令不达，奏报多为旧闻",
                    "control_note": "occupied",
                }
            )
        elif mode == "contested":
            region["control_note"] = "contested"
            if agent in {"官", "太监"}:
                region.update(
                    {
                        "reporter": province_official(world, name)[0] if agent == "官" else "镇守太监",
                        "rebel_band": rebel_band(province["rebel_power"]),
                        "misery_band": misery_band(province["misery"]),
                        "devastation_band": devastation_band(province["devastation"]),
                        "note": "兵戈交错，驿路不稳，奏报迟误",
                    }
                )
            elif agent == "吏":
                region.update(
                    {
                        "reporter": "胥吏",
                        "rebel_band": "有传闻" if province["rebel_power"] > 50 else "未明",
                        "misery_band": misery_band(province["misery"]),
                        "devastation_band": "未明",
                        "note": "兵戈交错，驿路不稳，奏报迟误",
                    }
                )
            else:
                region.update(
                    {
                        "reporter": None,
                        "rebel_band": "未明",
                        "misery_band": "未明",
                        "devastation_band": "未明",
                        "note": "兵戈交错，所报恐失实",
                    }
                )
        elif agent in {"官", "太监"}:  # 得力经手人：详报，流寇/民困/残破 band 准确
            region.update(
                {
                    "reporter": province_official(world, name)[0] if agent == "官" else "镇守太监",
                    "rebel_band": rebel_band(province["rebel_power"]),
                    "misery_band": misery_band(province["misery"]),
                    "devastation_band": devastation_band(province["devastation"]),
                    "note": "详报",
                }
            )
        elif agent == "吏":  # A7 常规胥吏：略有失真，流寇只闻风声、残破说不准
            region.update(
                {
                    "reporter": "胥吏",
                    "rebel_band": "有传闻" if province["rebel_power"] > 50 else "未明",
                    "misery_band": misery_band(province["misery"]),
                    "devastation_band": "未明",
                    "note": "普通官僚，奏报略有失真",
                }
            )
        else:  # 无：所报恐失实，流寇/民困/残破皆未明
            region.update(
                {
                    "reporter": None,
                    "rebel_band": "未明",
                    "misery_band": "未明",
                    "devastation_band": "未明",
                    "note": "无得力之臣，所报恐失实",
                }
            )
        regions[name] = region

    regions_meta: dict[str, dict] = {}
    for region_id, meta in world.get("regions", {}).items():
        mode = meta.get("mode", "")
        if is_hostile_controlled_ming_region(world, region_id):
            control_note = "occupied"
        elif mode == "contested":
            control_note = "contested"
        else:
            control_note = ""
        regions_meta[region_id] = {
            "controller_id": meta.get("controller_id", ""),
            "mode": mode,
            "control_note": control_note,
            "neighbors": list(meta.get("neighbors", ())),
        }

    liao = world["liao"]
    p = liao["pressure"]
    if liao["mutiny"]:
        warning_band = "哗变"
    elif p >= 75:
        warning_band = "军心将变"
    elif p >= 45:
        warning_band = "军心不稳"
    elif p >= 20:
        warning_band = "支应维艰"
    else:
        warning_band = "平稳"

    c = world["consensus"]
    public_debt = public_liaodong_debt_view(world)
    central_arrears = public_debt["central_dushi_budget_claim"]["arrears"]
    frontier_arrears = public_debt["frontier_army_operational_arrears"]
    debt_is_active = any(
        amount is None or amount > 0.0
        for amount in (central_arrears, frontier_arrears)
    )
    return {
        "month": world["month"],
        "treasury": round(world["treasury"]),
        "regions": regions,
        "regions_meta": regions_meta,
        "liao": {
            # Account uncertainty is conservatively active; it must not be
            # collapsed into the same state as a known zero balance.
            "active": bool(liao["mutiny"] or p > 0.0 or debt_is_active),
            "cost_visible": round(liao["cost"]),
            # Deprecated compatibility alias.  It is the operational account
            # projection, never the detached legacy ``world.liao.arrears``.
            "arrears_visible": public_debt["frontier_army_operational_arrears"],
            "warning_band": warning_band,
            "mutiny": liao["mutiny"],
            **public_debt,
        },
        "consensus": {
            "orthodoxy_band": consensus_band(c["orthodoxy"]),
            "reform_band": consensus_band(c["reform"]),
            "eunuch_tolerance_band": consensus_band(c["eunuch_tolerance"]),
            "observed_crisis_windows": crisis_windows(world, observed=True),
        },
        "issues": {"active": visible_active_issue_titles(world)},
    }
