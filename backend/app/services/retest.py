"""修复复测联合判定。

验收必须同时用「植被覆盖率」和「水质复测（溶解氧）」两项证据判定：
- 两个必测指标分别对照**本项目**设定的下限；
- 任一项缺失时先登记待补原因，而不是直接按不达标处理；
- 同一水质样本只取一个修订（revision）的完整快照，禁止一项用补正前、
  另一项用补正后的值拼出报告；
- 判定结果同时给出单项结论和生态评分，供治理队长签发及修复项目登记完工使用。
"""
from __future__ import annotations

import re
import threading
from datetime import datetime
from typing import Any

from app.store import store

# 未配置项目下限时使用的行业默认值：植被覆盖率不低于 70%，溶解氧不低于 5.0mg/L。
DEFAULT_VEGETATION_MIN = 70.0
DEFAULT_DISSOLVED_OXYGEN_MIN = 5.0

REQUIRED_INDICATORS = ("植被覆盖率", "溶解氧")
SAMPLE_FIELDS = ("采样日期", "pH值", "溶解氧", "氨氮浓度", "藻类密度", "所属水域")
LAB_RECEIPT_ROLE = "检测员"

# 实验室更正提交与签发同一时刻发生时，串行化样本修订和签发快照的读取。
SAMPLE_LOCK = threading.RLock()


def parse_number(value: Any) -> float | None:
    """把 "72%"、"4.8mg/L" 之类的业务文本解析成数字，失败返回 None。"""
    if value is None:
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    match = re.search(r"-?\d+(?:\.\d+)?", str(value))
    if not match:
        return None
    try:
        return float(match.group(0))
    except ValueError:
        return None


def parse_dissolved_oxygen(value: Any) -> float | None:
    """从 "pH7.3 DO4.8 NH3-N0.32" 或直接数值中解析溶解氧。"""
    if value is None:
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    text = str(value)
    match = re.search(r"(?:DO|溶解氧)\s*[:：]?\s*(-?\d+(?:\.\d+)?)", text, re.IGNORECASE)
    if match:
        return float(match.group(1))
    return parse_number(text)


# ------------------------------------------------------------
# 样本与项目关联
# ------------------------------------------------------------

def find_project_for_check(check: dict[str, Any]) -> dict[str, Any] | None:
    project_id = check.get("_eco_restore_id") or check.get("_source_eco_restore_id")
    if project_id is not None:
        project = store.find("eco_restore", int(project_id))
        if project is not None:
            return project
    water = check.get("_restore_water", "")
    if water:
        for project in store.rows("eco_restore"):
            if project.get("修复水域") == water:
                return project
    return None


def find_sample_for_check(check: dict[str, Any]) -> dict[str, Any] | None:
    """只认显式关联或本次验收创建的复测样本，避免误用日常监测数据。"""
    sample_id = check.get("_water_quality_id") or check.get("_source_water_quality_id")
    if sample_id is not None:
        return store.find("water_quality", int(sample_id))

    linked = [
        row for row in store.rows("water_quality")
        if row.get("_source_restore_check_id") == check.get("id")
    ]
    if linked:
        return max(linked, key=lambda row: (int(row.get("_revision") or 1), row.get("id", 0)))

    if check.get("_restore_water"):
        named = [
            row for row in store.rows("water_quality")
            if row.get("所属水域") == check.get("_restore_water")
            and row.get("_source_restore_check_id") == check.get("id")
        ]
        if named:
            return max(named, key=lambda row: row.get("id", 0))
    return None


def attach_sample_to_check(check: dict[str, Any], sample: dict[str, Any]) -> None:
    check["_water_quality_id"] = sample.get("id")
    check["_restore_water"] = sample.get("所属水域") or check.get("_restore_water", "")
    sample["_source_restore_check_id"] = check.get("id")


def project_limits(project: dict[str, Any] | None) -> tuple[float, float]:
    """返回 (植被覆盖率下限, 溶解氧下限)。每个项目可以单独配置。"""
    vegetation_min = DEFAULT_VEGETATION_MIN
    oxygen_min = DEFAULT_DISSOLVED_OXYGEN_MIN
    if project:
        configured_vegetation = parse_number(
            project.get("植被覆盖率下限", project.get("_vegetation_min")))
        configured_oxygen = parse_number(
            project.get("溶解氧下限", project.get("_oxygen_min")))
        if configured_vegetation is not None:
            vegetation_min = configured_vegetation
        if configured_oxygen is not None:
            oxygen_min = configured_oxygen
    return vegetation_min, oxygen_min


# ------------------------------------------------------------
# 样本修订快照
# ------------------------------------------------------------

def capture_sample(sample: dict[str, Any]) -> dict[str, Any]:
    """一次性读取样本在某个修订上的完整快照，后续判定只使用这份快照。"""
    values = {field: sample.get(field) for field in SAMPLE_FIELDS if field in sample}
    corrections = [dict(record) for record in sample.get("_corrections") or []]
    original = dict(sample.get("_original_values") or {})
    for field, value in values.items():
        original.setdefault(field, value)
    return {
        "id": sample.get("id"),
        "values": values,
        "原值": original,
        "补正记录": corrections,
        "修订": int(sample.get("_revision") or 1),
        "负责人": sample.get("负责人", ""),
        "实验室回执": next(
            (str(record.get("实验室回执")) for record in reversed(corrections)
             if record.get("实验室回执")),
            "",
        ),
        "采集时刻": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }


def correction_map(snapshot: dict[str, Any] | None) -> dict[str, Any]:
    """取快照里每个字段最后一次实验室更正的新值（初测不算补正）。"""
    corrected: dict[str, Any] = {}
    if not snapshot:
        return corrected
    for record in snapshot.get("补正记录") or []:
        if record.get("类型") == "初测":
            continue
        field = record.get("字段")
        if field and record.get("新值") is not None:
            corrected[field] = record.get("新值")
    return corrected


def lab_receipt(
    snapshot: dict[str, Any] | None,
    project: dict[str, Any] | None,
) -> dict[str, Any]:
    """实验室回执的接收人与回执编号；缺样本时也要说明回执由谁接收。"""
    receiver = str((snapshot or {}).get("负责人") or "")
    receipt_no = str((snapshot or {}).get("实验室回执") or "")
    if not receiver and project:
        receiver = str(project.get("负责人") or "")
    return {
        "接收角色": LAB_RECEIPT_ROLE,
        "接收人": receiver or "待指派检测员",
        "实验室回执编号": receipt_no,
        "说明": f"实验室更正回执由{LAB_RECEIPT_ROLE}接收并归档到水质检测记录",
    }


def _eco_score(
    vegetation: float | None,
    oxygen: float | None,
    vegetation_min: float,
    oxygen_min: float,
) -> float | None:
    """生态评分：植被覆盖率与溶解氧各占 50%，达到下限即得该项满分。"""
    if vegetation is None and oxygen is None:
        return None
    vegetation_score = 0.0 if vegetation is None else min(max(vegetation, 0.0), 100.0)
    if oxygen is None or oxygen_min <= 0:
        oxygen_score = 0.0
    else:
        oxygen_score = min(max(oxygen / oxygen_min * 100.0, 0.0), 100.0)
    return round(vegetation_score * 0.5 + oxygen_score * 0.5, 1)


# ------------------------------------------------------------
# 联合判定
# ------------------------------------------------------------

def evaluate_retest(
    check: dict[str, Any],
    sample_snapshot: dict[str, Any] | None = None,
    *,
    sample_resolved: bool = False,
) -> dict[str, Any]:
    """对一份验收报告做「植被覆盖率 + 溶解氧」联合判定。

    ``sample_snapshot`` 由签发流程预先抓取，确保整份报告只引用一个修订。
    返回值同时带中文业务字段和少量英文别名，方便页面和外部系统读取。
    """
    project = find_project_for_check(check)
    vegetation_min, oxygen_min = project_limits(project)

    if not sample_resolved:
        sample = find_sample_for_check(check)
        sample_snapshot = capture_sample(sample) if sample is not None else None

    vegetation_value = parse_number(check.get("植被覆盖率"))
    if vegetation_value is not None and vegetation_value <= 0:
        # 种子数据用 0% 表示“尚未复测”，按缺项处理，而不是按 0 分处理。
        vegetation_value = None

    if sample_snapshot is not None:
        oxygen_value = parse_number(sample_snapshot["values"].get("溶解氧"))
        if oxygen_value is not None and oxygen_value <= 0:
            # 触发验收时生成的占位复测样本（0）表示尚未实测，按缺项处理。
            oxygen_value = None
        revision = sample_snapshot.get("修订")
        original_map = dict(sample_snapshot.get("原值") or {})
        corrected_map = correction_map(sample_snapshot)
        used_map = dict(sample_snapshot.get("values") or {})
    else:
        oxygen_value = parse_dissolved_oxygen(check.get("水质复测"))
        revision = check.get("_revision_used")
        original_map = dict(check.get("_sample_original") or {})
        corrected_map = dict(check.get("_sample_corrected") or {})
        used_map = dict(check.get("_sample_used") or {})
        if oxygen_value is not None:
            used_map.setdefault("溶解氧", oxygen_value)

    # 报告的植被覆盖率也属于证据快照的一部分。
    original_map.setdefault("植被覆盖率", check.get("植被覆盖率"))
    used_map["植被覆盖率"] = check.get("植被覆盖率")
    if oxygen_value is not None:
        used_map["溶解氧"] = oxygen_value

    items: list[dict[str, Any]] = []
    missing_reasons: list[str] = []
    for indicator, value, minimum in (
        ("植被覆盖率", vegetation_value, vegetation_min),
        ("溶解氧", oxygen_value, oxygen_min),
    ):
        missing = value is None
        passed_item = bool(not missing and value >= minimum)
        item = {
            "指标": indicator,
            "原样本值": original_map.get(indicator),
            "补正值": corrected_map.get(indicator),
            "实际使用值": value,
            "本项下限": minimum,
            "达标": passed_item,
            "缺项": missing,
            "passed": passed_item,
        }
        if missing:
            reason = f"缺少{indicator}复测证据"
            item["待补原因"] = reason
            missing_reasons.append(reason)
            if sample_snapshot is None and indicator == "溶解氧":
                item["待补原因"] = "缺少溶解氧复测水样"
                missing_reasons[-1] = "缺少溶解氧复测水样"
        elif not passed_item:
            item["不达标原因"] = f"{indicator}{value}未达到本项目下限{minimum}"
        items.append(item)

    passed = all(item["达标"] for item in items) and not missing_reasons
    if missing_reasons:
        conclusion = "待补证"
    elif passed:
        conclusion = "达标"
    else:
        conclusion = "不达标"

    failure_reasons = [
        item["不达标原因"] for item in items
        if not item["达标"] and not item["缺项"]
    ]

    eco_score = _eco_score(vegetation_value, oxygen_value, vegetation_min, oxygen_min)
    receipt = lab_receipt(sample_snapshot, project)

    return {
        "验收报告": check.get("id"),
        "修复项目": project.get("id") if project else check.get("_eco_restore_id"),
        "项目名称": project.get("修复水域") if project else check.get("_restore_water", ""),
        "项目下限": {"植被覆盖率": vegetation_min, "溶解氧": oxygen_min},
        "单项判定": items,
        "items": items,
        "生态评分": eco_score,
        "eco_score": eco_score,
        "综合判定": conclusion,
        "passed": passed,
        "可签发": passed,
        "待补原因": missing_reasons,
        "missing_evidence": missing_reasons,
        "未达标原因": failure_reasons,
        "样本修订": revision,
        "样本已更正": bool(corrected_map),
        "原样本值": original_map,
        "补正值": corrected_map,
        "实际使用值": used_map,
        "实验室回执": receipt,
        "_sample_snapshot": sample_snapshot,
    }


def signed_view(check: dict[str, Any]) -> dict[str, Any]:
    """回查旧签发：保留签发时冻结的实际使用值，同时标出当前已知的补正值。"""
    snapshot = check.get("_signoff_snapshot")
    if not snapshot:
        live = evaluate_retest(check)
        result = dict(live)
        result["签发快照"] = False
        result["是否已签发"] = check.get("status") == "已确认"
        if result["是否已签发"]:
            result["回查说明"] = (
                "该报告在启用签发快照前签发，实际使用值取自报告登记的水质复测文本；"
                "如样本此后有实验室更正，补正值单独列示，不覆盖签发时的读数。"
            )
        return result

    result = {
        key: value for key, value in snapshot.items()
        if key != "_sample_snapshot"
    }
    result["单项判定"] = [dict(item) for item in snapshot.get("单项判定") or []]
    result["items"] = result["单项判定"]
    result["签发快照"] = True
    result["是否已签发"] = True
    result["签发时间"] = check.get("_signed_at", "")
    result["签发时修订"] = snapshot.get("样本修订")

    # 签发后实验室可能又提交了更正：当前补正值与签发时实际使用值必须分开呈现。
    current_sample = find_sample_for_check(check)
    if current_sample is not None:
        current = capture_sample(current_sample)
        current_corrected = correction_map(current)
        for item in result["单项判定"]:
            indicator = item.get("指标")
            if indicator in current_corrected:
                item["签发时补正值"] = item.get("补正值")
                item["补正值"] = current_corrected[indicator]
        result["当前样本修订"] = current.get("修订")
    result["回查说明"] = (
        "原样本值为补正前读数，补正值为实验室最新更正读数，"
        "实际使用值为签发当时冻结的读数；三者不可混用。"
    )
    return result


def retest_failure_message(judgment: dict[str, Any]) -> str:
    """把判定结果压缩成签发失败时页面上能直接读懂的一句话。"""
    missing = judgment.get("missing_evidence") or []
    failures = judgment.get("未达标原因") or [
        item.get("不达标原因", "") for item in judgment.get("items") or []
        if not item.get("达标") and not item.get("缺项")
    ]
    receipt = judgment.get("实验室回执") or {}
    receiver = f"{receipt.get('接收角色')}（{receipt.get('接收人')}）"
    if missing:
        evidence = f"缺{'、'.join(missing)}"
        if failures:
            evidence += f"；{'；'.join(failures)}"
        return f"签发失败：{evidence}；待补原因已登记；实验室回执由{receiver}接收"

    details = []
    for item in judgment.get("items") or []:
        if item.get("达标"):
            continue
        detail = f"{item['指标']}{item.get('实际使用值')}未达到本项目下限{item.get('本项下限')}"
        if item.get("补正值") is not None:
            detail += (
                f"（原样本{item.get('原样本值')}，"
                f"补正值{item.get('补正值')}，实际使用{item.get('实际使用值')}）"
            )
        details.append(detail)
    if not details:
        details = failures or ["联合判定未通过"]
    return f"签发失败：{'；'.join(details)}；实验室回执由{receiver}接收"


def retest_todo(judgment: dict[str, Any], source: str) -> dict[str, Any]:
    """复测需要补做时，发回原修复项目的待办。"""
    if judgment.get("missing_evidence"):
        reason = "、".join(judgment["missing_evidence"])
        todo_type = "补做复测"
    else:
        reason = "；".join(
            f"{item['指标']}未达到下限（实测{item.get('实际使用值')}，下限{item.get('本项下限')}）"
            for item in judgment.get("items") or []
            if not item.get("达标")
        )
        todo_type = "复测整改"
    return {
        "类型": todo_type,
        "原因": reason,
        "来源": source,
        "验收报告": judgment.get("验收报告"),
        "验收结论": judgment.get("综合判定"),
        "创建时间": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "状态": "待处理",
    }


def push_todo_to_project(
    project: dict[str, Any] | None,
    judgment: dict[str, Any],
    source: str,
) -> dict[str, Any] | None:
    """把复测待办写回原修复项目；相同原因只保留一条未处理待办。"""
    if project is None:
        return None
    todo = retest_todo(judgment, source)
    todos = project.setdefault("完工待办", [])
    for existing in todos:
        if existing.get("状态") == "待处理" and existing.get("原因") == todo["原因"]:
            return existing
    todos.append(todo)
    project["完工状态"] = "待补复测" if todo["类型"] == "补做复测" else "复测未通过"
    project["待补原因"] = todo["原因"]
    return todo


def find_check_for_project(project_id: int) -> dict[str, Any] | None:
    """找到修复项目对应的最新验收报告。"""
    checks = [
        row for row in store.rows("restore_check")
        if (row.get("_eco_restore_id") or row.get("_source_eco_restore_id")) == project_id
    ]
    if not checks:
        return None
    return max(checks, key=lambda row: row.get("id", 0))
