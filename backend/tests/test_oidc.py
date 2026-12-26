"""真实 OIDC 校验（FR-ADM-004 的生产形态）。

离线的做法：本地生成一对 RSA 密钥，桩掉「取元数据」与「取 JWK」这两个 HTTP 出口，
其余全部走真实代码——签名验证、iss/aud/exp 校验、受众不匹配、篡改检测都由 PyJWT 真正执行。
这样用例不依赖网络，也不会把「解析了但没验签」当成通过。
"""

from __future__ import annotations

import base64
import time

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from app.services import oidc
from tests.conftest import auth_headers, register_tenant

ISSUER = "http://idp.test"
CLIENT_ID = "ruopu"


def _b64(number: int) -> str:
    raw = number.to_bytes((number.bit_length() + 7) // 8, "big")
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


class _SigningKey:
    def __init__(self, key) -> None:
        self.key = key


class _StubJwks:
    def __init__(self, public_key) -> None:
        self._public_key = public_key

    def get_signing_key_from_jwt(self, _token: str) -> _SigningKey:
        return _SigningKey(self._public_key)


@pytest.fixture()
def rsa_idp(monkeypatch):
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    discovery = {
        "issuer": ISSUER,
        "jwks_uri": f"{ISSUER}/keys",
        "id_token_signing_alg_values_supported": ["RS256"],
    }

    def fake_get(url: str) -> dict:
        if url.endswith("/.well-known/openid-configuration"):
            return dict(discovery)
        raise AssertionError(f"unexpected discovery url: {url}")

    monkeypatch.setattr(oidc, "_http_get_json", fake_get)
    monkeypatch.setattr(
        oidc, "_jwks_client", lambda _uri, ttl=oidc.DEFAULT_TTL_SECONDS: _StubJwks(private_key.public_key())
    )
    oidc.reset_cache()
    yield private_key
    oidc.reset_cache()


def _token(private_key, **overrides) -> str:
    now = int(time.time())
    claims = {
        "iss": ISSUER,
        "aud": CLIENT_ID,
        "sub": "sub-1001",
        "email": "sso@acme.test",
        "preferred_username": "sso",
        "iat": now,
        "exp": now + 300,
    }
    claims.update(overrides)
    return jwt.encode(claims, private_key, algorithm="RS256", headers={"kid": "test-key"})


# ---------------------------------------------------------------- 单元级

def test_discover_rejects_issuer_mismatch(monkeypatch):
    monkeypatch.setattr(
        oidc,
        "_http_get_json",
        lambda _url: {"issuer": "http://evil.test", "jwks_uri": "http://evil.test/keys"},
    )
    oidc.reset_cache()
    try:
        with pytest.raises(Exception) as exc:
            oidc.discover(ISSUER)
        assert "不一致" in str(exc.value)
    finally:
        oidc.reset_cache()


def test_verify_accepts_valid_token(rsa_idp):
    claims = oidc.verify_id_token(_token(rsa_idp), issuer=ISSUER, client_id=CLIENT_ID)
    assert claims["sub"] == "sub-1001"
    assert oidc.email_from_claims(claims) == "sso@acme.test"


def test_verify_rejects_wrong_audience(rsa_idp):
    token = _token(rsa_idp, aud="another-client")
    with pytest.raises(Exception) as exc:
        oidc.verify_id_token(token, issuer=ISSUER, client_id=CLIENT_ID)
    assert "受众" in str(exc.value)


def test_verify_rejects_expired_token(rsa_idp):
    now = int(time.time())
    token = _token(rsa_idp, iat=now - 900, exp=now - 600)
    with pytest.raises(Exception) as exc:
        oidc.verify_id_token(token, issuer=ISSUER, client_id=CLIENT_ID, leeway=0)
    assert "过期" in str(exc.value)


def test_verify_rejects_tampered_signature(rsa_idp):
    other_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    token = _token(other_key)  # 用另一把私钥签，公钥对不上
    with pytest.raises(Exception) as exc:
        oidc.verify_id_token(token, issuer=ISSUER, client_id=CLIENT_ID)
    assert "签名" in str(exc.value)


# ---------------------------------------------------------------- 接口级

def _idp(client, headers, **overrides):
    payload = {
        "provider": "dex",
        "issuer": ISSUER,
        "client_id": CLIENT_ID,
        "mode": "oidc",
        "enabled": True,
    }
    payload.update(overrides)
    return client.post("/api/admin/idps", headers=headers, json=payload)


def test_oidc_idp_requires_client_id(client):
    owner = register_tenant(client, email="oidc-cfg@acme.test", tenant_name="OIDC 配置")
    response = _idp(client, auth_headers(owner), client_id="")
    assert response.status_code == 422, response.text
    assert "client_id" in response.text


def test_sso_login_with_real_id_token(client, rsa_idp):
    owner = register_tenant(client, email="sso@acme.test", tenant_name="OIDC 登录")
    headers = auth_headers(owner)
    created = _idp(client, headers)
    assert created.status_code == 201, created.text

    # email 留空：账号必须取自已验签的令牌声明，而不是调用方自报
    response = client.post(
        "/api/auth/sso",
        headers=headers,
        json={"provider": "dex", "assertion": _token(rsa_idp)},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["mfa_required"] is False
    assert body["access_token"]
    assert body["user"]["email"] == "sso@acme.test"

    # 令牌可用于后续请求
    me = client.get("/api/auth/me", headers={"Authorization": f"Bearer {body['access_token']}"})
    assert me.status_code == 200, me.text


def test_sso_login_rejects_foreign_audience(client, rsa_idp):
    owner = register_tenant(client, email="sso2@acme.test", tenant_name="OIDC 拒绝")
    headers = auth_headers(owner)
    _idp(client, headers)
    response = client.post(
        "/api/auth/sso",
        headers=headers,
        json={"provider": "dex", "assertion": _token(rsa_idp, aud="someone-else")},
    )
    assert response.status_code == 401, response.text


def test_sso_login_rejects_unknown_subject(client, rsa_idp):
    owner = register_tenant(client, email="sso3@acme.test", tenant_name="OIDC 未知账号")
    headers = auth_headers(owner)
    _idp(client, headers)
    response = client.post(
        "/api/auth/sso",
        headers=headers,
        json={"provider": "dex", "assertion": _token(rsa_idp, email="ghost@acme.test")},
    )
    assert response.status_code == 401, response.text


def test_sso_login_works_without_existing_session(client, rsa_idp):
    """SSO 必须是「真正的登录入口」：没令牌也能换到令牌。"""

    owner = register_tenant(client, email="sso4@acme.test", tenant_name="OIDC 匿名登录")
    _idp(client, auth_headers(owner))

    response = client.post(
        "/api/auth/sso",
        json={
            "provider": "dex",
            "assertion": _token(rsa_idp, email="sso4@acme.test"),
            "tenant": owner["tenant"]["id"],
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["user"]["email"] == "sso4@acme.test"


def test_sso_login_without_tenant_hint_is_rejected(client):
    response = client.post("/api/auth/sso", json={"provider": "dex", "assertion": "x.y.z"})
    assert response.status_code == 422, response.text
    assert "租户标识" in response.text
