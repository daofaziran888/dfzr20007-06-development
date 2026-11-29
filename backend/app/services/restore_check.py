"""修复验收领域服务：签发前做植被覆盖率 × 水质复测联合判定。"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from app.services import retest
from app.services.base import BaseModuleService
from app.store import store


def _render_sample(values: dict[str, Any]) -> str:
    """把同一修订的样本值渲染成报告里的水质复测摘要。"""
    parts: list[str] = []
    if values.get("pH值") not in (None, ""):
        parts.append(f"pH{values['pH值']}")
    if values.get("溶解氧") not in (None, ""):
        parts.append(f"DO{values['溶解氧']}")
    if values.get("氨氮浓度") not in (None, ""):
        parts.append(f"NH3-N{values['氨氮浓度']}")
    return " ".join(parts)


class RestoreCheckService(BaseModuleService):
    MODULE = "restore_check"
    ENTITY = "验收报告"
    OPERATION_TERM = "签发验收"
    LIST_FIELDS = [
        "验收日期", "水质复测", "植被覆盖率", "生态评分", "综合判定", "待补原因",
        "登记编号", "负责人", "生效版本", "备注说明",
    ]
    REQUIRED_FIELDS = ["验收日期", "水质复测", "植被覆盖率"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"签发验收": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = []

    def run_action(
        self,
        entry_id: int,
        action: str,
        values: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        """签发验收必须通过联合判定；失败时留下待补原因并把待办发回修复项目。"""
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return super().run_action(entry_id, action)
        if action != self.OPERATION_TERM:
            return super().run_action(entry_id, action, values)

        values = values or {}
        with retest.SAMPLE_LOCK:
            if values.get("植被覆盖率") is not None:
                entry["植被覆盖率"] = values["植被覆盖率"]
            if values.get("水样记录id") is not None:
                sample = store.find("water_quality", int(values["水样记录id"]))
                if sample is not None:
                    retest.attach_sample_to_check(entry, sample)
            sample = retest.find_sample_for_check(entry)
            snapshot = retest.capture_sample(sample) if sample is not None else None
            judgment = retest.evaluate_retest(
                entry, sample_snapshot=snapshot, sample_resolved=True)

            if not judgment["可签发"]:
                entry["待补原因"] = list(judgment["待补原因"])
                entry["未达标原因"] = list(judgment.get("未达标原因") or [])
                entry["_latest_judgment"] = {
                    key: value for key, value in judgment.items()
                    if key != "_sample_snapshot"
                }
                project = retest.find_project_for_check(entry)
                retest.push_todo_to_project(project, judgment, f"验收报告{entry_id}签发")
                return None, retest.retest_failure_message(judgment)

            eco_score = judgment["生态评分"]
            if eco_score is not None:
                entry["生态评分"] = f"{eco_score:g}"
            if snapshot is not None:
                entry["水质复测"] = _render_sample(snapshot["values"]) or entry.get("水质复测")
            entry["待补原因"] = []
            entry["_signoff_snapshot"] = {
                key: value for key, value in judgment.items()
                if key != "_sample_snapshot"
            }
            entry["_signed_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            entry["_revision_used"] = judgment.get("样本修订")
            entry["_sample_original"] = judgment.get("原样本值")
            entry["_sample_corrected"] = judgment.get("补正值")
            entry["_sample_used"] = judgment.get("实际使用值")
            entry["备注说明"] = (
                f"{entry.get('备注说明', '')}｜签发采用样本修订{judgment.get('样本修订')}，"
                f"生态评分{entry.get('生态评分')}"
            ).lstrip("｜")

        return super().run_action(entry_id, action, values)

    def list_entries(self, **kwargs: Any) -> tuple[list[dict[str, Any]], int]:
        """列表直接展示联合判定结论与待补原因，无需逐条打开详情。"""
        rows, total = super().list_entries(**kwargs)
        for row in rows:
            judgment = self.judgment(row)
            row["综合判定"] = judgment["综合判定"]
            row["待补原因"] = "；".join(
                judgment.get("待补原因") or judgment.get("未达标原因") or []) or row.get("待补原因", "")
        return rows, total

    def judgment(self, entry: dict[str, Any]) -> dict[str, Any]:
        """页面/接口读取判定：已签发读签发快照，未签发读当前证据。"""
        if entry.get("_signoff_snapshot"):
            result = retest.signed_view(entry)
            entry["综合判定"] = result["综合判定"]
            return result
        judgment = retest.evaluate_retest(entry)
        judgment["签发快照"] = False
        judgment["是否已签发"] = entry.get("status") == "已确认"
        if judgment["是否已签发"]:
            judgment["回查说明"] = (
                "该报告在启用签发快照前签发，实际使用值取自报告登记的水质复测文本；"
                "如样本此后有实验室更正，补正值单独列示，不覆盖签发时的读数。"
            )
        if entry.get("待补原因"):
            raw = entry["待补原因"]
            reasons = list(raw) if isinstance(raw, (list, tuple)) else [str(raw)]
            judgment["待补原因"] = reasons
            judgment["missing_evidence"] = reasons
        entry["综合判定"] = judgment["综合判定"]
        return judgment

    def failure_judgment(self, entry_id: int) -> dict[str, Any] | None:
        """动作失败时返回最近一次判定，供页面展示缺哪项证据。"""
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None
        if entry.get("_latest_judgment"):
            return dict(entry["_latest_judgment"])
        return self.judgment(entry)
