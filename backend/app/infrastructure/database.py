from collections.abc import Generator
from datetime import UTC, datetime

from sqlalchemy import DateTime, Engine, TypeDecorator, create_engine, event
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import settings
from app.infrastructure.workspace import workspace_dir, workspace_key

settings.data_dir.mkdir(parents=True, exist_ok=True)


class Base(DeclarativeBase):
    pass


class UTCDateTime(TypeDecorator[datetime]):
    """始终按 UTC 读写的时间列。

    SQLite 不保存时区，写进去的 UTC 时间读回来会变成「不带时区的裸时间」，接口再
    原样吐给前端时也没有时区标记，浏览器就按本地时区去解析——整体差出一个时区。
    这里在写库时统一转成 UTC，读出来时补回 UTC 标记，各处拿到的就都是带时区的时间。
    """

    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect) -> datetime | None:  # type: ignore[no-untyped-def]
        if value is None:
            return None
        return value.astimezone(UTC).replace(tzinfo=None) if value.tzinfo else value

    def process_result_value(self, value: datetime | None, dialect) -> datetime | None:  # type: ignore[no-untyped-def]
        if value is None:
            return None
        return value.replace(tzinfo=UTC) if value.tzinfo is None else value


def configure_sqlite(dbapi_connection, _connection_record) -> None:  # type: ignore[no-untyped-def]
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.close()


# 每个数据空间一个连接池，按需创建
_engines: dict[str, Engine] = {}
_sessionmakers: dict[str, sessionmaker[Session]] = {}


def engine_for(key: str) -> Engine:
    """取某个数据空间的引擎；没有就现建（目录一起建出来）。"""

    directory = workspace_dir(key)
    # 按目录全路径缓存：只按空间名缓存的话，数据目录一变（换盘、测试换临时目录）
    # 还会拿到旧路径上的连接池，等于读错库
    cache_key = str(directory)
    if cache_key in _engines:
        return _engines[cache_key]
    directory.mkdir(parents=True, exist_ok=True)
    engine = create_engine(
        f"sqlite:///{(directory / 'workbench.db').as_posix()}",
        connect_args={"check_same_thread": False},
    )
    event.listen(engine, "connect", configure_sqlite)
    _engines[cache_key] = engine
    return engine


def current_engine() -> Engine:
    return engine_for(workspace_key())


def dispose_engines() -> None:
    """关掉所有缓存的连接池。

    换数据目录（测试、迁移旧数据）时要先关，否则 Windows 上文件还被占着，搬不动。
    """

    for engine in _engines.values():
        engine.dispose()
    _engines.clear()
    _sessionmakers.clear()


def SessionLocal(key: str | None = None) -> Session:
    """当前账号数据空间的会话。

    以前这里是个写死连接的 sessionmaker；现在按「当前登录的账号」现取，
    调用方的写法没变——切账号就是换一份库。后台线程可以显式传入创建任务时的
    空间名，避免用户中途退出/换号后读到另一个账号的库。
    """

    space = key or workspace_key()
    cache_key = str(workspace_dir(space))
    if cache_key not in _sessionmakers:
        # 和 engine_for 一样按目录全路径做键，避免数据目录换了还拿旧连接
        _sessionmakers[cache_key] = sessionmaker(
            bind=engine_for(space), expire_on_commit=False, class_=Session
        )
    return _sessionmakers[cache_key]()


# SQLite 没有迁移工具：建表之后再补上「后加的列」。只做加法，不改类型、不删列。
_LATER_COLUMNS: dict[str, dict[str, str]] = {
    "jobs": {
        "batch_id": "VARCHAR(36)",
        "batch_position": "INTEGER",
        "display_name": "VARCHAR(300)",
        "model_id": "VARCHAR(64)",
        "model_name": "VARCHAR(120)",
        "transcript_source": "VARCHAR(16)",
        "requested_model_id": "VARCHAR(64)",
        "prefer_subtitle": "BOOLEAN DEFAULT 1",
        "summary_options": "TEXT",
        "summary_document_id": "VARCHAR(36)",
        "stage_timings": "TEXT",
        # 合并/命名：这条任务生成总结时用的稿名、要并入的已有总结与输出方式
        "summary_title": "VARCHAR(300)",
        "summary_target_id": "VARCHAR(36)",
        "summary_output": "VARCHAR(16) DEFAULT 'new'",
        "summary_source_ids": "TEXT",
        # 总结过程中累计消耗；每次模型调用返回后更新
        "prompt_tokens": "INTEGER DEFAULT 0",
        "completion_tokens": "INTEGER DEFAULT 0",
        # 总结生成方式：standard = 原链路；smart = Agent 自主选工具
        "summary_agent_mode": "VARCHAR(16) DEFAULT 'standard'",
        # 付费门：这次用量有没有报给服务端（空 = 还没报）
        "usage_reported_at": "DATETIME",
    },
    "job_batches": {
        # 整批合并成一篇总结时，总结这一步挂在批次上而不是某条子任务上
        "summary_mode": "VARCHAR(16) DEFAULT 'separate'",
        "summary_title": "VARCHAR(300)",
        "summary_target_id": "VARCHAR(36)",
        "summary_output": "VARCHAR(16) DEFAULT 'new'",
        "summary_status": "VARCHAR(16) DEFAULT 'none'",
        "summary_progress": "INTEGER DEFAULT 0",
        "summary_message": "VARCHAR(500)",
        "summary_document_id": "VARCHAR(36)",
        "summary_prompt_tokens": "INTEGER DEFAULT 0",
        "summary_completion_tokens": "INTEGER DEFAULT 0",
        "summary_agent_mode": "VARCHAR(16) DEFAULT 'standard'",
    },
    # 来源作品的元信息：作者、作品介绍、封面图文件名（封面存在数据目录的 covers/ 下）
    "documents": {
        "uploader": "VARCHAR(200)",
        "description": "TEXT",
        "cover_file": "VARCHAR(120)",
        # 带 DEFAULT 是必要的：老库补列时，SQLite 会用它填满已有行，
        # 否则历史文案的 source_kind 会是 NULL，接口校验直接失败。
        "source_kind": "VARCHAR(16) DEFAULT 'single'",
        # 正文形态：0 = 一行一句，1 = 智能分句整理过的自然段（段落之间空行）。
        # 老库里的文案保持原有的逐行展示，所以默认 0。
        "paragraph_body": "BOOLEAN DEFAULT 0",
        # 同步状态：为空表示还没上传过
        "synced_at": "DATETIME",
        "remote_updated_at": "DATETIME",
    },
    "summary_documents": {
        "synced_at": "DATETIME",
        "remote_updated_at": "DATETIME",
        # 质量门的一句话结论：老库里没有这一列，补上时留空即可
        "review_note": "TEXT",
        "agent_mode": "VARCHAR(16) DEFAULT 'standard'",
        "agent_trace": "TEXT DEFAULT '[]'",
        "quality_report": "TEXT DEFAULT '{}'",
        "evidence_count": "INTEGER DEFAULT 0",
    },
}

_LATER_INDEXES = (
    "CREATE INDEX IF NOT EXISTS ix_jobs_batch_id ON jobs (batch_id)",
    "CREATE INDEX IF NOT EXISTS ix_job_batch_position ON jobs (batch_id, batch_position)",
)


def _add_missing_columns() -> None:
    with current_engine().begin() as connection:
        # 老库或测试里造的模拟库可能还没有后来新增的表；表不存在就跳过，别让 ALTER 报错
        existing_tables = {
            row[0]
            for row in connection.exec_driver_sql(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
        for table, columns in _LATER_COLUMNS.items():
            if table not in existing_tables:
                continue
            existing = {
                row[1]
                for row in connection.exec_driver_sql(f"PRAGMA table_info({table})")
            }
            for name, ddl in columns.items():
                if name not in existing:
                    connection.exec_driver_sql(
                        f"ALTER TABLE {table} ADD COLUMN {name} {ddl}"
                    )
        for ddl in _LATER_INDEXES:
            connection.exec_driver_sql(ddl)


def _backfill_document_source_kind() -> None:
    """给老库回填文案来源。

    `documents.source_kind` 是新加的列，ALTER TABLE 之后历史行一律是默认值
    'single'，但其中一部分本来就是批次跑出来的。按关联任务回填一次，免得文案库
    把批量提取来的文案标成「单条」。幂等：只把名下有批次任务的 single 改成 batch。
    """

    with current_engine().begin() as connection:
        connection.exec_driver_sql(
            "UPDATE documents SET source_kind = 'batch' WHERE source_kind = 'single' "
            "AND id IN (SELECT document_id FROM jobs "
            "WHERE batch_id IS NOT NULL AND document_id IS NOT NULL)"
        )


def _backfill_summary_sources() -> None:
    """老库里的总结稿补一条素材关系。

    以前一份总结只对应一条文案，关系就是 `summary_documents.document_id`。新增
    `summary_sources` 之后，合并稿要靠它记录「这一篇覆盖了哪几条视频」；历史稿也
    补上一行，列表里的「来源数」与删除文案时的保护逻辑才有统一口径。
    """

    with current_engine().begin() as connection:
        connection.exec_driver_sql(
            "INSERT OR IGNORE INTO summary_sources "
            "(summary_id, document_id, position, created_at) "
            "SELECT id, document_id, 1, CURRENT_TIMESTAMP FROM summary_documents "
            "WHERE document_id IS NOT NULL"
        )


def init_database() -> None:
    """建好当前数据空间：首次进某个账号时现建表，并补上后加的列。"""

    from app.infrastructure import models  # noqa: F401

    Base.metadata.create_all(current_engine())
    _add_missing_columns()
    _backfill_document_source_kind()
    _backfill_summary_sources()


def get_session() -> Generator[Session, None, None]:
    with SessionLocal() as session:
        yield session
