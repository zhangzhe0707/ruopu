"""配置加载：工程根 .env 与环境变量（<任务目录>/automation-results/ruopu 布局下还读任务目录 .env）。"""

from __future__ import annotations

import os
import secrets
import json
import logging
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlsplit

APP_ROOT = Path(__file__).resolve().parents[3]          # .../ruopu


def _resolve_task_root(app_root: Path) -> Path:
    """只有「<任务目录>/automation-results/ruopu」这种布局才向上两级。

    工程迁到 D:\\AI_Project\\ruopu 这类独立布局后再向上两级会落到盘符根（D:\\），
    于是去读 D:\\.env —— 那不是本项目的配置源，一旦存在就会静默覆盖配置。
    判据只看目录名，不看文件是否存在：放不放 .env 不应改变配置来源的语义。
    """

    return app_root.parent.parent if app_root.parent.name == "automation-results" else app_root


TASK_ROOT = _resolve_task_root(APP_ROOT)


def env_candidates() -> tuple[Path, ...]:
    """.env 候选路径，按优先级从低到高；同一路径只出现一次。"""

    paths = [APP_ROOT / ".env"]
    task_env = TASK_ROOT / ".env"
    if task_env not in paths:
        paths.append(task_env)
    return tuple(paths)


def _parse_env_file(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.is_file():
        return values
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        if key.startswith("export "):
            key = key[len("export ") :].strip()
        if not key:
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        values[key] = value
    return values


def load_env_files() -> dict[str, str]:
    """按优先级合并 .env：工程根 .env < 任务目录 .env（若该布局成立）< 进程环境变量。"""

    merged: dict[str, str] = {}
    # 测试与离线自测必须可复现：RUOPU_SKIP_ENV_FILES=1 时不读任何 .env，
    # 否则一旦本机放了真实凭据，离线用例会静默打真实上游并消耗额度。
    if not _as_bool(os.environ.get("RUOPU_SKIP_ENV_FILES")):
        for candidate in env_candidates():
            merged.update(_parse_env_file(candidate))
    merged.update({k: v for k, v in os.environ.items() if v != ""})
    return merged


def _as_bool(value: str | None, default: bool = False) -> bool:
    # 空串按「未设置」处理：`.env.example` 里常见的 `XXX=` 不应该被读成 false，
    # 否则「留空使用默认值」的注释会与实际行为相反。
    if value is None or not str(value).strip():
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _as_int(value: str | None, default: int) -> int:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return default


def _as_float(value: str | None, default: float) -> float:
    try:
        parsed = float(str(value).strip())
        return parsed if parsed >= 0 else default
    except (TypeError, ValueError):
        return default


@dataclass(frozen=True)
class Settings:
    app_name: str
    version: str
    app_env: str
    sales_mode: str
    database_url: str
    sqlite_path: Path
    data_dir: Path
    upload_dir: Path
    jwt_secret: str
    # 租户模型凭据的加密主密钥（BYOK）。留空则用 jwt_secret 派生——
    # 但那样轮换 jwt_secret 会让已存凭据无法解密，生产应显式配置。
    credential_key: str
    token_ttl_seconds: int
    # 同步路由跑在 Starlette 的线程池里，线程数与数据库连接数必须成对收敛：
    # 线程数 > 连接容量时，多出来的请求会卡在池上等 30 秒再报超时，表现像「服务卡死」。
    threadpool_size: int
    db_pool_size: int
    db_max_overflow: int
    # 单条语句超时与连接超时（毫秒）。没有它们时，数据库"半死"（进程被冻结、
    # 网络黑洞）会让请求一直挂着：客户端超时但服务端线程仍被占住，
    # 连接池很快被拖干，表现为"整个服务没响应"而不是"这一条查询失败"。
    db_statement_timeout_ms: int
    db_connect_timeout_seconds: int
    # 套接字层超时（libpq tcp_user_timeout，毫秒）。statement_timeout 只在
    # **服务端开始执行**后才计时；数据库进程被冻结/网络黑洞时语句根本没开始，
    # 客户端会一直等下去。没有这一项，健康检查能挂到分钟级。
    db_socket_timeout_ms: int
    backend_host: str
    backend_port: int
    web_port: int
    runtime_port: int
    runtime_url: str
    runtime_dedicated_urls: dict[str, str]
    runtime_shard_urls: list[str]
    internal_service_token: str
    llm_base_url: str
    llm_api_key: str
    llm_model: str
    llm_embedding_model: str
    # 平台默认模型的可选参考单价（元/千 token）。没有显式配置时保持 0，
    # 由页面清楚标成「未定价」；不能凭模型名猜供应商价格。
    llm_input_price_per_1k: float
    llm_output_price_per_1k: float
    llm_price_currency: str
    llm_price_configured: bool
    # 嵌入可以单独指向另一家服务。原因很实际：公网 DeepSeek 只提供 chat，
    # 没有 /embeddings 端点；而语义检索依赖嵌入，硬把两者绑在同一个 base_url 上，
    # 换 chat 供应商就会连带把语义检索降级成关键词匹配。
    # 留空表示沿用 LLM_BASE_URL / LLM_API_KEY（单供应商时行为不变）。
    embedding_base_url: str
    embedding_api_key: str
    embedding_dim: int
    # 嵌入单请求条数。上游普遍有硬上限（text-embedding-v4 为 10 条，超出直接
    # 400 batch size is invalid），8MB 文档能切出 5000+ 块，必须分批提交。
    embedding_batch_size: int
    # 分批的并发度。单批 10 条时 5000 块=500+ 请求，串行会先撞网关 300 秒超时。
    embedding_concurrency: int
    # 单批嵌入的超时。共用 LLM_TIMEOUT（120 秒）时，一批卡住要 3 次重试
    # 才失败，等于为了等一条已经死掉的连接白等 6 分钟；30 秒足够正常批次
    # （实测 0.9–2.3 秒），也让失败更快暴露。
    embedding_timeout_seconds: int
    # 超过这个块数的文档改走后台索引（上传立即返回 202）。阈值取 120：
    # 120 块 ≈ 11 秒，是一个请求还能接受的等待；再大就该让用户先拿到结果。
    index_inline_max_chunks: int
    # 行级安全（仅 PostgreSQL 生效）：默认关闭，开启前必须先建非超级用户角色，
    # 否则超级用户会无条件绕过策略，看起来开了其实没生效。
    rls_enabled: bool
    # 启动时是否执行建表与迁移。生产用最小权限角色连接时置 false，
    # 迁移由部署步骤以所有者身份单独执行（scripts/pg_rls_setup.py 会代跑）。
    migrate_on_startup: bool
    # 容器沙箱（FR-DEV-005）：auto=有 Docker 就用、没有就明确回报未执行；
    # docker=强制使用；none=停用。docker_distro 非空时经 WSL 调 docker CLI。
    sandbox_executor: str
    sandbox_image: str
    sandbox_docker_distro: str
    sandbox_timeout_seconds: int
    sandbox_memory: str
    sandbox_cpus: str
    sandbox_retention_days: int
    # 定时执行的调度循环：默认开启。关闭后 schedule 只在「立即运行」时执行，
    # 到点不会自动跑——这也是本轮之前的状态，保留开关便于对照与排障。
    scheduler_enabled: bool
    scheduler_interval_seconds: int
    # 重排模式：rules=确定性规则分（默认，离线可复现）；model=调模型打分；
    # auto=有真实模型就用模型、否则回落规则。模型重排会真实消耗 token。
    rerank_mode: str
    llm_timeout_seconds: int
    turn_stale_seconds: int
    # 对话请求在「进入模型调用前」允许等待的总时长（秒）。超过即视为客户端早已
    # 放弃（前端发送超时 150 秒）：不再调用模型，直接把这一轮落 failed。
    # 典型场景：数据库被冻结，请求卡在检索/写库上，恢复后不应再继续烧 token。
    chat_turn_deadline_seconds: int
    # 登录防爆破：账号维度与来源 IP 维度分别计数；任一到阈值临时锁定。
    # IP 阈值放得比账号宽，避免共享出口被个别用户连累。
    login_max_failures: int
    login_ip_max_failures: int
    login_window_seconds: int
    login_lock_seconds: int
    # 单条消息字符上限：没有上限时 2 万字消息会被照单执行，token 成本与滥用
    # 都不可控。8000 字符对一份长制度问答已经足够。
    max_message_chars: int
    # 交互式接口文档（/api/docs、/api/openapi.json）。默认 saas 开、private 关：
    # 私有化实例的文档入口等于把 208 个接口清单和参数结构直接挂在内网入口上。
    api_docs_enabled: bool
    max_upload_mb: int
    default_monthly_token_limit: int
    default_rpm_limit: int
    log_level: str
    platform_operator_email: str
    platform_operator_password: str
    # 私有化部署的归属锚点：部署脚本在引导首个管理员时写下这个邮箱。
    # 未注册邮箱的登录尝试无法从数据里推断「属于哪个租户」，但私有化实例
    # 只有一个业务租户，用它的 owner 邮箱反查即可；没有这个锚点就只能
    # 退回「库里恰好只有一个租户」的猜测（大量历史租户的库里不成立）。
    private_owner_email: str
    cors_origins: list[str] = field(default_factory=list)
    env_sources: list[str] = field(default_factory=list)

    @property
    def is_sqlite(self) -> bool:
        return self.database_url.startswith("sqlite")

    @property
    def allows_self_signup(self) -> bool:
        return self.sales_mode == "saas"

    @property
    def llm_configured(self) -> bool:
        return bool(self.llm_base_url and self.llm_api_key and self.llm_model)

    @property
    def operator_configured(self) -> bool:
        """是否具备引导创建平台运营员的条件。口令只在引导时使用，不对外暴露。"""
        return bool(self.platform_operator_email and self.platform_operator_password)


def _persist_secret(path: Path, value: str) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        path.write_text(value, encoding="utf-8")
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
    return path.read_text(encoding="utf-8").strip() or value


def _parse_url_list(raw: object) -> list[str]:
    """解析 RUNTIME_SHARD_URLS：逗号分隔的共享池地址列表。

    只接受 http(s)；非法项丢弃。空列表表示「不启用分片」，回落 RUNTIME_URL。
    """

    items = [part.strip().rstrip("/") for part in str(raw or "").split(",")]
    return [item for item in items if item.startswith(("http://", "https://"))]


def _parse_dedicated_urls(raw: object) -> dict[str, str]:
    """解析 RUNTIME_DEDICATED_URLS：{"tenant_id": "http://host:port"}。

    非法 JSON、非对象、或值不是 http(s) 的条目一律丢弃并记录警告——
    配置写错时宁可回落共享池，也不能让某个租户悄悄打到错误地址。
    """

    text = str(raw or "").strip()
    if not text:
        return {}
    logger = logging.getLogger("ruopu")
    try:
        parsed = json.loads(text)
    except Exception:  # noqa: BLE001
        logger.warning("RUNTIME_DEDICATED_URLS 不是合法 JSON，已忽略")
        return {}
    if not isinstance(parsed, dict):
        logger.warning("RUNTIME_DEDICATED_URLS 必须是 JSON 对象，已忽略")
        return {}
    result: dict[str, str] = {}
    for key, value in parsed.items():
        tenant_id = str(key or "").strip()
        url = str(value or "").strip().rstrip("/")
        if not tenant_id or not url.startswith(("http://", "https://")):
            logger.warning("RUNTIME_DEDICATED_URLS 存在无效条目，已忽略：%s", tenant_id or "<empty>")
            continue
        result[tenant_id] = url
    return result


# Windows 开发机的真实模型凭据常放在用户环境变量里：HAIMACLOUD_API_HOST /
# HAIMACLOUD_API_Key。它们只是 LLM_* 的兜底别名——显式配置的 LLM_BASE_URL /
# LLM_API_KEY 永远优先，避免本机环境变量悄悄改掉 .env 里的供应商。
# Windows 环境变量名大小写不敏感，os.environ 里通常是全大写，所以两种写法都认。
_MODEL_HOST_ALIAS = "HAIMACLOUD_API_HOST"
_MODEL_KEY_ALIASES = ("HAIMACLOUD_API_Key", "HAIMACLOUD_API_KEY")


def _first_env(env: dict[str, str], *names: str) -> str:
    for name in names:
        value = str(env.get(name) or "").strip()
        if value:
            return value
    return ""


def _normalize_provider_host(raw: str) -> str:
    """端点别名归一化：只写主机时补 https:// 和 /v1，已带路径的原样保留。

    这个变量在有的机器上写完整端点（https://api.haimacloud.com/v1），
    有的只写主机名；后者直接拼 /chat/completions 会 404。
    """

    text = str(raw or "").strip().rstrip("/")
    if not text:
        return ""
    if "://" not in text:
        text = "https://" + text
    if urlsplit(text).path in {"", "/"}:
        text += "/v1"
    return text


def _build_settings() -> Settings:
    env = load_env_files()
    data_dir = Path(env.get("RUOPU_DATA_DIR") or (APP_ROOT / "data"))
    if not data_dir.is_absolute():
        data_dir = (APP_ROOT / data_dir).resolve()
    data_dir.mkdir(parents=True, exist_ok=True)

    secret = str(env.get("JWT_SECRET") or "").strip()
    if not secret:
        secret = _persist_secret(data_dir / ".secret_key", secrets.token_hex(32))

    internal_token = str(env.get("INTERNAL_SERVICE_TOKEN") or "").strip()
    if not internal_token:
        internal_token = _persist_secret(data_dir / ".internal_token", secrets.token_hex(24))

    sqlite_path = Path(env.get("SQLITE_PATH") or "data/ruopu.db")
    if not sqlite_path.is_absolute():
        sqlite_path = (APP_ROOT / sqlite_path).resolve()
    sqlite_path.parent.mkdir(parents=True, exist_ok=True)

    database_url = str(env.get("DATABASE_URL") or "").strip()
    if not database_url:
        database_url = f"sqlite+pysqlite:///{sqlite_path.as_posix()}"

    sales_mode = str(env.get("SALES_MODE") or "saas").strip().lower()
    if sales_mode not in {"saas", "private"}:
        raise ValueError(f"SALES_MODE 只能是 saas 或 private，当前为 {sales_mode!r}")

    cors = [
        item.strip()
        for item in str(
            env.get("CORS_ORIGINS")
            or f"http://127.0.0.1:{_as_int(env.get('WEB_PORT'), 5173)},http://localhost:{_as_int(env.get('WEB_PORT'), 5173)}"
        ).split(",")
        if item.strip()
    ]

    # 模型凭据：显式 LLM_* 优先，其次 Windows 用户环境变量别名；
    # 嵌入未单独配置时沿用解析后的对话端点（单供应商时一处配置即可）。
    llm_base_url = str(env.get("LLM_BASE_URL") or "").strip()
    if not llm_base_url:
        llm_base_url = _normalize_provider_host(str(env.get(_MODEL_HOST_ALIAS) or ""))
    llm_api_key = str(env.get("LLM_API_KEY") or "").strip()
    if not llm_api_key:
        llm_api_key = _first_env(env, *_MODEL_KEY_ALIASES)
    embedding_base_url = str(env.get("EMBEDDING_BASE_URL") or "").strip() or llm_base_url
    embedding_api_key = str(env.get("EMBEDDING_API_KEY") or "").strip() or llm_api_key
    input_price_raw = str(env.get("LLM_INPUT_PRICE_PER_1K") or "").strip()
    output_price_raw = str(env.get("LLM_OUTPUT_PRICE_PER_1K") or "").strip()

    return Settings(
        app_name="Ruopu",
        # 0.2.0：并入 FDE 实施部署平台（六阶段台账、可重入部署引擎、CLI），
        # 以及 0.1.1/0.1.2 的安全与端到端修复。版本号参与 /api/health 与部署
        # 报告，升级演练要靠它区分「新镜像真的换上了」与「只是容器重启了」。
        version="0.2.0",
        app_env=str(env.get("APP_ENV") or "development").strip().lower(),
        sales_mode=sales_mode,
        database_url=database_url,
        sqlite_path=sqlite_path,
        data_dir=data_dir,
        upload_dir=data_dir / "uploads",
        jwt_secret=secret,
        credential_key=str(env.get("RUOPU_CREDENTIAL_KEY") or "").strip(),
        token_ttl_seconds=_as_int(env.get("TOKEN_TTL_SECONDS"), 43200),
        threadpool_size=_as_int(env.get("THREADPOOL_SIZE"), 20),
        db_pool_size=_as_int(env.get("DB_POOL_SIZE"), 10),
        db_max_overflow=_as_int(env.get("DB_MAX_OVERFLOW"), 20),
        db_statement_timeout_ms=_as_int(env.get("DB_STATEMENT_TIMEOUT_MS"), 15000),
        db_connect_timeout_seconds=_as_int(env.get("DB_CONNECT_TIMEOUT_SECONDS"), 5),
        db_socket_timeout_ms=_as_int(env.get("DB_SOCKET_TIMEOUT_MS"), 8000),
        backend_host=str(env.get("BACKEND_HOST") or "127.0.0.1"),
        backend_port=_as_int(env.get("BACKEND_PORT"), 8080),
        web_port=_as_int(env.get("WEB_PORT"), 5173),
        runtime_port=_as_int(env.get("RUNTIME_PORT"), 8090),
    runtime_url=str(env.get("RUNTIME_URL") or f"http://127.0.0.1:{_as_int(env.get('RUNTIME_PORT'), 8090)}"),
        runtime_dedicated_urls=_parse_dedicated_urls(env.get("RUNTIME_DEDICATED_URLS")),
        runtime_shard_urls=_parse_url_list(env.get("RUNTIME_SHARD_URLS")),
        internal_service_token=internal_token,
        llm_base_url=llm_base_url,
        llm_api_key=llm_api_key,
        llm_model=str(env.get("LLM_MODEL") or "").strip(),
        llm_embedding_model=str(env.get("LLM_EMBEDDING_MODEL") or "").strip(),
        llm_input_price_per_1k=_as_float(input_price_raw, 0.0),
        llm_output_price_per_1k=_as_float(output_price_raw, 0.0),
        llm_price_currency=(str(env.get("LLM_PRICE_CURRENCY") or "CNY").strip().upper() or "CNY")[:8],
        # 必须两项都显式给出才算配置完成；只填输入价时输出仍为 0，但页面会
        # 展示明细，避免「看起来有价、实际只算了一半」。
        llm_price_configured=bool(input_price_raw and output_price_raw),
        embedding_base_url=embedding_base_url,
        embedding_api_key=embedding_api_key,
        # 向量维度用于 PostgreSQL 的 chunk_vectors 列定义（pgvector 要求定长）。
        # 默认 1024：text-embedding-v4 等常见模型的输出维度；与真实模型不一致时
        # 迁移会建出对应列宽，写入方按实际维度校验并显式报警，不做静默截断。
        embedding_dim=_as_int(env.get("EMBEDDING_DIM"), 1024),
        embedding_batch_size=_as_int(env.get("EMBED_BATCH_SIZE"), 10),
        embedding_concurrency=_as_int(env.get("EMBED_CONCURRENCY"), 4),
        embedding_timeout_seconds=_as_int(env.get("EMBED_TIMEOUT_SECONDS"), 30),
        index_inline_max_chunks=_as_int(env.get("INDEX_INLINE_MAX_CHUNKS"), 120),
        # 行级安全在 PostgreSQL 上**默认开启**：策略没被部署过时它不产生任何影响
        # （表上没有策略，注入的 app.tenant_id 只是闲置），一旦部署过就立刻生效。
        # 反过来（默认关闭）意味着「策略装好了、却因为漏配一个环境变量而不生效」，
        # 这种失败是静默的，只有真正越权时才会被发现。
        # SQLite 上没有 RLS，默认关闭；显式 RLS_ENABLED=0 仍可关掉（用于排障对比）。
        rls_enabled=_as_bool(
            env.get("RLS_ENABLED"), default=database_url.startswith("postgresql")
        ),
        migrate_on_startup=_as_bool(env.get("MIGRATE_ON_STARTUP"), True),
        sandbox_executor=(str(env.get("SANDBOX_EXECUTOR") or "auto").strip().lower() or "auto"),
        sandbox_image=str(env.get("SANDBOX_IMAGE") or "ruopu-sandbox:0.1.0").strip(),
        sandbox_docker_distro=str(env.get("SANDBOX_DOCKER_DISTRO") or "").strip(),
        sandbox_timeout_seconds=_as_int(env.get("SANDBOX_TIMEOUT_SECONDS"), 10),
        sandbox_memory=str(env.get("SANDBOX_MEMORY") or "256m").strip(),
        sandbox_cpus=str(env.get("SANDBOX_CPUS") or "0.5").strip(),
        sandbox_retention_days=_as_int(env.get("SANDBOX_RETENTION_DAYS"), 7),
        scheduler_enabled=_as_bool(env.get("SCHEDULER_ENABLED"), default=True),
        scheduler_interval_seconds=_as_int(env.get("SCHEDULER_INTERVAL_SECONDS"), 30),
        rerank_mode=str(env.get("RERANK_MODE") or "rules").strip().lower(),
        llm_timeout_seconds=_as_int(env.get("LLM_TIMEOUT_SECONDS"), 120),
        turn_stale_seconds=_as_int(env.get("TURN_STALE_SECONDS"), 180),
        chat_turn_deadline_seconds=_as_int(env.get("CHAT_TURN_DEADLINE_SECONDS"), 120),
        login_max_failures=_as_int(env.get("LOGIN_MAX_FAILURES"), 5),
        login_ip_max_failures=_as_int(env.get("LOGIN_IP_MAX_FAILURES"), 30),
        login_window_seconds=_as_int(env.get("LOGIN_WINDOW_SECONDS"), 900),
        login_lock_seconds=_as_int(env.get("LOGIN_LOCK_SECONDS"), 600),
        max_message_chars=_as_int(env.get("MAX_MESSAGE_CHARS"), 8000),
        # 默认跟着形态走：saas 需要文档给集成方看；private 是交付给客户的内网实例，
        # 默认不把接口清单暴露出去。需要时用 API_DOCS_ENABLED=1 显式打开。
        api_docs_enabled=_as_bool(env.get("API_DOCS_ENABLED"), default=sales_mode != "private"),
        max_upload_mb=_as_int(env.get("MAX_UPLOAD_MB"), 32),
        default_monthly_token_limit=_as_int(env.get("DEFAULT_MONTHLY_TOKEN_LIMIT"), 2_000_000),
        default_rpm_limit=_as_int(env.get("DEFAULT_RPM_LIMIT"), 120),
        log_level=str(env.get("LOG_LEVEL") or "INFO").upper(),
        platform_operator_email=str(env.get("PLATFORM_OPERATOR_EMAIL") or "").strip().lower(),
        platform_operator_password=str(env.get("PLATFORM_OPERATOR_PASSWORD") or ""),
        private_owner_email=str(env.get("PRIVATE_OWNER_EMAIL") or "").strip().lower(),
        cors_origins=cors,
        env_sources=[str(p) for p in env_candidates() if p.is_file()],
    )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return _build_settings()


def reload_settings() -> Settings:
    get_settings.cache_clear()
    return get_settings()
