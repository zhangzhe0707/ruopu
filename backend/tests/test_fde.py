"""FDE 实施域验收：阶段门禁、回退留痕、令牌范围、事件幂等与证据校验。"""

from __future__ import annotations

import hashlib
from contextlib import contextmanager

from fastapi.testclient import TestClient

from app.core.config import reload_settings
from tests.conftest import auth_headers, register_tenant

OPERATOR_EMAIL = "ops@ruopu.internal"
OPERATOR_PASSWORD = "OpsPassw0rd!2026"


@contextmanager
def operator_client(monkeypatch):
    monkeypatch.setenv("PLATFORM_OPERATOR_EMAIL", OPERATOR_EMAIL)
    monkeypatch.setenv("PLATFORM_OPERATOR_PASSWORD", OPERATOR_PASSWORD)
    reload_settings()

    from app.main import create_app

    with TestClient(create_app()) as test_client:
        yield test_client


def operator_headers(client: TestClient) -> dict:
    login = client.post(
        "/api/auth/login", json={"email": OPERATOR_EMAIL, "password": OPERATOR_PASSWORD}
    )
    assert login.status_code == 200, login.text
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


def create_project(client: TestClient, headers: dict, code: str = "acme-portal") -> str:
    response = client.post(
        "/api/fde/projects",
        headers=headers,
        json={"code": code, "customer_name": "Acme 制造", "target_host": "10.0.0.11"},
    )
    assert response.status_code == 200, response.text
    return response.json()["project"]["id"]


def complete_stage(client: TestClient, headers: dict, project_id: str, stage: str) -> None:
    detail = client.get(f"/api/fde/projects/{project_id}", headers=headers)
    assert detail.status_code == 200, detail.text
    items = [
        row
        for row in detail.json()["checklist"]
        if row["stage"] == stage and row["required"] and row["status"] != "done"
    ]
    for item in items:
        response = client.post(
            f"/api/fde/projects/{project_id}/checklist/{item['key']}",
            headers=headers,
            json={"status": "done", "evidence_ref": f"evidence/{item['key']}.json"},
        )
        assert response.status_code == 200, response.text


def issue_token(client: TestClient, headers: dict, project_id: str) -> str:
    response = client.post(
        f"/api/fde/projects/{project_id}/tokens",
        headers=headers,
        json={"name": "现场实施", "expires_in_days": 7},
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["plaintext"].startswith("fde_")
    return payload["plaintext"]


def create_run(client: TestClient, token: str, kind: str = "install") -> str:
    response = client.post(
        "/api/fde/runs",
        headers={"X-FDE-Token": token},
        json={"kind": kind, "version_to": "v1.0.0"},
    )
    assert response.status_code == 200, response.text
    return response.json()["run"]["id"]


def test_stage_advance_requires_evidence_and_rejects_skipping(client, monkeypatch):
    with operator_client(monkeypatch) as ops:
        headers = operator_headers(ops)
        project_id = create_project(ops, headers)

        # 只改状态不交证据 → 422
        bare = ops.post(
            f"/api/fde/projects/{project_id}/stage/advance",
            headers=headers,
            json={"stage": "configure"},
        )
        assert bare.status_code == 422, bare.text
        assert "证据" in bare.json()["error"]["message"]

        # 跳段 → 409
        skipping = ops.post(
            f"/api/fde/projects/{project_id}/stage/advance",
            headers=headers,
            json={"stage": "deploy", "evidence_kind": "preflight", "evidence_ref": "preflight.json"},
        )
        assert skipping.status_code == 409, skipping.text
        assert "不可跳跃" in skipping.json()["error"]["message"]

        # 检查项未完成 → 409（出口条件）
        blocked = ops.post(
            f"/api/fde/projects/{project_id}/stage/advance",
            headers=headers,
            json={"stage": "configure", "evidence_kind": "preflight", "evidence_ref": "preflight.json"},
        )
        assert blocked.status_code == 409, blocked.text
        assert "必检项" in blocked.json()["error"]["message"]

        complete_stage(ops, headers, project_id, "assess")
        advanced = ops.post(
            f"/api/fde/projects/{project_id}/stage/advance",
            headers=headers,
            json={
                "stage": "configure",
                "evidence_kind": "preflight",
                "evidence_ref": "preflight.json",
                "evidence_sha256": "a" * 64,
                "summary": "体检 12 项全过",
            },
        )
        assert advanced.status_code == 200, advanced.text
        assert advanced.json()["project"]["stage"] == "configure"
        assert advanced.json()["evidence"]["sha256"] == "a" * 64

        # 原地重复推进 → 409（只能向前）
        again = ops.post(
            f"/api/fde/projects/{project_id}/stage/advance",
            headers=headers,
            json={"stage": "configure", "evidence_kind": "preflight", "evidence_ref": "x.json"},
        )
        assert again.status_code == 409, again.text


def test_stage_rollback_requires_reason_and_leaves_trace(client, monkeypatch):
    with operator_client(monkeypatch) as ops:
        headers = operator_headers(ops)
        project_id = create_project(ops, headers, code="rollback-demo")
        complete_stage(ops, headers, project_id, "assess")
        moved = ops.post(
            f"/api/fde/projects/{project_id}/stage/advance",
            headers=headers,
            json={"stage": "configure", "evidence_kind": "preflight", "evidence_ref": "preflight.json"},
        )
        assert moved.status_code == 200, moved.text

        no_reason = ops.post(
            f"/api/fde/projects/{project_id}/stage/rollback",
            headers=headers,
            json={"stage": "assess"},
        )
        assert no_reason.status_code == 422, no_reason.text
        assert "原因" in no_reason.json()["error"]["message"]

        rolled = ops.post(
            f"/api/fde/projects/{project_id}/stage/rollback",
            headers=headers,
            json={"stage": "assess", "reason": "客户改了网段，需要重新体检"},
        )
        assert rolled.status_code == 200, rolled.text
        assert rolled.json()["project"]["stage"] == "assess"

        detail = ops.get(f"/api/fde/projects/{project_id}", headers=headers).json()
        configure = next(row for row in detail["stages"] if row["stage"] == "configure")
        # 被回退的那一段保留 rolled_back 状态，原因写在它的 note 上
        assert configure["status"] == "rolled_back"
        assert "客户改了网段" in configure["note"]


def test_token_is_project_scoped_and_revocable(client, monkeypatch):
    with operator_client(monkeypatch) as ops:
        headers = operator_headers(ops)
        project_a = create_project(ops, headers, code="tenant-a")
        project_b = create_project(ops, headers, code="tenant-b")
        token_a = issue_token(ops, headers, project_a)
        token_b = issue_token(ops, headers, project_b)

        run_b = create_run(ops, token_b)
        foreign = ops.post(
            f"/api/fde/runs/{run_b}/events",
            headers={"X-FDE-Token": token_a},
            json={"events": [{"event_id": "e-1", "stage": "preflight", "status": "started"}]},
        )
        assert foreign.status_code == 403, foreign.text

        # 吊销后立即失效
        token_row = ops.get(f"/api/fde/projects/{project_a}", headers=headers).json()["tokens"][0]
        revoked = ops.post(
            f"/api/fde/projects/{project_a}/tokens/{token_row['id']}/revoke",
            headers=headers,
            json={"reason": "现场实施结束"},
        )
        assert revoked.status_code == 200, revoked.text
        denied = ops.post(
            "/api/fde/runs",
            headers={"X-FDE-Token": token_a},
            json={"kind": "install"},
        )
        assert denied.status_code == 401, denied.text
        assert "吊销" in denied.json()["error"]["message"]


def test_run_events_are_idempotent(client, monkeypatch):
    with operator_client(monkeypatch) as ops:
        headers = operator_headers(ops)
        project_id = create_project(ops, headers, code="idempotent-demo")
        token = issue_token(ops, headers, project_id)
        run_id = create_run(ops, token)
        batch = {
            "events": [
                {"event_id": "evt-1", "stage": "preflight", "status": "started", "occurred_at_ms": 1000},
                {
                    "event_id": "evt-2",
                    "stage": "preflight",
                    "status": "succeeded",
                    "duration_ms": 1200,
                    "log_digest": "sha256:abc",
                    "occurred_at_ms": 2200,
                },
            ]
        }
        first = ops.post(f"/api/fde/runs/{run_id}/events", headers={"X-FDE-Token": token}, json=batch)
        assert first.status_code == 200, first.text
        assert first.json()["accepted"] == 2

        second = ops.post(f"/api/fde/runs/{run_id}/events", headers={"X-FDE-Token": token}, json=batch)
        assert second.status_code == 200, second.text
        assert second.json()["accepted"] == 0
        assert sorted(second.json()["duplicates"]) == ["evt-1", "evt-2"]

        detail = ops.get(f"/api/fde/runs/{run_id}", headers=headers)
        assert detail.status_code == 200, detail.text
        assert len(detail.json()["events"]) == 2
        assert detail.json()["run"]["current_stage"] == "preflight"


def test_evidence_digest_mismatch_is_rejected(client, monkeypatch):
    with operator_client(monkeypatch) as ops:
        headers = operator_headers(ops)
        project_id = create_project(ops, headers, code="evidence-demo")
        content = '{"checks": 12, "failed": 0}'

        bad = ops.post(
            f"/api/fde/projects/{project_id}/evidence",
            headers=headers,
            json={
                "kind": "preflight",
                "filename": "preflight.json",
                "sha256": "0" * 64,
                "content_text": content,
            },
        )
        assert bad.status_code == 422, bad.text
        assert bad.json()["error"]["code"] == "evidence_digest_mismatch"

        digest = hashlib.sha256(content.encode("utf-8")).hexdigest()
        good = ops.post(
            f"/api/fde/projects/{project_id}/evidence",
            headers=headers,
            json={
                "kind": "preflight",
                "filename": "preflight.json",
                "sha256": digest,
                "content_text": content,
                "summary": "体检 12 项全过",
            },
        )
        assert good.status_code == 200, good.text
        assert good.json()["accepted"] is True
        assert good.json()["evidence"]["sha256"] == digest

        detail = ops.get(f"/api/fde/projects/{project_id}", headers=headers).json()
        assert len(detail["evidence"]) == 1


def test_ordinary_tenant_owner_denied_on_fde_routes(client, monkeypatch):
    owner = register_tenant(client, email="owner@denied-fde.test", tenant_name="DeniedFde")
    with operator_client(monkeypatch) as ops:
        listing = ops.get("/api/fde/projects", headers=auth_headers(owner))
        create = ops.post(
            "/api/fde/projects",
            headers=auth_headers(owner),
            json={"code": "hijack", "customer_name": "不应创建"},
        )
        for response in (listing, create):
            assert response.status_code == 403, response.text
            assert response.json()["error"]["code"] == "forbidden"


def test_eval_run_is_accepted_evidence_and_gate_item_exists(client, monkeypatch):
    """评测结果要能当证据推进阶段，且台账里能看到 eval 门禁项。

    这一条守的是「验收口径」：没有它，CLI 的 eval 门禁跑出来的结果
    只能躺在报告里，进不了阶段推进的证据链。
    """
    with operator_client(monkeypatch) as ops:
        headers = operator_headers(ops)
        project_id = create_project(ops, headers, code="acme-eval-gate")

        detail = ops.get(f"/api/fde/projects/{project_id}", headers=headers).json()
        keys = {(row["stage"], row["key"]) for row in detail["checklist"]}
        assert ("accept", "eval_gate") in keys
        assert ("assess", "requirement_confirmed") in keys
        assert ("assess", "change_log") in keys

        complete_stage(ops, headers, project_id, "assess")
        advanced = ops.post(
            f"/api/fde/projects/{project_id}/stage/advance",
            headers=headers,
            json={
                "stage": "configure",
                "evidence_kind": "eval_run",
                "evidence_ref": "tmp/evidence/eval-20261129/eval.json",
            },
        )
        assert advanced.status_code == 200, advanced.text
        assert advanced.json()["project"]["stage"] == "configure"
