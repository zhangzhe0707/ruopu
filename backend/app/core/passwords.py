"""口令策略：所有「设置口令」的入口共用一套规则。

为什么放在服务端而不是只靠前端提示：前端提示只在浏览器里成立，
`POST /api/admin/members`、`POST /api/auth/register`、`/auth/bootstrap`
都可以直接调用。系统测试用 3 位口令 `123` 建出账号并登录成功，
根因就是成员创建路径绕过了注册路径已有的长度检查。

规则刻意保持克制——只拦「一眼可爆破」的口令，不要求大小写数字符号齐全：
长口令短语（例如 `correct horse battery`）同样安全，强行要求字符类别
反而会把人推向 `Passw0rd!` 这类可预测的写法。
"""

from __future__ import annotations

from app.core.errors import ValidationError

MIN_LENGTH = 8
# 上限只为挡住「拿几十兆字符串去跑 PBKDF2」这类廉价资源消耗，正常口令远达不到。
MAX_LENGTH = 128

# 常见弱口令（小写比较）。名单不求全，覆盖撞库字典里最先被尝试的那些；
# 真正的兜底是长度与「纯数字」规则，名单只是把最典型的几类说清楚。
COMMON_PASSWORDS = {
    "password",
    "passw0rd",
    "password1",
    "password123",
    "12345678",
    "123456789",
    "1234567890",
    "87654321",
    "11111111",
    "00000000",
    "88888888",
    "qwertyui",
    "qwerty123",
    "qazwsxedc",
    "1qaz2wsx",
    "abc12345",
    "abcd1234",
    "admin123",
    "administrator",
    "letmein1",
    "welcome1",
    "iloveyou",
    "ruopu",
    "ruopu123",
    "deepseek",
    "changeme",
}


def validate_password(password: str, *, field: str = "密码") -> str:
    """校验并原样返回口令；不满足策略时抛 422。

    注意：只用于「设置新口令」的入口。登录校验不能套用本函数——
    历史账号里可能已有不符合新策略的口令，登录时拦下来等于把人锁在门外，
    泄漏风险反而更高（用户会去别处复用或找管理员重置）。
    """

    value = str(password or "")
    if len(value) < MIN_LENGTH:
        raise ValidationError(f"{field}至少 {MIN_LENGTH} 位")
    if len(value) > MAX_LENGTH:
        raise ValidationError(f"{field}不能超过 {MAX_LENGTH} 位")
    lowered = value.lower()
    if lowered in COMMON_PASSWORDS:
        raise ValidationError(f"{field}过于常见，请更换一个不易猜测的{field}")
    if value.isdigit():
        raise ValidationError(f"{field}不能是纯数字")
    if len(set(value)) == 1:
        raise ValidationError(f"{field}不能是重复字符")
    return value
