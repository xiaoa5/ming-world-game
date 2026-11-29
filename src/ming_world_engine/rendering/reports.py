"""Human-readable observed and debug reports."""

from __future__ import annotations

from ming_world_engine.observation import observe, visible_active_issue_titles
from ming_world_engine.rules import EventLogEntry
from ming_world_engine.rules._shared import (
    consensus_band,
    misery_band,
    rebel_band,
    unrest_band,
)
from ming_world_engine.rules.personnel import capable_agent, province_official
from ming_world_engine.rules.rebellion import REBEL_CHANNELS, _new_rebel_delta
from ming_world_engine.rules.region_control import is_hostile_controlled_ming_region
from ming_world_engine.scenarios.default import PROVINCE_ORDER
from ming_world_engine.observation.visibility import public_liaodong_debt_view


def _account_text(value: object) -> str:
    return "未明" if value is None else str(round(float(value), 1))


def render_observed_report(
    world: dict,
    month: int,
    fired: list[str],
    fired_events: list[EventLogEntry] | None = None,
) -> str:
    report = observe(world)
    lines = [
        "",
        f"=== 第 {month} 月奏报 ===",
        f"户部库银：{round(world['treasury'])}",
    ]
    debt = public_liaodong_debt_view(world)
    central_claim = debt["central_dushi_budget_claim"]
    frontier_arrears = debt["frontier_army_operational_arrears"]
    lines.append(
        "辽东饷账："
        f"中央督师预算欠项 {_account_text(central_claim['arrears'])}，"
        f"边军实际积欠 {_account_text(frontier_arrears)}"
        "（联动口径，不可相加）"
    )
    liao = world["liao"]
    if liao["mutiny"]:
        lines.append("★辽东军报：军士索饷哗溃、军镇失控，后金乘势进逼！★")
    elif (
        liao["cost"] > 0
        or liao["pressure"] > 0
        or central_claim["arrears"]
        or frontier_arrears
    ):
        liao_line = (
            "辽东军报：本月督师预算"
            f"实付 {_account_text(central_claim['actual_paid'])} / "
            f"应付 {_account_text(central_claim['monthly_due'])}；饷账见上"
        )
        p = liao["pressure"]
        if p >= 75:
            liao_line += "；边臣急奏：军士鼓噪索饷，辽东军心将变"
        elif p >= 45:
            liao_line += "；兵部奏：辽东军心不稳"
        elif p >= 20:
            liao_line += "；户部奏：辽饷支应维艰"
        lines.append(liao_line)
    lines.append("地方奏报：")
    for name in PROVINCE_ORDER:
        value = report[name]
        line = f"  {name}: 民情{unrest_band(value)}，奏报指数 {value}"
        agent = capable_agent(world, name)
        prov = world["provinces"][name]
        mode = world.get("regions", {}).get(name, {}).get("mode")
        if is_hostile_controlled_ming_region(world, name):
            controller = world.get("regions", {}).get(name, {}).get("controller_id", "敌方")
            line += f"（该地已失控，{controller}据其地；政令不达，奏报多为旧闻）"
        elif mode == "contested":
            line += "（兵戈交错，驿路不稳，奏报迟误）"
        elif agent in {"官", "太监"}:
            reporter = province_official(world, name)[0] if agent == "官" else "镇守太监"
            line += (
                f"（{reporter}详报：流寇{rebel_band(prov['rebel_power'])}、"
                f"民困{misery_band(prov['misery'])}）"
            )
        elif agent == "吏":  # A7 常规胥吏：奏报略有失真，流寇只闻风声
            rumor = "流寇有传闻" if prov["rebel_power"] > 50 else "流寇未明"
            line += f"（胥吏粗report：{rumor}、民困{misery_band(prov['misery'])}，所报略有失真）"
        else:
            line += "（无得力之臣，所报恐失实）"
        lines.append(line)

    c = world["consensus"]
    lines.append("朝议风向：")
    lines.append(f"  礼法祖制：{consensus_band(c['orthodoxy'])}")
    lines.append(f"  改革议论：{consensus_band(c['reform'])}")
    lines.append(f"  内廷干政：{consensus_band(c['eunuch_tolerance'])}")
    obs_windows = []
    if world["liao"]["pressure"] > 60:
        obs_windows.append("辽饷危殆")
    if world["treasury"] < 80:
        obs_windows.append("府库将罄")
    if obs_windows:
        lines.append(f"（国难之际：{'、'.join(obs_windows)}——行非常之政，朝议或宽）")

    active_issue_titles = visible_active_issue_titles(world)
    if active_issue_titles:
        lines.append("当前危机/待办事项：" + "、".join(active_issue_titles))

    visible_events = [name for name in fired if name != "瞒报"]
    if visible_events:
        lines.append("本月传闻：" + "、".join(visible_events))
    else:
        lines.append("本月传闻：无明确大事。")

    visible_event_titles = [
        event.title
        for event in (fired_events or [])
        if event.visible
        and not event.event_id.endswith(":ongoing")
        and not event.event_id.endswith(":failed_ongoing")
    ]
    if visible_event_titles:
        lines.append("本月大事：" + "、".join(visible_event_titles))
    return "\n".join(lines)


def render_debug_report(
    world: dict,
    fired: list[str],
    fired_events: list[EventLogEntry] | None = None,
) -> str:
    lines = ["", "[debug truth]"]
    for name in PROVINCE_ORDER:
        province = world["provinces"][name]
        p_fire = min(0.90, (province["misery"] / 100.0) ** 1.5) * 100.0
        fired_marker = " yes" if province.get("_fired_this_month") else " no"
        lines.append(
            "  "
            + f"{name}: unrest={province['unrest']:.1f}, "
            + f"rebel={province['rebel_power']:.1f}, "
            + f"misery={province['misery']:.1f}, "
            + f"dark_flow={province['dark_flow']:.3f}, "
            + f"dev={province['devastation']:.0f}, cap={province['capture_bonus']:.3f}, "
            + f"p_fire={p_fire:.1f}%, fired={fired_marker}"
            + ("  [镇守太监]" if province.get("eunuch") else "")
        )
    # 流寇内生账目（只列有火势或本月有进出账的省）：net = 招募+裹挟+掠 − 饿−逃−封−剿−抚。
    rebel_lines = []
    for name in PROVINCE_ORDER:
        province = world["provinces"][name]
        bd = province.get("rebel_delta") or _new_rebel_delta()
        active = province["rebel_power"] > 0.5 or any(
            abs(bd[k]) > 1e-6 for k in REBEL_CHANNELS
        )
        if active:
            rebel_lines.append(
                f"    {name}: rp={province['rebel_power']:.1f} "
                f"食{province.get('rebel_food', 0.0):.0f} 机{province.get('rebel_mobility', 1.0):.2f} "
                f"组{province.get('rebel_org', 0.0):.2f} 支{province.get('rebel_support', 0.0):.2f} | "
                f"招{bd['recruitment']:.1f} 裹{bd['neighbor_inflow']:.1f} 掠{bd['loot_gain']:.1f} 事+{bd['event_gain']:.1f} "
                f"饿{bd['starvation_loss']:.1f} 逃{bd['desertion_loss']:.1f} 封{bd['blockade_effect']:.1f} "
                f"剿{bd['combat_loss']:.1f} 抚{bd['amnesty_absorption']:.1f} 事-{bd['event_loss']:.1f} "
                f"net{bd['net_delta']:+.1f}"
            )
    if rebel_lines:
        lines.append("  流寇账目:")
        lines.extend(rebel_lines)
    for name, official in world["officials"].items():
        lines.append(
            "  "
            + f"{name}: province={official['province']}, "
            + f"loyalty={official['loyalty']:.1f}"
        )
    liao = world["liao"]
    debt = public_liaodong_debt_view(world)
    central_claim = debt["central_dushi_budget_claim"]
    frontier_arrears = debt["frontier_army_operational_arrears"]
    lines.append(
        "  辽东: "
        + f"督师预算欠项={_account_text(central_claim['arrears'])}, "
        + f"边军实际积欠={_account_text(frontier_arrears)}, "
        + f"军心={liao['morale']:.0f}, 忠诚={liao['loyalty']:.0f}, 压力={liao['pressure']:.0f}"
    )
    c = world["consensus"]
    lines.append(
        "  共识: "
        + f"orthodoxy={c['orthodoxy']:.0f}, "
        + f"reform={c['reform']:.0f}, "
        + f"eunuch_tolerance={c['eunuch_tolerance']:.0f}"
    )
    f_ = world["last_fiscal"]
    lines.append(
        "  财政: "
        + f"上缴={f_['regional_remit']:.0f}, 中央={f_['central_upkeep']:.0f}, "
        + f"督师预算应付={_account_text(f_.get('dushi_due'))}/"
        + f"实付={_account_text(f_.get('dushi_paid'))}/"
        + f"本月欠付={_account_text(f_.get('dushi_shortfall'))}, "
        + f"行动={f_['action_spending']:.0f}, 加税={f_['tax_pulse_income']:.0f}, "
        + f"裁省={f_['spending_cuts']:.0f}, 规则={f_.get('rule_effects', 0.0):+.0f}, "
        + f"月底={f_['ending_treasury']:.0f}"
    )
    if world["bankruptcy_streak"] > 0:
        lines.append(f"  ★府库空转 streak={world['bankruptcy_streak']}（国家机器空转，伤官僚/共识/隐流）")
    crisis = []
    if world["liao"]["pressure"] > 60:
        crisis.append("辽饷")
    if world["treasury"] < 80:
        crisis.append("府库")
    if any(p["rebel_power"] > 50 for p in world["provinces"].values()):
        crisis.append("流寇")
    lines.append("  危机窗口: " + ("、".join(crisis) if crisis else "无"))
    lines.append("  cards=" + ("、".join(fired) if fired else "none"))
    if fired_events:
        lines.append(
            "  events="
            + "、".join(f"{event.event_id}:{event.title}" for event in fired_events)
        )
    else:
        lines.append("  events=none")
    flags = world.get("event_flags", {})
    if flags:
        parts = [
            f"{event_id}@{data.get('fired_month', '?')}"
            for event_id, data in sorted(flags.items())
        ]
        lines.append("  event_flags=" + "、".join(parts))
    active_issues = world.get("active_issues", {})
    if active_issues:
        parts = [
            f"{issue_id}@{data.get('started_month', '?')}->{data.get('last_month', '?')}"
            for issue_id, data in sorted(active_issues.items())
            if isinstance(data, dict)
        ]
        lines.append("  active_issues=" + "、".join(parts))
    else:
        lines.append("  active_issues=none")
    issue_log = world.get("issue_log", [])
    if issue_log:
        lines.append(
            "  issue_log_tail="
            + "、".join(entry.event_id for entry in issue_log[-5:])
        )
    return "\n".join(lines)
