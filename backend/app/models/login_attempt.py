"""登录失败计数（按账号指纹与来源 IP 两个维度）。

刻意**不带 tenant_id**：登录发生在「租户尚未知」的阶段，账号可能不存在，
锁定时也还没通过鉴权。把计数放进某个租户会在两个方向上都出错——
未知账号无处可写，跨租户撞库又会被拆散到不同租户里各自计数。

代价是不受行级安全约束：这张表只存哈希后的账号指纹与 IP、失败次数与锁定时间，
不含口令、邮箱明文或任何业务数据。读取它的只有登录入口本身。
"""

from __future__ import annotations

from sqlalchemy import Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, IdMixin


class LoginAttempt(Base, IdMixin):
    __tablename__ = "login_attempts"
    __table_args__ = (UniqueConstraint("scope", "subject", name="uq_login_attempts_scope_subject"),)

    # scope: account（账号指纹）/ ip（来源地址）
    scope: Mapped[str] = mapped_column(String(16), nullable=False)
    # 账号存 sha256(email) 前 40 位，IP 存原值——都不需要可逆。
    subject: Mapped[str] = mapped_column(String(80), nullable=False)
    failures: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    # 全部用 Unix 秒：两种方言都按整数比较，不需要处理时区/朴素时间的差异。
    window_started_at: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    locked_until: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    updated_at: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
