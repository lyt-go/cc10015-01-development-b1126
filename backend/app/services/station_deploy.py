"""站位布设领域服务：布设站位需校验航次计划状态、气象海况和人员可用性。
支持事务回滚和重试恢复。

调查范围（改线）变更在此重新判定坐标：
- 每次范围修改生成一个新的坐标版本，并配套一份审批记录（坐标与版本配套）；
- 一次范围修改必须关联一份明确的生效布设（候选单），否则不予受理；
- 已完成作业的站位继续留在航次历史，禁止因改航线重新布设；
- 改线影响已下发候选单时，交候选单服务转复核并失效原设备指派。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.station_candidate import (
    CANDIDATE_MODULE,
    COORD_MODULE,
    SCOPE_MODULE,
    StationCandidateService,
    ensure_coordinate_versions,
    latest_coordinate,
    next_id,
)
from app.store import store


class StationDeployService(BaseModuleService):
    MODULE = "station_deploy"
    ENTITY = "站位记录"
    OPERATION_TERM = "确认站位"
    LIST_FIELDS = ["航次编号", "站位编号", "经纬度坐标", "水深数据", "采样类型", "计划作业时间", "实际作业时间", "布设人", "备注说明"]
    REQUIRED_FIELDS = ["航次编号", "站位编号", "经纬度坐标", "水深数据"]
    STATUS_ORDER = ["待布设", "已布设", "已作业", "已跳过"]
    ACTION_RULES = {"确认站位": "已布设", "开始作业": "已作业", "跳过站位": "已跳过"}
    NEGATIVE_ACTIONS = ["跳过站位"]

    def run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"

        target = self.ACTION_RULES.get(action)
        if target is None:
            return None, f"动作「{action}」不属于{self.MODULE}可执行范围"

        # 幂等检查
        idempotent_key = f"{self.MODULE}:{entry_id}:{action}"
        if store.is_idempotent(idempotent_key):
            return None, f"动作「{action}」已执行，请勿重复操作"

        # 站位布设前置条件：检查航次计划是否已批准
        if action == "确认站位":
            cruise_rows = store.rows("cruise_plan")
            if not any(r.get("status") == "已批准" for r in cruise_rows):
                return None, "航次计划尚未批准，无法布设站位"

        # 站位作业前置条件：检查是否有恶劣海况
        if action == "开始作业":
            weather_rows = store.rows("weather_obs")
            severe_weather = any(r.get("status") == "恶劣海况" for r in weather_rows)
            if severe_weather:
                return None, "当前存在恶劣海况标记，无法开始站位作业"
            # 检查布设人是否可用（受排班和潜水影响）
            deployer = entry.get("布设人", "")
            if deployer:
                crew_rows = store.find_by("crew_schedule", "队员姓名", deployer)
                for crew in crew_rows:
                    if crew.get("unavailable") or crew.get("diving_aborted"):
                        return None, f"布设人「{deployer}」当前不可用（受排班/潜水中止影响）"

        # 保存操作前快照，支持回滚
        tx_id = f"{self.MODULE}:{entry_id}:{action}:tx"
        store.save_snapshot(tx_id, self.MODULE, entry_id)

        old_status = entry.get("status")
        entry["status"] = target
        entry["pending"] = target in ("待布设", "已布设")
        entry["abnormal"] = action in self.NEGATIVE_ACTIONS
        entry["action_timestamp"] = str(Any)

        store.mark_idempotent(idempotent_key)

        return entry, f"{self.ENTITY}已{action}"

    def get_operable_stations(self) -> list[dict[str, Any]]:
        """返回当前可作业的站位列表（排除恶劣海况和人员不足影响）。"""
        weather_rows = store.rows("weather_obs")
        severe = any(r.get("status") == "恶劣海况" for r in weather_rows)
        rows = store.rows(self.MODULE)
        operable = []
        for r in rows:
            if severe and r.get("status") not in ("待布设", "已布设"):
                continue
            if r.get("status") == "已跳过":
                continue
            # 检查布设人可用性
            deployer = r.get("布设人", "")
            if deployer:
                crew_rows = store.find_by("crew_schedule", "队员姓名", deployer)
                for crew in crew_rows:
                    if crew.get("unavailable") or crew.get("diving_aborted"):
                        r["crew_blocked"] = True
                        r["crew_block_reason"] = f"布设人{deployer}不可用"
            operable.append(r)
        return operable

    # ------------------------------------------------------------------
    # 调查范围变更（改线）：重新判定坐标
    # ------------------------------------------------------------------
    def apply_scope_change(
        self,
        cruise_no: str,
        changes: list[dict[str, Any]],
        reason: str,
        effective_candidate_id: int,
        approver: str = "计划组",
    ) -> tuple[dict[str, Any] | None, str]:
        """调查范围变更后重新判定坐标。

        changes: [{"station_id": 1, "经纬度坐标": "新坐标"}, ...]
        一次范围修改必须关联一份明确的生效布设（候选单），
        并为每个受影响站位生成与新坐标版本配套的审批记录。
        """
        ensure_coordinate_versions()

        effective_sheet = store.find(CANDIDATE_MODULE, effective_candidate_id)
        if effective_sheet is None:
            return None, "一次范围修改必须关联一份明确的生效布设（候选单）"
        if effective_sheet.get("航次编号") != cruise_no:
            return None, "生效布设与本次范围修改的航次不一致"
        if effective_sheet.get("status") not in ("已受理", "已下发", "复核中", "已复核"):
            return None, "关联的候选单尚未受理，不能作为生效布设"

        affected_station_ids: list[int] = []
        scope_approval_ids: list[int] = []
        skipped: list[dict[str, str]] = []
        for change in changes:
            station_id = int(change.get("station_id", 0))
            new_coord = str(change.get("经纬度坐标", "")).strip()
            station = store.find(self.MODULE, station_id)
            if station is None:
                skipped.append({"station_id": station_id, "原因": "站位不存在"})
                continue
            if station.get("航次编号") != cruise_no:
                skipped.append({"station_id": station_id, "原因": "站位不属于本航次"})
                continue
            if station.get("status") == "已作业":
                # 已完成作业的站位继续留在航次历史，禁止因改航线重新布设
                skipped.append({
                    "station_id": station_id,
                    "站位编号": station.get("站位编号", ""),
                    "原因": "站位已完成作业，留在航次历史，禁止重新布设",
                })
                continue
            if not new_coord:
                skipped.append({"station_id": station_id, "原因": "缺少重新判定后的坐标"})
                continue

            previous = latest_coordinate(station_id)
            version_no = f"V{int((previous or {}).get('version_no', 'V0')[1:] or 0) + 1}"
            version_row = {
                "id": next_id(COORD_MODULE),
                "station_id": station_id,
                "version_no": version_no,
                "经纬度坐标": new_coord,
                "变更原因": reason,
                "approval_id": None,
            }
            store.rows(COORD_MODULE).append(version_row)

            approval_row = {
                "id": next_id(SCOPE_MODULE),
                "航次编号": cruise_no,
                "station_id": station_id,
                "站位编号": station.get("站位编号", ""),
                "采用坐标版本": version_no,
                "审批坐标": new_coord,
                "上一版本": (previous or {}).get("version_no"),
                "审批人": approver,
                "变更原因": reason,
                "生效布设id": effective_candidate_id,
                "状态": "已审批",
            }
            store.rows(SCOPE_MODULE).append(approval_row)
            # 审批记录里的坐标与采用的版本配套
            version_row["approval_id"] = approval_row["id"]

            station["经纬度坐标"] = new_coord
            station["plan_changed"] = True
            station["plan_change_msg"] = f"调查范围变更，坐标重新判定为 {version_no}"
            affected_station_ids.append(station_id)
            scope_approval_ids.append(approval_row["id"])

        if not affected_station_ids:
            return None, f"没有可重新判定的站位：{skipped}"

        # 改线影响的站位交给布设服务：已下发候选单转复核、原指派失效
        turned = StationCandidateService().mark_rerouted(cruise_no, affected_station_ids, reason)

        return {
            "航次编号": cruise_no,
            "变更原因": reason,
            "生效布设id": effective_candidate_id,
            "受影响站位": affected_station_ids,
            "审批记录ids": scope_approval_ids,
            "转复核候选单ids": turned,
            "跳过": skipped,
        }, "调查范围变更已重新判定坐标，审批记录与坐标版本配套"
