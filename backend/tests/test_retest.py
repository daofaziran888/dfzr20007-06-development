"""修复复测联合判定测试：植被覆盖率 × 溶解氧，样本修订与签发快照。"""
from __future__ import annotations

import pytest


def setup_project(store, restore_id=2, vegetation_min="70%", oxygen_min="5.0"):
    project = store.find("eco_restore", restore_id)
    project["植被覆盖率下限"] = vegetation_min
    project["溶解氧下限"] = oxygen_min
    return project


def make_check(store, restore_id=2, vegetation="72%"):
    project = store.find("eco_restore", restore_id)
    rows = store.rows("restore_check")
    check_id = max((int(row.get("id", 0)) for row in rows), default=0) + 1
    check = {
        "id": check_id,
        "status": "待确认",
        "pending": True,
        "abnormal": False,
        "验收日期": "2026-11-29",
        "水质复测": "待检测",
        "植被覆盖率": vegetation,
        "生态评分": "0",
        "登记编号": f"REST-{check_id:04d}",
        "负责人": "赵六",
        "生效版本": "v1",
        "备注说明": "测试验收",
        "_eco_restore_id": project["id"],
        "_restore_water": project.get("修复水域", ""),
    }
    rows.append(check)
    return check


def make_sample(store, check, oxygen="5.1", ph="7.1", ammonia="0.3"):
    rows = store.rows("water_quality")
    sample_id = max((int(row.get("id", 0)) for row in rows), default=0) + 1
    sample = {
        "id": sample_id,
        "status": "待确认",
        "pending": True,
        "abnormal": False,
        "采样日期": "2026-11-29",
        "pH值": ph,
        "溶解氧": oxygen,
        "氨氮浓度": ammonia,
        "所属水域": check.get("_restore_water", ""),
        "登记编号": f"WATE-{sample_id:04d}",
        "负责人": "检测员乙",
        "生效版本": "v1",
        "备注说明": "验收复测水样",
        "_revision": 1,
        "_corrections": [],
        "_original_values": {
            "采样日期": "2026-11-29", "pH值": ph, "溶解氧": oxygen,
            "氨氮浓度": ammonia, "所属水域": check.get("_restore_water", ""),
        },
    }
    rows.append(sample)
    check["_water_quality_id"] = sample_id
    sample["_source_restore_check_id"] = check.get("id")
    return sample


class TestJointJudgment:
    def test_vegetation_and_oxygen_both_pass(self, store):
        """植被 72%、溶解氧 5.1 同时达到本项目下限，可以签发。"""
        from app.services import service_for

        setup_project(store)
        check = make_check(store)
        make_sample(store, check, oxygen="5.1")
        judgment = service_for("restore_check").judgment(check)
        assert judgment["综合判定"] == "达标"
        assert all(item["达标"] for item in judgment["单项判定"])
        assert judgment["生态评分"] is not None

    def test_two_required_indicators_have_separate_limits(self, store):
        """两个必测指标分别对照本项目下限，不能合并成一个总分。"""
        from app.services import service_for

        setup_project(store, vegetation_min="80%", oxygen_min="5.0")
        check = make_check(store, vegetation="72%")
        make_sample(store, check, oxygen="6.0")
        judgment = service_for("restore_check").judgment(check)
        items = {item["指标"]: item for item in judgment["单项判定"]}
        assert items["植被覆盖率"]["达标"] is False
        assert items["溶解氧"]["达标"] is True
        assert judgment["综合判定"] == "不达标"

    def test_missing_indicator_leaves_pending_reason(self, store):
        """缺一项时先留下待补原因，而不是直接判定不达标。"""
        from app.services import service_for

        setup_project(store)
        check = make_check(store, vegetation="0%")
        make_sample(store, check, oxygen="5.1")
        judgment = service_for("restore_check").judgment(check)
        assert judgment["综合判定"] == "待补证"
        assert any("植被覆盖率" in reason for reason in judgment["待补原因"])

    def test_missing_sample_reports_oxygen_gap(self, store):
        """没有复测水样时，溶解氧作为缺项列入待补原因。"""
        from app.services import service_for

        setup_project(store)
        check = make_check(store, vegetation="72%")
        judgment = service_for("restore_check").judgment(check)
        assert judgment["综合判定"] == "待补证"
        assert any("溶解氧" in reason for reason in judgment["待补原因"])


class TestSampleCorrection:
    def test_correction_creates_revision_and_keeps_original(self, store):
        """实验室更正溶解氧 5.1→4.8，保留原样本值和补正值。"""
        from app.services import service_for

        setup_project(store)
        check = make_check(store)
        sample = make_sample(store, check, oxygen="5.1")
        service = service_for("water_quality")
        entry, message = service.submit_correction(sample["id"], {"溶解氧": "4.8"})
        assert entry is not None
        assert entry["溶解氧"] == "4.8"
        assert entry["_revision"] == 2
        history = service.revisions(sample["id"])
        assert history["原样本值"]["溶解氧"] == "5.1"
        assert history["补正记录"][-1]["新值"] == "4.8"
        assert history["补正记录"][-1]["接收人"] == "检测员乙"

    def test_corrected_oxygen_fails_signoff(self, store):
        """同一水样被更正为 4.8 后，签发使用 4.8 而不是原 5.1。"""
        from app.services import service_for

        setup_project(store)
        check = make_check(store)
        sample = make_sample(store, check, oxygen="5.1")
        service_for("water_quality").submit_correction(sample["id"], {"溶解氧": "4.8"})
        entry, message = service_for("restore_check").run_action(check["id"], "签发验收")
        assert entry is None
        assert "4.8" in message
        assert "5.0" in message

    def test_signoff_uses_single_revision(self, store):
        """签发报告不能一项来自补正前、一项来自补正后。"""
        from app.services import retest, service_for

        setup_project(store)
        check = make_check(store)
        sample = make_sample(store, check, oxygen="5.1")
        before = retest.capture_sample(sample)
        service_for("water_quality").submit_correction(sample["id"], {"溶解氧": "4.8"})
        judgment = retest.evaluate_retest(
            check, sample_snapshot=before, sample_resolved=True)
        assert judgment["样本修订"] == 1
        assert judgment["实际使用值"]["溶解氧"] == 5.1
        assert judgment["实际使用值"]["植被覆盖率"] == "72%"

    def test_signoff_failure_keeps_reasons_and_receipt_receiver(self, store):
        """签发失败时留下待补/未达标原因，并说明实验室回执由谁接收。"""
        from app.services import service_for

        setup_project(store)
        check = make_check(store)
        sample = make_sample(store, check, oxygen="5.1")
        service_for("water_quality").submit_correction(sample["id"], {"溶解氧": "4.8"})
        service_for("restore_check").run_action(check["id"], "签发验收")
        assert check["未达标原因"] == ["溶解氧4.8未达到本项目下限5.0"]
        receipt = check["_latest_judgment"]["实验室回执"]
        assert receipt["接收角色"] == "检测员"
        assert receipt["接收人"] == "检测员乙"

    def test_missing_evidence_stored_as_todo_reason(self, store):
        """缺证据时先登记待补原因，与不达标原因分开保存。"""
        from app.services import service_for

        setup_project(store)
        check = make_check(store, vegetation="0%")
        make_sample(store, check, oxygen="5.1")
        service_for("restore_check").run_action(check["id"], "签发验收")
        assert check["待补原因"] == ["缺少植被覆盖率复测证据"]
        assert check["未达标原因"] == []


class TestSignedLookback:
    def test_signed_snapshot_keeps_used_value_after_correction(self, store):
        """回查旧签发：原样本值、补正值、当时实际使用值三者分开。"""
        from app.services import service_for

        setup_project(store)
        check = make_check(store)
        sample = make_sample(store, check, oxygen="5.1")
        entry, message = service_for("restore_check").run_action(check["id"], "签发验收")
        assert entry is not None, message
        assert entry["_revision_used"] == 1

        service_for("water_quality").submit_correction(sample["id"], {"溶解氧": "4.8"})
        view = service_for("restore_check").judgment(entry)
        assert view["签发快照"] is True
        assert view["综合判定"] == "达标"
        item = next(i for i in view["单项判定"] if i["指标"] == "溶解氧")
        assert item["原样本值"] == "5.1"
        assert item["补正值"] == "4.8"
        assert item["实际使用值"] == 5.1
        assert view["当前样本修订"] == 2

    def test_signed_entry_exposes_water_quality_summary(self, store):
        """签发后的水质复测摘要直接来自采用的修订。"""
        from app.services import service_for

        setup_project(store)
        check = make_check(store)
        make_sample(store, check, oxygen="5.1")
        entry, _ = service_for("restore_check").run_action(check["id"], "签发验收")
        assert "DO5.1" in entry["水质复测"]
        assert entry["生态评分"]


class TestCompletionRegistration:
    def test_completion_accepted_with_passing_judgment(self, store):
        """单项复测判定达标时，修复项目可以登记完工。"""
        from app.services import service_for

        setup_project(store)
        check = make_check(store)
        make_sample(store, check, oxygen="5.1")
        service_for("restore_check").run_action(check["id"], "签发验收")
        entry, message = service_for("eco_restore").run_action(2, "登记完工")
        assert entry is not None, message
        assert entry["完工状态"] == "已完工"
        assert entry["完工登记"][-1]["生态评分"] is not None

    def test_failed_completion_returns_todo_to_project(self, store):
        """复测需要补做时，把待办发回原修复项目。"""
        from app.services import service_for

        setup_project(store)
        check = make_check(store)
        make_sample(store, check, oxygen="4.8")
        service_for("restore_check").run_action(check["id"], "签发验收")
        entry, message = service_for("eco_restore").run_action(2, "登记完工")
        assert entry is None
        assert "待办已发回修复项目2" in message
        project = store.find("eco_restore", 2)
        assert project["完工状态"] in ("待补复测", "复测未通过")
        assert project["完工待办"][-1]["状态"] == "待处理"

    def test_missing_vegetation_blocks_completion(self, store):
        """缺植被覆盖率证据时完工登记失败，并写回待补原因。"""
        from app.services import service_for

        setup_project(store)
        check = make_check(store, vegetation="0%")
        make_sample(store, check, oxygen="5.1")
        entry, message = service_for("eco_restore").run_action(2, "登记完工")
        assert entry is None
        assert "植被覆盖率" in message


class TestApiRetest:
    def test_check_judgment_endpoint(self, client, store):
        response = client.get("/api/retest/check/1")
        assert response.status_code == 200
        data = response.json()
        assert "单项判定" in data
        assert "生态评分" in data

    def test_submit_correction_endpoint(self, client, store):
        response = client.post(
            "/api/retest/water-quality/1/corrections",
            json={"values": {"溶解氧": "6.6"}, "operator": "检测员甲"},
        )
        assert response.status_code == 200
        data = response.json()
        assert data["ok"] is True
        assert data["entry"]["溶解氧"] == "6.6"
        assert data["history"]["原样本值"]["溶解氧"] == "6.8"

    def test_submit_sample_endpoint(self, client, store):
        response = client.post(
            "/api/retest/check/2/submit-sample",
            json={"values": {"水样记录id": 3}},
        )
        assert response.status_code == 200
        assert response.json()["judgment"]["单项判定"]

    def test_completion_endpoint(self, client, store):
        response = client.get("/api/retest/eco-restore/2/completion")
        assert response.status_code == 200
        data = response.json()
        assert "是否可完工" in data
        assert "实验室回执" in data

    def test_unknown_check_rejected(self, client):
        assert client.get("/api/retest/check/9999").status_code == 404
