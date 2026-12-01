"""联合巡查合并审核 API。

与通用资源路由分开，避免把合并审核单混进 20 个业务模块的列表。
前缀：/api/joint-review
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, HTTPException, Query

from app.services.joint_review import joint_review

router = APIRouter(prefix="/api/joint-review", tags=["联合巡查合并审核"])


def _require_sheet(sheet_id: int) -> dict[str, Any]:
    sheet = joint_review.get_sheet(sheet_id)
    if sheet is None:
        raise HTTPException(status_code=404, detail=f"合并审核单 {sheet_id} 不存在")
    return sheet


@router.get("/sheets")
def list_sheets(
    batch_key: str | None = Query(default=None),
    status: str | None = Query(default=None),
) -> dict[str, Any]:
    sheets = joint_review.list_sheets(batch_key=batch_key, status=status)
    return {"ok": True, "total": len(sheets), "items": sheets}


@router.get("/boxes")
def list_boxes() -> dict[str, Any]:
    boxes = joint_review.list_boxes()
    return {"ok": True, "total": len(boxes), "boxes": boxes}


@router.get("/observations/{observation_id}/review-detail")
def get_review_detail(observation_id: int) -> dict[str, Any]:
    detail = joint_review.observation_review_detail(observation_id)
    if detail is None:
        raise HTTPException(status_code=404, detail=f"观测记录 {observation_id} 不存在")
    return {"ok": True, "detail": detail}


@router.get("/sheets/{sheet_id}")
def get_sheet(sheet_id: int) -> dict[str, Any]:
    return {"ok": True, "sheet": _require_sheet(sheet_id)}


@router.get("/sheets/{sheet_id}/summary")
def get_summary(sheet_id: int) -> dict[str, Any]:
    sheet = _require_sheet(sheet_id)
    return {"ok": True, "summary": sheet["summary"]}


@router.post("/sheets")
def create_sheet(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    sheet, message = joint_review.create_sheet(
        batch_key=payload.get("batch_key"),
        observation_ids=payload.get("observation_ids"),
        title=payload.get("title"),
        created_by=payload.get("created_by"),
    )
    if sheet is None:
        return {"ok": False, "message": message, "sheet": None}
    return {"ok": True, "message": message, "sheet": sheet}


@router.post("/sheets/{sheet_id}/reports")
def attach_report(sheet_id: int, payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    if "observation_id" not in payload:
        raise HTTPException(status_code=422, detail="缺少 observation_id")
    sheet, message = joint_review.attach_report(
        sheet_id, observation_id=int(payload["observation_id"])
    )
    return {"ok": sheet is not None, "message": message, "sheet": sheet}


@router.post("/sheets/{sheet_id}/adoptions")
def adopt_sighting(sheet_id: int, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    sheet, message = joint_review.adopt_group(
        sheet_id,
        sighting_key=payload.get("sighting_key"),
        reviewer=payload.get("reviewer"),
    )
    return {"ok": sheet is not None, "message": message, "sheet": sheet}


@router.post("/sheets/{sheet_id}/boxes/verify")
def verify_box(sheet_id: int, payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    box_no = str(payload.get("box_no") or "").strip()
    collection_no = str(payload.get("collection_no") or "").strip()
    operator = str(payload.get("operator") or "").strip()
    if not box_no or not collection_no or not operator:
        raise HTTPException(status_code=422, detail="box_no、collection_no、operator 均为必填")
    sheet, message = joint_review.verify_box(
        sheet_id,
        box_no=box_no,
        collection_no=collection_no,
        operator=operator,
        attribution=payload.get("attribution"),
    )
    return {"ok": sheet is not None, "message": message, "sheet": sheet}


@router.post("/sheets/{sheet_id}/requests")
def submit_request(sheet_id: int, payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    required = ("box_no", "kind", "applicant", "slip_no")
    missing = [field for field in required if not str(payload.get(field) or "").strip()]
    if missing:
        raise HTTPException(status_code=422, detail=f"缺少字段：{'、'.join(missing)}")
    sheet, message = joint_review.submit_request(
        sheet_id,
        box_no=str(payload["box_no"]),
        kind=str(payload["kind"]),
        applicant=str(payload["applicant"]),
        slip_no=str(payload["slip_no"]),
        destination=payload.get("destination"),
        slip_type=payload.get("slip_type"),
        approved=bool(payload.get("approved", True)),
        accepted_at=payload.get("accepted_at"),
    )
    return {"ok": sheet is not None, "message": message, "sheet": sheet}


@router.post("/requests/{request_id}/handover")
def process_handover(request_id: int, payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    seal_check = str(payload.get("seal_check") or "").strip()
    operator = str(payload.get("operator") or "").strip()
    if not seal_check or not operator:
        raise HTTPException(status_code=422, detail="seal_check、operator 均为必填")
    sheet, message = joint_review.process_handover(
        request_id,
        seal_check=seal_check,
        operator=operator,
        signed_by=payload.get("signed_by"),
    )
    return {"ok": sheet is not None, "message": message, "sheet": sheet}


@router.post("/requests/{request_id}/complete")
def complete_handover(request_id: int, payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    action = str(payload.get("action") or "").strip()
    seal_check = str(payload.get("seal_check") or "").strip()
    if not action or not seal_check:
        raise HTTPException(status_code=422, detail="action、seal_check 均为必填")
    sheet, message = joint_review.complete_handover(
        request_id,
        action=action,
        seal_check=seal_check,
        receiver=payload.get("receiver"),
        signed_by=payload.get("signed_by"),
    )
    return {"ok": sheet is not None, "message": message, "sheet": sheet}


@router.post("/sheets/{sheet_id}/reopen")
def reopen_sheet(sheet_id: int) -> dict[str, Any]:
    sheet, message = joint_review.reopen_sheet(sheet_id)
    return {"ok": sheet is not None, "message": message, "sheet": sheet}


@router.post("/sheets/{sheet_id}/requests/resubmit")
def resubmit_requests(sheet_id: int) -> dict[str, Any]:
    sheet, message = joint_review.resubmit_requests(sheet_id)
    return {"ok": sheet is not None, "message": message, "sheet": sheet}


@router.post("/sheets/{sheet_id}/schedule-next")
def schedule_next(sheet_id: int, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    sheet, message = joint_review.schedule_next(
        sheet_id,
        signed_by=payload.get("signed_by"),
        reviewer=payload.get("reviewer"),
    )
    return {"ok": sheet is not None, "message": message, "sheet": sheet}
