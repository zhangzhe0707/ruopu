"""实施台账的部署运行视图：真实引擎 journal 经 CLI 口径上报后，工作台能读回时间线。

这里的六行事件取自 2026-11-27 的一次真实 private 安装
（fde/state/runs/20261127T104253-3793/journal.jsonl），耗时与指纹都是实测值。
断言的是 ops-web「实施」域运行视图真正依赖的字段：当前阶段、状态、退出码与阶段耗时。
"""

from __future__ import annotations

from fastapi.testclient import TestClient

from tests.conftest import register_tenant  # noqa: F401 - 保持与其它 fde 测试一致的导入面
from tests.test_fde import (
    complete_stage,
    create_project,
    operator_client,
    operator_headers,
)

# 真实运行：预检 3.8s → 制品 868.7s → 数据层 5.2s → 应用层 10.1s → 入口 3.8s → 验证 2.7s
REAL_JOURNAL = [
    {"stage": "preflight", "status": "succeeded", "exit_code": 0, "duration_ms": 3768},
    {"stage": "artifacts", "status": "succeeded", "exit_code": 0, "duration_ms": 868698},
    {"stage": "data", "status": "succeeded", "exit_code": 0, "duration_ms": 5208},
    {"stage": "app", "status": "succeeded", "exit_code": 0, "duration_ms": 10090},
    {"stage": "edge", "status": "succeeded", "exit_code": 0, "duration_ms": 3846},
    {"stage": "verify", "status": "succeeded", "exit_code": 0, "duration_ms": 2704},
]
RUN_ID = "20261127T104253-3793"


def _events() -> list[dict]:
    return [
        {
            "event_id": f"{RUN_ID}-{row['stage']}-{row['status']}",
            "stage": row["stage"],
            "status": row["status"],
            "attempt": 1,
            "duration_ms": row["duration_ms"],
            "blocker": "",
            "occurred_at_ms": 1_795_776_000_000 + index * 1000,
        }
        for index, row in enumerate(REAL_JOURNAL)
    ]


def test_real_run_timeline_is_visible_in_project_detail(client, monkeypatch) -> None:
    # client 夹具负责准备临时库与 saas 形态（运营员账号由此存在）；
    # operator_client 再覆盖运营员口令，与其它 fde 用例保持同一套前置。
    with operator_client(monkeypatch) as ops:
        headers = operator_headers(ops)
        project_id = create_project(ops, headers, code="acme-runview")
        complete_stage(ops, headers, project_id, "assess")
        ops.post(
            f"/api/fde/projects/{project_id}/stage/advance",
            headers=headers,
            json={
                "stage": "assess",
                "evidence_kind": "preflight",
                "evidence_ref": "runs/20261127T104253-3793",
                "summary": "体检通过",
            },
        )

        token = ops.post(
            f"/api/fde/projects/{project_id}/tokens",
            headers=headers,
            json={"name": "现场实施", "scopes": "runs:write,evidence:write"},
        )
        assert token.status_code == 200, token.text
        cli_headers = {"X-FDE-Token": token.json()["plaintext"]}

        created = ops.post(
            "/api/fde/runs",
            headers=cli_headers,
            json={"kind": "install", "mode": "private", "summary": "private 安装"},
        )
        assert created.status_code == 200, created.text
        run_id = created.json()["run"]["id"]

        first = ops.post(
            f"/api/fde/runs/{run_id}/events", headers=cli_headers, json={"events": _events()}
        )
        assert first.status_code == 200, first.text
        # 幂等：同样的 event_id 再报一次不应产生重复
        ops.post(f"/api/fde/runs/{run_id}/events", headers=cli_headers, json={"events": _events()})
        finished = ops.post(
            f"/api/fde/runs/{run_id}/finish",
            headers=cli_headers,
            json={"status": "succeeded", "exit_code": 0, "summary": "六段全过"},
        )
        assert finished.status_code == 200, finished.text

        detail = ops.get(f"/api/fde/projects/{project_id}", headers=headers)
        assert detail.status_code == 200, detail.text
        run = detail.json()["runs"][0]
        assert run["id"] == run_id
        assert run["status"] == "succeeded"
        assert run["current_stage"] == "verify"
        assert run["exit_code"] == 0
        # 运行级 duration_ms 是这次运行的墙钟耗时（测试里是毫秒级）；
        # 每个阶段的真实耗时来自事件，工作台的阶段时间线用的正是后者。
        assert run["duration_ms"] is not None

        events = ops.get(f"/api/fde/runs/{run_id}", headers=headers)
        assert events.status_code == 200, events.text
        rows = events.json()["events"]
        assert [row["stage"] for row in rows] == [row["stage"] for row in REAL_JOURNAL]
        assert sum(1 for row in rows if row["stage"] == "artifacts") == 1
        durations = {row["stage"]: row.get("duration_ms") for row in rows}
        assert durations["artifacts"] == 868_698
        assert durations["preflight"] == 3_768
