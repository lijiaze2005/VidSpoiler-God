/**
 * 列表接口的分页响应。
 *
 * `next_cursor` 为 null 表示已经到底；前端不要自己拼游标，把它原样回传即可。
 */
export interface Page<T> {
  items: T[]
  next_cursor: string | null
}

export type JobStatus = 'queued' | 'running' | 'completed' | 'failed' | 'cancelled'
export type SummaryAgentMode = 'standard' | 'smart'
export type KnowledgeAgentMode = 'quick' | 'deep'

export interface AgentTraceStep {
  index: number
  action: string
  label: string
  detail: string
  reason?: string
  from_model?: boolean
}

export interface AgentEvidence {
  id: string
  source_id: string
  source_ref: string
  title: string
  platform: string
  kind: string
  text: string
  timecode: string | null
  confidence: number
}

export interface AgentQualityReport {
  agent_mode?: SummaryAgentMode
  evidence_count?: number
  visual_evidence_count?: number
  memory_used?: string[]
  fallback_used?: boolean
  review_note?: string
  issues?: string[]
  notes?: string[]
}

export interface AgentMemoryItem {
  id: string
  kind: 'preference' | 'fact' | 'risk' | 'decision' | string
  scope: 'global' | 'document' | 'series' | string
  scope_ref: string | null
  content: string
  source_document_id: string | null
  confidence: number
  status: 'candidate' | 'active' | string
  use_count: number
  last_used_at: string | null
  created_at: string
}

export interface Job {
  id: string
  document_id: string | null
  batch_id: string | null
  batch_position: number | null
  display_name: string | null
  platform: string
  source_type: 'url' | 'file'
  source_value: string
  mode: 'auto' | 'fast' | 'accurate'
  /** 创建任务时在首页指定的模型；为空表示按 mode 走默认路由。 */
  requested_model_id: string | null
  model_id: string | null
  model_name: string | null
  transcript_source: 'subtitle' | 'asr' | null
  status: JobStatus
  stage: string
  progress: number
  message: string
  error_code: string | null
  error_message: string | null
  /** 这条任务生成的总结文档 id；还没生成或生成失败时为空。 */
  summary_id: string | null
  /** standard = 原总结链路；smart = Agent 自主选工具 */
  summary_agent_mode: SummaryAgentMode
  /** 本次总结累计消耗；生成中随每次模型调用刷新。 */
  prompt_tokens: number
  completion_tokens: number
  /** 端到端剩余时间预估（秒）；任务已结束或算不出来时为空。 */
  remaining_seconds: number | null
  created_at: string
  updated_at: string
}

export type JobBatchStatus = 'queued' | 'running' | 'paused' | 'completed' | 'partial_failed' | 'failed' | 'cancelled'

export interface JobBatchPreflightItem {
  position: number
  raw_source: string
  normalized_source: string | null
  platform: string
  status: 'valid' | 'duplicate' | 'unsupported'
  message: string
}

export interface JobBatchPreflight {
  total_count: number
  valid_count: number
  duplicate_count: number
  unsupported_count: number
  can_submit: boolean
  items: JobBatchPreflightItem[]
  /** 提交前只能粗估：还不知道视频时长，界面要标明「解析后会更新」。 */
  estimate: { total_seconds: number; total_high_seconds: number }
  estimated_tokens: number
  summary_ready: boolean
  summary_error: string | null
}

/** 提交任务时的合并设置：分别出稿，或合成一篇 / 并入已有总结。 */
export interface MergeSummarySettings {
  summary_mode: 'separate' | 'merge'
  summary_title: string | null
  summary_target_id: string | null
  summary_output: 'new' | 'overwrite'
}

export interface JobBatch {
  id: string
  title: string
  kind: string
  control_status: 'active' | 'paused' | 'cancelled'
  status: JobBatchStatus
  progress: number
  total_count: number
  queued_count: number
  running_count: number
  completed_count: number
  failed_count: number
  cancelled_count: number
  parent_batch_id: string | null
  /** separate = 每条各出一份；merge = 整批合成一篇。 */
  summary_mode: 'separate' | 'merge'
  /** 合并稿的名字（用户填的）；为空时后端按第一条视频推出来。 */
  summary_title: string | null
  /** none / pending / running / done / failed */
  summary_status: 'none' | 'pending' | 'running' | 'done' | 'failed'
  summary_progress: number
  summary_message: string | null
  /** 合并总结生成后的稿子 id。 */
  summary_id: string | null
  /** 合并总结的累计消耗；子任务的用量记在各自的 Job 上。 */
  summary_prompt_tokens: number
  summary_completion_tokens: number
  summary_target_id: string | null
  summary_output: 'new' | 'overwrite'
  summary_agent_mode: SummaryAgentMode
  created_at: string
  updated_at: string
}

export interface JobBatchDetail extends JobBatch {
  jobs: Job[]
}

/** 「总结文档」栏目里一行要用的一点总结稿信息：最新那份成稿 + 一共几份。 */
export interface DocumentSummaryDigest {
  id: string
  title: string
  count: number
}

/** 同一条文案的某一份成稿；重新生成会产出多份，编辑页据此切换版本。 */
export interface DocumentSummaryVersion {
  id: string
  title: string
  created_at: string
}

export interface DocumentSummary {
  id: string
  title: string
  platform: string
  source_type: string
  source_value: string
  /** 单条提取还是批量提取来的；列表用它标注来源。 */
  source_kind: 'single' | 'batch'
  /** processing = 提取中，draft = 提取完成；历史数据里可能残留已废弃的 reviewed / exported。 */
  status: 'processing' | 'draft'
  duration_seconds: number | null
  word_count: number
  /** 来源作品作者；本地文件没有。 */
  uploader: string | null
  /** 是否存了封面图，图片由 /api/documents/{id}/cover 提供。 */
  has_cover: boolean
  /** 最新那份成稿总结；为空表示这条还没出稿（那种文案不列在这个栏目里）。 */
  summary: DocumentSummaryDigest | null
  created_at: string
  updated_at: string
}

/** 只含 id 与标题的轻量文档表示；任务行、批次行按它反查标题。 */
export interface DocumentTitle {
  id: string
  title: string
}

/** 文案库里的作者聚合：一位作者一条。 */
export interface AuthorSummary {
  name: string
  count: number
  total_words: number
  /** 第一次与最近一次提取这位作者的作品。 */
  first_at: string
  latest_at: string
}

/** 作者列表：封顶返回 + 总数，界面据此说明「只显示了前 N 位」。 */
export interface AuthorPage {
  items: AuthorSummary[]
  total: number
}

export interface TranscriptSegment {
  id: number
  position: number
  start_ms: number | null
  end_ms: number | null
  raw_text: string
  text: string
}

export interface DocumentDetail extends DocumentSummary {
  segments: TranscriptSegment[]
  /** 来源作品介绍，通常比标题长；没有就是 null。 */
  description: string | null
  /**
   * 正文形态：false = 一行一句，true = 「智能分句」整理过的自然段（段落之间空行）。
   * 一条分段就是一块正文，这个标记只决定段落之间是否空行。
   */
  paragraph_body: boolean
  /** 原始音轨是否还留在本机；false 时编辑页不渲染播放器。 */
  media_available: boolean
}

/** 智能分句的结果：整理后的分段已经落库，document 是可直接替换的新文案。 */
export interface PolishedText {
  text: string
  /** 整理后的自然段数量与句子数量，用于界面上的说明文字。 */
  paragraphs: number
  sentences: number
  /** 合并掉的滚动重复条目数；0 表示没有发现重复。 */
  merged: number
  /** 是否调用了标点模型；正文本来就带标点时为 false。 */
  punctuated: boolean
  document: DocumentDetail
}

/**
 * 进入编辑页时带上的位置信息。
 *
 * 编辑页可能从工作台、文案库或任务队列打开，返回按钮要回到真正来的地方，
 * 而不是一律回到文案库。直接打开链接时没有这份信息，退回文案库。
 */
export interface EditorNavState {
  from?: string
  label?: string
}

export interface Connector {
  id: string
  name: string
  status: 'ready' | 'needs_setup' | 'planned'
  detail: string
}

/** 平台登录 Cookie 的配置状态；内容本身不会回传到前端。 */
export interface CredentialStatus {
  platform: string
  configured: boolean
  /** false 表示凭据可选：不配置也能用，配置后支持会员或登录可见内容（如 B站）。 */
  required: boolean
  entries: number
  updated_at: number | null
}

/**
 * 浏览器助手会话状态。
 * guest：打开浏览器取游客身份，用户无需操作；login：等待用户扫码登录。
 */
export interface LoginStatus {
  platform: string
  mode: 'guest' | 'login'
  status: 'idle' | 'running' | 'saved' | 'failed' | 'cancelled'
  message: string
  entries: number
}

export interface AppSettings {
  theme: 'system' | 'light' | 'dark'
  /** 新建任务时默认选中的识别模型 id。 */
  default_model: string
  /** 是否优先使用平台字幕；关掉后始终用所选模型重新转写。 */
  prefer_subtitle: boolean
  keep_media: boolean
  storage_path: string
  /** 兜底解析接口的 API Key 是否已配置；明文只写不读，后端不会回传。 */
  fallback_api_key_set: boolean
  /** 已配置的 Key 长度（仅用于界面黑点占位，不回传明文）。 */
  fallback_api_key_length: number
  /** 仅提交时使用：写入兜底解析的 API Key（空串表示清除）；读取设置时不会返回。 */
  fallback_api_key?: string
  /** 保存总结 Key 时后端顺手做的校验结果（只在这一步返回） */
  summary_key_check?: ApiKeyCheck | null
  /** 总结用的服务商 id（见 /api/summary-providers），默认 deepseek。 */
  summary_provider: string
  /** 当前生效的接口地址：用户手填的优先，否则跟随服务商预设 / .env.local。 */
  summary_base_url: string
  /** 当前生效的模型名。 */
  summary_model: string
  /** 地址与模型是不是用户手填的（false 表示还能跟随预设 / 环境变量变化）。 */
  summary_base_url_custom: boolean
  summary_model_custom: boolean
  /** 总结（AI 总结）API Key 是否已配置；明文只写不读。 */
  deepseek_api_key_set: boolean
  /** 已配置的 Key 长度（仅用于界面黑点占位，不回传明文）。 */
  deepseek_api_key_length: number
  /** 仅提交时使用：写入总结用的 API Key（空串表示清除）；读取设置时不会返回。 */
  deepseek_api_key?: string
  /** 启动时自动查一次新版本；关闭后连一次请求都不会发出去。 */
  auto_check_update: boolean
  /** 点过「跳过此版本」记下的版本号，空串表示正常提示。 */
  ignored_version: string
}

/** Release 里的下载资产，后端只挑 Windows 免安装包（zip）。 */
export interface UpdateAsset {
  name: string
  size: number
  url: string
}

export interface UpdateRelease {
  version: string
  tag: string
  name: string
  /** Release 正文（markdown 原文），由界面决定怎么展示。 */
  notes: string
  published_at: string
  page_url: string
  asset: UpdateAsset | null
}

export interface UpdateProgress {
  version: string
  file_name: string
  status: 'pending' | 'running' | 'verifying' | 'cancelling' | 'ready' | 'failed' | 'cancelled'
  percent: number
  downloaded_bytes: number
  total_bytes: number
  path: string
  message: string
  error: string | null
  updated_at: number
}

/** 已经下载到本机的更新包；重启程序后依然在。 */
export interface UpdatePackage {
  file_name: string
  version: string
  size: number
  path: string
}

export interface UpdateState {
  current_version: string
  /** 打包版才谈得上替换程序目录；开发模式只展示版本与提示。 */
  packaged: boolean
  latest: UpdateRelease | null
  /** 已经按 ignored_version 过滤过的结论，界面直接用它决定要不要提示。 */
  has_update: boolean
  ignored_version: string
  checked_at: number | null
  error: string | null
  auto_check: boolean
  download: UpdateProgress | null
  package: UpdatePackage | null
}

export type ModelState = 'ready' | 'missing' | 'partial' | 'broken' | 'installing'

export interface InstallProgress {
  model_id: string
  action: 'download'
  status: 'pending' | 'running' | 'cancelling' | 'completed' | 'failed' | 'cancelled'
  percent: number
  downloaded_bytes: number
  total_bytes: number
  file_name: string
  completed_files: number
  total_files: number
  message: string
  error: string | null
  updated_at: number
}

export interface RecognitionModel {
  id: string
  name: string
  /** punctuation 是辅助模型（标点恢复），不参与语音识别，只服务「智能分句」。 */
  engine: 'sensevoice' | 'faster_whisper' | 'punctuation'
  tier: 'fast' | 'accurate' | 'utility'
  description: string
  languages: string
  recommended: boolean
  note: string | null
  state: ModelState
  path: string | null
  installed_bytes: number
  approx_bytes: number
  missing_files: string[]
  message: string
  source: string | null
  engine_ready: boolean
  progress: InstallProgress | null
}

export interface EngineStatus {
  engine: 'sensevoice' | 'faster_whisper' | 'punctuation'
  package_ready: boolean
  model_ready: boolean
  ready: boolean
  active_model: string | null
  specs: string[]
}

export interface ModelCatalog {
  storage: {
    models_root: string
    total_bytes: number
    disk_free_bytes: number | null
  }
  engines: EngineStatus[]
  models: RecognitionModel[]
  active_tasks: InstallProgress[]
}

export interface SummaryOptionChoice {
  id: string
  label: string
  hint: string
}

export interface SummaryOptionGroup {
  id:
    | 'sections'
    | 'elements'
    | 'detail'
    | 'timestamps'
    | 'tone'
    | 'language'
    | 'extras'
  label: string
  kind: 'single' | 'multi'
  choices: SummaryOptionChoice[]
  default: string[]
  /** 非空表示这一组是两级选择：这些取值算「关」，其余算「开」（时间戳用） */
  nested_off: string[]
}

export interface SummaryOptionCatalog {
  groups: SummaryOptionGroup[]
  defaults: Record<string, string | string[]>
  labels: {
    /** 文档类型由模型判断，这里只是归档口径的显示名。 */
    doc_type: Record<string, string>
    sections: Record<string, string>
    elements: Record<string, string>
  }
}

/** 提交任务或重新生成时传给后端的选项；字段名与后端一一对应。 */
export interface SummaryOptions {
  sections: string[]
  /** 呈现方式：数据表 / 待办清单 / 关键指标 / 术语表 / 常见问答 / 金句卡 / 章节小结 */
  elements: string[]
  detail: string
  timestamps: string
  tone: string
  language: string
  extras: string[]
  /** 用户自己填的补充要求（可选，最多 500 字） */
  custom_prompt: string
}

export interface SummaryStatus {
  ready: boolean
  model: string
  /** .env.local 的绝对路径：没配 Key 时直接告诉用户去哪儿填。 */
  env_file: string
  message: string
  /** 选中的服务商：界面上「总结由谁生成」跟着它变。 */
  provider: string
  provider_label: string
  base_url: string
  /** 申请 Key 的官方页面；自定义服务商为 null。 */
  key_url: string | null
}

/** 一个服务商预设：选中后界面自动带出接口地址与默认模型。 */
export interface SummaryProvider {
  id: string
  label: string
  base_url: string
  model: string
  key_url: string | null
  hint: string
}

export interface SummaryProviderCatalog {
  default: string
  providers: SummaryProvider[]
}

/** Key 校验结果；models 是接口顺手报回来的可用模型，给模型名做候选。 */
export interface ApiKeyCheck {
  ok: boolean
  message: string
  models?: string[]
}

/** 常用提示词：用户存下来的「补充要求」小抄，勾选即填回输入框。只存本机。 */
export interface PromptTemplate {
  id: string
  name: string
  content: string
  use_count: number
  /** 为空表示还没用过；列表按它倒排，常用的一直在最上面。 */
  last_used_at: string | null
  created_at: string
  updated_at: string
}

/** 知识询问的素材：总结稿或已提取文案的视频。 */
export interface KnowledgeSource {
  id: string
  kind: 'summary' | 'video'
  title: string
  /** 总结稿 id 或文案 id。 */
  ref: string
  platform: string
  source_count: number
  word_count: number
}

export interface KnowledgeCitation {
  source_id: string
  title: string
  kind: string
  timecode: string | null
}

export interface KnowledgeStep {
  label: string
  detail: string
}

export interface KnowledgeAnswer {
  answer: string
  answer_html: string
  sources: KnowledgeSource[]
  citations: KnowledgeCitation[]
  conflicts: string[]
  review_note: string
  steps: KnowledgeStep[]
  prompt_tokens: number
  completion_tokens: number
  duration_seconds: number
  rounds: number
  agent_mode: KnowledgeAgentMode
  evidence: AgentEvidence[]
  memory_used: string[]
  fallback_notes: string[]
}

export interface KnowledgePreflight {
  estimated_prompt_tokens: number
  estimated_completion_tokens: number
  estimated_low_tokens: number
  estimated_high_tokens: number
  estimated_total_tokens: number
  source_count: number
  word_count: number
  note: string
}

export interface KnowledgeTask {
  id: string
  status: 'queued' | 'running' | 'done' | 'failed'
  progress: number
  message: string
  prompt_tokens: number
  completion_tokens: number
  steps: KnowledgeStep[]
  result: KnowledgeAnswer | null
  error_message: string | null
  created_at: string
  updated_at: string
}

export interface SummaryDocument {
  id: string
  document_id: string
  title: string
  doc_type: string
  status: 'generating' | 'ready' | 'failed'
  model: string | null
  chunk_count: number
  prompt_tokens: number
  completion_tokens: number
  duration_seconds: number
  error_code: string | null
  error_message: string | null
  review_note: string | null
  agent_mode: SummaryAgentMode
  evidence_count: number
  /** 1 = 单篇稿；>1 = 合并了多条视频。 */
  source_count: number
  /** 这篇稿来自哪条视频；合并稿取第一条素材。 */
  source_title: string
  platform: string
  created_at: string
  updated_at: string
}

export interface SummarySource {
  document_id: string
  title: string
  platform: string
  duration_seconds: number | null
  word_count: number
}

export interface SummaryDetail extends SummaryDocument {
  content_html: string
  content_markdown: string
  options: SummaryOptions
  /** 来源文案的标题与平台，导出时写进页脚。 */
  document_title: string
  platform: string
  sources: SummarySource[]
  /** 覆盖式合并后留了上一版，可恢复。 */
  has_previous_version: boolean
  agent_trace: AgentTraceStep[]
  quality_report: AgentQualityReport
}

/** 本机登录态：界面据此决定显示登录页还是主界面。 */
export interface AccountStatus {
  logged_in: boolean
  phone: string
  expires_at: string | null
  /** 当前账号后端地址；Supabase 改造后是 Supabase URL。 */
  server_base_url: string
  /** Supabase 是否可达：不可达时界面要给出可操作的提示。 */
  server_reachable: boolean
}

export interface AccountSession {
  logged_in: boolean
  phone: string
  nickname?: string
  expires_at: string | null
}

/** 忘记密码的进度：没注册过 / 已提交等管理员 / 管理员已重置。 */
export type PasswordResetState = 'unknown' | 'requested' | 'done'

export interface PasswordResetStatus {
  state: PasswordResetState
  detail: string
}
