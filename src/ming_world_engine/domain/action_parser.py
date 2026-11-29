from __future__ import annotations

from ming_world_engine.domain.action_specs import FACILITY_SPECS, UNIT_UPGRADES
from ming_world_engine.domain.actions import PlayerAction
from ming_world_engine.domain.offices import OFFICE_ORDER, OFFICE_SPECS
from ming_world_engine.domain.regions import VALID_PROVINCES, canonical_region_id
from ming_world_engine.rules._shared import parse_amount


def parse_action(line: str) -> PlayerAction:
    text = line.strip()
    if not text:
        return PlayerAction("空过")
    if text in {"help", "帮助", "？", "?"}:
        return PlayerAction("help")
    if text in {"quit", "exit", "退出"}:
        return PlayerAction("quit")
    if text == "空过":
        return PlayerAction("空过")

    parts = text.split()
    kind = parts[0]

    if kind in {"派官", "调任", "督师"}:
        if len(parts) != 3:
            raise ValueError(f"{kind} 格式：{kind} <人物> <地区>")
        province = canonical_region_id(parts[2])
        if province not in VALID_PROVINCES:
            raise ValueError(f"未知地区：{parts[2]}")
        return PlayerAction(kind=kind, actor=parts[1], province=province)

    # 刀7 人事：任命走官职注册表（人职分离），罢免/召回反向。人物/在任校验在执行阶段对 world 做。
    if kind == "任命":
        if len(parts) != 3:
            raise ValueError("任命 格式：任命 <人物> <官职>")
        if parts[2] not in OFFICE_SPECS:
            raise ValueError(f"未知官职：{parts[2]}（可任：{'/'.join(OFFICE_ORDER)}）")
        return PlayerAction("任命", actor=parts[1], target=parts[2])
    if kind == "罢免":
        if len(parts) != 2:
            raise ValueError("罢免 格式：罢免 <官职>")
        if parts[1] not in OFFICE_SPECS:
            raise ValueError(f"未知官职：{parts[1]}（可任：{'/'.join(OFFICE_ORDER)}）")
        return PlayerAction("罢免", target=parts[1])
    if kind == "召回":
        if len(parts) != 2:
            raise ValueError("召回 格式：召回 <人物>")
        return PlayerAction("召回", actor=parts[1])

    # 刀8b 军队指挥组：派将 <军> <人> <职位>（副将/参谋/后勤/监军）/ 卸将 <军> <职位>。
    if kind == "派将":
        if len(parts) != 4:
            raise ValueError("派将 格式：派将 <军队> <人物> <职位>（副将/参谋/后勤/监军）")
        return PlayerAction("派将", target=parts[1], actor=parts[2], role=parts[3])
    if kind == "卸将":
        if len(parts) != 3:
            raise ValueError("卸将 格式：卸将 <军队> <职位>")
        return PlayerAction("卸将", target=parts[1], role=parts[2])

    if kind in {"裁驿", "核账", "派太监"}:
        if len(parts) != 2:
            raise ValueError(f"{kind} 格式：{kind} <省>")
        province = parts[1]
        if province not in VALID_PROVINCES:
            raise ValueError(f"未知省份：{province}")
        return PlayerAction(kind, province, 0)

    if kind == "裁宗禄":  # PR-024：国策、无省——裁减宗禄（动皇帝亲戚）
        if len(parts) != 2:
            raise ValueError("裁宗禄 格式：裁宗禄 <数额>")
        return PlayerAction("裁宗禄", amount=parse_amount(parts[1]))

    if kind == "拨饷":  # 刀9：拨督师饷——拨饷 督师 <额>；设计债 B1：拨饷 关宁|东江 <额>（协饷，进藩镇自有金库）
        if len(parts) != 3 or parts[1] not in {"督师", "关宁", "东江"}:
            raise ValueError("拨饷 格式：拨饷 督师|关宁|东江 <数额>")
        return PlayerAction("拨饷", target=parts[1], amount=parse_amount(parts[2]))

    if kind == "迁都":  # 刀1.5：崇祯主角的关键选择——迁都 <省>（典型南京/江南）
        if len(parts) != 2:
            raise ValueError("迁都 格式：迁都 <省>")
        province = parts[1]
        if province not in VALID_PROVINCES:
            raise ValueError(f"未知省份：{province}")
        return PlayerAction("迁都", province=province)

    if kind == "建造":  # 刀4b：建设施——建造 <省> <设施>
        if len(parts) != 3:
            raise ValueError("建造 格式：建造 <省> <设施>（设施：" + "/".join(FACILITY_SPECS) + "）")
        province = parts[1]
        if province not in VALID_PROVINCES:
            raise ValueError(f"未知省份：{province}")
        if parts[2] not in FACILITY_SPECS:
            raise ValueError(f"未知设施：{parts[2]}（可建：{'/'.join(FACILITY_SPECS)}）")
        return PlayerAction("建造", province=province, target=parts[2])

    if kind == "升级":  # 刀5b：研发单位升级——升级 <燧发枪/近代骑兵/法国炮>
        if len(parts) != 2:
            raise ValueError("升级 格式：升级 <" + "/".join(UNIT_UPGRADES) + ">")
        if parts[1] not in UNIT_UPGRADES:
            raise ValueError(f"未知升级：{parts[1]}（可研：{'/'.join(UNIT_UPGRADES)}）")
        return PlayerAction("升级", target=parts[1])

    if kind in {"加税", "增饷", "赈济", "剿匪", "军事封锁", "封锁",
                "整顿财税", "财税", "招抚", "招安", "清丈", "核优免"}:
        if len(parts) != 3:
            raise ValueError(f"{kind} 格式：{kind} <省> <数额>")
        province = parts[1]
        if province not in VALID_PROVINCES:
            raise ValueError(f"未知省份：{province}")
        if kind == "封锁":
            kind = "军事封锁"
        if kind == "财税":  # 别名
            kind = "整顿财税"
        if kind == "招安":  # 别名
            kind = "招抚"
        return PlayerAction(kind, province, parse_amount(parts[2]))

    # PR-017d 军事命令：军队名/地区在执行阶段对 world 校验（parse 阶段只 canonicalize 已知 alias）。
    if kind == "募兵":
        if len(parts) != 3:
            raise ValueError("募兵 格式：募兵 <地区> <数额>")
        province = canonical_region_id(parts[1])
        if province not in VALID_PROVINCES:
            raise ValueError(f"未知地区：{parts[1]}（募兵仅限大明行政区）")
        return PlayerAction("募兵", province=province, amount=parse_amount(parts[2]))

    if kind in {"练兵", "配械", "补给"}:
        if len(parts) != 3:
            raise ValueError(f"{kind} 格式：{kind} <军队> <数额>")
        return PlayerAction(kind, actor=parts[1], amount=parse_amount(parts[2]))

    if kind == "进军":
        if len(parts) != 3:
            raise ValueError("进军 格式：进军 <军队> <地区>")
        return PlayerAction("进军", actor=parts[1], province=canonical_region_id(parts[2]))

    if kind == "攻击":
        if len(parts) != 3:
            raise ValueError("攻击 格式：攻击 <我军> <敌军>")
        return PlayerAction("攻击", actor=parts[1], target=parts[2])

    if kind == "分兵":
        if len(parts) != 3:
            raise ValueError("分兵 格式：分兵 <军队> <数额>")
        return PlayerAction("分兵", actor=parts[1], amount=parse_amount(parts[2]))

    if kind == "合兵":
        if len(parts) != 3:
            raise ValueError("合兵 格式：合兵 <军队甲> <军队乙>")
        return PlayerAction("合兵", actor=parts[1], target=parts[2])

    raise ValueError("无法识别命令。输入 help 查看可用命令。")


__all__ = [
    "parse_action",
]
