# -*- coding: utf-8 -*-
"""布设工作流测试：候选单、改线转复核、坐标版本配套、设备指派领用。

覆盖业务叙述中的关键规则：
1. 两个航次各有 S01 时，候选单只收录本航次 S01；已作业站位禁止重布；
2. 领队提交候选单后、下发前可受理计划组移出 S01 的更正；
3. 布设受理 -> 下发班组，生成派发回执（固化原坐标）与设备指派；
4. 调查范围变更重新判定坐标，审批记录与坐标版本配套，一次变更关联一份生效布设；
5. 改线与下发重叠时已下发单转复核、原指派失效，续班查询给出下一步；
6. 甲班凭原指查重领用资格；退配/改派或失效后拒绝再领用；与乙航次指派交叉核对；
7. 已发出的回执仍能查到原坐标，已完成作业的站位仍留航次历史。
"""
from __future__ import annotations

import pytest

from app.store import store
from app.services.station_candidate import (
    ASSIGN_MODULE,
    CANDIDATE_MODULE,
    ITEM_MODULE,
    DISPATCH_MODULE,
    COORD_MODULE,
    SCOPE_MODULE,
    REQUISITION_MODULE,
    StationCandidateService,
    ensure_coordinate_versions,
)
from app.services.station_deploy import StationDeployService
from app.services.equipment_assignment import EquipmentAssignmentService


@pytest.fixture(autouse=True)
def reset_store():
    store.reset()
    ensure_coordinate_versions()


def _stations(cruise_no: str):
    return [r for r in store.rows("station_deploy") if r.get("航次编号") == cruise_no]


def _station(cruise_no: str, code: str):
    return next(
        r for r in store.rows("station_deploy")
        if r.get("航次编号") == cruise_no and r.get("站位编号") == code
    )


# ============================================================
# 1. 按航次预览：同号 S01 只收录本航次；已作业站位禁止重布
# ============================================================
def test_preview_scopes_by_cruise_and_excludes_worked_stations():
    svc = StationCandidateService()
    preview = svc.preview("CRUI-0001")

    codes = {item["站位编号"] for item in preview["included"]}
    # 甲航次的 S01 收录，乙航次的同号 S01 不混入
    assert "S01" in codes
    included_station_ids = {item["station_id"] for item in preview["included"]}
    assert _station("CRUI-0002", "S01")["id"] not in included_station_ids

    # 已完成作业的 S09 被排除，并说明留在航次历史禁止重布
    excluded = {item["站位编号"]: item for item in preview["excluded"]}
    assert "S09" in excluded
    assert "禁止" in excluded["S09"]["原因"]

    # 同号点交叉提示
    s01 = next(item for item in preview["included"] if item["站位编号"] == "S01")
    assert s01["同号点所在其他航次"] == ["CRUI-0002"]


# ============================================================
# 2. 提交候选单 + 下发前受理移出 S01 的更正
# ============================================================
def test_submit_candidate_and_remove_station_before_dispatch():
    svc = StationCandidateService()
    s01 = _station("CRUI-0001", "S01")
    s02 = _station("CRUI-0001", "S02")

    sheet, msg = svc.create_candidate("CRUI-0001", "甲班", "领队张", [s01["id"], s02["id"]])
    assert sheet is not None, msg
    assert sheet["status"] == "待下发"

    # 计划组提出移出 S01 的更正并被受理
    item, msg = svc.remove_station(sheet["id"], s01["id"], "计划组更正：移出S01")
    assert item is not None, msg
    assert item["状态"] == "已移出"
    assert "S01" in item["移出原因"]

    # 已下发的候选单不允许再移出
    sheet2, _ = svc.create_candidate("CRUI-0001", "甲班", "领队张", [s02["id"]])
    svc.run_action(sheet2["id"], "布设受理")
    svc.run_action(sheet2["id"], "下发班组")
    blocked, msg = svc.remove_station(sheet2["id"], s02["id"], "再移出")
    assert blocked is None and "转复核" in msg


# ============================================================
# 3. 受理 -> 下发：生成回执与设备指派，回执固化原坐标
# ============================================================
def test_dispatch_creates_receipt_and_assignment_with_original_coords():
    svc = StationCandidateService()
    s02 = _station("CRUI-0001", "S02")
    original_coord = s02["经纬度坐标"]

    sheet, _ = svc.create_candidate("CRUI-0001", "甲班", "领队张", [s02["id"]])
    accepted, msg = svc.run_action(sheet["id"], "布设受理")
    assert accepted is not None and accepted["status"] == "已受理"

    # 未受理不能下发
    sheet_other, _ = svc.create_candidate("CRUI-0001", "甲班", "领队张", [s02["id"]])
    bad, msg = svc.run_action(sheet_other["id"], "下发班组")
    assert bad is None and "受理" in msg

    dispatched, msg = svc.run_action(sheet["id"], "下发班组")
    assert dispatched is not None and dispatched["status"] == "已下发"

    receipts = [r for r in svc.receipts("CRUI-0001") if r.get("候选单id") == sheet["id"]]
    assert len(receipts) == 1
    receipt = receipts[0]
    assert receipt["站位编号"] == "S02"
    assert receipt["回执坐标"] == original_coord
    assert receipt["回执坐标版本"] == "V1"

    assignments = [a for a in store.rows(ASSIGN_MODULE)
                   if a.get("候选单id") == sheet["id"]]
    assert len(assignments) == 1 and assignments[0]["status"] == "有效"
    assert assignments[0]["班组"] == "甲班"


# ============================================================
# 4. 范围变更：重新判定坐标，版本与审批配套，必须关联生效布设
# ============================================================
def test_scope_change_rejudges_coordinates_with_paired_approval():
    candidate_svc = StationCandidateService()
    deploy_svc = StationDeployService()
    s02 = _station("CRUI-0001", "S02")

    sheet, _ = candidate_svc.create_candidate("CRUI-0001", "甲班", "领队张", [s02["id"]])
    candidate_svc.run_action(sheet["id"], "布设受理")
    candidate_svc.run_action(sheet["id"], "下发班组")

    # 没有关联生效布设 -> 拒绝
    result, msg = deploy_svc.apply_scope_change(
        "CRUI-0001",
        [{"station_id": s02["id"], "经纬度坐标": "119.0000E,25.0000N"}],
        "调查范围东移", effective_candidate_id=99999, approver="计划组",
    )
    assert result is None and "生效布设" in msg

    result, msg = deploy_svc.apply_scope_change(
        "CRUI-0001",
        [{"station_id": s02["id"], "经纬度坐标": "119.0000E,25.0000N"}],
        "调查范围东移", effective_candidate_id=sheet["id"], approver="计划组",
    )
    assert result is not None, msg

    # 新坐标版本 V2 与审批记录配套
    versions = [v for v in store.rows(COORD_MODULE) if v["station_id"] == s02["id"]]
    v2 = next(v for v in versions if v["version_no"] == "V2")
    assert v2["经纬度坐标"] == "119.0000E,25.0000N"
    approval = next(a for a in store.rows(SCOPE_MODULE) if a["id"] == v2["approval_id"])
    assert approval["审批坐标"] == v2["经纬度坐标"]
    assert approval["采用坐标版本"] == "V2"
    assert approval["生效布设id"] == sheet["id"]

    # 已发出的回执仍保留原坐标
    receipt = next(
        r for r in candidate_svc.receipts("CRUI-0001") if r.get("候选单id") == sheet["id"]
    )
    assert receipt["回执坐标"] == "118.3000E,24.6000N"
    assert receipt["回执坐标版本"] == "V1"

    # 已作业站位 S09 不会被重新布设
    s09 = _station("CRUI-0001", "S09")
    result2, _ = deploy_svc.apply_scope_change(
        "CRUI-0001",
        [{"station_id": s09["id"], "经纬度坐标": "99.0000E,0.0000N"}],
        "再次改线", effective_candidate_id=sheet["id"],
    )
    assert result2 is None
    assert _station("CRUI-0001", "S09")["经纬度坐标"] == "118.6000E,24.9000N"


# ============================================================
# 5. 改线与下发重叠：转复核、指派失效，续班查询给出下一步
# ============================================================
def test_reroute_turns_dispatched_sheet_to_review_and_invalidates_assignment():
    candidate_svc = StationCandidateService()
    deploy_svc = StationDeployService()
    s02 = _station("CRUI-0001", "S02")

    sheet, _ = candidate_svc.create_candidate("CRUI-0001", "甲班", "领队张", [s02["id"]])
    candidate_svc.run_action(sheet["id"], "布设受理")
    candidate_svc.run_action(sheet["id"], "下发班组")
    assignment = next(a for a in store.rows(ASSIGN_MODULE) if a.get("候选单id") == sheet["id"])
    assert assignment["status"] == "有效"

    _, msg = deploy_svc.apply_scope_change(
        "CRUI-0001",
        [{"station_id": s02["id"], "经纬度坐标": "119.1000E,25.1000N"}],
        "改线避让渔业区", effective_candidate_id=sheet["id"],
    )
    assert "重新判定" in msg

    sheet_after = store.find(CANDIDATE_MODULE, sheet["id"])
    assert sheet_after["status"] == "复核中"
    dispatch_row = next(r for r in store.rows(DISPATCH_MODULE) if r.get("候选单id") == sheet["id"])
    assert dispatch_row["状态"] == "转复核"
    assert store.find(ASSIGN_MODULE, assignment["id"])["status"] == "失效"

    # 领队查询下一班从哪里继续
    handoff = candidate_svc.handoff("CRUI-0001", "甲班")
    assert handoff["当前候选单"]["id"] == sheet["id"]
    assert any(i["状态"] == "转复核" for i in handoff["复核中明细"])
    assert "新候选单" in handoff["下一步提示"]

    # 复核通过后候选单走完
    done, _ = candidate_svc.run_action(sheet["id"], "复核通过")
    assert done["status"] == "已复核"


# ============================================================
# 6. 设备领用：凭原指查重资格；失效拒绝；跨航次交叉核对
# ============================================================
def test_requisition_rules_assignment_validity_and_cross_cruise_check():
    assign_svc = EquipmentAssignmentService()
    candidate_svc = StationCandidateService()
    deploy_svc = StationDeployService()
    s02 = _station("CRUI-0001", "S02")

    sheet, _ = candidate_svc.create_candidate("CRUI-0001", "甲班", "领队张", [s02["id"]])
    candidate_svc.run_action(sheet["id"], "布设受理")
    candidate_svc.run_action(sheet["id"], "下发班组")
    assignment = next(a for a in store.rows(ASSIGN_MODULE) if a.get("候选单id") == sheet["id"])

    # 甲班凭本次指派领用成功
    req, msg = assign_svc.requisition(assignment["id"], "CRUI-0001", "甲班", "甲班领料员")
    assert req is not None, msg
    assert req["依据派发记录id"] == assignment["派发记录id"]

    # 同一指派不能重复领用
    again, msg = assign_svc.requisition(assignment["id"], "CRUI-0001", "甲班", "甲班领料员")
    assert again is None and "重复" in msg

    # 与乙航次 S01 的指派相互核对：航次不符拒绝
    yi_assignment = next(
        a for a in store.rows(ASSIGN_MODULE)
        if a.get("航次编号") == "CRUI-0002" and a.get("站位编号") == "S01"
    )
    cross, msg = assign_svc.requisition(yi_assignment["id"], "CRUI-0001", "甲班", "甲班领料员")
    assert cross is None and "航次" in msg
    # 班组不符同样拒绝
    cross_team, msg = assign_svc.requisition(yi_assignment["id"], "CRUI-0002", "甲班", "甲班领料员")
    assert cross_team is None and "班组" in msg

    # 改线导致原指派失效后，不能据它再发一份领用
    deploy_svc.apply_scope_change(
        "CRUI-0001",
        [{"station_id": s02["id"], "经纬度坐标": "119.2000E,25.2000N"}],
        "改线", effective_candidate_id=sheet["id"],
    )
    # 先清理历史领用以验证“失效指派拒绝”而非“重复”拦截
    store.rows(REQUISITION_MODULE).clear()
    invalid_req, msg = assign_svc.requisition(assignment["id"], "CRUI-0001", "甲班", "甲班领料员")
    assert invalid_req is None and "失效" in msg and "新候选单" in msg


def test_requisition_rejected_after_withdraw_or_reassign():
    assign_svc = EquipmentAssignmentService()
    assignment = next(
        a for a in store.rows(ASSIGN_MODULE)
        if a.get("航次编号") == "CRUI-0001" and a.get("站位编号") == "S02"
    )
    # 退配后原指派失效
    done, msg = assign_svc.run_action(assignment["id"], "退配")
    assert done is not None, msg
    req, msg = assign_svc.requisition(assignment["id"], "CRUI-0001", "甲班", "甲班领料员")
    assert req is None and "失效" in msg

    # 退配动作幂等
    again, _ = assign_svc.run_action(assignment["id"], "退配")
    assert again is None


# ============================================================
# 7. 新候选单承接改线后的新坐标，领用依据可追溯
# ============================================================
def test_new_candidate_after_reroute_uses_latest_coordinate_and_traceable_basis():
    candidate_svc = StationCandidateService()
    deploy_svc = StationDeployService()
    s02 = _station("CRUI-0001", "S02")

    first_sheet, _ = candidate_svc.create_candidate("CRUI-0001", "甲班", "领队张", [s02["id"]])
    candidate_svc.run_action(first_sheet["id"], "布设受理")
    candidate_svc.run_action(first_sheet["id"], "下发班组")
    deploy_svc.apply_scope_change(
        "CRUI-0001",
        [{"station_id": s02["id"], "经纬度坐标": "119.3000E,25.3000N"}],
        "改线", effective_candidate_id=first_sheet["id"],
    )

    # 改线后重新预览/建单，采用新版本坐标
    preview = candidate_svc.preview("CRUI-0001")
    s02_preview = next(i for i in preview["included"] if i["站位编号"] == "S02")
    assert s02_preview["采用坐标版本"] == "V2"
    assert s02_preview["经纬度坐标"] == "119.3000E,25.3000N"

    new_sheet, _ = candidate_svc.create_candidate("CRUI-0001", "甲班", "领队张", [s02["id"]])
    candidate_svc.run_action(new_sheet["id"], "布设受理")
    candidate_svc.run_action(new_sheet["id"], "下发班组")
    new_assignment = next(
        a for a in store.rows(ASSIGN_MODULE) if a.get("候选单id") == new_sheet["id"]
    )
    req, msg = EquipmentAssignmentService().requisition(
        new_assignment["id"], "CRUI-0001", "甲班", "甲班领料员"
    )
    assert req is not None, msg

    # 领用依据可追溯到新派发记录与候选单
    assert req["依据候选单id"] == new_sheet["id"]
    assert req["依据派发记录id"] == new_assignment["派发记录id"]
    listed = EquipmentAssignmentService().list_requisitions("CRUI-0001")
    assert any(r["领用单号"] == req["领用单号"] for r in listed)


# ============================================================
# 8. 候选单只收录本航次站位：乙航次建单不含甲航次 S01
# ============================================================
def test_second_cruise_candidate_only_contains_its_own_s01():
    svc = StationCandidateService()
    preview = svc.preview("CRUI-0002")
    codes = {item["站位编号"] for item in preview["included"]}
    assert "S01" in codes
    station_ids = {item["station_id"] for item in preview["included"]}
    jia_s01 = _station("CRUI-0001", "S01")
    assert jia_s01["id"] not in station_ids

    sheet, msg = svc.create_candidate("CRUI-0002", "乙班", "领队李")
    assert sheet is not None, msg
    items = [i for i in store.rows(ITEM_MODULE) if i.get("候选单id") == sheet["id"]]
    assert all(i["航次编号"] == "CRUI-0002" for i in items)
