"""修复验收与水质复测联合判定接口。"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.services import retest, service_for
from app.store import store

router = APIRouter(prefix="/api/retest", tags=["复测判定"])


class CorrectionPayload(BaseModel):
    values: dict[str, Any] = Field(default_factory=dict)
    operator: str | None = None
    receipt_no: str | None = None
    reason: str = ""


def _check_or_404(check_id: int) -> dict[str, Any]:
    check = store.find("restore_check", check_id)
    if check is None:
        raise HTTPException(status_code=404, detail=f"验收报告{check_id}不存在")
    return check


@router.get("/check/{check_id}")
def check_judgment(check_id: int) -> dict[str, Any]:
    """读取验收报告的单项复测判定（已签发则返回签发快照）。"""
    check = _check_or_404(check_id)
    return service_for("restore_check").judgment(check)


@router.post("/check/{check_id}/submit-sample")
def submit_sample(check_id: int, payload: CorrectionPayload) -> dict[str, Any]:
    """把现场水样（及植被覆盖率）提交给验收报告；水样可已带实验室补正。"""
    check = _check_or_404(check_id)
    sample_id = payload.values.get("水样记录id") or payload.values.get("sample_id")
    sample = store.find("water_quality", int(sample_id)) if sample_id is not None else None
    if sample is None:
        raise HTTPException(status_code=404, detail=f"水样记录{sample_id}不存在")
    if payload.values.get("植被覆盖率") is not None:
        check["植被覆盖率"] = payload.values["植被覆盖率"]
    retest.attach_sample_to_check(check, sample)
    return {
        "ok": True,
        "message": f"水样{sample.get('id')}已提交验收报告{check_id}",
        "sample_revision": int(sample.get("_revision") or 1),
        "judgment": service_for("restore_check").judgment(check),
    }


@router.post("/water-quality/{sample_id}/corrections")
def submit_correction(sample_id: int, payload: CorrectionPayload) -> dict[str, Any]:
    """实验室更正同一读数：生成新修订，保留原样本值与补正值。"""
    service = service_for("water_quality")
    entry, message = service.submit_correction(
        sample_id,
        payload.values,
        operator=payload.operator or "",
        receipt_no=payload.receipt_no or "",
        reason=payload.reason or "",
    )
    if entry is None:
        raise HTTPException(status_code=400, detail=message)
    return {"ok": True, "message": message, "entry": entry, "history": service.revisions(sample_id)}


@router.get("/water-quality/{sample_id}/revisions")
def sample_revisions(sample_id: int) -> dict[str, Any]:
    """回查样本各修订：原样本值、补正值、当前值。"""
    history = service_for("water_quality").revisions(sample_id)
    if history is None:
        raise HTTPException(status_code=404, detail=f"水样记录{sample_id}不存在")
    return history


@router.get("/eco-restore/{restore_id}/completion")
def project_completion(restore_id: int) -> dict[str, Any]:
    """修复详情页读取单项复测判定与尚未处理的复测待办。"""
    project = store.find("eco_restore", restore_id)
    if project is None:
        raise HTTPException(status_code=404, detail=f"修复项目{restore_id}不存在")
    return service_for("eco_restore").completion_judgment(project)
