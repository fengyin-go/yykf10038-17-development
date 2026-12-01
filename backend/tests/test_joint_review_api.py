"""联合巡查合并审核 API 集成测试。"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.services.joint_review import reset_joint_review


@pytest.fixture(autouse=True)
def clean_scene():
    reset_joint_review()
    yield
    reset_joint_review()


def _sheet_id(client: TestClient) -> int:
    body = client.get("/api/joint-review/sheets").json()
    assert body["ok"] is True
    assert body["total"] == 1
    return body["items"][0]["id"]


class TestSheetAPI:
    def test_list_sheets(self, client: TestClient):
        body = client.get("/api/joint-review/sheets").json()
        sheet = body["items"][0]
        assert sheet["batch_key"] == "JB-2026-1201-AM"
        assert sheet["summary"]["first_sighting"]["count"] == 6
        assert sheet["summary"]["first_sighting"]["report_count"] == 2

    def test_get_sheet_404(self, client: TestClient):
        assert client.get("/api/joint-review/sheets/999").status_code == 404

    def test_create_sheet_idempotent(self, client: TestClient):
        body = client.post(
            "/api/joint-review/sheets", json={"batch_key": "JB-2026-1201-AM"}
        ).json()
        assert body["ok"] is True
        assert body["sheet"]["sheet_count_for_batch"] == 1
        assert "未重复生成" in body["message"]

    def test_review_detail_endpoint(self, client: TestClient):
        body = client.get("/api/joint-review/observations/5/review-detail").json()
        assert body["ok"] is True
        assert body["detail"]["observation_id"] == 5


class TestAdoptionAPI:
    def test_adopt_and_custody_flow(self, client: TestClient):
        sheet_id = _sheet_id(client)
        body = client.post(
            f"/api/joint-review/sheets/{sheet_id}/adoptions", json={}
        ).json()
        assert body["ok"] is True
        detail = client.get("/api/joint-review/observations/5/review-detail").json()
        assert detail["detail"]["审核详情"]["证据来源"]["采集号"] == "JC-2026-1201-01"

        sheet = client.get(f"/api/joint-review/sheets/{sheet_id}").json()["sheet"]
        request_id = sheet["custody_requests"][0]["id"]

        rejected = client.post(
            f"/api/joint-review/requests/{request_id}/handover",
            json={"seal_check": "照片", "operator": "样本员周岚"},
        ).json()
        assert rejected["ok"] is False
        assert "照片不能代替原盒" in rejected["message"]

        accepted = client.post(
            f"/api/joint-review/requests/{request_id}/handover",
            json={"seal_check": "原封条", "operator": "样本员周岚"},
        ).json()
        assert accepted["ok"] is True
        detail = client.get("/api/joint-review/observations/5/review-detail").json()
        assert detail["detail"]["审核详情"]["当前持盒人"] == "接班巡查员孙浩"

    def test_blocked_second_request_requires_resubmit(self, client: TestClient):
        sheet_id = _sheet_id(client)
        sheet = client.get(f"/api/joint-review/sheets/{sheet_id}").json()["sheet"]
        first, second = sheet["custody_requests"]
        client.post(
            f"/api/joint-review/requests/{first['id']}/handover",
            json={"seal_check": "原封条", "operator": "样本员周岚"},
        )
        body = client.post(
            f"/api/joint-review/requests/{second['id']}/handover",
            json={"seal_check": "原封条", "operator": "样本员周岚"},
        ).json()
        assert body["ok"] is True
        assert "仅一份" in body["message"]
        pending = body["sheet"]["pending_requests"]
        assert [item["slip_no"] for item in pending] == ["FM-2026-1201-01"]

        reopened = client.post(
            f"/api/joint-review/sheets/{sheet_id}/reopen"
        ).json()
        assert "接班巡查员孙浩" in reopened["message"]

        resubmitted = client.post(
            f"/api/joint-review/sheets/{sheet_id}/requests/resubmit"
        ).json()
        assert resubmitted["ok"] is True
        assert "仍为未办联" in resubmitted["message"]

    def test_verify_box_endpoint_checks_collection_no(self, client: TestClient):
        sheet_id = _sheet_id(client)
        bad = client.post(
            f"/api/joint-review/sheets/{sheet_id}/boxes/verify",
            json={
                "box_no": "BOX-2026-1201-02",
                "collection_no": "JC-NOT-MATCH",
                "operator": "样本员周岚",
            },
        ).json()
        assert bad["ok"] is False
        good = client.post(
            f"/api/joint-review/sheets/{sheet_id}/boxes/verify",
            json={
                "box_no": "BOX-2026-1201-02",
                "collection_no": "JC-2026-1201-02",
                "operator": "样本员周岚",
            },
        ).json()
        assert good["ok"] is True
        assert good["sheet"]["summary"]["independent_sightings"][0][
            "evidence_eligible"
        ] is True


class TestRouteIsolation:
    def test_joint_review_not_shadowed_by_resource_route(self, client: TestClient):
        assert client.get("/api/joint-review/sheets").status_code == 200
        assert client.get("/api/joint-review/boxes").status_code == 200

    def test_boxes_endpoint_lists_two_originals(self, client: TestClient):
        body = client.get("/api/joint-review/boxes").json()
        assert body["total"] == 2
        boxes = {item["box_no"]: item for item in body["boxes"]}
        assert boxes["BOX-2026-1201-01"]["verified"] is True
        assert boxes["BOX-2026-1201-01"]["holder"] == "样本员周岚"
        assert boxes["BOX-2026-1201-02"]["verified"] is False
        assert boxes["BOX-2026-1201-02"]["state"] == "在库待核"
