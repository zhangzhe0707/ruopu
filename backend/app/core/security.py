"""口令哈希与签名令牌。

使用标准库实现，避免引入额外密码学依赖：
- 口令：PBKDF2-HMAC-SHA256，独立盐值
- 令牌：base64url(payload).HMAC-SHA256 签名，载荷含租户、角色与过期时间
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
import uuid
from typing import Any

PBKDF2_ROUNDS = 260_000


def new_id(prefix: str = "") -> str:
    raw = uuid.uuid4().hex
    return f"{prefix}_{raw}" if prefix else raw


def hash_password(password: str, salt: str | None = None) -> tuple[str, str]:
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256", str(password or "").encode("utf-8"), salt.encode("utf-8"), PBKDF2_ROUNDS
    )
    return digest.hex(), salt


def verify_password(password: str, password_hash: str, salt: str) -> bool:
    candidate, _ = hash_password(password, salt)
    return hmac.compare_digest(candidate, str(password_hash or ""))


def _b64encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64decode(value: str) -> bytes:
    padding = "=" * (-len(value) % 4)
    return base64.urlsafe_b64decode(value + padding)


def sign_token(payload: dict[str, Any], secret: str, ttl_seconds: int) -> tuple[str, int]:
    now = int(time.time())
    body = {**payload, "iat": now, "exp": now + int(ttl_seconds)}
    body.setdefault("jti", uuid.uuid4().hex)
    encoded = _b64encode(json.dumps(body, separators=(",", ":"), ensure_ascii=False).encode("utf-8"))
    signature = hmac.new(secret.encode("utf-8"), encoded.encode("ascii"), hashlib.sha256).hexdigest()
    return f"v1.{encoded}.{signature}", int(body["exp"])


def verify_token(token: str, secret: str) -> dict[str, Any]:
    try:
        version, encoded, signature = str(token or "").split(".")
    except ValueError as exc:
        raise ValueError("令牌格式不正确") from exc
    if version != "v1":
        raise ValueError("不支持的令牌版本")
    expected = hmac.new(secret.encode("utf-8"), encoded.encode("ascii"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, signature):
        raise ValueError("令牌签名校验失败")
    body = json.loads(_b64decode(encoded).decode("utf-8"))
    if int(body.get("exp") or 0) < int(time.time()):
        raise ValueError("令牌已过期")
    return body

