"""联合巡查合并审核单领域测试。"""
from __future__ import annotations

import pytest

from app.services.joint_review import (
    BOX_IN_CUSTODY,
    BOX_SEALED,
    GROUP_ADOPTED,
    REQUEST_ACTIVE,
    REQUEST_DONE,
    REQUEST_PENDING,
    SEAL_CHECK_PHOTO,
    joint_review,
    reset_joint_review,
)


@pytest.fixture(autouse=True)
def clean_scene():
    reset_joint_review()
    yield
    reset_joint_review()


def _sheet() -> dict:
    sheets = joint_review.list_sheets()
    assert len(sheets) == 1
    return sheets[0]


class TestMergedSheet:
    def test_seed_reports_grouped_into_one_sheet(self):
        sheet = _sheet()
        assert sheet["batch_key"] == "JB-2026-1201-AM"
        assert sheet["summary"]["first_sighting"]["observation_ids"] == [5, 6]
        assert sheet["summary"]["first_sighting"]["report_count"] == 2
        assert sheet["summary"]["independent_sightings"][0]["observation_ids"] == [7]

    def test_repeat_batch_submit_keeps_single_sheet(self):
        first = _sheet()
        sheet, message = joint_review.create_sheet(batch_key="JB-2026-1201-AM")
        assert sheet["id"] == first["id"]
        assert sheet["sheet_count_for_batch"] == 1
        assert "未重复生成" in message

    def test_same_sighting_not_double_counted(self):
        sheet = _sheet()
        first = sheet["summary"]["first_sighting"]
        assert first["count"] == 6
        assert first["raw_sum"] == 12
        assert "不按报告份数累加" in sheet["groups"][0]["count_rule"]

    def test_attach_late_report_to_existing_group(self):
        sheet = _sheet()
        sheet, message = joint_review.attach_report(sheet["id"], observation_id=7)
        assert "已在合并审核单内" in message
        first = sheet["summary"]["first_sighting"]
        assert first["observation_ids"] == [5, 6]
        assert first["count"] == 6

    def test_late_report_merges_into_original_group_without_double_count(self, store):
        extra = {
            "id": 90,
            "status": "待审核",
            "pending": True,
            "abnormal": False,
            "观测物种": "川金丝猴",
            "观测数量": 6,
            "发现位置": "云顶山北坡3号样线",
            "观测时间": "2026-12-01 08:10",
            "观测人员": "北坡一队巡护员钱进",
            "joint_patrol": True,
            "joint_batch": "JB-2026-1201-AM",
            "patrol_team": "北坡一队",
            "sighting_key": "SIGHT-2026-1201-AM-3",
            "report_time": "2026-12-01T08:10:00",
            "report_kind": "迟到补报",
        }
        store.rows("observation").append(extra)
        try:
            sheet = _sheet()
            sheet, message = joint_review.attach_report(sheet["id"], observation_id=90)
            assert "保持不变" in message
            first = sheet["groups"][0]
            assert first["observation_ids"] == [5, 6, 90]
            assert first["original_observation_ids"] == [5, 6]
            assert first["report_count"] == 3
            assert first["count"] == 6
            assert first["raw_sum"] == 18
            assert first["late_reports"] == [90]
        finally:
            store.rows("observation").remove(extra)


class TestAdoption:
    def test_adopt_first_sighting_records_evidence(self):
        sheet = _sheet()
        sheet, message = joint_review.adopt_group(sheet["id"])
        first = sheet["summary"]["first_sighting"]
        assert first["status"] == GROUP_ADOPTED
        assert first["count"] == 6
        assert first["collection_no"] == "JC-2026-1201-01"
        assert first["box_no"] == "BOX-2026-1201-01"

        detail = joint_review.observation_review_detail(5)["审核详情"]
        assert detail["合并审核单"] == sheet["sheet_no"]
        assert detail["证据来源"]["采集号"] == "JC-2026-1201-01"
        assert detail["证据来源"]["样本编号"] == "SAMP-2026-004"
        assert detail["当前持盒人"] == "样本员周岚"
        assert joint_review.observation_review_detail(6)["status"] == "已确认"

    def test_adoption_is_idempotent(self):
        sheet = _sheet()
        joint_review.adopt_group(sheet["id"])
        sheet, message = joint_review.adopt_group(
            sheet["id"], sighting_key="SIGHT-2026-1201-AM-3"
        )
        assert "未重复计数" in message
        assert sheet["summary"]["first_sighting"]["count"] == 6
        assert len(sheet["adoption_events"]) == 1

    def test_default_adoption_does_not_jump_to_late_sighting(self):
        sheet = _sheet()
        joint_review.adopt_group(sheet["id"])
        sheet, message = joint_review.adopt_group(sheet["id"])
        assert sheet is not None
        assert "未重复计数" in message
        assert sheet["summary"]["first_sighting"]["status"] == GROUP_ADOPTED
        assert (
            sheet["summary"]["independent_sightings"][0]["status"] != GROUP_ADOPTED
        )

    def test_unverified_box_cannot_be_adoption_basis(self):
        sheet = _sheet()
        sheet, message = joint_review.adopt_group(
            sheet["id"], sighting_key="SIGHT-2026-1201-PM-1"
        )
        assert sheet is None
        assert "尚未核实归属" in message
        assert _sheet()["summary"]["independent_sightings"][0]["status"] == "待核"

    def test_verify_box_rejects_mismatched_collection_no(self):
        sheet = _sheet()
        sheet, message = joint_review.verify_box(
            sheet["id"],
            box_no="BOX-2026-1201-02",
            collection_no="JC-WRONG",
            operator="样本员周岚",
        )
        assert sheet is None
        assert "不一致" in message

    def test_verified_box_allows_independent_adoption(self):
        sheet = _sheet()
        sheet, _ = joint_review.verify_box(
            sheet["id"],
            box_no="BOX-2026-1201-02",
            collection_no="JC-2026-1201-02",
            operator="样本员周岚",
        )
        sheet, message = joint_review.adopt_group(
            sheet["id"], sighting_key="SIGHT-2026-1201-PM-1"
        )
        assert "计数 3" in message
        independent = sheet["summary"]["independent_sightings"][0]
        assert independent["status"] == GROUP_ADOPTED
        assert independent["collection_no"] == "JC-2026-1201-02"
        detail = joint_review.observation_review_detail(7)["审核详情"]
        assert detail["采用数量"] == 3
        assert detail["证据来源"]["原盒编号"] == "BOX-2026-1201-02"

    def test_first_sighting_can_still_be_adopted_after_late_report(self):
        sheet = _sheet()
        joint_review.attach_report(sheet["id"], observation_id=7)
        sheet, message = joint_review.adopt_group(
            sheet["id"], sighting_key="SIGHT-2026-1201-AM-3"
        )
        assert sheet is not None
        assert sheet["summary"]["first_sighting"]["count"] == 6
        assert sheet["summary"]["first_sighting"]["adopted_at"]


class TestCustody:
    def test_photo_cannot_replace_original_seal(self):
        sheet = _sheet()
        request_id = sheet["custody_requests"][0]["id"]
        sheet, message = joint_review.process_handover(
            request_id, seal_check=SEAL_CHECK_PHOTO, operator="样本员周岚"
        )
        assert sheet is None
        assert "照片不能代替原盒" in message

    def test_two_requests_on_one_physical_box(self):
        sheet = _sheet()
        first, second = sheet["custody_requests"]
        assert first["status"] == "已受理"
        assert second["status"] == "已受理"
        assert first["box_no"] == second["box_no"] == "BOX-2026-1201-01"

        sheet, message = joint_review.process_handover(
            first["id"], seal_check="原封条", operator="样本员周岚"
        )
        assert "接班巡查员孙浩持有" in message
        box = next(b for b in sheet["boxes"] if b["box_no"] == "BOX-2026-1201-01")
        assert box["state"] == "借出现场"
        assert box["holder"] == "接班巡查员孙浩"

        sheet, message = joint_review.process_handover(
            second["id"], seal_check="原封条", operator="样本员周岚"
        )
        assert "仅一份" in message
        blocked = next(r for r in sheet["custody_requests"] if r["id"] == second["id"])
        assert blocked["status"] == REQUEST_PENDING
        assert "未办联" in blocked["note"]

    def test_observation_detail_receives_custody_result(self):
        sheet = _sheet()
        joint_review.adopt_group(sheet["id"])
        request_id = sheet["custody_requests"][0]["id"]
        joint_review.process_handover(
            request_id, seal_check="原封条", operator="样本员周岚"
        )
        detail = joint_review.observation_review_detail(5)["审核详情"]
        assert detail["当前持盒人"] == "接班巡查员孙浩"
        assert len(detail["原盒交割"]) == 1

    def test_reopen_resubmit_and_continue_from_unfinished_slip(self):
        sheet = _sheet()
        joint_review.adopt_group(sheet["id"])
        first, second = sheet["custody_requests"]

        joint_review.process_handover(
            first["id"], seal_check="原封条", operator="样本员周岚"
        )
        joint_review.process_handover(
            second["id"], seal_check="原封条", operator="样本员周岚"
        )

        sheet, message = joint_review.reopen_sheet(sheet["id"])
        assert "接班巡查员孙浩" in message
        assert len(sheet["uncompleted_requests"]) == 2

        sheet, message = joint_review.resubmit_requests(sheet["id"])
        assert "仍为未办联" in message
        assert not sheet["pending_requests"] or all(
            item["status"] == REQUEST_PENDING for item in sheet["pending_requests"]
        )

        sheet, message = joint_review.complete_handover(
            first["id"],
            action="现场交回",
            seal_check="原封条",
            receiver="样本员周岚",
            signed_by="接班巡查员孙浩",
        )
        assert "可凭该记录安排下一次交接" in message
        assert sheet["boxes"][0]["state"] == BOX_IN_CUSTODY

        sheet, message = joint_review.resubmit_requests(sheet["id"])
        assert "FM-2026-1201-01 已重送受理" in message

        sheet, message = joint_review.schedule_next(
            sheet["id"], signed_by="错误的人"
        )
        assert "不一致" in message

        sheet, message = joint_review.schedule_next(
            sheet["id"], signed_by="接班巡查员孙浩"
        )
        assert "已凭接班巡查员孙浩的签收记录" in message

        sheet, message = joint_review.process_handover(
            second["id"], seal_check="原封条", operator="样本员周岚"
        )
        assert "封存交箱柜" in message
        box = next(b for b in sheet["boxes"] if b["box_no"] == "BOX-2026-1201-01")
        assert box["state"] == BOX_SEALED
        assert "交箱柜" in box["holder"]

        sheet, message = joint_review.complete_handover(
            second["id"],
            action="会签结束解除封存",
            seal_check="原封条",
            receiver="样本员周岚",
            signed_by="两队交箱经办人",
        )
        assert "解除封存" in message
        assert all(
            item["status"] == REQUEST_DONE for item in sheet["custody_requests"]
        )


class TestFinalReview:
    def test_review_first_adoption_time_counts_and_collection_numbers(self):
        sheet = _sheet()
        joint_review.verify_box(
            sheet["id"],
            box_no="BOX-2026-1201-02",
            collection_no="JC-2026-1201-02",
            operator="样本员周岚",
        )
        sheet, _ = joint_review.adopt_group(
            sheet["id"], sighting_key="SIGHT-2026-1201-AM-3"
        )
        sheet, _ = joint_review.adopt_group(
            sheet["id"], sighting_key="SIGHT-2026-1201-PM-1"
        )
        first = sheet["summary"]["first_sighting"]
        independent = sheet["summary"]["independent_sightings"][0]
        assert first["adopted_at"]
        assert first["count"] == 6
        assert independent["count"] == 3
        assert first["collection_no"] == "JC-2026-1201-01"
        assert independent["collection_no"] == "JC-2026-1201-02"
        assert sheet["summary"]["adopted_sample_ids"] == [4, 5]

    def test_health_module_count_unchanged(self, client):
        body = client.get("/api/health").json()
        assert body["modules"] == 20
