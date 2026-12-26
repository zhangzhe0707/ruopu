"""共享池分片：按租户哈希固定到某一片。"""

from __future__ import annotations

from app.core.config import get_settings, reload_settings
from app.services import runtime_endpoint
from tests.conftest import auth_headers, register_tenant, tenant_session

SHARDS = "http://127.0.0.1:9001,http://127.0.0.1:9002,http://127.0.0.1:9003"


def test_shard_is_stable_and_hides_address(client, monkeypatch):
    monkeypatch.setenv("RUNTIME_SHARD_URLS", SHARDS)
    reload_settings()
    owner = register_tenant(client, email="shard1@acme.test", tenant_name="分片")
    tenant_id = owner["tenant"]["id"]

    with tenant_session(tenant_id) as session:
        first = runtime_endpoint.resolve_runtime_endpoint(session, tenant_id=tenant_id)
        second = runtime_endpoint.resolve_runtime_endpoint(session, tenant_id=tenant_id)

    assert first.url == second.url, "同一租户必须固定落在同一片"
    assert first.shard_count == 3
    assert 0 <= first.shard < 3
    public = first.public()
    assert "url" not in public, "对外响应不能回显内网地址"
    assert public["shard_count"] == 3


def test_hash_spreads_tenants_across_shards():
    settings = get_settings()
    picked = {
        runtime_endpoint._shard_for(settings, f"ten_{index:03d}")[2] for index in range(40)
    }
    assert len(picked) > 1, f"40 个租户应分布在多片上，实际 {picked}"


def test_dedicated_tenant_ignores_shard(client, monkeypatch):
    monkeypatch.setenv("RUNTIME_SHARD_URLS", SHARDS)
    monkeypatch.setenv(
        "RUNTIME_DEDICATED_URLS", '{"*": "http://127.0.0.1:9099"}'
    )
    reload_settings()
    owner = register_tenant(client, email="shard2@acme.test", tenant_name="独享")
    tenant_id = owner["tenant"]["id"]
    headers = auth_headers(owner)

    patched = client.patch(
        "/api/admin/tenant", headers=headers, json={"is_dedicated": True}
    )
    assert patched.status_code == 200, patched.text

    # 独享地址按租户 id 配置，这里直接用真实键覆盖一遍
    monkeypatch.setenv("RUNTIME_DEDICATED_URLS", f'{{"{tenant_id}": "http://127.0.0.1:9099"}}')
    reload_settings()

    with tenant_session(tenant_id) as session:
        endpoint = runtime_endpoint.resolve_runtime_endpoint(session, tenant_id=tenant_id)
    assert endpoint.source == "dedicated"
    assert endpoint.url == "http://127.0.0.1:9099"
