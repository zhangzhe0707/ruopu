"""租户模型凭据的加密存储（BYOK）。

要解决的问题：原实现只存「密钥所在的环境变量名」，于是给某个租户换一把 key
需要改 compose 的 env 并重启 backend——在「自助开通、多租户共享集群」的形态下
这条路走不通，运营上等于没有 BYOK。

取舍：
- 用对称加密（Fernet = AES-128-CBC + HMAC）落库，而不是 KMS。理由是本项目要求
  可离线、可私有化部署，强依赖云 KMS 会把私有化部署挡在门外；KMS 版本可以在
  这里替换 `_fernet()` 而不影响调用方。
- 主密钥优先取 `RUOPU_CREDENTIAL_KEY`（独立于 JWT 密钥），未配置时由
  `jwt_secret` 经 HKDF 派生。**轮换 jwt_secret 会导致已存凭据无法解密**，
  所以生产建议显式配置独立的主密钥——这条写进部署说明，不靠猜。
- 明文只在内存里存在一瞬：接口从不回显，日志不打印，页面上只显示掩码提示。
"""

from __future__ import annotations

import base64
import hashlib

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from app.core.config import get_settings

_INFO = b"ruopu-tenant-model-credentials-v1"


class CredentialError(RuntimeError):
    """凭据无法解密（主密钥换了、或密文被改过）。"""


def _fernet() -> Fernet:
    settings = get_settings()
    configured = (settings.credential_key or "").strip()
    if configured:
        # 允许直接给一把合法的 Fernet 密钥
        try:
            return Fernet(configured.encode())
        except Exception:  # noqa: BLE001
            # 否则当口令处理：仍然走 HKDF 派生，避免「配了但格式不对就静默降级」
            raw = configured.encode()
    else:
        raw = (settings.jwt_secret or "").encode()
    key = HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=_INFO).derive(raw)
    return Fernet(base64.urlsafe_b64encode(key))


def encrypt_secret(secret: str) -> str:
    return _fernet().encrypt(secret.encode("utf-8")).decode("ascii")


def decrypt_secret(token: str) -> str:
    if not token:
        return ""
    try:
        return _fernet().decrypt(token.encode("ascii")).decode("utf-8")
    except InvalidToken as exc:
        raise CredentialError("凭据无法解密：主密钥与写入时不一致，请重新录入") from exc


def secret_hint(secret: str) -> str:
    """给人看的掩码：只保留末四位。

    刻意不保留前缀：`sk-` 这类前缀看着「不泄露信息」，但它同时也是密钥格式的
    线索；而末四位足以回答「我填的是不是那一把」这个唯一真实需求。
    """

    text = (secret or "").strip()
    if not text:
        return ""
    if len(text) <= 4:
        return "…"
    return f"…{text[-4:]}"


def fingerprint(secret: str) -> str:
    """用于「同一把 key 是否被换了」的比对，不可逆。"""

    return hashlib.sha256((secret or "").encode("utf-8")).hexdigest()[:12]
