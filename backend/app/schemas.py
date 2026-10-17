from __future__ import annotations

from datetime import datetime
from typing import Generic, Literal, TypeVar
from urllib.parse import urlparse

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.domain.summary_options import SummaryOptions, parse_summary_options
from app.infrastructure.model_catalog import public_model_name
from app.infrastructure.provider_catalog import DEFAULT_PROVIDER_ID, get_provider

T = TypeVar("T")


class Page(BaseModel, Generic[T]):
    """分页响应：一页数据 + 下一页游标。

    `next_cursor` 为 None 表示已经到底。前端不要自己拼游标，原样回传即可。
    """

    items: list[T]
    next_cursor: str | None = None


class SummaryOptionsPayload(BaseModel):
    """提交任务与重新生成时用的总结选项。

    字段缺省即用默认值；取值非法（比如章节 id 拼错）直接 422，不等到生成时才失败。
    文档类型不在这里——由模型读完成稿自己判断。
    """

    sections: list[str] | None = None
    # 呈现方式：数据表 / 待办清单 / 关键指标 / 术语表 / 常见问答 / 金句卡 / 章节小结
    # 留空表示「纯段落」，不回落默认值
    elements: list[str] | None = None
    # 默认最详尽：默认行为是完整保留内容，想短的用户自己往下选
    detail: str = "deep"
    timestamps: str = "key"
    tone: str = "neutral"
    language: str = "zh"
    extras: list[str] = Field(default_factory=list)
    # 用户自己填的补充要求（可选，最多 500 字），用来指导模型但不推翻结构要求
    custom_prompt: str = ""

    @model_validator(mode="after")
    def _validate_option_ids(self) -> SummaryOptionsPayload:
        parse_summary_options(self.model_dump(exclude_none=True))
        return self

    def to_options(self) -> SummaryOptions:
        return parse_summary_options(self.model_dump(exclude_none=True))


class JobCreate(BaseModel):
    source_type: Literal["url", "file"]
    source: str = Field(min_length=1, max_length=4000)
    mode: Literal["auto", "fast", "accurate"] = "auto"
    # 指定用哪个识别模型（首页选择）；留空时按 mode 自动挑选。
    model_id: str | None = Field(default=None, max_length=64)
    # 是否优先使用平台字幕；关掉后跳过字幕，始终用所选模型重新转写。
    prefer_subtitle: bool = True
    # 总结选项：这个版本里总结是必做步骤，所以没有「要不要总结」的开关
    summary_options: SummaryOptionsPayload = Field(default_factory=SummaryOptionsPayload)
    # 合并 / 命名：给了 summary_target_id 就把这条视频并进那份已有总结
    summary_title: str | None = Field(default=None, max_length=300)
    summary_target_id: str | None = Field(default=None, max_length=36)
    # new = 另存一份新稿；overwrite = 覆盖目标稿（覆盖前自动留一版可恢复的旧稿）
    summary_output: Literal["new", "overwrite"] = "new"
    # standard = 原总结链路；smart = 总结生成 Agent
    summary_agent_mode: Literal["standard", "smart"] = "standard"

    @field_validator("source")
    @classmethod
    def strip_source(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("链接或文件路径不能为空")
        return value

    @field_validator("summary_title")
    @classmethod
    def strip_title(cls, value: str | None) -> str | None:
        text = (value or "").strip()
        return text or None


class JobRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    document_id: str | None
    batch_id: str | None
    batch_position: int | None
    display_name: str | None
    platform: str
    source_type: str
    source_value: str
    mode: str
    requested_model_id: str | None
    model_id: str | None
    model_name: str | None
    transcript_source: str | None
    status: str
    stage: str
    progress: int
    message: str
    error_code: str | None
    error_message: str | None
    # 生成出的总结文档 id；还没生成或生成失败时为空
    summary_id: str | None = None
    summary_agent_mode: str = "standard"
    # 本次总结累计消耗；生成中会随每次模型调用刷新
    prompt_tokens: int = 0
    completion_tokens: int = 0
    # 端到端剩余时间预估（秒）；任务已结束或算不出来时为空
    remaining_seconds: float | None = None
    created_at: datetime
    updated_at: datetime

    @model_validator(mode="after")
    def _hide_model_name(self) -> JobRead:
        """任务里也只露模型的序号。

        老任务库里存的是「SenseVoice Small（极速文本）」这类快照名，这里按模型编号
        换成序号；编号也对不上（模型下架过）就统一说「识别模型」。
        """

        self.model_name = public_model_name(
            self.model_id or self.requested_model_id, self.model_name
        )
        return self


class JobBatchPreflightRequest(BaseModel):
    sources: list[str] = Field(min_length=1, max_length=50)
    summary_options: SummaryOptionsPayload = Field(default_factory=SummaryOptionsPayload)
    # separate = 每条视频各出一份总结（默认）；merge = 整批合成一篇
    summary_mode: Literal["separate", "merge"] = "separate"
    summary_title: str | None = Field(default=None, max_length=300)
    summary_target_id: str | None = Field(default=None, max_length=36)
    summary_output: Literal["new", "overwrite"] = "new"
    summary_agent_mode: Literal["standard", "smart"] = "standard"

    @field_validator("summary_title")
    @classmethod
    def strip_batch_title(cls, value: str | None) -> str | None:
        text = (value or "").strip()
        return text or None


class JobBatchCreate(JobBatchPreflightRequest):
    title: str | None = Field(default=None, min_length=1, max_length=300)
    mode: Literal["auto", "fast", "accurate"] = "auto"
    model_id: str | None = Field(default=None, max_length=64)
    prefer_subtitle: bool = True
    client_request_id: str = Field(min_length=8, max_length=100)


class JobBatchPreflightItem(BaseModel):
    position: int
    raw_source: str
    normalized_source: str | None
    platform: str
    status: Literal["valid", "duplicate", "unsupported"]
    message: str


class JobBatchPreflightRead(BaseModel):
    total_count: int
    valid_count: int
    duplicate_count: int
    unsupported_count: int
    can_submit: bool
    items: list[JobBatchPreflightItem]
    # 提交时还不知道视频时长，所以给的是粗略区间（总秒数 + 上浮后的上限）
    estimate: dict[str, float] = Field(default_factory=dict)
    estimated_tokens: int = 0
    # DeepSeek 是否可用：没配 Key 时 can_submit 会被压成 False 并给出原因
    summary_ready: bool = True
    summary_error: str | None = None


class SummaryRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    document_id: str
    title: str
    doc_type: str
    status: str
    model: str | None = None
    chunk_count: int
    prompt_tokens: int
    completion_tokens: int
    duration_seconds: float
    error_code: str | None = None
    error_message: str | None = None
    # 质量门的一句话结论（审稿通过 / 发现几处问题 / 没审成）
    review_note: str | None = None
    agent_mode: str = "standard"
    evidence_count: int = 0
    # 这篇稿覆盖了几条视频：1 = 单篇稿，>1 = 合并稿
    source_count: int = 1
    # 列表里要显示「这篇稿的名字 + 它来自哪条视频」
    source_title: str = ""
    platform: str = "unknown"
    created_at: datetime
    updated_at: datetime


class SummarySourceRead(BaseModel):
    """合并稿里的一条素材视频。"""

    document_id: str
    title: str
    platform: str = "unknown"
    duration_seconds: float | None = None
    word_count: int = 0


class SummaryDetail(SummaryRead):
    content_html: str
    content_markdown: str
    options: dict
    # 来源信息：这份总结是从哪条文案生成的
    document_title: str = ""
    platform: str = "unknown"
    sources: list[SummarySourceRead] = Field(default_factory=list)
    # 覆盖式合并会留一版旧稿；有值时编辑页给出「恢复上一版」
    has_previous_version: bool = False
    # Agent 的决策轨迹与质量报告：标准链路为空
    agent_trace: list[dict] = Field(default_factory=list)
    quality_report: dict = Field(default_factory=dict)


class SummaryContentWrite(BaseModel):
    """富文本正文：编辑页保存的就是这段 HTML。"""

    html: str = Field(min_length=1, max_length=2_000_000)


class SummaryTitleWrite(BaseModel):
    title: str = Field(min_length=1, max_length=300)

    @field_validator("title")
    @classmethod
    def strip_title(cls, value: str) -> str:
        text = value.strip()
        if not text:
            raise ValueError("总结稿名称不能为空")
        return text


class SummaryRegenerateRequest(BaseModel):
    summary_options: SummaryOptionsPayload = Field(default_factory=SummaryOptionsPayload)
    summary_agent_mode: Literal["standard", "smart"] = "standard"


class SummaryStatusRead(BaseModel):
    ready: bool
    model: str
    env_file: str
    message: str
    # 选中的服务商与当前生效的接口地址：界面拿它显示「总结由谁生成」和申请 Key 的入口
    provider: str = DEFAULT_PROVIDER_ID
    provider_label: str = ""
    base_url: str = ""
    key_url: str | None = None


class KnowledgeAskRequest(BaseModel):
    """知识询问：问题 + 必须选中的素材（总结稿和/或视频链接）。"""

    question: str = Field(min_length=1, max_length=2000)
    summary_ids: list[str] = Field(default_factory=list, max_length=20)
    links: list[str] = Field(default_factory=list, max_length=20)
    # quick = 原 BM25 Agent；deep = 证据/画面/记忆增强的深研 Agent
    agent_mode: Literal["quick", "deep"] = "quick"

    @field_validator("question")
    @classmethod
    def strip_question(cls, value: str) -> str:
        text = value.strip()
        if not text:
            raise ValueError("问题不能为空")
        return text


class KnowledgeSourceRead(BaseModel):
    id: str
    kind: Literal["summary", "video"]
    title: str
    # 总结稿 id 或文案 id：界面据此给「打开」链接
    ref: str
    platform: str = "unknown"
    source_count: int = 1
    word_count: int = 0


class KnowledgeCitationRead(BaseModel):
    source_id: str
    title: str
    kind: str
    timecode: str | None = None


class KnowledgeStepRead(BaseModel):
    label: str
    detail: str


class KnowledgeAnswerRead(BaseModel):
    answer: str
    answer_html: str
    sources: list[KnowledgeSourceRead]
    citations: list[KnowledgeCitationRead]
    conflicts: list[str]
    review_note: str = ""
    steps: list[KnowledgeStepRead]
    prompt_tokens: int = 0
    completion_tokens: int = 0
    duration_seconds: float = 0.0
    rounds: int = 1
    agent_mode: str = "quick"
    evidence: list[dict] = Field(default_factory=list)
    memory_used: list[str] = Field(default_factory=list)
    fallback_notes: list[str] = Field(default_factory=list)


class KnowledgePreflightRead(BaseModel):
    """提问前的粗估：区间用于让用户知道量级，最终以任务累计 usage 为准。"""

    estimated_prompt_tokens: int
    estimated_completion_tokens: int
    estimated_low_tokens: int
    estimated_high_tokens: int
    estimated_total_tokens: int
    source_count: int = 0
    word_count: int = 0
    note: str = "粗估，实际取决于 Agent 的检索轮数"


class KnowledgeTaskRead(BaseModel):
    id: str
    status: Literal["queued", "running", "done", "failed"]
    progress: int
    message: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    steps: list[KnowledgeStepRead] = Field(default_factory=list)
    result: KnowledgeAnswerRead | None = None
    error_message: str | None = None
    created_at: datetime
    updated_at: datetime


class MemoryItemRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    kind: str
    scope: str
    scope_ref: str | None = None
    content: str
    source_document_id: str | None = None
    confidence: float
    status: str
    use_count: int
    last_used_at: datetime | None = None
    created_at: datetime


class SummaryProviderRead(BaseModel):
    """一个服务商预设：选中后界面自动带出接口地址与默认模型。"""

    id: str
    label: str
    base_url: str
    model: str
    key_url: str | None = None
    hint: str = ""


class SummaryProviderCatalogRead(BaseModel):
    default: str
    providers: list[SummaryProviderRead]


class ApiKeyCheckRead(BaseModel):
    """校验结果。`models` 是接口顺手报回来的可用模型，界面拿来给模型名做候选。"""

    ok: bool
    message: str
    models: list[str] = Field(default_factory=list)


class JobBatchRead(BaseModel):
    id: str
    title: str
    kind: str
    control_status: str
    status: str
    progress: int
    total_count: int
    queued_count: int
    running_count: int
    completed_count: int
    failed_count: int
    cancelled_count: int
    parent_batch_id: str | None
    # 合并总结的进度与结果：separate 模式下 summary_status 恒为 none
    summary_mode: str = "separate"
    summary_title: str | None = None
    summary_status: str = "none"
    summary_progress: int = 0
    summary_message: str | None = None
    summary_id: str | None = None
    summary_prompt_tokens: int = 0
    summary_completion_tokens: int = 0
    summary_target_id: str | None = None
    summary_output: str = "new"
    summary_agent_mode: str = "standard"
    created_at: datetime
    updated_at: datetime


class JobBatchDetailRead(JobBatchRead):
    jobs: list[JobRead]


class SegmentWrite(BaseModel):
    id: int | None = None
    position: int = Field(ge=0)
    start_ms: int | None = Field(default=None, ge=0)
    end_ms: int | None = Field(default=None, ge=0)
    text: str = ""


class SegmentRead(SegmentWrite):
    model_config = ConfigDict(from_attributes=True)

    id: int
    raw_text: str


class DocumentSummaryDigest(BaseModel):
    """一条文案的最新成稿总结 + 一共几份。"""

    id: str
    title: str
    count: int


class DocumentSummaryVersion(BaseModel):
    """同一条文案的某一份成稿；重新生成会产出多份，供编辑页切换。"""

    model_config = ConfigDict(from_attributes=True)

    id: str
    title: str
    created_at: datetime


class DocumentRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    title: str
    platform: str
    source_type: str
    source_value: str
    # 'single' | 'batch'：这条文案来自单条提取还是批量提取
    source_kind: str = "single"
    status: str
    duration_seconds: float | None
    word_count: int
    # 正文形态：False = 字幕原样一行一句，True = 智能分句整理过的自然段（段落之间空行）。
    # 由保存正文的两个入口各自维护，前端据此决定正文怎么排版。
    paragraph_body: bool = False
    # 来源作品的元信息：作者与封面（封面由 /api/documents/{id}/cover 提供）
    uploader: str | None = None
    has_cover: bool = False
    # 「总结文档」栏目：行里两个入口（看总结稿 / 看文案）都靠它。
    # 这条文案还没出稿时为空——那种文案不列在栏目的列表接口里。
    summary: DocumentSummaryDigest | None = None
    created_at: datetime
    updated_at: datetime


class DocumentTitleRead(BaseModel):
    """只有 id 与标题的轻量表示，给任务/批次行反查标题用。"""

    model_config = ConfigDict(from_attributes=True)

    id: str
    title: str


class AuthorSummary(BaseModel):
    """文案库里的作者聚合：一位作者一条。"""

    name: str
    count: int
    total_words: int
    # 时间跨度：第一次与最近一次提取这个作者的作品
    first_at: datetime
    latest_at: datetime


class AuthorPage(BaseModel):
    """作者列表：封顶返回 + 总数，界面据此说明「只显示了前 N 位」。"""

    items: list[AuthorSummary]
    total: int


class DocumentDetail(DocumentRead):
    segments: list[SegmentRead]
    # 来源作品介绍，通常比标题长，只在详情里给
    description: str | None = None
    # 原始音轨是否还留在本机（由设置里的「保留原始音视频」决定）；
    # 没保留时前端不渲染播放器，也不要去请求媒体接口。
    media_available: bool = False


class DocumentUpdate(BaseModel):
    """可改的文案属性：目前只有标题。"""

    title: str | None = Field(default=None, min_length=1, max_length=300)


class SegmentsReplace(BaseModel):
    segments: list[SegmentWrite]


class BodyWrite(BaseModel):
    """整篇正文：一行一条分段，段落之间以空行分隔（空行只作排版）。"""

    text: str = Field(min_length=1, max_length=2_000_000)


class PolishRead(BaseModel):
    """智能分句的结果：整理后的分段已经落库，附带新文案与界面说明用的统计。"""

    text: str
    # 整理后的自然段数量与句子数量，用于界面上的说明文字
    paragraphs: int
    sentences: int
    # 合并掉的滚动重复条目数（0 表示没有发现重复）
    merged: int
    # 是否调用了标点模型（正文本来就带标点时是 false）
    punctuated: bool
    # 整理直接写回后的文案：前端拿它替换当前文档，不用再走一遍保存
    document: DocumentDetail


class SettingPatch(BaseModel):
    theme: Literal["system", "light", "dark"] | None = None
    default_model: str | None = Field(default=None, max_length=64)
    prefer_subtitle: bool | None = None
    keep_media: bool | None = None
    storage_path: str | None = Field(default=None, max_length=1000)
    # 兜底解析接口的 API Key：只写不读（保存后接口只回传「是否已配置」），空串表示清除
    fallback_api_key: str | None = Field(default=None, max_length=200)
    # 总结（AI 总结）的 API Key：只写不读，空串表示清除
    deepseek_api_key: str | None = Field(default=None, max_length=200)
    # 总结用的服务商：留空表示回到默认的 DeepSeek
    summary_provider: str | None = Field(default=None, max_length=32)
    # 接口地址与模型名：留空表示跟随所选服务商的预设（默认服务商则跟随 .env.local）
    summary_base_url: str | None = Field(default=None, max_length=300)
    summary_model: str | None = Field(default=None, max_length=120)
    # 是否在启动时自动查新版本；ignored_version 是「跳过此版本」记下的版本号，空串表示恢复提示
    auto_check_update: bool | None = None
    ignored_version: str | None = Field(default=None, max_length=32)

    @field_validator("summary_provider")
    @classmethod
    def _known_provider(cls, value: str | None) -> str | None:
        """服务商只能是清单里有的；空串代表回到默认。"""

        if value is None or not value.strip():
            return "" if value is not None else None
        provider_id = value.strip()
        if get_provider(provider_id) is None:
            raise ValueError(f"未知的服务商：{provider_id}")
        return provider_id

    @field_validator("summary_base_url")
    @classmethod
    def _http_endpoint(cls, value: str | None) -> str | None:
        """接口地址必须是带协议的完整地址；末尾斜杠没有意义，统一去掉。"""

        if value is None:
            return None
        endpoint = value.strip().rstrip("/")
        if not endpoint:
            return ""
        # 允许本地地址（http://127.0.0.1:11434/v1），所以只校验协议与主机段
        parsed = urlparse(endpoint)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("接口地址要以 http:// 或 https:// 开头，例如 https://api.deepseek.com")
        return endpoint

    @field_validator("summary_model")
    @classmethod
    def _trimmed_model(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return value.strip()


class CookieWrite(BaseModel):
    """用户粘贴的 Cookie 原文；后端只保存加密结果，永不回传内容。"""

    cookie: str = Field(min_length=1, max_length=200_000)


class CookieStatusRead(BaseModel):
    platform: str
    configured: bool
    entries: int
    updated_at: float | None
    # False 表示该平台的凭据可选：不配置也能用，配置后支持会员或登录可见内容。
    required: bool = True


class LoginStatusRead(BaseModel):
    """浏览器助手会话状态；获取成功后 Cookie 会直接写入加密存储。"""

    platform: str
    mode: Literal["guest", "login"]
    status: Literal["idle", "running", "saved", "failed", "cancelled"]
    message: str
    entries: int


class InstallProgressRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    model_id: str
    action: str
    status: str
    percent: int
    downloaded_bytes: int
    total_bytes: int
    file_name: str
    completed_files: int
    total_files: int
    message: str
    error: str | None
    updated_at: float


class ModelStatusRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    engine: str
    tier: str
    description: str
    languages: str
    recommended: bool
    note: str | None
    state: Literal["ready", "missing", "partial", "broken", "installing"]
    path: str | None
    installed_bytes: int
    approx_bytes: int
    missing_files: list[str]
    message: str
    source: str | None
    engine_ready: bool
    progress: InstallProgressRead | None


class EngineStatusRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    engine: str
    package_ready: bool
    model_ready: bool
    ready: bool
    active_model: str | None
    specs: list[str]


class ModelStorageRead(BaseModel):
    models_root: str
    total_bytes: int
    disk_free_bytes: int | None


class ModelCatalogRead(BaseModel):
    storage: ModelStorageRead
    engines: list[EngineStatusRead]
    models: list[ModelStatusRead]
    active_tasks: list[InstallProgressRead]


class UpdateAssetRead(BaseModel):
    """Release 里的下载资产：只挑 Windows 免安装包（zip）。"""

    name: str
    size: int
    url: str


class UpdateReleaseRead(BaseModel):
    version: str
    tag: str
    name: str
    # Release 正文（markdown 原文），由界面自行截断展示
    notes: str
    published_at: str
    page_url: str
    asset: UpdateAssetRead | None = None


class UpdateProgressRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    version: str
    file_name: str
    status: str
    percent: int
    downloaded_bytes: int
    total_bytes: int
    path: str
    message: str
    error: str | None = None
    updated_at: float


class UpdatePackageRead(BaseModel):
    """已经下载到本机的更新包；重启程序后依然在。"""

    file_name: str
    version: str
    size: int
    path: str


class UpdateStateRead(BaseModel):
    current_version: str
    # 打包版才谈得上「替换程序目录」；开发模式只展示版本与提示
    packaged: bool
    latest: UpdateReleaseRead | None = None
    # 已经按 ignored_version 过滤过的结论：界面直接用它决定要不要提示
    has_update: bool = False
    ignored_version: str = ""
    checked_at: float | None = None
    error: str | None = None
    auto_check: bool = True
    download: UpdateProgressRead | None = None
    package: UpdatePackageRead | None = None


class PromptTemplateWrite(BaseModel):
    """存一条常用提示词。名字撞车就是覆盖内容，所以这里没有单独的「更新」语义。

    这里的长度上限故意放宽：真正的上限（名字 30 字、内容 500 字）在应用层校验，
    好给出人话的错误提示；这一层只挡住明显畸形的请求体。
    """

    name: str = Field(max_length=200)
    content: str = Field(max_length=4000)


class PromptTemplatePatch(BaseModel):
    """改名或改内容；不传的字段原样保留。"""

    name: str | None = Field(default=None, max_length=200)
    content: str | None = Field(default=None, max_length=4000)


class PromptTemplateRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    content: str
    use_count: int
    last_used_at: datetime | None = None
    created_at: datetime
    updated_at: datetime
