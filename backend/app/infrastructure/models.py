from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import (
    Boolean,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.infrastructure.database import Base, UTCDateTime


def utcnow() -> datetime:
    return datetime.now(UTC)


def new_id() -> str:
    return str(uuid4())


class Document(Base):
    __tablename__ = "documents"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    title: Mapped[str] = mapped_column(String(300), default="未命名文案")
    platform: Mapped[str] = mapped_column(String(32), default="unknown", index=True)
    source_type: Mapped[str] = mapped_column(String(16))
    source_value: Mapped[str] = mapped_column(Text)
    # 这条文案是单条提取还是批量提取来的：'single' | 'batch'。与 source_type 区分开——
    # source_type 说的是来源形态（链接 / 本地文件），这里说的是用户当初怎么提交的。
    source_kind: Mapped[str] = mapped_column(String(16), default="single")
    status: Mapped[str] = mapped_column(String(24), default="processing", index=True)
    duration_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    # 来源作品的元信息：作者、作品介绍，以及封面图文件名（文件在数据目录的 covers/ 下）
    uploader: Mapped[str | None] = mapped_column(String(200), nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    cover_file: Mapped[str | None] = mapped_column(String(120), nullable=True)
    word_count: Mapped[int] = mapped_column(Integer, default=0)
    # 正文形态：False = 字幕原样一行一句；True = 「智能分句」整理过的自然段（段落之间空行）。
    # 只决定正文（编辑框、预览、复制、txt/json 导出）怎么排版，分段与时间码是另一回事。
    paragraph_body: Mapped[bool] = mapped_column(Boolean, default=False)
    # 同步：上次成功上传的时间；与 updated_at 一比就知道还有没有待同步的改动
    synced_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    # 云端那条的修改时间（回读时用）
    remote_updated_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, index=True)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, onupdate=utcnow)

    segments: Mapped[list[TranscriptSegment]] = relationship(
        back_populates="document",
        cascade="all, delete-orphan",
        order_by="TranscriptSegment.position",
    )
    summaries: Mapped[list[SummaryDocument]] = relationship(
        back_populates="document",
        cascade="all, delete-orphan",
        order_by="SummaryDocument.created_at",
    )
    jobs: Mapped[list[Job]] = relationship(back_populates="document")
    evidence: Mapped[list[VideoEvidence]] = relationship(
        back_populates="document",
        cascade="all, delete-orphan",
        order_by="VideoEvidence.start_ms",
    )

    @property
    def has_cover(self) -> bool:
        """对外只说明「有没有封面」，封面文件名属于实现细节，不出后端。"""

        return self.cover_file is not None


class TranscriptSegment(Base):
    __tablename__ = "transcript_segments"
    __table_args__ = (Index("ix_segment_document_position", "document_id", "position"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    document_id: Mapped[str] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"),
        index=True,
    )
    position: Mapped[int] = mapped_column(Integer)
    start_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    end_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    raw_text: Mapped[str] = mapped_column(Text, default="")
    text: Mapped[str] = mapped_column(Text, default="")
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, onupdate=utcnow)

    document: Mapped[Document] = relationship(back_populates="segments")


class JobBatch(Base):
    __tablename__ = "job_batches"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    title: Mapped[str] = mapped_column(String(300), default="批量提取")
    kind: Mapped[str] = mapped_column(String(16), default="url")
    control_status: Mapped[str] = mapped_column(String(16), default="active", index=True)
    expected_count: Mapped[int] = mapped_column(Integer)
    client_request_id: Mapped[str] = mapped_column(String(100), unique=True, index=True)
    request_fingerprint: Mapped[str] = mapped_column(String(64))
    parent_batch_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    # 总结方式：separate = 每条视频各出一份（旧行为）；merge = 整批合成一篇。
    summary_mode: Mapped[str] = mapped_column(String(16), default="separate")
    # 合并稿的名字（用户自己起）；为空时由第一条文案的标题推出来
    summary_title: Mapped[str | None] = mapped_column(String(300), nullable=True)
    # 要并入的已有总结，以及并入方式是新建一份还是覆盖原稿
    summary_target_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    summary_output: Mapped[str] = mapped_column(String(16), default="new")
    # standard = 原总结链路；smart = 总结稿生成 Agent
    summary_agent_mode: Mapped[str] = mapped_column(String(16), default="standard")
    # none / pending / running / done / failed —— 批次子任务跑完后接的那一步
    summary_status: Mapped[str] = mapped_column(String(16), default="none")
    summary_progress: Mapped[int] = mapped_column(Integer, default=0)
    summary_message: Mapped[str | None] = mapped_column(String(500), nullable=True)
    summary_document_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    # 合并总结的累计 token：和每条子任务的总结分开记
    summary_prompt_tokens: Mapped[int] = mapped_column(Integer, default=0)
    summary_completion_tokens: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, index=True)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, onupdate=utcnow)

    jobs: Mapped[list[Job]] = relationship(
        back_populates="batch",
        order_by="Job.batch_position",
    )


class Job(Base):
    __tablename__ = "jobs"
    __table_args__ = (Index("ix_job_batch_position", "batch_id", "batch_position"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    document_id: Mapped[str | None] = mapped_column(
        ForeignKey("documents.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    batch_id: Mapped[str | None] = mapped_column(
        ForeignKey("job_batches.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    batch_position: Mapped[int | None] = mapped_column(Integer, nullable=True)
    display_name: Mapped[str | None] = mapped_column(String(300), nullable=True)
    platform: Mapped[str] = mapped_column(String(32), default="unknown")
    source_type: Mapped[str] = mapped_column(String(16))
    source_value: Mapped[str] = mapped_column(Text)
    mode: Mapped[str] = mapped_column(String(16), default="auto")
    # 用户指定的识别模型（在首页选择）；为空时按 mode 走默认路由。
    requested_model_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # 是否优先使用平台字幕；关闭时跳过字幕，始终用所选模型重新转写。
    prefer_subtitle: Mapped[bool] = mapped_column(Boolean, default=True)
    # 实际使用的识别模型；走平台原生字幕、没有调用模型时为空。
    model_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    model_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    # 文案来源：subtitle（平台/已上传字幕）或 asr（本地识别）。
    transcript_source: Mapped[str | None] = mapped_column(String(16), nullable=True)
    status: Mapped[str] = mapped_column(String(24), default="queued", index=True)
    stage: Mapped[str] = mapped_column(String(32), default="waiting")
    progress: Mapped[int] = mapped_column(Integer, default=0)
    message: Mapped[str] = mapped_column(String(500), default="等待处理")
    error_code: Mapped[str | None] = mapped_column(String(80), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    # 本次任务提交时勾选的总结选项（JSON）；这个版本里恒非空
    summary_options: Mapped[str | None] = mapped_column(Text, nullable=True)
    # 合并/命名：单独一条任务也可以并入已有总结。summary_output = new | overwrite
    summary_title: Mapped[str | None] = mapped_column(String(300), nullable=True)
    summary_target_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    summary_output: Mapped[str] = mapped_column(String(16), default="new")
    # standard = 原总结链路；smart = 总结稿生成 Agent
    summary_agent_mode: Mapped[str] = mapped_column(String(16), default="standard")
    # 需要「按这批素材重新合成一篇」时用的文案 id 列表（JSON 数组）：
    # 换选项重新生成合并稿、或重跑整批总结时用得上，为空表示普通单篇路径
    summary_source_ids: Mapped[str | None] = mapped_column(Text, nullable=True)
    # 生成出的总结稿 id；生成失败或还没生成时为空
    summary_document_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    # 本次总结累计消耗：每次模型调用返回后由 worker 更新，前端轮询显示
    prompt_tokens: Mapped[int] = mapped_column(Integer, default=0)
    completion_tokens: Mapped[int] = mapped_column(Integer, default=0)
    # 各阶段实测耗时（JSON），供预估自我校准
    stage_timings: Mapped[str | None] = mapped_column(Text, nullable=True)
    # 付费门结算：这次用量报给服务端的时间；为空表示还没报（也用来做只报一次的标记）
    usage_reported_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, index=True)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, onupdate=utcnow)

    document: Mapped[Document | None] = relationship(back_populates="jobs")
    batch: Mapped[JobBatch | None] = relationship(back_populates="jobs")

    @property
    def summary_id(self) -> str | None:
        """接口里叫 summary_id 更顺，列名保持 summary_document_id 不动。"""

        return self.summary_document_id


class KnowledgeAskTask(Base):
    """知识询问的后台任务：前端轮询它拿当前步骤与累计 token。"""

    __tablename__ = "knowledge_asks"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    question: Mapped[str] = mapped_column(Text)
    summary_ids: Mapped[str] = mapped_column(Text, default="[]")
    links: Mapped[str] = mapped_column(Text, default="[]")
    agent_mode: Mapped[str] = mapped_column(String(16), default="quick")
    status: Mapped[str] = mapped_column(String(16), default="queued", index=True)
    progress: Mapped[int] = mapped_column(Integer, default=0)
    message: Mapped[str] = mapped_column(String(500), default="等待处理")
    prompt_tokens: Mapped[int] = mapped_column(Integer, default=0)
    completion_tokens: Mapped[int] = mapped_column(Integer, default=0)
    steps_json: Mapped[str] = mapped_column(Text, default="[]")
    result_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, index=True)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, onupdate=utcnow)


class AppSetting(Base):
    __tablename__ = "app_settings"

    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    value: Mapped[str] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, onupdate=utcnow)


class SummaryDocument(Base):
    """AI 总结文档：由一条文案生成，可多份、可编辑、可导出。"""

    __tablename__ = "summary_documents"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    document_id: Mapped[str] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), index=True
    )
    title: Mapped[str] = mapped_column(String(300), default="未命名总结")
    doc_type: Mapped[str] = mapped_column(String(64))
    # 选项快照：当时选了什么永远查得到，不受选项目录后续改动影响
    options: Mapped[str] = mapped_column(Text, default="{}")
    status: Mapped[str] = mapped_column(String(16), default="generating", index=True)
    content_html: Mapped[str] = mapped_column(Text, default="")
    content_markdown: Mapped[str] = mapped_column(Text, default="")
    model: Mapped[str | None] = mapped_column(String(64), nullable=True)
    chunk_count: Mapped[int] = mapped_column(Integer, default=1)
    prompt_tokens: Mapped[int] = mapped_column(Integer, default=0)
    completion_tokens: Mapped[int] = mapped_column(Integer, default=0)
    duration_seconds: Mapped[float] = mapped_column(Float, default=0.0)
    error_code: Mapped[str | None] = mapped_column(String(80), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    # 质量门的一句话结论（审稿通过 / 发现几处问题 / 没审成）；没启用时为空
    review_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Agent 模式的运行痕迹：standard = 原链路，smart = 模型自主选工具
    agent_mode: Mapped[str] = mapped_column(String(16), default="standard")
    agent_trace: Mapped[str] = mapped_column(Text, default="[]")
    quality_report: Mapped[str] = mapped_column(Text, default="{}")
    evidence_count: Mapped[int] = mapped_column(Integer, default=0)
    # 同步状态与 Documents 一套：为空表示还没上传过
    synced_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    remote_updated_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, index=True)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, onupdate=utcnow)

    document: Mapped[Document] = relationship(back_populates="summaries")
    # 这条总结覆盖的全部素材视频：单篇稿只有一条，合并稿有多条。
    # document_id 仍然保留（老代码、云端同步都靠它），指向其中第一条。
    sources: Mapped[list[SummarySource]] = relationship(
        back_populates="summary",
        cascade="all, delete-orphan",
        order_by="SummarySource.position",
        lazy="selectin",
    )
    revisions: Mapped[list[SummaryRevision]] = relationship(
        back_populates="summary",
        cascade="all, delete-orphan",
        order_by="SummaryRevision.created_at",
    )

    @property
    def source_count(self) -> int:
        # 老库在补关系之前可能是空的；对外至少算一条，别把历史稿显示成「0 条」
        return max(1, len(self.sources))


class SummarySource(Base):
    """总结稿与素材文案的多对多关系。"""

    __tablename__ = "summary_sources"
    __table_args__ = (
        UniqueConstraint("summary_id", "document_id", name="uq_summary_source_document"),
        Index("ix_summary_source_order", "summary_id", "position"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    summary_id: Mapped[str] = mapped_column(
        ForeignKey("summary_documents.id", ondelete="CASCADE"), index=True
    )
    document_id: Mapped[str] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), index=True
    )
    position: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)

    summary: Mapped[SummaryDocument] = relationship(back_populates="sources")
    document: Mapped[Document] = relationship()


class SummaryRevision(Base):
    """覆盖式合并前留下的上一版正文：只留最近一版，够用户反悔就行。"""

    __tablename__ = "summary_revisions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    summary_id: Mapped[str] = mapped_column(
        ForeignKey("summary_documents.id", ondelete="CASCADE"), index=True
    )
    title: Mapped[str] = mapped_column(String(300), default="")
    content_html: Mapped[str] = mapped_column(Text, default="")
    content_markdown: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)

    summary: Mapped[SummaryDocument] = relationship(back_populates="revisions")


class SyncDeletion(Base):
    """本机删掉的东西：云端要跟着标记删除，所以删除也得留一条待上传的记录。"""

    __tablename__ = "sync_deletions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    kind: Mapped[str] = mapped_column(String(16))  # document | summary
    remote_key: Mapped[str] = mapped_column(String(64), index=True)
    deleted_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    synced_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)


class SyncMeta(Base):
    """同步状态的小键值表：上次推送时间、上次错误原因等。"""

    __tablename__ = "sync_meta"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(Text, default="")
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, onupdate=utcnow)


class PromptTemplate(Base):
    """常用提示词：用户把「补充要求」里顺手写成的小抄留一份，下次直接勾选。

    只存本机，跟着这台电脑走（文案库、总结文档也都是这个路子）。名字唯一：
    同名再存一次就是改内容，免得列表里堆一串看不出差别的重复项。
    """

    __tablename__ = "prompt_templates"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(30), unique=True)
    content: Mapped[str] = mapped_column(Text)
    use_count: Mapped[int] = mapped_column(Integer, default=0)
    # 为空表示还没用过：列表按「用过的时间」倒排，常用的一直浮在上面
    last_used_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, onupdate=utcnow)


class VideoEvidence(Base):
    """视频证据片段：转写、画面 OCR 或其它可引用的观察。

    转写片段仍以 TranscriptSegment 为准；这张表只存“额外证据”，目前主要是从
    本地视频抽出的关键帧 OCR。它让总结和知识问询可以引用画面里出现的文字，
    而不必把原始视频长期留在本机。
    """

    __tablename__ = "video_evidence"
    __table_args__ = (Index("ix_video_evidence_document_time", "document_id", "start_ms"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    document_id: Mapped[str] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), index=True
    )
    kind: Mapped[str] = mapped_column(String(24), default="frame_ocr")
    text: Mapped[str] = mapped_column(Text, default="")
    start_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    end_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    confidence: Mapped[float] = mapped_column(Float, default=1.0)
    meta: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)

    document: Mapped[Document] = relationship(back_populates="evidence")


class MemoryItem(Base):
    """Agent 长期记忆。

    candidate 是 Agent 提议、等待用户确认的记忆；active 才会参与后续任务。
    scope=global 的记忆跨视频生效，scope=document 的记忆只服务某条视频。
    """

    __tablename__ = "memory_items"
    __table_args__ = (
        Index("ix_memory_scope_status", "scope", "scope_ref", "status"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    kind: Mapped[str] = mapped_column(String(24), default="preference")
    scope: Mapped[str] = mapped_column(String(16), default="global")
    scope_ref: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    content: Mapped[str] = mapped_column(Text)
    source_document_id: Mapped[str | None] = mapped_column(
        ForeignKey("documents.id", ondelete="SET NULL"), nullable=True
    )
    confidence: Mapped[float] = mapped_column(Float, default=0.7)
    status: Mapped[str] = mapped_column(String(16), default="candidate", index=True)
    use_count: Mapped[int] = mapped_column(Integer, default=0)
    last_used_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utcnow, onupdate=utcnow
    )
