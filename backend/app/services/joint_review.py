"""联合巡查合并审核单领域服务。

业务背景
========
北坡两队在同一条巡护线路上联合巡查，各自把早报报回物种观测。两条早报指向
同一次目击，需要由审核员在一张「合并审核单」上一起核对，而不是按报告份数
逐条审核。合并审核单同时承载这次目击所对应实物样本（原盒）的签收、借出、
封存和交回，保证「样本采集」用的是实际采用的证据来源。

实现要点
========
1. 合并审核单按 ``batch_key`` 幂等：同一批联合巡查重复提交只保留一张可复核
   的单据，调用方拿到的是同一张单。
2. 目击按 ``sighting_key`` 分组。组内份数可查，但数量只计一次，不按报告份数
   翻倍。
3. 只有已按采集号签收、归属已核实的原盒才能作为该组的采用依据；归属待核的
   证据不参与合并依据，但仍可作为独立目击单独核实、单独采纳。
4. 一盒原物只有一份，同一时刻只能交给一方。第二项用样安排在没有排到时转为
   「未办联」，等现场交回原盒或会签结束解除封存后再从未办联接续。
5. 现场比对和柜内封签都必须当面查验原封条，照片不能代替原盒。每次借出、
   交回都回写物种观测的 ``审核详情``，审核员依据实际持盒人的签收记录安排
   下一次交接。

状态数据保存在本服务内的内存仓库里，不新增 ``store`` 业务表，因此
``/api/health`` 的模块数仍是 20。
"""
from __future__ import annotations

import copy
import itertools
from collections import OrderedDict
from datetime import datetime
from typing import Any

from app.store import store

# --- 常量 -----------------------------------------------------------------

DEFAULT_BATCH = "JB-2026-1201-AM"
SAMPLE_CLERK = "样本员周岚"
CABINET_HOLDER = "交箱柜（双方会签）"
SITE_LOCATION = "发现点（云顶山北坡3号样线）"
CABINET_LOCATION = "交箱柜"

BOX_IN_CUSTODY = "在样本员保管"
BOX_ON_SITE = "借出现场"
BOX_SEALED = "封存柜"
BOX_AWAITING_VERIFY = "在库待核"

REQUEST_ACCEPTED = "已受理"
REQUEST_PENDING = "待办"
REQUEST_ACTIVE = "执行中"
REQUEST_DONE = "已完成"

GROUP_PENDING = "待审核"
GROUP_AWAITING = "待核"
GROUP_ADOPTED = "已采用"

SHEET_PENDING = "待审核"
SHEET_PARTIAL = "部分采用"
SHEET_ADOPTED = "已采用"

KIND_ON_SITE = "现场比对"
KIND_SEAL = "封存会签"
SUBMISSION_KINDS = {
    KIND_ON_SITE: "复查单",
    KIND_SEAL: "封存联",
}
SEAL_CHECK_ORIGINAL = "原封条"
SEAL_CHECK_PHOTO = "照片"

ORIGINAL_SEAL_ERROR = "照片不能代替原盒查验原封条，须当面查验原封条"
UNVERIFIED_EVIDENCE_ERROR = "尚未核实归属的证据不能作为本组合并采用依据"


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _report_time(row: dict[str, Any]) -> str:
    return str(row.get("report_time") or row.get("观测时间") or "")


class JointReviewService:
    """联合巡查合并审核单的领域服务（内存实现）。"""

    def __init__(self) -> None:
        # 首次初始化时留一份原始快照，reset 时连同观测、样本一起还原，
        # 避免测试或演示反复操作后把种子数据改花。
        self._initial_observations = {
            int(row["id"]): copy.deepcopy(row)
            for row in store.rows("observation")
            if row.get("joint_patrol")
        }
        self._initial_samples = {
            int(row["id"]): copy.deepcopy(row)
            for row in store.rows("sample")
            if row.get("collection_no")
        }
        self.reset()

    # --- 初始化 / 重置 -----------------------------------------------------

    def reset(self) -> None:
        self._restore_seed_rows()

        self._sheets: dict[int, dict[str, Any]] = {}
        self._batch_index: dict[str, int] = {}
        self._requests: dict[int, dict[str, Any]] = {}
        self._duplicate_submissions: dict[str, int] = {}
        self._sheet_seq = itertools.count(1)
        self._request_seq = itertools.count(1)
        self._boxes = self._build_boxes()

        reports = self._collect_reports(batch_key=DEFAULT_BATCH)
        if reports:
            sheet = self._insert_sheet(
                batch_key=DEFAULT_BATCH,
                reports=reports,
                title="北坡两队联合巡查合并审核单",
                created_by="审核员陈涛",
                created_at="2026-12-01T08:05:00",
            )
            self._seed_custody_requests(sheet["id"])

    def _restore_seed_rows(self) -> None:
        observations = store.rows("observation")
        for index, row in enumerate(observations):
            snapshot = self._initial_observations.get(int(row.get("id", 0)))
            if snapshot is not None:
                observations[index] = copy.deepcopy(snapshot)
        samples = store.rows("sample")
        for index, row in enumerate(samples):
            snapshot = self._initial_samples.get(int(row.get("id", 0)))
            if snapshot is not None:
                samples[index] = copy.deepcopy(snapshot)

    def _build_boxes(self) -> dict[str, dict[str, Any]]:
        boxes: dict[str, dict[str, Any]] = {}
        for sample in store.rows("sample"):
            box_no = sample.get("evidence_box_no")
            if not box_no:
                continue
            signed = sample.get("签收状态") == "已签收"
            signed_at = str(sample.get("签收时间") or "")
            history: list[dict[str, Any]] = []
            if signed:
                history.append(
                    {
                        "event": "样本员按采集号签收",
                        "原盒编号": box_no,
                        "采集号": sample.get("collection_no"),
                        "from": sample.get("采集人员") or "采集人",
                        "to": SAMPLE_CLERK,
                        "seal_check": SEAL_CHECK_ORIGINAL,
                        "seal_no": f"FS-{str(box_no)[-2:]}-20261201",
                        "operator": SAMPLE_CLERK,
                        "signed_by": SAMPLE_CLERK,
                        "slip_no": None,
                        "sheet_no": None,
                        "at": signed_at or "2026-12-01T08:30:00",
                    }
                )
            box = {
                "box_no": box_no,
                "collection_no": sample.get("collection_no"),
                "sample_id": int(sample["id"]),
                "sample_no": sample.get("样本编号"),
                "seal_no": f"FS-{str(box_no)[-2:]}-20261201",
                "seal_intact": True,
                "seal_check_mode": SEAL_CHECK_ORIGINAL if signed else None,
                "seal_checked_at": signed_at or None,
                "verified": signed,
                "attribution": (
                    "首盒已按采集号签收，交由样本员保管"
                    if signed
                    else "第二盒归属未核，暂不能作为合并依据"
                ),
                "holder": SAMPLE_CLERK if signed else "待核",
                "state": BOX_IN_CUSTODY if signed else BOX_AWAITING_VERIFY,
                "single_original": True,
                "observation_ids": [
                    int(sample["linked_observation_id"])
                ] if sample.get("linked_observation_id") else [],
                "custody_history": history,
                "last_event": copy.deepcopy(history[-1]) if history else None,
            }
            boxes[box_no] = box
        return boxes

    def _seed_custody_requests(self, sheet_id: int) -> None:
        """两项已受理的用样安排同时压在同一盒原物上。"""
        self.submit_request(
            sheet_id,
            box_no="BOX-2026-1201-01",
            kind=KIND_ON_SITE,
            applicant="接班巡查员孙浩",
            slip_no="FH-2026-1201-01",
            destination=SITE_LOCATION,
            accepted_at="2026-12-01T09:05:00",
        )
        self.submit_request(
            sheet_id,
            box_no="BOX-2026-1201-01",
            kind=KIND_SEAL,
            applicant="两队交箱经办人（一队马骏/二队何静）",
            slip_no="FM-2026-1201-01",
            destination=CABINET_LOCATION,
            accepted_at="2026-12-01T09:08:00",
        )

    # --- 查询 -------------------------------------------------------------

    def list_sheets(
        self,
        *,
        batch_key: str | None = None,
        status: str | None = None,
    ) -> list[dict[str, Any]]:
        sheets = sorted(self._sheets.values(), key=lambda item: item["id"])
        if batch_key:
            sheets = [item for item in sheets if item.get("batch_key") == batch_key]
        if status:
            sheets = [item for item in sheets if item.get("status") == status]
        return [self._view(item) for item in sheets]

    def get_sheet(self, sheet_id: int) -> dict[str, Any] | None:
        sheet = self._sheets.get(sheet_id)
        return self._view(sheet) if sheet else None

    def summary(self, sheet_id: int) -> dict[str, Any] | None:
        sheet = self._sheets.get(sheet_id)
        return self._summary(sheet) if sheet else None

    def list_boxes(self) -> list[dict[str, Any]]:
        return [
            self._box_view(box)
            for box in sorted(self._boxes.values(), key=lambda item: item["box_no"])
        ]

    def observation_review_detail(self, observation_id: int) -> dict[str, Any] | None:
        observation = store.find("observation", observation_id)
        if observation is None:
            return None
        return {
            "observation_id": observation_id,
            "观测物种": observation.get("观测物种"),
            "status": observation.get("status"),
            "pending": observation.get("pending"),
            "审核详情": observation.get("审核详情"),
        }

    # --- 合并审核单 ---------------------------------------------------------

    def create_sheet(
        self,
        *,
        batch_key: str | None = None,
        observation_ids: list[int] | None = None,
        title: str | None = None,
        created_by: str | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        """生成合并审核单。

        同一 ``batch_key``（或同一组 observation_ids）重复提交时返回已存在的单，
        不会生成第二张可复核的单据。
        """
        reports = self._collect_reports(
            batch_key=batch_key, observation_ids=observation_ids
        )
        if not reports:
            return None, "没有找到可合并的联合巡查观测报告"
        key = batch_key or "OBS-" + "-".join(
            str(item) for item in sorted(int(row["id"]) for row in reports)
        )
        existing_id = self._batch_index.get(key)
        if existing_id is not None:
            self._duplicate_submissions[key] = self._duplicate_submissions.get(key, 0) + 1
            sheet = self._sheets[existing_id]
            return (
                self._view(sheet),
                f"同一次批量审核已存在合并审核单 {sheet['sheet_no']}，未重复生成",
            )
        sheet = self._insert_sheet(
            batch_key=key,
            reports=reports,
            title=title or "联合巡查合并审核单",
            created_by=created_by or "审核员",
        )
        return self._view(sheet), f"已生成合并审核单 {sheet['sheet_no']}"

    def attach_report(
        self,
        sheet_id: int,
        *,
        observation_id: int,
    ) -> tuple[dict[str, Any] | None, str]:
        """把迟到补报并入原合并审核单。

        与已有目击同键时并入原组，原审核成员和计数保持不变（不翻倍）；
        属于另一个时段时单独成组，可独立采纳。
        """
        sheet = self._sheets.get(sheet_id)
        if sheet is None:
            return None, "合并审核单不存在"
        observation = store.find("observation", observation_id)
        if observation is None:
            return None, f"观测记录 {observation_id} 不存在"
        if not observation.get("joint_patrol"):
            return None, "该观测记录不是联合巡查报告，不能并入合并审核单"
        key = observation.get("sighting_key") or f"OBS-{observation_id}"

        for group in sheet["groups"]:
            if group["sighting_key"] == key:
                if observation_id in group["observation_ids"]:
                    return self._view(sheet), "该迟到补报已在合并审核单内，未重复并入"
                group["observation_ids"].append(observation_id)
                group["report_count"] = len(group["observation_ids"])
                group["teams"] = sorted(
                    set(group["teams"]) | {str(observation.get("patrol_team") or "未标注队伍")}
                )
                group["report_kinds"].append(str(observation.get("report_kind") or "补报"))
                group["raw_sum"] = int(group.get("raw_sum") or group["count"]) + int(
                    observation.get("观测数量") or 0
                )
                group["late_reports"].append(observation_id)
                self._refresh_evidence(sheet)
                sheet["updated_at"] = _now()
                return (
                    self._view(sheet),
                    f"迟到补报已并入目击 {key}，原审核成员 {group['original_observation_ids']} "
                    f"与计数 {group['count']} 保持不变",
                )

        group = self._make_group(
            key, [observation], len(sheet["groups"]) + 1
        )
        group["late_reports"] = [observation_id]
        sheet["groups"].append(group)
        sheet["updated_at"] = _now()
        return (
            self._view(sheet),
            f"迟到补报属于另一个时段，已单独成组 {key}，可独立采纳",
        )

    # --- 采用 -------------------------------------------------------------

    def adopt_group(
        self,
        sheet_id: int,
        *,
        sighting_key: str | None = None,
        reviewer: str | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        """从合并审核单提交某一次目击的采用。

        不传 ``sighting_key`` 时指向首次合并目击（仍按幂等处理），不会误跳到
        需要单独核实的迟到目击。重复采用同一次目击返回原采用记录，不重复计数。
        """
        sheet = self._sheets.get(sheet_id)
        if sheet is None:
            return None, "合并审核单不存在"
        group = self._select_group(sheet, sighting_key)
        if group is None:
            return None, "合并审核单中没有找到待采用的目击"

        reviewer = reviewer or sheet.get("created_by") or "审核员"
        key = group["sighting_key"]
        if group["status"] == GROUP_ADOPTED:
            return (
                self._view(sheet),
                f"目击 {key} 已于 {group['adopted_at']} 采用，重复提交未重复计数",
            )
        if not group.get("evidence_eligible"):
            return None, UNVERIFIED_EVIDENCE_ERROR

        adopted_at = _now()
        group["status"] = GROUP_ADOPTED
        group["adopted_at"] = adopted_at
        group["adopted_by"] = reviewer
        group["adoption_record"] = {
            "adopted_at": adopted_at,
            "adopted_by": reviewer,
            "count": group["count"],
            "observation_ids": list(group["observation_ids"]),
            "evidence_sample_id": group["evidence_sample_id"],
            "collection_no": group["evidence_collection_no"],
            "box_no": group["evidence_box_no"],
        }

        box = self._boxes.get(str(group.get("evidence_box_no")))
        sample = store.find("sample", int(group["evidence_sample_id"]))
        if sample is not None:
            sample["采用审核单"] = sheet["sheet_no"]
            sample["采用状态"] = "已用于合并审核"
            sample["采用时间"] = adopted_at

        if group["evidence_sample_id"] not in sheet["adopted_sample_ids"]:
            sheet["adopted_sample_ids"].append(group["evidence_sample_id"])
        sheet["adoption_events"].append(
            {
                "sighting_key": key,
                "adopted_at": adopted_at,
                "adopted_by": reviewer,
                "count": group["count"],
                "collection_no": group["evidence_collection_no"],
            }
        )

        for observation_id in group["observation_ids"]:
            observation = store.find("observation", observation_id)
            if observation is None:
                continue
            observation["status"] = "已确认"
            observation["pending"] = False
            observation["abnormal"] = False
            detail = observation.setdefault("审核详情", {})
            detail.update(
                {
                    "合并审核单": sheet["sheet_no"],
                    "合并审核单ID": sheet["id"],
                    "目击标识": key,
                    "采用时间": adopted_at,
                    "采用数量": group["count"],
                    "报告份数": group["report_count"],
                    "计数规则": group["count_rule"],
                    "证据来源": {
                        "样本编号": sample.get("样本编号") if sample else None,
                        "采集号": group["evidence_collection_no"],
                        "原盒编号": group["evidence_box_no"],
                    },
                    "当前持盒人": box["holder"] if box else None,
                    "审核员": reviewer,
                }
            )
            detail.setdefault("审核历史", []).append(
                {"动作": "采用目击", "合并审核单": sheet["sheet_no"], "时间": adopted_at}
            )

        self._refresh_sheet_status(sheet)
        sheet["updated_at"] = adopted_at
        return (
            self._view(sheet),
            f"目击 {key} 已采用，计数 {group['count']}，证据采集号 {group['evidence_collection_no']}",
        )

    def verify_box(
        self,
        sheet_id: int,
        *,
        box_no: str,
        collection_no: str,
        operator: str,
        attribution: str | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        """按采集号核实原盒归属，并补上样本签收记录。

        实物样本必须对应当时的采集记录；采集号对不上时拒绝核实。
        """
        sheet = self._sheets.get(sheet_id)
        if sheet is None:
            return None, "合并审核单不存在"
        box = self._boxes.get(box_no)
        if box is None:
            return None, f"原盒 {box_no} 不存在"
        if not self._sheet_uses_box(sheet, box_no):
            return None, f"原盒 {box_no} 不在本合并审核单的目击范围内"
        sample = store.find("sample", int(box["sample_id"]))
        if sample is None:
            return None, "原盒对应的样本采集记录不存在"
        if not collection_no or collection_no != sample.get("collection_no"):
            return None, (
                "实物样本与当时的采集记录不一致："
                f"清单采集号 {box.get('collection_no')}，提交 {collection_no or '空'}"
            )
        if box["verified"]:
            return self._view(sheet), f"原盒 {box_no} 归属已核实，无需重复核实"

        verified_at = _now()
        box["verified"] = True
        box["attribution"] = attribution or f"经{operator}核对采集号 {collection_no}，归属已核"
        box["verified_by"] = operator
        box["verified_at"] = verified_at
        box["state"] = BOX_IN_CUSTODY
        box["holder"] = sample.get("签收人") or SAMPLE_CLERK
        box["custody_history"].append(
            {
                "event": "核实归属并签收",
                "原盒编号": box_no,
                "采集号": collection_no,
                "from": "待核",
                "to": box["holder"],
                "seal_check": "原封条",
                "operator": operator,
                "signed_by": box["holder"],
                "at": verified_at,
            }
        )
        sample["签收状态"] = "已签收"
        sample["签收人"] = box["holder"]
        sample["签收时间"] = verified_at
        sample["样本状态"] = "已按采集号签收"

        sheet["box_verifications"].append(
            {
                "box_no": box_no,
                "collection_no": collection_no,
                "operator": operator,
                "at": verified_at,
            }
        )
        self._refresh_evidence(sheet)
        sheet["updated_at"] = verified_at
        return (
            self._view(sheet),
            f"原盒 {box_no} 归属已按采集号 {collection_no} 核实，可作为独立目击的采用依据",
        )

    # --- 原盒交接 ---------------------------------------------------------

    def submit_request(
        self,
        sheet_id: int,
        *,
        box_no: str,
        kind: str,
        applicant: str,
        slip_no: str,
        destination: str | None = None,
        slip_type: str | None = None,
        approved: bool = True,
        accepted_at: str | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        """提交一份用样安排（借出现场比对／封存交箱会签）。"""
        sheet = self._sheets.get(sheet_id)
        if sheet is None:
            return None, "合并审核单不存在"
        box = self._boxes.get(box_no)
        if box is None:
            return None, f"原盒 {box_no} 不存在"
        if kind not in SUBMISSION_KINDS:
            return None, f"用样安排类型「{kind}」不在受理范围"
        expected_slip = SUBMISSION_KINDS[kind]
        slip_type = slip_type or expected_slip
        if slip_type != expected_slip:
            return None, f"{kind}须持{expected_slip}，不能使用{slip_type}"

        for request_id in sheet["request_ids"]:
            existing = self._requests.get(request_id)
            if (
                existing
                and existing["box_no"] == box_no
                and existing["slip_no"] == slip_no
                and existing["kind"] == kind
            ):
                return (
                    self._view(sheet),
                    f"申请 {slip_no} 已在合并审核单内，未重复登记",
                )

        request_id = next(self._request_seq)
        box_available = box["state"] == BOX_IN_CUSTODY
        if approved and box_available:
            status = REQUEST_ACCEPTED
            note = "已受理"
        else:
            status = REQUEST_PENDING
            note = (
                "未办联：原盒当前不在样本员手中"
                if approved
                else f"未办联：{expected_slip}未获批准"
            )
        request = {
            "id": request_id,
            "sheet_id": sheet_id,
            "sheet_no": sheet["sheet_no"],
            "box_no": box_no,
            "collection_no": box["collection_no"],
            "kind": kind,
            "applicant": applicant,
            "slip_no": slip_no,
            "slip_type": expected_slip,
            "slip_approved": approved,
            "destination": destination
            or (SITE_LOCATION if kind == KIND_ON_SITE else CABINET_LOCATION),
            "status": status,
            "note": note,
            "accepted_at": accepted_at or _now(),
            "created_at": _now(),
            "started_at": None,
            "completed_at": None,
            "signed_by": None,
            "result": None,
        }
        self._requests[request_id] = request
        sheet["request_ids"].append(request_id)
        sheet["updated_at"] = _now()
        return self._view(sheet), f"用样安排 {slip_no} 已登记（{status}）"

    def process_handover(
        self,
        request_id: int,
        *,
        seal_check: str,
        operator: str,
        signed_by: str | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        """样本员凭合并审核单办理原盒交接。"""
        request = self._requests.get(request_id)
        if request is None:
            return None, f"用样申请 {request_id} 不存在"
        sheet = self._sheets.get(int(request["sheet_id"]))
        if sheet is None:
            return None, "合并审核单不存在"
        box = self._boxes.get(str(request["box_no"]))
        if box is None:
            return None, "原盒不存在"

        if request["status"] == REQUEST_DONE:
            return None, f"申请 {request['slip_no']} 已办结，不能重复交接"
        if request["status"] == REQUEST_ACTIVE:
            return None, f"申请 {request['slip_no']} 正在执行，原盒尚未交回"
        if request["status"] != REQUEST_ACCEPTED:
            return None, f"申请 {request['slip_no']} 尚未受理，请先重送申请"
        if seal_check != SEAL_CHECK_ORIGINAL:
            return None, ORIGINAL_SEAL_ERROR
        if not box["seal_intact"]:
            return None, "原封条已破损，不能办理原盒交接"
        if not request.get("slip_approved", True):
            return None, f"{request['slip_type']}未获批准，不能办理交接"

        if box["state"] != BOX_IN_CUSTODY:
            request["status"] = REQUEST_PENDING
            request["blocked_by"] = box["holder"]
            request["blocked_at"] = _now()
            request["note"] = f"未办联：首盒原物仅一份，现由{box['holder']}持有"
            return (
                self._view(sheet),
                f"首盒原物仅一份，现由{box['holder']}持有；"
                f"{request['slip_no']} 转为未办联，待交回或解除封存后接续",
            )

        start_at = _now()
        from_holder = box["holder"]
        if request["kind"] == KIND_ON_SITE:
            to_holder = request["applicant"]
            box["state"] = BOX_ON_SITE
            event_name = "原盒借出现场比对"
        else:
            to_holder = CABINET_HOLDER
            box["state"] = BOX_SEALED
            event_name = "原盒封存交箱柜会签"

        box["holder"] = to_holder
        box["seal_check_mode"] = SEAL_CHECK_ORIGINAL
        box["seal_checked_at"] = start_at
        event = {
            "event": event_name,
            "原盒编号": box["box_no"],
            "采集号": box["collection_no"],
            "from": from_holder,
            "to": to_holder,
            "seal_check": SEAL_CHECK_ORIGINAL,
            "seal_no": box["seal_no"],
            "operator": operator,
            "signed_by": signed_by or request["applicant"],
            "slip_no": request["slip_no"],
            "sheet_no": sheet["sheet_no"],
            "at": start_at,
        }
        box["custody_history"].append(event)
        box["last_event"] = event
        request["status"] = REQUEST_ACTIVE
        request["started_at"] = start_at
        request["signed_by"] = event["signed_by"]
        request["handover_event"] = event

        for group in self._groups_for_box(sheet, box["box_no"]):
            for observation_id in group["observation_ids"]:
                observation = store.find("observation", observation_id)
                if observation is not None:
                    self._write_custody_detail(observation, sheet, event)
        sheet["updated_at"] = start_at
        return (
            self._view(sheet),
            f"{event_name}已办理，原盒现由{to_holder}持有，已查验原封条 {box['seal_no']}",
        )

    def complete_handover(
        self,
        request_id: int,
        *,
        action: str,
        seal_check: str,
        receiver: str | None = None,
        signed_by: str | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        """现场交回原盒或会签结束解除封存，原盒回到样本员处。"""
        request = self._requests.get(request_id)
        if request is None:
            return None, f"用样申请 {request_id} 不存在"
        sheet = self._sheets.get(int(request["sheet_id"]))
        if sheet is None:
            return None, "合并审核单不存在"
        box = self._boxes.get(str(request["box_no"]))
        if box is None:
            return None, "原盒不存在"
        if request["status"] == REQUEST_DONE:
            return self._view(sheet), f"申请 {request['slip_no']} 已办结，未重复办理"
        if request["status"] != REQUEST_ACTIVE:
            return None, f"申请 {request['slip_no']} 尚未借出或封存，不能办理交回"
        if seal_check != SEAL_CHECK_ORIGINAL:
            return None, ORIGINAL_SEAL_ERROR

        expected_action = (
            "现场交回" if request["kind"] == KIND_ON_SITE else "会签结束解除封存"
        )
        if action not in (expected_action, "交回", "解除封存", "会签完成"):
            return None, f"{request['kind']}须办理「{expected_action}」"
        normalized = expected_action

        done_at = _now()
        from_holder = box["holder"]
        return_holder = receiver or SAMPLE_CLERK
        signed = signed_by or from_holder
        event = {
            "event": normalized,
            "原盒编号": box["box_no"],
            "采集号": box["collection_no"],
            "from": from_holder,
            "to": return_holder,
            "seal_check": SEAL_CHECK_ORIGINAL,
            "seal_no": box["seal_no"],
            "operator": receiver or SAMPLE_CLERK,
            "signed_by": signed,
            "slip_no": request["slip_no"],
            "sheet_no": sheet["sheet_no"],
            "at": done_at,
        }
        box["custody_history"].append(event)
        box["last_event"] = event
        box["holder"] = return_holder
        box["state"] = BOX_IN_CUSTODY
        box["seal_check_mode"] = SEAL_CHECK_ORIGINAL
        box["seal_checked_at"] = done_at
        request["status"] = REQUEST_DONE
        request["completed_at"] = done_at
        request["result"] = normalized
        request["return_receipt"] = {
            "signed_by": signed,
            "receiver": return_holder,
            "at": done_at,
            "seal_check": SEAL_CHECK_ORIGINAL,
        }

        for group in self._groups_for_box(sheet, box["box_no"]):
            for observation_id in group["observation_ids"]:
                observation = store.find("observation", observation_id)
                if observation is not None:
                    self._write_custody_detail(observation, sheet, event)

        pending = self._pending_requests(sheet, box_no=box["box_no"])
        sheet["updated_at"] = done_at
        message = (
            f"{normalized}：原盒 {box['box_no']} 已由{return_holder}签收，"
            f"签收记录 {signed}，可凭该记录安排下一次交接"
        )
        if pending:
            message += f"；未办联 {len(pending)} 项待接续"
        return self._view(sheet), message

    def reopen_sheet(self, sheet_id: int) -> tuple[dict[str, Any] | None, str]:
        """重新打开合并审核单，查看首盒实际保管人和未办联。"""
        sheet = self._sheets.get(sheet_id)
        if sheet is None:
            return None, "合并审核单不存在"
        sheet["reopened_at"] = _now()
        sheet["open"] = True
        sheet["updated_at"] = sheet["reopened_at"]
        view = self._view(sheet)
        holders = "；".join(
            f"{box['box_no']} 现由{box['holder']}持有（{box['state']}）"
            for box in view["boxes"]
        )
        slips = "、".join(
            f"{item['slip_no']}（{item['kind']}，{item['status']}）"
            for item in view["uncompleted_requests"]
        )
        return (
            view,
            f"已重新打开合并审核单 {sheet['sheet_no']}。保管情况：{holders}。"
            f"未办联：{slips or '无'}",
        )

    def resubmit_requests(self, sheet_id: int) -> tuple[dict[str, Any] | None, str]:
        """重送原合并单上的用样申请，不新建重复申请。

        原盒被一方持有时，其余申请保持未办联；原盒交回或解除封存后，
        未办联的申请随重送转为已受理，等待审核员凭签收记录安排。
        """
        sheet = self._sheets.get(sheet_id)
        if sheet is None:
            return None, "合并审核单不存在"
        requests = [
            self._requests[request_id]
            for request_id in sheet["request_ids"]
            if request_id in self._requests
            and self._requests[request_id]["status"] != REQUEST_DONE
        ]
        if not requests:
            return self._view(sheet), "没有需要重送的申请"

        report: list[str] = []
        for request in sorted(requests, key=lambda item: item["id"]):
            box = self._boxes.get(str(request["box_no"]))
            if request["status"] == REQUEST_ACTIVE:
                report.append(f"{request['slip_no']} 仍在执行，待交回")
                continue
            if box is None or box["state"] != BOX_IN_CUSTODY:
                request["status"] = REQUEST_PENDING
                request["note"] = (
                    f"未办联：原盒由{box['holder'] if box else '未知人员'}持有，暂不能受理"
                )
                report.append(f"{request['slip_no']} 仍为未办联")
                continue
            if not request.get("slip_approved", True):
                request["status"] = REQUEST_PENDING
                request["note"] = f"未办联：{request['slip_type']}未获批准"
                report.append(f"{request['slip_no']} 仍为未办联（{request['slip_type']}未获批）")
                continue
            request["status"] = REQUEST_ACCEPTED
            request["resubmitted_at"] = _now()
            request["note"] = "重送后已受理，待凭签收记录安排交接"
            report.append(f"{request['slip_no']} 已重送受理")
        sheet["updated_at"] = _now()
        return self._view(sheet), "重送结果：" + "；".join(report)

    def schedule_next(
        self,
        sheet_id: int,
        *,
        signed_by: str | None = None,
        reviewer: str | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        """审核员凭实际持盒人的签收记录安排下一次交接。

        优先安排未办联申请，其次安排已受理但尚未开始执行的申请。
        """
        sheet = self._sheets.get(sheet_id)
        if sheet is None:
            return None, "合并审核单不存在"
        queue = [
            self._requests[request_id]
            for request_id in sheet["request_ids"]
            if request_id in self._requests
            and self._requests[request_id]["status"] in (REQUEST_PENDING, REQUEST_ACCEPTED)
            and self._requests[request_id].get("started_at") is None
            and self._requests[request_id].get("scheduled_at") is None
        ]
        queue.sort(key=lambda item: (item["status"] != REQUEST_PENDING, item["id"]))
        if not queue:
            return self._view(sheet), "当前没有待安排的申请"
        request = queue[0]
        box = self._boxes.get(str(request["box_no"]))
        if box is None:
            return None, "原盒不存在"
        if box["state"] != BOX_IN_CUSTODY:
            return (
                self._view(sheet),
                f"原盒仍由{box['holder']}持有，须先交回或解除封存",
            )
        receipt = self._last_receipt(box)
        if receipt is None:
            return None, "缺少实际持盒人的签收记录，不能安排下一次交接"
        actual_holder = receipt.get("signed_by")
        if signed_by and signed_by != actual_holder:
            return (
                self._view(sheet),
                f"签收记录中的实际持盒人是{actual_holder}，与提交的{signed_by}不一致，未安排接续",
            )
        request["status"] = REQUEST_ACCEPTED
        request["scheduled_at"] = _now()
        request["scheduled_by"] = reviewer or sheet.get("created_by") or "审核员"
        request["receipt_holder"] = actual_holder
        request["note"] = f"凭{actual_holder}的签收记录接续"
        sheet["updated_at"] = request["scheduled_at"]
        return (
            self._view(sheet),
            f"已凭{actual_holder}的签收记录安排 {request['slip_no']} 接续",
        )

    # --- 内部：视图与统计 ---------------------------------------------------

    def _view(self, sheet: dict[str, Any]) -> dict[str, Any]:
        data = copy.deepcopy(sheet)
        requests = [
            copy.deepcopy(self._requests[request_id])
            for request_id in sheet["request_ids"]
            if request_id in self._requests
        ]
        data["custody_requests"] = sorted(requests, key=lambda item: item["id"])
        data["uncompleted_requests"] = [
            item
            for item in data["custody_requests"]
            if item["status"] in (REQUEST_PENDING, REQUEST_ACCEPTED, REQUEST_ACTIVE)
        ]
        data["pending_requests"] = [
            item
            for item in data["custody_requests"]
            if item["status"] == REQUEST_PENDING
        ]
        box_nos = {group.get("evidence_box_no") for group in sheet["groups"]}
        box_nos |= {item["box_no"] for item in requests}
        data["boxes"] = [
            self._box_view(self._boxes[box_no])
            for box_no in sorted(box_no for box_no in box_nos if box_no in self._boxes)
        ]
        data["summary"] = self._summary(sheet)
        data["sheet_count_for_batch"] = self._batch_count(sheet.get("batch_key"))
        data["duplicate_submissions"] = self._duplicate_submissions.get(
            str(sheet.get("batch_key")), 0
        )
        return data

    def _box_view(self, box: dict[str, Any]) -> dict[str, Any]:
        data = copy.deepcopy(box)
        data["available"] = box["state"] == BOX_IN_CUSTODY
        data["queued_request_ids"] = [
            request["id"]
            for request in sorted(self._requests.values(), key=lambda item: item["id"])
            if request["box_no"] == box["box_no"]
            and request["status"] in (REQUEST_PENDING, REQUEST_ACCEPTED)
        ]
        return data

    def _summary(self, sheet: dict[str, Any]) -> dict[str, Any]:
        groups = sheet["groups"]
        first = next(
            (group for group in groups if not group.get("independent")),
            groups[0] if groups else None,
        )
        independent = [group for group in groups if group.get("independent")]
        return {
            "sheet_no": sheet["sheet_no"],
            "batch_key": sheet["batch_key"],
            "sheet_count_for_batch": self._batch_count(sheet.get("batch_key")),
            "duplicate_submissions": self._duplicate_submissions.get(
                str(sheet.get("batch_key")), 0
            ),
            "first_sighting": self._group_summary(first) if first else None,
            "independent_sightings": [self._group_summary(item) for item in independent],
            "adopted_sample_ids": list(sheet["adopted_sample_ids"]),
            "boxes": [
                {
                    "box_no": box["box_no"],
                    "collection_no": box["collection_no"],
                    "sample_no": box["sample_no"],
                    "verified": box["verified"],
                    "holder": box["holder"],
                    "state": box["state"],
                    "seal_intact": box["seal_intact"],
                    "seal_no": box["seal_no"],
                }
                for box in sorted(self._boxes.values(), key=lambda item: item["box_no"])
                if self._sheet_uses_box(sheet, box["box_no"])
            ],
        }

    def _group_summary(self, group: dict[str, Any]) -> dict[str, Any]:
        return {
            "sighting_key": group["sighting_key"],
            "observation_ids": list(group["observation_ids"]),
            "count": group["count"],
            "report_count": group["report_count"],
            "raw_sum": group["raw_sum"],
            "status": group["status"],
            "adopted_at": group.get("adopted_at"),
            "adopted_by": group.get("adopted_by"),
            "collection_no": group.get("evidence_collection_no"),
            "box_no": group.get("evidence_box_no"),
            "evidence_eligible": group.get("evidence_eligible"),
        }

    def _batch_count(self, batch_key: str | None) -> int:
        if not batch_key:
            return 0
        return sum(1 for item in self._sheets.values() if item.get("batch_key") == batch_key)

    def _sheet_uses_box(self, sheet: dict[str, Any], box_no: str) -> bool:
        if any(group.get("evidence_box_no") == box_no for group in sheet["groups"]):
            return True
        return any(
            self._requests.get(request_id, {}).get("box_no") == box_no
            for request_id in sheet["request_ids"]
        )

    def _groups_for_box(self, sheet: dict[str, Any], box_no: str) -> list[dict[str, Any]]:
        return [
            group for group in sheet["groups"] if group.get("evidence_box_no") == box_no
        ]

    def _pending_requests(
        self, sheet: dict[str, Any], *, box_no: str | None = None
    ) -> list[dict[str, Any]]:
        pending = [
            self._requests[request_id]
            for request_id in sheet["request_ids"]
            if request_id in self._requests
            and self._requests[request_id]["status"] == REQUEST_PENDING
        ]
        if box_no:
            pending = [item for item in pending if item["box_no"] == box_no]
        return sorted(pending, key=lambda item: item["id"])

    def _last_receipt(self, box: dict[str, Any]) -> dict[str, Any] | None:
        for event in reversed(box["custody_history"]):
            if event.get("signed_by"):
                return event
        return None

    def _select_group(
        self, sheet: dict[str, Any], sighting_key: str | None
    ) -> dict[str, Any] | None:
        if sighting_key:
            return next(
                (
                    group
                    for group in sheet["groups"]
                    if group["sighting_key"] == sighting_key
                ),
                None,
            )
        # 不带目击标识时默认提交首次目击的采用；即使已采用也返回同一组，
        # 让重复提交保持幂等，不会误跳到需要单独核实的迟到目击。
        merged = [group for group in sheet["groups"] if not group.get("independent")]
        if merged:
            return next(
                (group for group in merged if group["status"] != GROUP_ADOPTED),
                merged[0],
            )
        return next(
            (group for group in sheet["groups"] if group["status"] != GROUP_ADOPTED),
            sheet["groups"][0] if sheet["groups"] else None,
        )

    def _refresh_sheet_status(self, sheet: dict[str, Any]) -> None:
        adopted = [group for group in sheet["groups"] if group["status"] == GROUP_ADOPTED]
        if not adopted:
            sheet["status"] = SHEET_PENDING
        elif len(adopted) == len(sheet["groups"]):
            sheet["status"] = SHEET_ADOPTED
        else:
            sheet["status"] = SHEET_PARTIAL

    def _write_custody_detail(
        self,
        observation: dict[str, Any],
        sheet: dict[str, Any],
        event: dict[str, Any],
    ) -> None:
        detail = observation.setdefault("审核详情", {})
        detail.setdefault("合并审核单", sheet["sheet_no"])
        detail.setdefault("目击标识", sheet.get("batch_key"))
        detail["当前持盒人"] = event["to"]
        detail["原盒当前状态"] = event["event"]
        detail["最近签收人"] = event.get("signed_by")
        history = detail.setdefault("原盒交割", [])
        if not any(
            item.get("slip_no") == event.get("slip_no")
            and item.get("event") == event.get("event")
            and item.get("at") == event.get("at")
            for item in history
        ):
            history.append(copy.deepcopy(event))

    # --- 内部：报告收集与分组 -----------------------------------------------

    def _collect_reports(
        self,
        *,
        batch_key: str | None = None,
        observation_ids: list[int] | None = None,
    ) -> list[dict[str, Any]]:
        rows = [row for row in store.rows("observation") if row.get("joint_patrol")]
        if observation_ids:
            wanted = {int(item) for item in observation_ids}
            rows = [row for row in rows if int(row.get("id", 0)) in wanted]
        if batch_key:
            rows = [row for row in rows if row.get("joint_batch") == batch_key]
        return sorted(rows, key=_report_time)

    def _insert_sheet(
        self,
        *,
        batch_key: str,
        reports: list[dict[str, Any]],
        title: str,
        created_by: str,
        created_at: str | None = None,
    ) -> dict[str, Any]:
        sheet_id = next(self._sheet_seq)
        created_at = created_at or _now()
        groups = self._build_groups(reports)
        sheet = {
            "id": sheet_id,
            "sheet_no": f"MR-2026-1201-{sheet_id:03d}",
            "batch_key": batch_key,
            "title": title,
            "route_id": 1,
            "route_name": "云顶山脊巡护线A段",
            "cover_area": "云顶山北坡核心区",
            "status": SHEET_PENDING,
            "open": True,
            "created_by": created_by,
            "created_at": created_at,
            "updated_at": created_at,
            "reopened_at": None,
            "groups": groups,
            "request_ids": [],
            "adopted_sample_ids": [],
            "adoption_events": [],
            "box_verifications": [],
            "note": "合并审核单：两队报告同一次目击只计一次，原盒交接以实际签收为准",
        }
        self._sheets[sheet_id] = sheet
        self._batch_index[batch_key] = sheet_id
        return sheet

    def _build_groups(self, reports: list[dict[str, Any]]) -> list[dict[str, Any]]:
        grouped: "OrderedDict[str, list[dict[str, Any]]]" = OrderedDict()
        for observation in reports:
            key = observation.get("sighting_key") or f"OBS-{observation.get('id')}"
            grouped.setdefault(str(key), []).append(observation)
        return [
            self._make_group(key, members, index)
            for index, (key, members) in enumerate(grouped.items(), start=1)
        ]

    def _make_group(
        self,
        sighting_key: str,
        reports: list[dict[str, Any]],
        seq: int,
    ) -> dict[str, Any]:
        observation_ids = [int(row["id"]) for row in reports]
        counts = [int(row.get("观测数量") or 0) for row in reports]
        times = [_report_time(row) for row in reports]
        teams = sorted(
            {
                str(row.get("patrol_team") or "未标注队伍")
                for row in reports
            }
        )
        sample, box = self._pick_evidence(observation_ids)
        signed = bool(sample and sample.get("签收状态") == "已签收")
        eligible = bool(
            signed
            and sample
            and sample.get("collection_no")
            and box
            and box["verified"]
            and box["seal_intact"]
        )
        independent = seq > 1
        return {
            "sighting_key": sighting_key,
            "seq": seq,
            "observation_ids": observation_ids,
            "original_observation_ids": list(observation_ids),
            "report_count": len(observation_ids),
            "teams": teams,
            "report_kinds": [str(row.get("report_kind") or "报告") for row in reports],
            "time_window": f"{times[0]}–{times[-1]}" if times else "",
            "count": max(counts) if counts else 0,
            "original_count": max(counts) if counts else 0,
            "raw_sum": sum(counts),
            "count_rule": "同一次目击只计一次，不按报告份数累加",
            "independent": independent,
            "status": GROUP_AWAITING if independent else GROUP_PENDING,
            "adopted_at": None,
            "adopted_by": None,
            "adoption_record": None,
            "late_reports": [],
            "evidence_sample_id": int(sample["id"]) if sample else None,
            "evidence_collection_no": sample.get("collection_no") if sample else None,
            "evidence_box_no": box["box_no"] if box else None,
            "evidence_eligible": eligible,
            "evidence_note": (
                "已按采集号签收，可作为采用依据"
                if eligible
                else (
                    "归属待核，不能作为本组合并依据"
                    if sample
                    else "没有对应实物样本"
                )
            ),
        }

    def _pick_evidence(
        self, observation_ids: list[int]
    ) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
        wanted = set(observation_ids)
        samples = [
            sample
            for sample in store.rows("sample")
            if sample.get("linked_observation_id") in wanted
            and sample.get("collection_no")
        ]
        if not samples:
            return None, None
        samples.sort(key=lambda item: (item.get("签收状态") != "已签收", int(item["id"])))
        sample = samples[0]
        box = self._boxes.get(str(sample.get("evidence_box_no")))
        return sample, box

    def _refresh_evidence(self, sheet: dict[str, Any]) -> None:
        for group in sheet["groups"]:
            sample, box = self._pick_evidence(group["observation_ids"])
            if sample is None:
                continue
            group["evidence_sample_id"] = int(sample["id"])
            group["evidence_collection_no"] = sample.get("collection_no")
            group["evidence_box_no"] = box["box_no"] if box else None
            signed = sample.get("签收状态") == "已签收"
            group["evidence_eligible"] = bool(
                signed
                and sample.get("collection_no")
                and box
                and box["verified"]
                and box["seal_intact"]
            )
            group["evidence_note"] = (
                "已按采集号签收，可作为采用依据"
                if group["evidence_eligible"]
                else "归属待核，不能作为本组合并依据"
            )


joint_review = JointReviewService()


def reset_joint_review() -> None:
    """还原联合巡查场景，供测试或演示重放。"""
    joint_review.reset()
