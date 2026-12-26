"""行级安全的运行态验收（仅 PostgreSQL 且 RLS_ENABLED=1）。

SQLite 下整文件跳过：那里没有 RLS，应用层租户过滤是唯一防线，谈不上验证。

这些用例存在的理由：策略「建好了」不等于「生效了」。以下三种失效都只有真库能揭穿：
  - 用超级用户连接：会绕过全部策略，连 FORCE 也拦不住，且不报任何错；
  - 只写 USING 不写 WITH CHECK：读不到别人的行，却能插入别人的 tenant_id；
  - 会话级 GUC 残留：连接池把上一个租户的身份带给下一个请求。
"""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.core import db
from app.core.config import get_settings
from app.core.security import new_id
from app.core.tenant_context import TenantContext, bound, system_scope
from app.models.tenant import User
from tests.conftest import auth_headers, register_tenant


def _require_rls() -> None:
    settings = get_settings()
    if settings.is_sqlite:
        pytest.skip("SQLite 没有行级安全")
    if not settings.rls_enabled:
        pytest.skip("RLS_ENABLED 未开启")


def _two_tenants(client) -> tuple[dict, dict]:
    first = register_tenant(client, email="a@rls.test", tenant_name="RLS 甲")
    second = register_tenant(client, email="b@rls.test", tenant_name="RLS 乙")
    return first, second


def test_unbound_session_sees_nothing(client):
    """没有租户、也没有显式旁路时必须读不到任何租户数据（失败要闭）。"""

    _require_rls()
    register_tenant(client, email="closed@rls.test", tenant_name="闭环租户")

    with db.session_scope() as session:
        assert int(session.scalar(text("select count(*) from users")) or 0) == 0
        assert int(session.scalar(text("select count(*) from tenants")) or 0) == 0

    # 同一连接池里的下一条连接也一样：GUC 是事务级的，不会残留上一个租户
    with db.session_scope() as session:
        assert int(session.scalar(text("select count(*) from users")) or 0) == 0

    # 显式声明的跨租户作用域才看得到
    with db.session_scope() as session:
        with system_scope(session, "verify"):
            assert int(session.scalar(text("select count(*) from users")) or 0) == 1


def test_tenant_query_without_where_only_sees_own_rows(client):
    """模拟「代码忘了写 WHERE」：即使查询不限租户，也只能看到自己。"""

    _require_rls()
    first, second = _two_tenants(client)
    tenant_a = first["tenant"]["id"]

    with db.session_scope() as session:
        with bound(session, TenantContext(tenant_id=tenant_a, role="owner")):
            user_tenants = session.execute(text("select tenant_id from users")).scalars().all()
            tenant_ids = session.execute(text("select id from tenants")).scalars().all()

    assert user_tenants == [tenant_a]
    assert tenant_ids == [tenant_a]
    assert second["tenant"]["id"] not in tenant_ids


def test_write_with_foreign_tenant_is_rejected(client):
    """WITH CHECK 必须挡住「读到自己的、写进别人的」。"""

    _require_rls()
    first, second = _two_tenants(client)
    tenant_a = first["tenant"]["id"]

    with pytest.raises(DBAPIError):
        with db.session_scope() as session:
            with bound(session, TenantContext(tenant_id=tenant_a, role="owner")):
                session.add(
                    User(
                        id=new_id("usr"),
                        tenant_id=second["tenant"]["id"],
                        email="intruder@rls.test",
                        display_name="越权",
                        password_hash="x",
                        password_salt="y",
                        role="member",
                        status="active",
                    )
                )
                session.flush()

    # 越权写入没有落库
    with db.session_scope() as session:
        with system_scope(session, "verify"):
            assert session.scalar(text("select count(*) from users")) == 2


def test_api_flows_stay_isolated_under_rls(client):
    """业务接口：甲的资料对乙不可见，检索也不跨租户。"""

    _require_rls()
    first, second = _two_tenants(client)

    created = client.post(
        "/api/knowledge/text",
        headers=auth_headers(first),
        json={"title": "付款办法", "content": "标准付款账期为发票签收后 45 个自然日。"},
    )
    assert created.status_code == 200, created.text

    mine = client.get("/api/knowledge/documents", headers=auth_headers(first))
    assert mine.status_code == 200
    assert [row["title"] for row in mine.json()] == ["付款办法"]

    theirs = client.get("/api/knowledge/documents", headers=auth_headers(second))
    assert theirs.status_code == 200
    assert theirs.json() == []

    search = client.post(
        "/api/knowledge/search",
        headers=auth_headers(second),
        json={"query": "付款账期多少天"},
    )
    assert search.status_code == 200
    assert search.json()["hits"] == []


def test_relogin_and_api_key_still_work(client):
    """身份解析路径本身要能在 RLS 下工作：否则开启即全员无法登录。"""

    _require_rls()
    owner = register_tenant(client, email="login@rls.test", tenant_name="登录租户")

    login = client.post(
        "/api/auth/login",
        json={"email": "login@rls.test", "password": owner["password"]},
    )
    assert login.status_code == 200, login.text

    issued = client.post("/api/auth/api-keys", headers=auth_headers(owner), json={"name": "rls"})
    assert issued.status_code == 200, issued.text
    secret = issued.json()["secret"]
    me = client.get("/api/auth/me", headers={"X-API-Key": secret})
    assert me.status_code == 200, me.text
    assert me.json()["tenant_id"] == owner["tenant"]["id"]


def test_sandbox_retention_purges_across_tenants_under_rls(client):
    """保留期清理是全局任务：未绑租户时也必须真的删到行。

    这条用例对应一个只在 RLS 开启后才出现的静默缺陷：DELETE 不带租户上下文
    时会「成功执行但影响 0 行」，过期记录于是永久留在库里，且不报任何错。
    """

    _require_rls()
    from datetime import datetime, timedelta, timezone

    from app.models.admin_dev import SandboxRun
    from app.services import sandbox as sandbox_service

    owner = register_tenant(client, email="purge@rls.test", tenant_name="清理租户")
    tenant_id = owner["tenant"]["id"]
    stale = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=30)

    with db.session_scope() as session:
        with bound(session, TenantContext(tenant_id=tenant_id, role="owner")):
            session.add(
                SandboxRun(
                    id=new_id("sbx"),
                    tenant_id=tenant_id,
                    language="python",
                    code_excerpt="print(1)",
                    status="executed",
                    executed=True,
                    created_at=stale,
                    updated_at=stale,
                )
            )
            session.flush()

    with db.session_scope() as session:
        purged = sandbox_service.purge_expired(session, days=7)
        session.commit()
    assert purged >= 1


def test_child_tables_have_no_cross_tenant_rows_even_without_where(client):
    """静态基线的 40 处集中在子表：即使代码忘了写 WHERE，RLS 也必须挡住别家租户的行。

    chat_messages 与 chunks 都不带可直接查询的租户上下文，查询只按 session_id /
    document_id 过滤；它们的安全性依赖父对象已按租户校验。这条用例换成「裸查询」
    来验证数据库层兜底：租户甲不加任何条件，也只能读到自己的消息与分块。
    """

    _require_rls()
    first, second = _two_tenants(client)
    tenant_a = first["tenant"]["id"]
    tenant_b = second["tenant"]["id"]

    for account, label in ((first, "甲"), (second, "乙")):
        chat = client.post("/api/chat/sessions", headers=auth_headers(account), json={"title": f"{label}的会话"})
        assert chat.status_code == 200, chat.text
        sent = client.post(
            f"/api/chat/sessions/{chat.json()['id']}/messages",
            headers=auth_headers(account),
            json={"content": f"{label}租户的消息"},
        )
        assert sent.status_code == 200, sent.text
        doc = client.post(
            "/api/knowledge/text",
            headers=auth_headers(account),
            json={"title": f"{label}文档", "content": f"{label}租户的内部制度，不得被其他租户看到。" * 4},
        )
        assert doc.status_code == 200, doc.text

    with db.session_scope() as session:
        with bound(session, TenantContext(tenant_id=tenant_a, role="owner")):
            message_tenants = set(session.execute(text("select tenant_id from chat_messages")).scalars().all())
            chunk_tenants = set(session.execute(text("select tenant_id from chunks")).scalars().all())

    assert message_tenants == {tenant_a}
    assert chunk_tenants == {tenant_a}
    assert tenant_b not in message_tenants | chunk_tenants


def test_cross_tenant_child_resource_endpoints_return_404_under_rls(client):
    """子资源接口：拿到别家的会话 / 文档 ID 也读不到消息、块、版本与生命周期。"""

    _require_rls()
    first, second = _two_tenants(client)

    chat = client.post("/api/chat/sessions", headers=auth_headers(first), json={"title": "甲的会话"})
    assert chat.status_code == 200, chat.text
    chat_id = chat.json()["id"]
    sent = client.post(
        f"/api/chat/sessions/{chat_id}/messages",
        headers=auth_headers(first),
        json={"content": "你好"},
    )
    assert sent.status_code == 200, sent.text

    doc = client.post(
        "/api/knowledge/text",
        headers=auth_headers(first),
        json={"title": "甲文档", "content": "甲租户内部制度，其他租户不可见。"},
    )
    assert doc.status_code == 200, doc.text
    doc_id = doc.json()["id"]

    for path in (
        f"/api/chat/sessions/{chat_id}",
        f"/api/chat/sessions/{chat_id}/events?after_seq=0",
        f"/api/knowledge/documents/{doc_id}",
        f"/api/knowledge/documents/{doc_id}/blocks",
        f"/api/knowledge/documents/{doc_id}/versions",
        f"/api/knowledge/documents/{doc_id}/lifecycle",
    ):
        response = client.get(path, headers=auth_headers(second))
        assert response.status_code == 404, f"{path} 跨租户应 404，实际 {response.status_code}"

    # 同一个 ID 对所属租户仍正常可读：证明上面的 404 来自租户边界，不是资源不存在
    own = client.get(f"/api/chat/sessions/{chat_id}", headers=auth_headers(first))
    assert own.status_code == 200 and len(own.json()["messages"]) == 2
