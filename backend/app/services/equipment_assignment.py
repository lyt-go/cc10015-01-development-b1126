"""设备指派与领用领域服务。

班组（如甲班）能否领用设备，只凭本次站位下发时生成的原始指派查询资格：
- 指派有效且班组、航次匹配时，方可凭其领用设备，一份指派只允许领用一次；
- 改线转复核、退配或改派后原指派失效，必须拒绝，不能据失效指派再发一份领用；
- 跨航次同号点（如乙航次也有 S01）的指派相互核对，航次或班组不符即拒绝；
- 已形成的设备领用依据永久保留，可追溯到派发记录与候选明细。
"""
from __future__ import annotations

from app.services.base import BaseModuleService
from app.services.station_candidate import (
    ASSIGN_MODULE,
    REQUISITION_MODULE,
    next_id,
)
from app.store import store


class EquipmentAssignmentService(BaseModuleService):
    MODULE = ASSIGN_MODULE
    ENTITY = "设备指派"
    OPERATION_TERM = "退配"
    LIST_FIELDS = ["指派编号", "航次编号", "班组", "站位编号", "设备名称", "失效原因"]
    REQUIRED_FIELDS = ["指派编号", "航次编号", "班组", "站位编号"]
    STATUS_ORDER = ["有效", "失效"]
    ACTION_RULES = {"退配": "失效", "改派": "失效"}
    NEGATIVE_ACTIONS = ["退配", "改派"]

    def run_action(self, entry_id: int, action: str):
        assignment = store.find(self.MODULE, entry_id)
        if assignment is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        if action not in self.ACTION_RULES:
            return None, f"动作「{action}」不属于{self.MODULE}可执行范围"
        idempotent_key = f"{self.MODULE}:{entry_id}:{action}"
        if store.is_idempotent(idempotent_key):
            return None, f"动作「{action}」已执行，请勿重复操作"
        if assignment.get("status") != "有效":
            return None, "指派已失效，不能重复退配或改派"
        assignment["status"] = "失效"
        assignment["pending"] = False
        assignment["abnormal"] = True
        assignment["失效原因"] = action
        store.mark_idempotent(idempotent_key)
        return assignment, f"{self.ENTITY}已{action}，请改查新候选单的新指派"

    def requisition(
        self, assignment_id: int, cruise_no: str, team: str, receiver: str
    ) -> tuple[dict | None, str]:
        """班组凭原指派申请领用设备；失效指派必须拒绝。"""
        assignment = store.find(self.MODULE, assignment_id)
        if assignment is None:
            return None, f"设备指派 {assignment_id} 不存在"

        # 与其他航次（如乙航次 S01）的指派相互核对：航次、班组必须一致
        if assignment.get("航次编号") != cruise_no:
            return None, (
                f"指派归属航次 {assignment.get('航次编号')}，"
                f"与本次申请航次 {cruise_no} 不符，不能跨航次领用"
            )
        if assignment.get("班组") != team:
            return None, (
                f"指派归属班组 {assignment.get('班组')}，"
                f"申请班组 {team} 无权凭该指派领用"
            )
        if assignment.get("status") != "有效":
            return None, (
                f"指派 {assignment.get('指派编号')} 已失效"
                f"（{assignment.get('失效原因') or '改线/退配/改派'}），"
                "拒绝领用，请在退配或改派后查询新候选单的新指派"
            )
        if any(r.get("指派id") == assignment_id for r in store.rows(REQUISITION_MODULE)):
            return None, "该指派已生成过领用记录，请勿重复领用"

        record = {
            "id": next_id(REQUISITION_MODULE),
            "领用单号": f"REQ-{assignment_id:03d}-{next_id(REQUISITION_MODULE):03d}",
            "指派id": assignment_id,
            "指派编号": assignment.get("指派编号"),
            "航次编号": cruise_no,
            "班组": team,
            "station_id": assignment.get("station_id"),
            "站位编号": assignment.get("站位编号"),
            "设备名称": assignment.get("设备名称"),
            "领用人": receiver,
            "依据派发记录id": assignment.get("派发记录id"),
            "依据候选单id": assignment.get("候选单id"),
            "状态": "已领用",
        }
        store.rows(REQUISITION_MODULE).append(record)
        return record, f"领用资格核验通过，已按指派 {assignment.get('指派编号')} 发放设备"

    def list_requisitions(self, cruise_no: str | None = None) -> list[dict]:
        rows = store.rows(REQUISITION_MODULE)
        if cruise_no:
            rows = [r for r in rows if r.get("航次编号") == cruise_no]
        return [dict(r) for r in rows]
