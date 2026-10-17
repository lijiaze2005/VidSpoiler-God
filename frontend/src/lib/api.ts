import type {
  ApiKeyCheck,
  AgentMemoryItem,
  AppSettings,
  AccountSession,
  AccountStatus,
  AuthorPage,
  Connector,
  CredentialStatus,
  DocumentDetail,
  DocumentSummary,
  DocumentSummaryVersion,
  DocumentTitle,
  InstallProgress,
  Job,
  JobBatch,
  JobBatchDetail,
  JobBatchPreflight,
  KnowledgeAnswer,
  KnowledgeAgentMode,
  KnowledgePreflight,
  KnowledgeTask,
  LoginStatus,
  MergeSummarySettings,
  ModelCatalog,
  PasswordResetStatus,
  Page,
  PolishedText,
  PromptTemplate,
  RecognitionModel,
  SummaryDetail,
  SummaryAgentMode,
  SummaryDocument,
  SummaryOptionCatalog,
  SummaryOptions,
  SummaryProviderCatalog,
  SummaryStatus,
  UpdateProgress,
  UpdateState,
} from '../types'
import {
  withSummaryDetailDefaults,
  withSummaryPageDefaults,
} from './summaryCompat'

/** 拼查询串；空值跳过，数组展开成重复参数（后端的 ids 用重复参数收）。 */
function queryString(params: Record<string, string | number | boolean | null | undefined | string[]>) {
  const search = new URLSearchParams()
  for (const [key, value] of Object.entries(params)) {
    if (value === null || value === undefined || value === '') continue
    if (Array.isArray(value)) {
      for (const item of value) search.append(key, item)
      continue
    }
    search.set(key, String(value))
  }
  const text = search.toString()
  return text ? `?${text}` : ''
}

async function request<T>(url: string, init?: RequestInit): Promise<T> {
  const response = await fetch(url, {
    ...init,
    headers: {
      'Content-Type': 'application/json',
      ...init?.headers,
    },
  })
  if (!response.ok) {
    const body = (await response.json().catch(() => null)) as
      | { detail?: string | Array<{ msg?: string }> }
      | null
    const detail = body?.detail
    // FastAPI 的校验错误 detail 是数组；直接塞进 Error 会显示成 [object Object]
    const message =
      typeof detail === 'string'
        ? detail
        : Array.isArray(detail)
          ? detail.map((item) => item?.msg).filter(Boolean).join('；')
          : ''
    throw new Error(message || `请求失败（${response.status}）`)
  }
  return response.json() as Promise<T>
}

export const api = {
  health: () => request<{ status: string; name: string; version: string }>('/api/health'),
  jobs: (params: { standalone?: boolean; status?: string[]; limit?: number; cursor?: string | null } = {}) =>
    request<Page<Job>>(`/api/jobs${queryString(params)}`),
  createJob: (payload: {
    source_type: 'url' | 'file'
    source: string
    mode: string
    model_id?: string | null
    prefer_subtitle?: boolean
    summary_options: SummaryOptions
    summary_agent_mode?: SummaryAgentMode
  } & Partial<MergeSummarySettings>) =>
    request<Job>('/api/jobs', { method: 'POST', body: JSON.stringify(payload) }),
  preflightBatch: (
    sources: string[],
    summaryOptions: SummaryOptions,
    merge?: Partial<MergeSummarySettings>,
    summaryAgentMode: SummaryAgentMode = 'standard',
  ) =>
    request<JobBatchPreflight>('/api/job-batches/preflight', {
      method: 'POST',
      body: JSON.stringify({
        sources,
        summary_options: summaryOptions,
        summary_agent_mode: summaryAgentMode,
        ...merge,
      }),
    }),
  createBatch: (payload: {
    title?: string
    sources: string[]
    mode: string
    model_id?: string | null
    prefer_subtitle?: boolean
    client_request_id: string
    summary_options: SummaryOptions
    summary_agent_mode?: SummaryAgentMode
  } & Partial<MergeSummarySettings>) => request<JobBatchDetail>('/api/job-batches', {
    method: 'POST',
    body: JSON.stringify(payload),
  }),
  /** 批次的 status 是派生值（含 paused / partial_failed），取值集合与任务不同。 */
  batches: (params: { status?: string[]; limit?: number; cursor?: string | null } = {}) =>
    request<Page<JobBatch>>(`/api/job-batches${queryString(params)}`),
  batch: (id: string) => request<JobBatchDetail>(`/api/job-batches/${id}`),
  pauseBatch: (id: string) =>
    request<JobBatchDetail>(`/api/job-batches/${id}/pause`, { method: 'POST' }),
  resumeBatch: (id: string) =>
    request<JobBatchDetail>(`/api/job-batches/${id}/resume`, { method: 'POST' }),
  cancelBatch: (id: string) =>
    request<JobBatchDetail>(`/api/job-batches/${id}/cancel`, { method: 'POST' }),
  retryFailedBatch: (id: string) =>
    request<JobBatchDetail>(`/api/job-batches/${id}/retry-failed`, { method: 'POST' }),
  retryBatchSummary: (id: string) =>
    request<JobBatchDetail>(`/api/job-batches/${id}/retry-summary`, { method: 'POST' }),
  uploadJob: async (
    file: File,
    mode: string,
    modelId: string | null | undefined,
    preferSubtitle: boolean,
    summaryOptions: SummaryOptions,
    merge?: Partial<MergeSummarySettings>,
    summaryAgentMode: SummaryAgentMode = 'standard',
  ) => {
    const form = new FormData()
    form.append('file', file)
    form.append('mode', mode)
    form.append('summary_options', JSON.stringify(summaryOptions))
    form.append('summary_agent_mode', summaryAgentMode)
    if (modelId) form.append('model_id', modelId)
    form.append('prefer_subtitle', String(preferSubtitle))
    if (merge?.summary_title) form.append('summary_title', merge.summary_title)
    if (merge?.summary_target_id) form.append('summary_target_id', merge.summary_target_id)
    if (merge?.summary_output) form.append('summary_output', merge.summary_output)
    const response = await fetch('/api/jobs/upload', { method: 'POST', body: form })
    if (!response.ok) {
      const body = (await response.json().catch(() => null)) as { detail?: string } | null
      throw new Error(body?.detail ?? `导入失败（${response.status}）`)
    }
    return response.json() as Promise<Job>
  },
  cancelJob: (id: string) => request<Job>(`/api/jobs/${id}/cancel`, { method: 'POST' }),
  /** 按原参数重新排队一次（失败/取消后的重试）。 */
  retryJob: (id: string) => request<Job>(`/api/jobs/${id}/retry`, { method: 'POST' }),
  /**
   * sort 只认白名单：updated / created / words；传别的会被后端拒绝。
   * only_with_summary 是「总结文档」栏目用的：只回已经出稿的文案。
   */
  documents: (params: { q?: string; platform?: string; uploader?: string; sort?: string; only_with_summary?: boolean; limit?: number; cursor?: string | null } = {}) =>
    request<Page<DocumentSummary>>(`/api/documents${queryString(params)}`),
  /** 同一条文案的全部成稿（新的在前），给总结稿编辑页切换版本用。 */
  documentSummaries: (id: string) =>
    request<DocumentSummaryVersion[]>(`/api/documents/${id}/summaries`),
  /** 按作者浏览文案库：每位作者一条聚合（封顶返回，q 可按名字找）。 */
  documentAuthors: (params: { q?: string; limit?: number } = {}) =>
    request<AuthorPage>(`/api/documents/authors${queryString(params)}`),
  /**
   * 批量导出：打包成 zip，由浏览器直接下载（和单篇导出一样走 `<a download>`）。
   * 给了 ids 就只导这几篇（其余筛选项会被忽略），没给就导当前筛选下的全部。
   */
  exportDocumentsUrl: (params: { ids?: string[]; q?: string; platform?: string; uploader?: string; sort?: string; only_with_summary?: boolean; format?: 'txt' | 'srt' | 'vtt' | 'json' }) =>
    `/api/documents/export${queryString(params)}`,
  /** 只回 id 与标题：任务行、批次行要显示文案标题，不必把整个文案库拉回来。 */
  documentTitles: (ids: string[]) =>
    request<DocumentTitle[]>(`/api/documents/titles${queryString({ ids })}`),
  document: (id: string) => request<DocumentDetail>(`/api/documents/${id}`),
  saveDocument: (id: string, payload: Partial<Pick<DocumentSummary, 'title'>>) =>
    request<DocumentSummary>(`/api/documents/${id}`, {
      method: 'PATCH',
      body: JSON.stringify(payload),
    }),
  /**
   * 整篇正文保存：一行一条分段，空行表示段落之间空一行。
   * 行数没变就地改字（时间码不动），行数变了按行重建（时间按字数比例分摊）。
   */
  saveBody: (id: string, text: string) =>
    request<DocumentDetail>(`/api/documents/${id}/body`, {
      method: 'PUT',
      body: JSON.stringify({ text }),
    }),
  deleteDocument: (id: string) =>
    request<{ id: string; removed: boolean }>(`/api/documents/${id}`, { method: 'DELETE' }),
  /** 智能分句：整理成带标点的自然段并直接落库，返回整理后的文案。 */
  polish: (id: string) =>
    request<PolishedText>(`/api/documents/${id}/polish`, { method: 'POST' }),
  /** 恢复原始分段：用识别原文重建「一行一句」的分段。 */
  restoreLines: (id: string) =>
    request<DocumentDetail>(`/api/documents/${id}/restore-lines`, { method: 'POST' }),
  exportUrl: (id: string, format: 'txt' | 'srt' | 'vtt' | 'json' | 'docx' | 'pdf') =>
    `/api/documents/${id}/export?format=${format}`,
  /** 总结相关的接口：选项目录、Key 状态、文档列表与编辑、导出、重新生成。 */
  summaryOptions: () => request<SummaryOptionCatalog>('/api/summary-options'),
  summaryStatus: () => request<SummaryStatus>('/api/summary-status'),
  /** 常用提示词：存一份「补充要求」小抄，下次勾选填回输入框。 */
  promptTemplates: () => request<PromptTemplate[]>('/api/prompt-templates'),
  savePromptTemplate: (payload: { name: string; content: string }) =>
    request<PromptTemplate>('/api/prompt-templates', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  updatePromptTemplate: (id: string, payload: { name?: string; content?: string }) =>
    request<PromptTemplate>(`/api/prompt-templates/${id}`, {
      method: 'PATCH',
      body: JSON.stringify(payload),
    }),
  deletePromptTemplate: (id: string) =>
    request<{ id: string; removed: boolean }>(`/api/prompt-templates/${id}`, {
      method: 'DELETE',
    }),
  usePromptTemplate: (id: string) =>
    request<PromptTemplate>(`/api/prompt-templates/${id}/use`, { method: 'POST' }),
  summaries: (params: { q?: string; doc_type?: string; merged?: boolean; limit?: number; cursor?: string | null } = {}) =>
    request<Page<SummaryDocument>>(`/api/summaries${queryString(params)}`)
      .then(withSummaryPageDefaults),
  summary: (id: string) =>
    request<SummaryDetail>(`/api/summaries/${id}`).then(withSummaryDetailDefaults),
  saveSummaryContent: async (id: string, html: string) =>
    withSummaryDetailDefaults(await request<SummaryDetail>(`/api/summaries/${id}/content`, {
      method: 'PUT',
      body: JSON.stringify({ html }),
    })),
  renameSummary: async (id: string, title: string) =>
    withSummaryDetailDefaults(await request<SummaryDetail>(`/api/summaries/${id}`, {
      method: 'PUT',
      body: JSON.stringify({ title }),
    })),
  deleteSummary: (id: string) =>
    request<{ id: string; removed: boolean }>(`/api/summaries/${id}`, { method: 'DELETE' }),
  restoreSummary: async (id: string) =>
    withSummaryDetailDefaults(
      await request<SummaryDetail>(`/api/summaries/${id}/restore`, { method: 'POST' }),
    ),
  /** 换一套选项重新生成：产出新文档，旧稿保留。 */
  regenerateSummary: (
    id: string,
    summaryOptions: SummaryOptions,
    summaryAgentMode: SummaryAgentMode = 'standard',
  ) =>
    request<Job>(`/api/summaries/${id}/regenerate`, {
      method: 'POST',
      body: JSON.stringify({
        summary_options: summaryOptions,
        summary_agent_mode: summaryAgentMode,
      }),
    }),
  /** 只重跑总结：文案已经在库里，不重新下载也不重新识别。 */
  retrySummary: (jobId: string) =>
    request<Job>(`/api/jobs/${jobId}/retry-summary`, { method: 'POST' }),
  summaryExportUrl: (id: string, format: 'docx' | 'pdf') =>
    `/api/summaries/${id}/export?format=${format}`,
  /** 内联预览：返回的是真正的 PDF（浏览器按真实页面渲染），用于「先预览再导出」 */
  summaryPreviewUrl: (id: string) => `/api/summaries/${id}/export?format=pdf&inline=1`,
  /** 知识询问：只检索用户选定的总结稿 / 已提取视频。 */
  knowledgeAsk: (payload: {
    question: string
    summary_ids: string[]
    links: string[]
    agent_mode?: KnowledgeAgentMode
  }) =>
    request<KnowledgeAnswer>('/api/knowledge/ask', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  /** 提问前的 token 粗估；不调用模型。 */
  knowledgePreflight: (payload: {
    question: string
    summary_ids: string[]
    links: string[]
    agent_mode?: KnowledgeAgentMode
  }) =>
    request<KnowledgePreflight>('/api/knowledge/preflight', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  /** 创建后台提问任务，前端轮询它拿步骤与累计 token。 */
  createKnowledgeTask: (payload: {
    question: string
    summary_ids: string[]
    links: string[]
    agent_mode?: KnowledgeAgentMode
  }) =>
    request<KnowledgeTask>('/api/knowledge/tasks', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  knowledgeTask: (id: string) =>
    request<KnowledgeTask>(`/api/knowledge/tasks/${id}`),
  memories: (params: { status?: string; document_id?: string } = {}) =>
    request<AgentMemoryItem[]>(`/api/memories${queryString(params)}`),
  confirmMemory: (id: string) =>
    request<AgentMemoryItem>(`/api/memories/${id}/confirm`, { method: 'POST' }),
  deleteMemory: (id: string) =>
    request<{ id: string; removed: boolean }>(`/api/memories/${id}`, {
      method: 'DELETE',
    }),
  documentPreviewUrl: (id: string) => `/api/documents/${id}/export?format=pdf&inline=1`,
  /** 账号：登录态、注册、登录、退出、余额（余额要等计费阶段）。 */
  accountStatus: () => request<AccountStatus>('/api/account'),
  accountRegister: (payload: {
    phone: string
    password: string
    password_confirm: string
    nickname?: string
  }) =>
    request<AccountSession>('/api/account/register', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  accountLogin: (payload: { phone: string; password: string }) =>
    request<AccountSession>('/api/account/login', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  /** 忘记密码：提交申请，同时取回进度（等管理员 / 已重置）。 */
  accountRequestPasswordReset: (payload: { phone: string }) =>
    request<PasswordResetStatus>('/api/account/password/reset-request', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  /** 登录页自助改密码：手机号 + 原密码，不需要登录态。 */
  accountChangePassword: (payload: {
    phone: string
    old_password: string
    new_password: string
    new_password_confirm: string
  }) =>
    request<{ detail: string }>('/api/account/password/change', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  accountLogout: () => request<{ logged_in: boolean }>('/api/account/logout', { method: 'POST' }),
  accountBalance: () =>
    request<{ balance_seconds: number | null; note: string }>('/api/account/balance'),
  /** 原始音轨的播放地址；未保留时该地址返回 404。 */
  mediaUrl: (id: string) => `/api/documents/${id}/media`,
  /** 来源作品封面图；没有封面时该地址返回 404。 */
  coverUrl: (id: string) => `/api/documents/${id}/cover`,
  connectors: () => request<Connector[]>('/api/connectors'),
  credentials: () => request<CredentialStatus[]>('/api/credentials'),
  saveCredential: (platform: string, cookie: string) =>
    request<CredentialStatus>(`/api/credentials/${platform}`, {
      method: 'PUT',
      body: JSON.stringify({ cookie }),
    }),
  deleteCredential: (platform: string) =>
    request<{ platform: string; removed: boolean }>(`/api/credentials/${platform}`, {
      method: 'DELETE',
    }),
  /** 启动浏览器助手：guest 取游客身份（无需操作），login 等待扫码登录。 */
  startBrowserLogin: (platform: string, mode: 'guest' | 'login' = 'guest') =>
    request<LoginStatus>(`/api/credentials/${platform}/login?mode=${mode}`, { method: 'POST' }),
  browserLoginStatus: (platform: string) =>
    request<LoginStatus>(`/api/credentials/${platform}/login`),
  cancelBrowserLogin: (platform: string) =>
    request<LoginStatus>(`/api/credentials/${platform}/login`, { method: 'DELETE' }),
  settings: () => request<AppSettings>('/api/settings'),
  updateSettings: (payload: Partial<AppSettings>) =>
    request<AppSettings>('/api/settings', { method: 'PATCH', body: JSON.stringify(payload) }),
  /** 总结用的服务商预设：界面拿它渲染下拉，选中后自动带出地址与模型。 */
  summaryProviders: () => request<SummaryProviderCatalog>('/api/summary-providers'),
  /** 校验当前生效的总结 Key（免费接口，不消耗额度），顺带取回可用模型清单。 */
  verifySummaryKey: () =>
    request<ApiKeyCheck>('/api/settings/verify-summary', { method: 'POST' }),
  models: () => request<ModelCatalog>('/api/models'),
  downloadModel: (id: string) =>
    request<InstallProgress>(`/api/models/${id}/download`, { method: 'POST' }),
  cancelModelInstall: (id: string) =>
    request<InstallProgress>(`/api/models/${id}/cancel`, { method: 'POST' }),
  verifyModel: (id: string) =>
    request<RecognitionModel>(`/api/models/${id}/verify`, { method: 'POST' }),
  deleteModel: (id: string) =>
    request<{ removed: boolean; model_id: string }>(`/api/models/${id}`, { method: 'DELETE' }),
  /** 版本状态；后端按设置节流，正常打开页面不会每次都打远程。 */
  updates: () => request<UpdateState>('/api/updates'),
  /** 界面上的「检查更新」：忽略节流立即查一次。 */
  checkUpdates: () => request<UpdateState>('/api/updates/check', { method: 'POST' }),
  downloadUpdate: () => request<UpdateProgress>('/api/updates/download', { method: 'POST' }),
  cancelUpdateDownload: () => request<UpdateProgress>('/api/updates/cancel', { method: 'POST' }),
  deleteUpdatePackage: () =>
    request<{ removed: boolean }>('/api/updates/package', { method: 'DELETE' }),
  /** 在资源管理器里打开更新包所在目录。 */
  revealUpdatePackage: () =>
    request<{ path: string; opened: boolean }>('/api/updates/reveal', { method: 'POST' }),
}
