"""布设工作流接口：候选单预览/建单/更正、改线范围变更、班组续班与设备领用。

通用列表、登记、动作仍走 resource 路由；这里只承载跨模块的工作流动作，
路由层不做业务判断，全部委托领域服务。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, Field

from app.schemas import ActionResult
from app.services.equipment_assignment import EquipmentAssignmentService
from app.services.station_candidate import StationCandidateService
from app.services.station_deploy import StationDeployService

router = APIRouter(prefix="/api/workflow", tags=["布设工作流"])


class CruiseBody(BaseModel):
    cruise_no: str


class CreateCandidateBody(BaseModel):
    cruise_no: str
    team: str
    leader: str = ""
    station_ids: list[int] | None = None


class RemoveStationBody(BaseModel):
    station_id: int
    reason: str = ""


class ScopeChangeBody(BaseModel):
    cruise_no: str
    reason: str
    effective_candidate_id: int
    approver: str = "计划组"
    changes: list[dict[str, Any]] = Field(default_factory=list)


class RequisitionBody(BaseModel):
    assignment_id: int
    cruise_no: str
    team: str
    receiver: str = ""


@router.get("/station-candidates/preview")
def preview_candidates(cruise_no: str) -> dict[str, Any]:
    """首席科学家按航次计划预览布设：同号点只收录本航次，已作业站位列入排除。"""
    return StationCandidateService().preview(cruise_no)


@router.post("/station-candidates", response_model=ActionResult)
def create_candidate(body: CreateCandidateBody) -> ActionResult:
    """领队提交候选单，准备给班组下发。"""
    entry, message = StationCandidateService().create_candidate(
        body.cruise_no, body.team, body.leader, body.station_ids
    )
    return ActionResult(ok=entry is not None, message=message, entry=entry)


@router.post("/station-candidates/{sheet_id}/remove-station", response_model=ActionResult)
def remove_station(sheet_id: int, body: RemoveStationBody) -> ActionResult:
    """下发前受理计划组更正（如移出 S01）。"""
    entry, message = StationCandidateService().remove_station(
        sheet_id, body.station_id, body.reason
    )
    return ActionResult(ok=entry is not None, message=message, entry=entry)


@router.get("/station-candidates/handoff")
def handoff(cruise_no: str, team: str) -> dict[str, Any]:
    """改线与下发重叠时，领队查询下一班从哪里继续。"""
    return StationCandidateService().handoff(cruise_no, team)


@router.get("/station-candidates/receipts")
def receipts(cruise_no: str) -> dict[str, Any]:
    """已发出的回执仍能查到原坐标（按派发时刻固化的版本）。"""
    rows = StationCandidateService().receipts(cruise_no)
    return {"items": rows, "total": len(rows)}


@router.post("/scope-change", response_model=ActionResult)
def apply_scope_change(body: ScopeChangeBody) -> ActionResult:
    """调查范围变更后重新判定坐标，一次变更关联一份明确的生效布设。"""
    entry, message = StationDeployService().apply_scope_change(
        cruise_no=body.cruise_no,
        changes=body.changes,
        reason=body.reason,
        effective_candidate_id=body.effective_candidate_id,
        approver=body.approver,
    )
    return ActionResult(ok=entry is not None, message=message, entry=entry)


@router.post("/equipment-requisitions", response_model=ActionResult)
def create_requisition(body: RequisitionBody) -> ActionResult:
    """班组凭本次指查重领用资格；失效指派必须拒绝。"""
    entry, message = EquipmentAssignmentService().requisition(
        assignment_id=body.assignment_id,
        cruise_no=body.cruise_no,
        team=body.team,
        receiver=body.receiver,
    )
    return ActionResult(ok=entry is not None, message=message, entry=entry)


@router.get("/equipment-requisitions")
def list_requisitions(cruise_no: str | None = None) -> dict[str, Any]:
    """已使用的设备领用依据可追溯。"""
    rows = EquipmentAssignmentService().list_requisitions(cruise_no)
    return {"items": rows, "total": len(rows)}
