"""水质检测领域服务：样本按修订（revision）管理，实验室更正生成新修订。"""
from __future__ import annotations

import copy
from datetime import datetime
from typing import Any

from app.services import retest
from app.services.base import BaseModuleService
from app.store import store

CORRECTABLE_FIELDS = ("pH值", "溶解氧", "氨氮浓度", "藻类密度", "采样日期")


def _next_receipt_no() -> str:
    existing = sum(len(row.get("_corrections") or []) for row in store.rows("water_quality"))
    return f"LAB-{datetime.now():%Y%m%d}-{existing + 1:03d}"


def is_placeholder(value: Any) -> bool:
    """触发验收时生成的占位复测读数（0/待检测/空）不算真实原始值。"""
    if value is None:
        return True
    text = str(value).strip()
    if text in ("", "0", "0.0", "待检测", "待补测"):
        return True
    try:
        return float(text) <= 0
    except ValueError:
        return False


class WaterQualityService(BaseModuleService):
    MODULE = "water_quality"
    ENTITY = "检测记录"
    OPERATION_TERM = "记录检测"
    LIST_FIELDS = ["采样日期", "pH值", "溶解氧", "氨氮浓度", "登记编号", "负责人", "生效版本", "备注说明"]
    REQUIRED_FIELDS = ["采样日期", "pH值", "溶解氧"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"记录检测": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = []

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        """登记复测水样：第一个修订的原值就是现场读数。"""
        entry, missing = super().create_entry(values)
        if entry is None:
            return entry, missing
        for field in ("所属水域", "采样点", "_source_restore_check_id"):
            if values.get(field) is not None:
                entry[field] = values.get(field)
        entry["_revision"] = 1
        entry["_corrections"] = []
        entry["_original_values"] = {
            field: entry.get(field) for field in retest.SAMPLE_FIELDS
            if field in entry
        }
        return entry, missing

    def submit_correction(
        self,
        entry_id: int,
        values: dict[str, Any],
        *,
        operator: str = "",
        receipt_no: str = "",
        reason: str = "",
    ) -> tuple[dict[str, Any] | None, str]:
        """实验室更正同一读数：生成新的样本修订，旧修订保留为原样本值。"""
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"

        changes = {
            field: values[field]
            for field in CORRECTABLE_FIELDS
            if field in values and str(values[field]).strip() != ""
            and str(values[field]) != str(entry.get(field))
        }
        if not changes:
            return None, "未提供需要更正的指标读数"

        with retest.SAMPLE_LOCK:
            revision = int(entry.get("_revision") or 1)
            collapsed = copy.deepcopy(entry)
            if not entry.get("_original_values"):
                entry["_original_values"] = {
                    field: collapsed.get(field) for field in retest.SAMPLE_FIELDS
                    if field in collapsed
                }
            entry.setdefault("_corrections", [])
            entry["_revision"] = revision + 1
            receipt = receipt_no.strip() or _next_receipt_no()
            for field, new_value in changes.items():
                old_value = entry.get(field)
                entry[field] = new_value
                # 占位读数（触发验收时生成的 0）被实验室实测值取代，属于第一次实测，
                # 不是“更正”：原样本值直接取实验室读数，不产生补正记录。
                if is_placeholder(old_value):
                    entry["_original_values"][field] = new_value
                    entry["_corrections"].append({
                        "字段": field,
                        "原值": None,
                        "新值": new_value,
                        "修订": entry["_revision"],
                        "实验室回执": receipt,
                        "更正人": operator or entry.get("负责人", ""),
                        "接收人": entry.get("负责人", ""),
                        "更正时间": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                        "原因": reason,
                        "类型": "初测",
                    })
                    continue
                entry["_corrections"].append({
                    "字段": field,
                    "原值": old_value,
                    "新值": new_value,
                    "修订": entry["_revision"],
                    "实验室回执": receipt,
                    "更正人": operator or entry.get("负责人", ""),
                    "接收人": entry.get("负责人", ""),
                    "更正时间": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    "原因": reason,
                })
            entry.setdefault("_revisions", []).append({
                "修订": revision,
                "快照": {
                    field: collapsed.get(field) for field in retest.SAMPLE_FIELDS
                    if field in collapsed
                },
                "归档时间": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            })
            entry["备注说明"] = (
                f"{entry.get('备注说明', '')}｜实验室更正{ '、'.join(changes) }，"
                f"回执{receipt}，当前修订{entry['_revision']}"
            ).lstrip("｜")

        return entry, f"已按实验室回执{receipt}更正并生成修订{entry['_revision']}"

    def revisions(self, entry_id: int) -> dict[str, Any] | None:
        """列出样本的全部修订，供回查原样本值与补正值。"""
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None
        original = dict(entry.get("_original_values") or {})
        history = list(entry.get("_revisions") or [])
        current = {field: entry.get(field) for field in retest.SAMPLE_FIELDS if field in entry}
        return {
            "id": entry_id,
            "当前修订": int(entry.get("_revision") or 1),
            "原样本值": original,
            "当前值": current,
            "补正记录": list(entry.get("_corrections") or []),
            "历史修订": history,
        }
