"""租户级模型接入配置（BYOK）。

边界：
- 密钥可以两种方式提供：**加密后落库**（自助录入，SaaS 形态必需），或登记一个
  环境变量名（兼容既有部署）。密文用 core/credentials.py 的 Fernet 加密，
  明文不落库、不回显、不进日志。
- 是否真正可用取决于凭据能否解密 / 环境变量是否存在，读取时如实回报，
  不在保存时假装校验成功。
- 请求体里带 `secret` / `password` 这类未知字段仍然 422：只有明确声明的
  `api_key` 字段会被接受，避免「顺手把密钥塞进任意字段」。
"""

from __future__ import annotations

import os
import re
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import ValidationError
from app.core import credentials
from app.core.security import new_id
from app.core.tenant_context import require, require_role
from app.models.usage import TenantModelConfig
from app.services import model_gateway

ENV_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _row(session: Session) -> TenantModelConfig | None:
    current = require(session).tenant_id
    return session.scalars(select(TenantModelConfig).where(TenantModelConfig.tenant_id == current)).first()


def _payload(session: Session, row: TenantModelConfig | None) -> dict:
    channel = model_gateway.resolve_channel(session)
    public = channel.public()
    public.pop("base_url", None)
    secret_source = "none"
    secret_error = ""
    if row and row.secret_ciphertext:
        try:
            credentials.decrypt_secret(row.secret_ciphertext)
            secret_source = "encrypted"
        except credentials.CredentialError as exc:
            secret_source = "unreadable"
            secret_error = str(exc)
    elif row and row.api_key_env and os.environ.get(row.api_key_env, "").strip():
        secret_source = "env"
    secret_present = secret_source in {"encrypted", "env"}
    return {
        "base_url": row.base_url if row else "",
        "model": row.model if row else "",
        "embedding_model": row.embedding_model if row else "",
        "api_key_env": row.api_key_env if row else "",
        "secret_hint": row.secret_hint if row else "",
        "secret_source": secret_source,
        "secret_error": secret_error,
        "enabled": bool(row.enabled) if row else False,
        "updated_at": row.updated_at.isoformat() if row and row.updated_at else None,
        "updated_by": row.updated_by if row else None,
        # 密钥是否已在进程环境中就绪；永远不返回密钥本身
        "secret_present": secret_present,
        "effective_channel": public,
        "notes": [
            "密钥可加密保存到库（推荐，改一次即可生效），也可只登记环境变量名",
            "接口从不回显密钥，日志不打印；页面上只显示掩码",
            "保存后请用诊断接口验证连通性；未配置密钥时渠道仍回落到平台默认或桩",
        ],
    }


def get_config(session: Session) -> dict:
    require_role(session, "admin")
    return _payload(session, _row(session))


def update_config(
    session: Session,
    *,
    base_url: str,
    model: str,
    embedding_model: str,
    api_key_env: str,
    enabled: bool,
    api_key: str = "",
    clear_api_key: bool = False,
) -> dict:
    require_role(session, "admin")

    base = str(base_url or "").strip()
    if base:
        if not (base.startswith("http://") or base.startswith("https://")):
            raise ValidationError("base URL 必须以 http:// 或 https:// 开头")
        if len(base) > 400:
            raise ValidationError("base URL 过长（上限 400 字符）")
        base = base.rstrip("/")

    model_name = str(model or "").strip()
    if len(model_name) > 160:
        raise ValidationError("模型名过长（上限 160 字符）")
    embedding = str(embedding_model or "").strip()
    if len(embedding) > 160:
        raise ValidationError("嵌入模型名过长（上限 160 字符）")

    env_name = str(api_key_env or "").strip()
    if env_name and not ENV_NAME.match(env_name):
        raise ValidationError("密钥环境变量名只能包含字母、数字与下划线，且不能以数字开头")

    secret_text = str(api_key or "").strip()
    if secret_text and len(secret_text) > 4096:
        raise ValidationError("密钥过长（上限 4096 字符）")

    current = require(session)
    row = _row(session)
    if row is None:
        row = TenantModelConfig(
            id=new_id("tmc"),
            tenant_id=current.tenant_id,
            base_url="",
            model="",
            embedding_model="",
            api_key_env="",
            enabled=False,
        )
        session.add(row)

    has_secret_after = bool(secret_text) or bool(
        row.secret_ciphertext and not clear_api_key
    ) or bool(env_name)
    if enabled and not (base and model_name and has_secret_after):
        raise ValidationError("启用租户模型需要同时提供 base URL、模型名与密钥（录入密钥或登记环境变量名）")

    row.base_url = base
    row.model = model_name
    row.embedding_model = embedding
    row.api_key_env = env_name
    if secret_text:
        row.secret_ciphertext = credentials.encrypt_secret(secret_text)
        row.secret_hint = credentials.secret_hint(secret_text)
    elif clear_api_key:
        row.secret_ciphertext = ""
        row.secret_hint = ""
    row.enabled = bool(enabled)
    row.updated_by = current.user_id
    row.last_checked_at = datetime.now(timezone.utc)
    session.flush()

    from app.services import audit as audit_service

    audit_service.log(
        session,
        action="tenant.model_config.update",
        target=current.tenant_id,
        detail={
            "base_url": base,
            "model": model_name,
            "embedding_model": embedding,
            "api_key_env": env_name,
            "enabled": bool(enabled),
            # 只记录「这次有没有换密钥」，不记录密钥本身与密文
            "secret_changed": bool(secret_text),
            "secret_cleared": bool(clear_api_key and not secret_text),
        },
    )
    session.commit()
    return _payload(session, row)
