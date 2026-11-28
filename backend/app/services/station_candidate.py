"""站位候选单领域服务。

承载首席科学家按航次计划预览布设、领队提交候选单、布设受理后下发班组的完整链路，
并处理改线（调查范围变更）与下发重叠时的转复核联动。

关键规则：
- 两个航次各有同号站位（如 S01）时，候选单只收录本航次的同号点；
- 已完成作业的站位继续留在航次历史，禁止因改航线重新布设，不进入候选单；
- 候选单下发前可受理计划组的更正（移出站位），下发后受改线影响只能转复核；
- 下发时固化派发回执坐标与坐标版本，并生成班组设备指派；
- 改线后已下发的派发单转复核、原设备指派失效，班组需改查新候选单。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.store import store

CANDIDATE_MODULE = "station_candidate"
ITEM_MODULE = "station_candidate_item"
DISPATCH_MODULE = "station_dispatch"
COORD_MODULE = "station_coordinate_version"
SCOPE_MODULE = "scope_approval"
ASSIGN_MODULE = "equipment_assignment"
REQUISITION_MODULE = "equipment_requisition"

# 候选单明细在下发后可能进入的终态，不再参与新派发
ITEM_FINISHED = ("已移出", "转复核", "已复核")


def next_id(module: str) -> int:
    return max((int(row.get("id", 0)) for row in store.rows(module)), default=0) + 1


def ensure_coordinate_versions() -> None:
    """为缺少坐标版本的站位补登 V1，坐标与站位当前记录保持一致。"""
    for station in store.rows("station_deploy"):
        station_id = int(station.get("id", 0))
        if any(v.get("station_id") == station_id for v in store.rows(COORD_MODULE)):
            continue
        store.rows(COORD_MODULE).append({
            "id": next_id(COORD_MODULE),
            "station_id": station_id,
            "version_no": "V1",
            "经纬度坐标": station.get("经纬度坐标", ""),
            "变更原因": "初始布设坐标",
            "approval_id": None,
        })


def latest_coordinate(station_id: int) -> dict[str, Any] | None:
    versions = [v for v in store.rows(COORD_MODULE) if v.get("station_id") == station_id]
    if not versions:
        return None
    return max(versions, key=lambda v: int(v.get("id", 0)))


class StationCandidateService(BaseModuleService):
    MODULE = CANDIDATE_MODULE
    ENTITY = "站位候选单"
    OPERATION_TERM = "布设受理"
    LIST_FIELDS = ["候选单号", "航次编号", "下发班组", "领队", "复核原因", "备注说明"]
    REQUIRED_FIELDS = ["候选单号", "航次编号", "下发班组"]
    STATUS_ORDER = ["待下发", "已受理", "已下发", "复核中", "已复核", "已关闭"]
    ACTION_RULES = {
        "布设受理": "已受理",
        "下发班组": "已下发",
        "转复核": "复核中",
        "复核通过": "已复核",
        "关闭候选单": "已关闭",
    }
    NEGATIVE_ACTIONS = ["转复核"]

    # ------------------------------------------------------------------
    # 预览与建单
    # ------------------------------------------------------------------
    def preview(self, cruise_no: str) -> dict[str, Any]:
        """按航次计划预览布设候选：只收录本航次未作业站位，已作业站位列入排除。"""
        ensure_coordinate_versions()
        included: list[dict[str, Any]] = []
        excluded: list[dict[str, Any]] = []
        for station in store.rows("station_deploy"):
            if station.get("航次编号") != cruise_no:
                # 其他航次（含同号 S01）一律不收录本航次候选单
                continue
            code = station.get("站位编号", "")
            if station.get("status") == "已作业":
                excluded.append({
                    "station_id": station.get("id"),
                    "站位编号": code,
                    "经纬度坐标": station.get("经纬度坐标", ""),
                    "原因": "站位已完成作业，继续留在航次历史，禁止因改航线重新布设",
                })
                continue
            same_code_other = sorted({
                str(s.get("航次编号"))
                for s in store.rows("station_deploy")
                if s.get("站位编号") == code and s.get("航次编号") != cruise_no
            })
            coord = latest_coordinate(int(station["id"])) or {}
            included.append({
                "station_id": station.get("id"),
                "站位编号": code,
                "经纬度坐标": station.get("经纬度坐标", ""),
                "采用坐标版本": coord.get("version_no", "V1"),
                "当前状态": station.get("status"),
                "同号点所在其他航次": same_code_other,
            })
        return {
            "航次编号": cruise_no,
            "included": included,
            "excluded": excluded,
            "included_count": len(included),
            "excluded_count": len(excluded),
        }

    def create_candidate(
        self,
        cruise_no: str,
        team: str,
        leader: str,
        station_ids: list[int] | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        """领队提交候选单，准备下发给班组。"""
        preview_payload = self.preview(cruise_no)
        allowed = {int(item["station_id"]) for item in preview_payload["included"]}
        if station_ids is None:
            chosen = sorted(allowed)
        else:
            chosen = [sid for sid in station_ids if sid in allowed]
        if not chosen:
            return None, "候选单至少要包含一个本航次未作业的站位"

        sheet = {
            "id": next_id(CANDIDATE_MODULE),
            "候选单号": f"SC-{cruise_no}-{next_id(CANDIDATE_MODULE):03d}",
            "航次编号": cruise_no,
            "下发班组": team,
            "领队": leader,
            "复核原因": "",
            "备注说明": "",
            "status": "待下发",
            "pending": True,
            "abnormal": False,
            "生效布设id": None,
        }
        store.rows(CANDIDATE_MODULE).append(sheet)
        for station_id in chosen:
            station = store.find("station_deploy", station_id)
            coord = latest_coordinate(station_id) or {}
            store.rows(ITEM_MODULE).append({
                "id": next_id(ITEM_MODULE),
                "候选单id": sheet["id"],
                "station_id": station_id,
                "站位编号": station.get("站位编号", "") if station else "",
                "航次编号": cruise_no,
                "提交坐标版本": coord.get("version_no", "V1"),
                "状态": "待下发",
                "移出原因": "",
                "复核原因": "",
            })
        return sheet, f"候选单已提交，含 {len(chosen)} 个站位，等待布设受理"

    def remove_station(
        self, sheet_id: int, station_id: int, reason: str
    ) -> tuple[dict[str, Any] | None, str]:
        """下发前受理计划组更正：把站位移出候选单（如移出 S01）。"""
        sheet = store.find(CANDIDATE_MODULE, sheet_id)
        if sheet is None:
            return None, f"{self.ENTITY} {sheet_id} 不存在"
        if sheet.get("status") != "待下发":
            return None, "候选单已受理或下发，不能再移出站位；受改线影响请走转复核"
        target = next(
            (item for item in store.rows(ITEM_MODULE)
             if item.get("候选单id") == sheet_id
             and int(item.get("station_id", 0)) == station_id
             and item.get("状态") not in ITEM_FINISHED),
            None,
        )
        if target is None:
            return None, "该站位不在候选单可更正范围内"
        target["状态"] = "已移出"
        target["移出原因"] = reason or "计划组更正移出"
        return target, f"站位已移出候选单：{target.get('移出原因')}"

    # ------------------------------------------------------------------
    # 状态流转
    # ------------------------------------------------------------------
    def run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        sheet = store.find(CANDIDATE_MODULE, entry_id)
        if sheet is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        target = self.ACTION_RULES.get(action)
        if target is None:
            return None, f"动作「{action}」不属于{self.MODULE}可执行范围"

        idempotent_key = f"{self.MODULE}:{entry_id}:{action}"
        if store.is_idempotent(idempotent_key):
            return None, f"动作「{action}」已执行，请勿重复操作"

        status = sheet.get("status")
        if action == "布设受理" and status != "待下发":
            return None, "只能受理待下发的候选单"
        if action == "下发班组" and status != "已受理":
            return None, "候选单需先经布设受理才能下发班组"
        if action == "转复核" and status != "已下发":
            return None, "只有已下发的候选单才能转复核"
        if action == "复核通过" and status != "复核中":
            return None, "只有复核中的候选单才能复核通过"

        if action == "下发班组":
            self._dispatch(sheet)
        elif action == "复核通过":
            self._finish_review(sheet)

        sheet["status"] = target
        sheet["pending"] = target not in ("已复核", "已关闭")
        sheet["abnormal"] = action in self.NEGATIVE_ACTIONS
        store.mark_idempotent(idempotent_key)
        return sheet, f"{self.ENTITY}已{action}"

    def _dispatch(self, sheet: dict[str, Any]) -> None:
        """布设服务受理后继续下发：固化回执坐标、生成派发记录与设备指派。"""
        items = [
            item for item in store.rows(ITEM_MODULE)
            if item.get("候选单id") == sheet["id"] and item.get("状态") == "待下发"
        ]
        for item in items:
            station_id = int(item["station_id"])
            coord = latest_coordinate(station_id) or {}
            dispatch_row = {
                "id": next_id(DISPATCH_MODULE),
                "候选单id": sheet["id"],
                "候选明细id": item["id"],
                "station_id": station_id,
                "站位编号": item.get("站位编号", ""),
                "航次编号": sheet["航次编号"],
                "班组": sheet["下发班组"],
                "下发坐标版本": coord.get("version_no", "V1"),
                "下发坐标": coord.get("经纬度坐标", ""),
                "回执坐标版本": coord.get("version_no", "V1"),
                "回执坐标": coord.get("经纬度坐标", ""),
                "状态": "已下发",
                "复核原因": "",
            }
            store.rows(DISPATCH_MODULE).append(dispatch_row)
            store.rows(ASSIGN_MODULE).append({
                "id": next_id(ASSIGN_MODULE),
                "指派编号": f"ASN-{sheet['id']:03d}-{station_id:03d}",
                "航次编号": sheet["航次编号"],
                "班组": sheet["下发班组"],
                "station_id": station_id,
                "站位编号": item.get("站位编号", ""),
                "候选单id": sheet["id"],
                "候选明细id": item["id"],
                "派发记录id": dispatch_row["id"],
                "设备名称": "待分配设备",
                "status": "有效",
                "pending": True,
                "abnormal": False,
                "失效原因": "",
            })
            item["状态"] = "已下发"
        sheet["生效布设id"] = sheet["id"]

    def _finish_review(self, sheet: dict[str, Any]) -> None:
        for item in store.rows(ITEM_MODULE):
            if item.get("候选单id") == sheet["id"] and item.get("状态") == "转复核":
                item["状态"] = "已复核"
        for dispatch_row in store.rows(DISPATCH_MODULE):
            if dispatch_row.get("候选单id") == sheet["id"] and dispatch_row.get("状态") == "转复核":
                dispatch_row["状态"] = "已复核"

    # ------------------------------------------------------------------
    # 改线联动
    # ------------------------------------------------------------------
    def mark_rerouted(
        self, cruise_no: str, station_ids: list[int], reason: str
    ) -> list[int]:
        """改线影响已下发候选单时，把受影响的派发单转复核、原设备指派失效。"""
        station_id_set = {int(sid) for sid in station_ids}
        turned: list[int] = []
        for sheet in store.rows(CANDIDATE_MODULE):
            if sheet.get("航次编号") != cruise_no or sheet.get("status") != "已下发":
                continue
            affected_items = [
                item for item in store.rows(ITEM_MODULE)
                if item.get("候选单id") == sheet["id"]
                and item.get("状态") == "已下发"
                and int(item.get("station_id", 0)) in station_id_set
            ]
            if not affected_items:
                continue
            sheet["status"] = "复核中"
            sheet["pending"] = True
            sheet["abnormal"] = True
            sheet["复核原因"] = reason
            for item in affected_items:
                item["状态"] = "转复核"
                item["复核原因"] = reason
                for dispatch_row in store.rows(DISPATCH_MODULE):
                    if dispatch_row.get("候选明细id") == item["id"] and dispatch_row.get("状态") == "已下发":
                        dispatch_row["状态"] = "转复核"
                        dispatch_row["复核原因"] = reason
                for assignment in store.rows(ASSIGN_MODULE):
                    if assignment.get("候选明细id") == item["id"] and assignment.get("status") == "有效":
                        assignment["status"] = "失效"
                        assignment["pending"] = False
                        assignment["abnormal"] = True
                        assignment["失效原因"] = f"改线转复核：{reason}"
            turned.append(int(sheet["id"]))
        return turned

    # ------------------------------------------------------------------
    # 班组侧查询
    # ------------------------------------------------------------------
    def handoff(self, cruise_no: str, team: str) -> dict[str, Any]:
        """领队/下一班续班查询：本航次本班组从哪份候选单、哪些站位继续。"""
        sheets = [
            row for row in store.rows(CANDIDATE_MODULE)
            if row.get("航次编号") == cruise_no and row.get("下发班组") == team
        ]
        if not sheets:
            return {
                "航次编号": cruise_no, "班组": team,
                "当前候选单": None, "待办明细": [], "下一步提示": "本航次本班组暂无候选单",
            }
        latest = max(sheets, key=lambda r: int(r.get("id", 0)))
        items = [
            item for item in store.rows(ITEM_MODULE)
            if item.get("候选单id") == latest["id"]
        ]
        pending_items = [i for i in items if i.get("状态") not in ITEM_FINISHED + ("已下发",)]
        review_items = [i for i in items if i.get("状态") == "转复核"]
        if review_items:
            hint = "存在改线转复核站位，复核通过后请按新候选单继续"
        elif latest.get("status") == "待下发":
            hint = "候选单待布设受理，受理下发后即可领班上工"
        elif latest.get("status") == "已受理":
            hint = "候选单已受理，等待下发班组"
        else:
            hint = "按当前候选单未完成明细继续作业"
        return {
            "航次编号": cruise_no,
            "班组": team,
            "当前候选单": {
                "id": latest["id"],
                "候选单号": latest.get("候选单号"),
                "status": latest.get("status"),
                "复核原因": latest.get("复核原因", ""),
            },
            "待办明细": pending_items,
            "复核中明细": review_items,
            "下一步提示": hint,
        }

    def receipts(self, cruise_no: str) -> list[dict[str, Any]]:
        """已发出的回执：即使后续改线，仍能按派发记录查到原坐标与原版本。"""
        return [
            dict(row) for row in store.rows(DISPATCH_MODULE)
            if row.get("航次编号") == cruise_no
        ]
