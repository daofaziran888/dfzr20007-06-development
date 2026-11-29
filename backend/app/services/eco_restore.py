"""生态修复领域服务：受理完工登记时读取单项复测判定。"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from app.services import retest
from app.services.base import BaseModuleService
from app.store import store

COMPLETE_ACTION = "登记完工"


class EcoRestoreService(BaseModuleService):
    MODULE = "eco_restore"
    ENTITY = "修复项目"
    OPERATION_TERM = "启动项目"
    LIST_FIELDS = ["修复水域", "修复方案", "植被恢复", "投放物种", "登记编号", "负责人", "生效版本", "备注说明"]
    REQUIRED_FIELDS = ["修复水域", "修复方案", "植被恢复"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"启动项目": "已确认", "提交确认": "待确认", "撤回记录": "已撤回", COMPLETE_ACTION: "已确认"}
    NEGATIVE_ACTIONS = []

    def completed(self, entry: dict[str, Any]) -> bool:
        history = entry.get("完工登记") or []
        return bool(history)

    def run_action(
        self,
        entry_id: int,
        action: str,
        values: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        """完工登记以单项复测判定为依据；判定不通过时把待办发回本项目。"""
        if action != COMPLETE_ACTION:
            return super().run_action(entry_id, action, values)

        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        if entry.get("status") != "已确认":
            return None, f"{self.ENTITY}尚未启动，不能登记完工"

        with retest.SAMPLE_LOCK:
            check = retest.find_check_for_project(entry_id)
            if check is None:
                judgment = {
                    "验收报告": None,
                    "单项判定": [],
                    "综合判定": "待补证",
                    "可签发": False,
                    "待补原因": ["尚未生成修复复测判定"],
                    "missing_evidence": ["尚未生成修复复测判定"],
                    "生态评分": None,
                    "实验室回执": retest.lab_receipt(None, entry),
                    "items": [],
                }
            else:
                judgment = retest.evaluate_retest(check)
                judgment["验收报告"] = check.get("id")

            if not judgment["可签发"]:
                todo = retest.push_todo_to_project(
                    entry, judgment, f"修复项目{entry_id}完工登记")
                reason = retest.retest_failure_message(judgment).replace("签发失败", "完工登记失败", 1)
                if todo:
                    reason += f"；待办已发回修复项目{entry_id}"
                return None, reason

            entry.setdefault("完工登记", []).append({
                "验收报告": judgment.get("验收报告"),
                "单项判定": judgment.get("单项判定"),
                "生态评分": judgment.get("生态评分"),
                "实际使用值": judgment.get("实际使用值"),
                "样本修订": judgment.get("样本修订"),
                "登记时间": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            })
            entry["完工状态"] = "已完工"
            entry["待补原因"] = []
            entry["完工验收判定"] = {
                key: value for key, value in judgment.items()
                if key != "_sample_snapshot"
            }
            entry.setdefault("完工待办", [])
            for todo in entry["完工待办"]:
                if todo.get("状态") == "待处理":
                    todo["状态"] = "已完成"

        return super().run_action(entry_id, action, values)

    def judgment(self, entry: dict[str, Any]) -> dict[str, Any]:
        """统一动作/详情接口读取的复测判定（别名，语义同完工判定）。"""
        return self.completion_judgment(entry)

    def failure_judgment(self, entry_id: int) -> dict[str, Any] | None:
        """完工登记失败时返回判定，页面据此说明缺哪项证据。"""
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None
        return self.completion_judgment(entry)

    def completion_judgment(self, entry: dict[str, Any]) -> dict[str, Any]:
        """修复详情页读取的单项复测判定，涵盖生态评分。"""
        if entry.get("完工验收判定"):
            result = dict(entry["完工验收判定"])
            result["是否可完工"] = True
            result["待办"] = [
                todo for todo in entry.get("完工待办") or []
                if todo.get("状态") == "待处理"
            ]
            return result

        check = retest.find_check_for_project(int(entry.get("id") or 0))
        if check is None:
            return {
                "验收报告": None,
                "单项判定": [],
                "综合判定": "待补证",
                "可签发": False,
                "待补原因": ["尚未生成修复复测判定"],
                "missing_evidence": ["尚未生成修复复测判定"],
                "生态评分": None,
                "实验室回执": retest.lab_receipt(None, entry),
                "是否可完工": False,
                "待办": entry.get("完工待办") or [],
            }
        result = retest.evaluate_retest(check)
        result["是否可完工"] = bool(result["可签发"])
        result["待办"] = [
            todo for todo in entry.get("完工待办") or []
            if todo.get("状态") == "待处理"
        ]
        return result
