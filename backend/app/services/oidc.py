"""真实 OIDC 身份源：discovery 缓存、JWKS 验签与 ID Token 校验。

与 `local_oidc` 的分工：
- `local_oidc` 是本机离线用的 HMAC 断言（`hmac(secret, "email:exp")`），只为在没有
  IdP 时把「登录 -> 令牌 -> 多因素」这条链路跑通，**不校验任何真实签名**；
- `oidc` 是生产形态：从 `issuer/.well-known/openid-configuration` 取元数据，
  用 `jwks_uri` 的 JWK 验 RS256/ES256 签名，并校验 `iss`、`aud`、`exp`、`iat`。

为什么自己校验 ID Token 而不只信前端：
断言是浏览器交上来的，任何客户端都能伪造。只有服务端按 IdP 的公钥验签、再核对
受众是不是本平台，才能证明「这个人确实在该 IdP 上通过了认证」。

缓存策略：discovery 与 JWK 都带 TTL。IdP 轮换签名密钥时旧公钥会在 TTL 内失效，
因此校验失败会强制刷新一次再判——既不做每次请求都拉公钥的傻事，也不会被轮换卡死。
"""

from __future__ import annotations

import time
from typing import Any

import httpx
import jwt

from app.core.errors import Unauthorized, ValidationError

DISCOVERY_PATH = "/.well-known/openid-configuration"
DEFAULT_TTL_SECONDS = 600
HTTP_TIMEOUT_SECONDS = 8.0
# 只接受非对称签名：HS* 的密钥就是 client secret，任何人都能拿它自签一个「合法」令牌。
ALLOWED_ALGORITHMS = ("RS256", "RS384", "RS512", "ES256", "ES384", "ES512")

_discovery_cache: dict[str, tuple[float, dict[str, Any]]] = {}
_jwks_cache: dict[str, tuple[float, jwt.PyJWKClient]] = {}


def _http_get_json(url: str) -> dict[str, Any]:
    """单独抽出来，测试可直接替换，不必真起 HTTP 服务。"""

    with httpx.Client(timeout=HTTP_TIMEOUT_SECONDS, follow_redirects=True) as client:
        response = client.get(url, headers={"accept": "application/json"})
    if response.status_code != 200:
        raise ValidationError(f"身份源元数据不可读（{url} 返回 {response.status_code}）")
    try:
        payload = response.json()
    except ValueError:
        raise ValidationError(f"身份源返回的不是 JSON（{url}）") from None
    if not isinstance(payload, dict):
        raise ValidationError(f"身份源元数据格式不正确（{url}）")
    return payload


def reset_cache() -> None:
    _discovery_cache.clear()
    _jwks_cache.clear()


def discover(issuer: str, *, ttl: int = DEFAULT_TTL_SECONDS) -> dict[str, Any]:
    """读并缓存 issuer 的 OIDC 元数据。"""

    base = str(issuer or "").strip().rstrip("/")
    if not base.startswith(("http://", "https://")):
        raise ValidationError("身份源 issuer 必须是 http(s) 地址")

    cached = _discovery_cache.get(base)
    now = time.time()
    if cached and cached[0] > now:
        return cached[1]

    payload = _http_get_json(base + DISCOVERY_PATH)
    # issuer 必须与配置一致：否则一个能控住 issuer 字段的攻击者可以把用户导向别处。
    declared = str(payload.get("issuer") or "").rstrip("/")
    if declared and declared != base:
        raise ValidationError(f"身份源 issuer 不一致（配置 {base}，声明 {declared}）")
    if not payload.get("jwks_uri"):
        raise ValidationError("身份源元数据缺少 jwks_uri")
    algorithms = [
        alg for alg in (payload.get("id_token_signing_alg_values_supported") or [])
        if alg in ALLOWED_ALGORITHMS
    ]
    payload["_algorithms"] = algorithms or ["RS256"]
    payload["issuer"] = declared or base
    _discovery_cache[base] = (now + ttl, payload)
    return payload


def _jwks_client(jwks_uri: str, *, ttl: int = DEFAULT_TTL_SECONDS) -> jwt.PyJWKClient:
    cached = _jwks_cache.get(jwks_uri)
    now = time.time()
    if cached and cached[0] > now:
        return cached[1]
    client = jwt.PyJWKClient(jwks_uri, cache_keys=True, timeout=HTTP_TIMEOUT_SECONDS)
    _jwks_cache[jwks_uri] = (now + ttl, client)
    return client


def verify_id_token(
    token: str,
    *,
    issuer: str,
    client_id: str,
    leeway: int = 60,
) -> dict[str, Any]:
    """校验 ID Token 并返回声明。失败一律 401，不泄露「是签名错还是过期」。"""

    if not str(token or "").strip():
        raise ValidationError("请提供 ID Token")
    if not client_id:
        raise ValidationError("身份源未配置 client_id")
    meta = discover(issuer)
    jwks_uri = str(meta["jwks_uri"])
    algorithms = list(meta["_algorithms"])

    def _decode() -> dict[str, Any]:
        signing_key = _jwks_client(jwks_uri).get_signing_key_from_jwt(token)
        return jwt.decode(
            token,
            signing_key.key,
            algorithms=algorithms,
            audience=client_id,
            issuer=meta["issuer"],
            leeway=leeway,
            options={"require": ["exp", "iat", "sub"], "verify_aud": True, "verify_iss": True},
        )

    try:
        return _decode()
    except (jwt.InvalidSignatureError, jwt.PyJWKClientError):
        # IdP 轮换密钥后的两种表现都要处理：
        #   - 同一 kid、换了公钥 -> InvalidSignatureError；
        #   - 新 kid、缓存里没有 -> PyJWKClientError（曾被漏掉，导致新令牌一律 401）。
        # 丢掉 JWK 缓存重试一次，仍失败才判无效。
        _jwks_cache.pop(jwks_uri, None)
        try:
            return _decode()
        except Exception:  # noqa: BLE001
            raise Unauthorized("ID Token 签名无效") from None
    except jwt.ExpiredSignatureError:
        raise Unauthorized("ID Token 已过期") from None
    except jwt.InvalidAudienceError:
        raise Unauthorized("ID Token 的受众不是本平台") from None
    except jwt.InvalidIssuerError:
        raise Unauthorized("ID Token 的签发方不匹配") from None
    except jwt.MissingRequiredClaimError as exc:
        raise Unauthorized(f"ID Token 缺少必要声明：{exc.claim}") from None
    except (jwt.PyJWTError, httpx.HTTPError) as exc:
        raise Unauthorized(f"ID Token 校验失败：{exc.__class__.__name__}") from None


def email_from_claims(claims: dict[str, Any]) -> str:
    """取账号标识：email 优先，其次 preferred_username / upn。"""

    for key in ("email", "preferred_username", "upn", "unique_name"):
        value = str(claims.get(key) or "").strip()
        if value:
            return value
    return ""
