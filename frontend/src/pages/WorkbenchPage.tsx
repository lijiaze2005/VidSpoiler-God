import { ArrowRight, CircleCheck, Cpu, FileText, FileUp, Link2, ListPlus, LoaderCircle, Plug, Rocket, ShieldCheck, Sparkles, TriangleAlert, X } from 'lucide-react'
import { ChangeEvent, FormEvent, useEffect, useMemo, useRef, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'

import { BatchExecution } from '../components/BatchExecution'
import { DocumentPreviewModal } from '../components/DocumentPreviewModal'
import { MergeSummaryPanel } from '../components/MergeSummaryPanel'
import { PixelWaiter } from '../components/PixelWaiter'
import { SummaryPreviewModal } from '../components/SummaryPreviewModal'
import { TaskExecution } from '../components/TaskExecution'
import { api } from '../lib/api'
import { SummaryOptionsPanel } from '../components/SummaryOptionsPanel'
import { jobDisplayTitle } from '../lib/jobDisplay'
import { emptyMergeChoice, mergePayload, type MergeChoice } from '../lib/mergeSummary'
import { defaultSummaryOptions, loadSummaryCatalog } from '../lib/summaryCatalog'
import type { Connector, SummaryAgentMode, SummaryDocument, SummaryOptionCatalog, SummaryOptions, SummaryStatus } from '../types'
import { isRunningBatch } from '../lib/jobBatch'
import { shortModelName } from '../lib/labels'
import type { DocumentTitle, Job, JobBatch, JobBatchDetail, JobBatchPreflight, ModelCatalog, RecognitionModel } from '../types'

function timeLabel(value: string) {
  return new Intl.DateTimeFormat('zh-CN', {
    month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit',
  }).format(new Date(value))
}

function sizeLabel(bytes: number) {
  return bytes >= 1024 ** 3
    ? `${(bytes / 1024 ** 3).toFixed(1)} GB`
    : `${Math.round(bytes / 1024 ** 2)} MB`
}

function batchLines(value: string) {
  return value.split(/\r?\n/).map((line) => line.trim()).filter(Boolean)
}

/** 卡片副标题：这个模型是什么模式、时间轴多细、多大。 */
function modelSubtitle(model: RecognitionModel) {
  const kind = model.tier === 'fast' ? '极速文本' : '精准时间轴'
  const detail = model.tier === 'fast' ? '30 秒粒度' : '句级时间戳'
  const size = sizeLabel(model.approx_bytes)
  return model.state === 'ready'
    ? `${kind} · ${detail} · ${size}`
    : `${kind} · ${size} · 未安装`
}

export function WorkbenchPage() {
  const [searchParams] = useSearchParams()
  // 任务队列的「去批量提取」会带 ?mode=batch 过来，进来就停在批量模式
  const [captureMode, setCaptureMode] = useState<'single' | 'batch'>(
    searchParams.get('mode') === 'batch' ? 'batch' : 'single',
  )
  const [source, setSource] = useState('')
  const [batchSource, setBatchSource] = useState('')
  const [batchPreflight, setBatchPreflight] = useState<JobBatchPreflight | null>(null)
  const [preflighting, setPreflighting] = useState(false)
  const [preflightError, setPreflightError] = useState('')
  const [modelId, setModelId] = useState('')
  const [preferSubtitle, setPreferSubtitle] = useState(true)
  const [jobs, setJobs] = useState<Job[]>([])
  // 右栏「最近文案」只展示 5 条，所以只取第一页，不再把整个文案库拉回来
  // 任务行、批次行要显示的标题：只按当前涉及的 document_id 查
  const [titles, setTitles] = useState<DocumentTitle[]>([])
  // 最近文案点击 → 文案预览弹窗
  const [docPreviewId, setDocPreviewId] = useState('')
  // 任务完成后自动弹出的总结文档（主产出）
  const [summaryPreviewId, setSummaryPreviewId] = useState('')
  const [recentSummaries, setRecentSummaries] = useState<SummaryDocument[]>([])
  const [summaryRefresh, setSummaryRefresh] = useState(0)
  // 本次会话刚提交的任务：刷新页面后清空，任务执行面板不会回显历史任务
  const [focusedJobId, setFocusedJobId] = useState('')
  const [catalog, setCatalog] = useState<ModelCatalog | null>(null)
  // 平台连接器状态：首次使用引导横幅靠它判断「平台连接」是否完成
  const [connectors, setConnectors] = useState<Connector[]>([])
  const [submitting, setSubmitting] = useState(false)
  const [uploading, setUploading] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [createdBatchId, setCreatedBatchId] = useState('')
  // 服务端最近批次的摘要：右栏要靠它认出「正在跑的那个批次」，不能只认本地刚提交的 id
  const [recentBatches, setRecentBatches] = useState<JobBatch[]>([])
  // 当前展示的批次详情：批量执行时右栏要逐条显示子任务，只有 id 看不到每条的状态
  const [batchDetail, setBatchDetail] = useState<JobBatchDetail | null>(null)
  const [retryingSummary, setRetryingSummary] = useState(false)
  // 总结是必做步骤：提交前就把要求勾好，提取完成会自动生成总结文档
  const [summaryCatalog, setSummaryCatalog] = useState<SummaryOptionCatalog | null>(null)
  const [summaryCatalogError, setSummaryCatalogError] = useState('')
  const [summaryOptions, setSummaryOptions] = useState<SummaryOptions>(() => defaultSummaryOptions(null))
  // 标准 = 原总结链路；智能 = Agent 自己决定查看证据、记忆、写作与核对
  const [summaryAgentMode, setSummaryAgentMode] = useState<SummaryAgentMode>('standard')
  // 总结方式：分别出稿 / 整批合成一篇 / 并入之前的总结
  const [mergeChoice, setMergeChoice] = useState<MergeChoice>(() => emptyMergeChoice())
  const [summaryStatus, setSummaryStatus] = useState<SummaryStatus | null>(null)
  const [singleEstimate, setSingleEstimate] = useState<{ total: number; high: number; tokens: number } | null>(null)
  // 预估只跟「详细程度」有关；用 ref 拿最新选项，避免在补充要求里打字就触发一轮预检请求
  const optionsRef = useRef(summaryOptions)
  const mergeRef = useRef(mergeChoice)
  useEffect(() => {
    optionsRef.current = summaryOptions
  }, [summaryOptions])
  useEffect(() => {
    mergeRef.current = mergeChoice
  }, [mergeChoice])
  const fileInput = useRef<HTMLInputElement>(null)
  const sourceInput = useRef<HTMLInputElement>(null)

  useEffect(() => {
    let active = true
    const load = () => Promise.all([
      api.jobs({ limit: 4 }),
      api.batches({ limit: 20 }),
    ])
      .then(([jobsPage, batchesPage]) => {
        if (!active) return
        setJobs(jobsPage.items)
        setRecentBatches(batchesPage.items)
      })
      .catch((reason: Error) => active && setError(reason.message))
    void load()
    const timer = window.setInterval(load, 1600)
    return () => { active = false; window.clearInterval(timer) }
  }, [])

  // 右栏要盯的批次：本次会话提交的优先（已结束也继续显示结果，用户刚提交就想看结论），
  // 否则回落到服务端「正在推进」的最新批次——切页面再回来、或刷新页面时，正在跑的批量
  // 任务不会从右栏消失；已结束与暂停的都不回落，避免把历史批次或无法收掉的暂停批次钉在首页。
  const runningBatch = recentBatches.find((batch) => isRunningBatch(batch.status))
  const monitoredBatchId = createdBatchId || runningBatch?.id || ''

  // 批次的子任务详情单独轮询。没有可监视的批次时（提交的是单条任务，或没有在跑的批次）
  // 不发请求，右栏回到原来的单任务形态。
  useEffect(() => {
    if (!monitoredBatchId) return
    let active = true
    const load = () => api.batch(monitoredBatchId)
      .then((detail) => active && setBatchDetail(detail))
      .catch((reason: Error) => active && setError(reason.message))
    void load()
    const timer = window.setInterval(load, 1600)
    return () => { active = false; window.clearInterval(timer) }
  }, [monitoredBatchId])

  // 只查当前这几条任务需要的文案标题。原来是把整个文案库拉下来在本地查找，文案一多，
  // 1.6 秒一次的轮询就成了实打实的负担；这里改成按 document_id 精确取。
  const titleIds = useMemo(() => {
    const ids = new Set<string>()
    for (const job of [...jobs, ...(batchDetail?.jobs ?? [])]) {
      if (job.document_id) ids.add(job.document_id)
    }
    return [...ids].sort()
  }, [jobs, batchDetail])
  const titleKey = titleIds.join(',')

  useEffect(() => {
    if (!titleKey) return
    let active = true
    api.documentTitles(titleKey.split(','))
      .then((items) => active && setTitles(items))
      .catch(() => undefined)
    return () => { active = false }
  }, [titleKey])

  useEffect(() => {
    if (captureMode !== 'batch') return
    const sources = batchLines(batchSource)
    if (sources.length === 0 || sources.length > 50) return
    let active = true
    const timer = window.setTimeout(() => {
      setPreflighting(true)
      setPreflightError('')
      void api.preflightBatch(
        sources,
        optionsRef.current,
        mergePayload('batch', mergeRef.current),
        summaryAgentMode,
      )
        .then((result) => active && setBatchPreflight(result))
        .catch((reason: Error) => active && setPreflightError(reason.message))
        .finally(() => active && setPreflighting(false))
    }, 350)
    return () => { active = false; window.clearTimeout(timer) }
  }, [
    batchSource,
    captureMode,
    summaryOptions.detail,
    summaryOptions.sections,
    summaryAgentMode,
    mergeChoice.mode,
    mergeChoice.title,
    mergeChoice.target?.id,
    mergeChoice.output,
  ])

  // 单条模式也先问一次预检：提交前就能给出粗估耗时与 token 量
  useEffect(() => {
    if (captureMode !== 'single') return
    const value = source.trim()
    // 空输入不预估：读的时候按「还没填链接」忽略上一次结果，不在这里同步写状态
    if (!value) return
    let active = true
    const timer = window.setTimeout(() => {
      void api.preflightBatch(
        [value],
        optionsRef.current,
        mergePayload('single', mergeRef.current),
        summaryAgentMode,
      )
        .then((result) => {
          if (!active) return
          setSingleEstimate({
            total: result.estimate?.total_seconds ?? 0,
            high: result.estimate?.total_high_seconds ?? 0,
            tokens: result.estimated_tokens,
          })
        })
        .catch(() => active && setSingleEstimate(null))
    }, 700)
    return () => { active = false; window.clearTimeout(timer) }
  }, [
    captureMode,
    source,
    summaryOptions.detail,
    summaryOptions.sections,
    summaryAgentMode,
    mergeChoice.title,
    mergeChoice.target?.id,
    mergeChoice.output,
  ])

  function selectCaptureMode(next: 'single' | 'batch') {
    setCaptureMode(next)
    setBatchPreflight(null)
    setPreflightError('')
    setPreflighting(false)
  }

  function changeBatchSource(value: string) {
    setBatchSource(value)
    setBatchPreflight(null)
    setPreflightError('')
    setPreflighting(false)
  }

  useEffect(() => {
    let active = true
    api.connectors()
      .then((items) => active && setConnectors(items))
      .catch(() => undefined)
    return () => { active = false }
  }, [])

  useEffect(() => {
    let active = true
    Promise.allSettled([api.models(), api.settings()])
      .then(([catalogResult, settingsResult]) => {
        if (!active) return
        const nextCatalog = catalogResult.status === 'fulfilled' ? catalogResult.value : null
        setCatalog(nextCatalog)
        if (settingsResult.status !== 'fulfilled') return
        setPreferSubtitle(settingsResult.value.prefer_subtitle)
        // 默认选中设置里的模型；它没装就退到推荐模型，再退到任意已装模型
        const preferred = settingsResult.value.default_model
        const installed = (nextCatalog?.models ?? []).filter((item) => item.state === 'ready')
        const pick = installed.find((item) => item.id === preferred)
          ?? installed.find((item) => item.recommended)
          ?? installed[0]
        setModelId(pick?.id ?? '')
      })
    return () => { active = false }
  }, [])

  const models = catalog?.models ?? []
  const missingModels = models.filter((item) => item.state !== 'ready')
  const readyModels = models.filter((item) => item.state === 'ready')
  const selectedModel = models.find((item) => item.id === modelId)

  // 首次使用引导：模型管理（有可用的识别模型）、平台连接（任一平台连接就绪，本地文件不算）
  // 两项都完成（或用户设置完毕）后横幅自动消失；数据来自 API 真实状态，刷新/回来即更新
  const pendingSetup = [
    {
      id: 'model',
      title: '模型管理',
      desc: '安装语音识别模型：视频没有字幕时，靠它在本地把声音转成文字。',
      done: readyModels.length > 0,
      to: '/models',
      action: '去模型管理',
      icon: Cpu,
    },
    {
      id: 'connector',
      title: '平台连接',
      desc: '接入 B站、抖音等视频平台，链接里的视频和字幕才能被读取。',
      done: connectors.some((item) => item.id !== 'local' && item.status === 'ready'),
      to: '/connectors',
      action: '去平台连接',
      icon: Plug,
    },
  ].filter((item) => !item.done)

  useEffect(() => {
    api.summaryStatus().then(setSummaryStatus).catch(() => undefined)
  }, [])

  // 选项目录到位后补上默认值（首屏渲染时目录还没回来）。
  // 顺手把目录也存下来给面板用。写状态待在 promise 回调里，不在 effect 体内同步写。
  useEffect(() => {
    let active = true
    loadSummaryCatalog()
      .then((catalog) => {
        if (!active) return
        setSummaryCatalog(catalog)
        setSummaryOptions((current) =>
          current.sections.length ? current : defaultSummaryOptions(catalog),
        )
      })
      .catch((reason: unknown) => {
        if (!active) return
        setSummaryCatalogError(
          reason instanceof Error ? reason.message : '读取总结选项失败',
        )
      })
    return () => {
      active = false
    }
  }, [])

  // 清空链接后不再显示上一次的预估：读的时候兜一层就够了
  const activeSingleEstimate = captureMode === 'single' && source.trim() ? singleEstimate : null
  const estimateText = (() => {
    const total = captureMode === 'batch' ? batchPreflight?.estimate?.total_seconds : activeSingleEstimate?.total
    const high = captureMode === 'batch' ? batchPreflight?.estimate?.total_high_seconds : activeSingleEstimate?.high
    if (!total) return null
    const tokens = captureMode === 'batch' ? batchPreflight?.estimated_tokens ?? 0 : activeSingleEstimate?.tokens ?? 0
    const minutes = (value: number) => Math.max(1, Math.round(value / 60))
    const tokenText = tokens ? ` · 约 ${(tokens / 10000).toFixed(1)} 万 token` : ''
    return `预计约 ${minutes(total)}～${minutes(high || total)} 分钟${tokenText}（粗估，解析出时长后会更新）`
  })()

  function submitMode() {
    // mode 只是给旧逻辑的兜底值，后端会按所选的模型推导
    return modelId.startsWith('faster-whisper') ? 'accurate' : 'fast'
  }

  // 没配总结用的 Key 时提交必然失败，直接把入口拦住并说清去哪儿填
  const summaryBlocked = summaryStatus !== null && !summaryStatus.ready
  // 用户可以在设置里换服务商，提示里要说出实际是哪一家
  const summaryLabel = summaryStatus?.provider_label || '所选的模型服务'

  function confirmSummaryPrivacy() {
    if (window.localStorage.getItem('vtw:summary-privacy') === 'yes') return true
    const ok = window.confirm(
      `总结文档由 ${summaryLabel} 生成：这次的转写稿文本会发送给该服务。\n音视频、Cookie 与平台凭据仍然只留在本机。\n\n继续提交？`,
    )
    if (ok) window.localStorage.setItem('vtw:summary-privacy', 'yes')
    return ok
  }

  function togglePreferSubtitle(next: boolean) {
    setPreferSubtitle(next)
    // 开关状态记到设置里，下次打开保持上次的选择
    void api.updateSettings({ prefer_subtitle: next }).catch(() => undefined)
  }

  async function submit(event: FormEvent) {
    event.preventDefault()
    const sources = batchLines(batchSource)
    if (summaryBlocked) return
    if (captureMode === 'single' && !source.trim()) return
    if (captureMode === 'batch' && (!batchPreflight?.can_submit || sources.length === 0)) return
    if (!confirmSummaryPrivacy()) return
    setSubmitting(true)
    setError('')
    setNotice('')
    setCreatedBatchId('')
    setBatchDetail(null)
    try {
      if (captureMode === 'batch') {
        const created = await api.createBatch({
          sources,
          mode: submitMode(),
          model_id: modelId || null,
          prefer_subtitle: preferSubtitle,
          client_request_id: crypto.randomUUID(),
          summary_options: summaryOptions,
          summary_agent_mode: summaryAgentMode,
          ...mergePayload('batch', mergeChoice),
        })
        setJobs((current) => [...created.jobs, ...current].slice(0, 4))
        setFocusedJobId(created.jobs[0]?.id ?? '')
        setBatchSource('')
        setBatchPreflight(null)
        setCreatedBatchId(created.id)
        setNotice(
          created.summary_mode === 'merge'
            ? `已创建批次，共 ${created.total_count} 条链接；全部提取完成后会合成一篇总结。`
            : `已创建批次，共 ${created.total_count} 条链接。`,
        )
        setMergeChoice(emptyMergeChoice())
        return
      }
      const created = await api.createJob({
        source_type: 'url',
        source,
        mode: submitMode(),
        model_id: modelId || null,
        prefer_subtitle: preferSubtitle,
        summary_options: summaryOptions,
        summary_agent_mode: summaryAgentMode,
        ...mergePayload('single', mergeChoice),
      })
      setJobs((current) => [created, ...current].slice(0, 4))
      setFocusedJobId(created.id)
      setSource('')
      setNotice(
        mergeChoice.target
          ? `已加入队列，完成后会并入《${mergeChoice.target.title}》。`
          : '已加入队列，完成后会自动归档到文案库。',
      )
      setMergeChoice(emptyMergeChoice())
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : '创建任务失败，请稍后重试')
    } finally {
      setSubmitting(false)
    }
  }

  async function upload(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0]
    event.target.value = ''
    if (!file) return
    setUploading(true)
    setError('')
    setNotice('')
    try {
      const created = await api.uploadJob(
        file,
        submitMode(),
        modelId || null,
        preferSubtitle,
        summaryOptions,
        mergePayload('single', mergeChoice),
        summaryAgentMode,
      )
      setJobs((current) => [created, ...current].slice(0, 4))
      setFocusedJobId(created.id)
      setNotice(`“${file.name}”已加入队列。`)
      setMergeChoice(emptyMergeChoice())
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : '导入失败，请确认文件可用')
    } finally {
      setUploading(false)
    }
  }

  // 任务执行优先显示正在跑的任务；其次是本次会话刚提交的那条（含完成/失败结果）。
  // 刷新页面后两个来源都为空，面板回到空态，不会回显上次的任务。
  const activeJob = jobs.find((job) => job.status === 'queued' || job.status === 'running')
  const focusedJob = focusedJobId ? jobs.find((job) => job.id === focusedJobId) : undefined
  const current = activeJob ?? focusedJob ?? null

  // 提取一完成就把总结文档推到用户面前，不必再去「总结文档」页里找
  const announcedSummaryJob = useRef('')
  useEffect(() => {
    if (!current || current.status !== 'completed') return
    const summaryId = current.summary_id
    if (!summaryId || announcedSummaryJob.current === current.id) return
    announcedSummaryJob.current = current.id
    setSummaryPreviewId(summaryId)
    // 新总结稿已经落库，顺手刷新「最近生成的总结文档」
    setSummaryRefresh((value) => value + 1)
  }, [current])

  // 整批合并出来的稿子不在任何一条子任务上，只能从批次详情里发现
  const announcedBatchSummary = useRef('')
  useEffect(() => {
    if (!batchDetail || batchDetail.summary_status !== 'done' || !batchDetail.summary_id) return
    if (announcedBatchSummary.current === batchDetail.id) return
    announcedBatchSummary.current = batchDetail.id
    setSummaryPreviewId(batchDetail.summary_id)
    setSummaryRefresh((value) => value + 1)
  }, [batchDetail])

  useEffect(() => {
    let active = true
    api
      .summaries({ limit: 5 })
      .then((page) => {
        if (active) setRecentSummaries(page.items)
      })
      .catch(() => undefined)
    return () => {
      active = false
    }
  }, [summaryRefresh])

  async function retryJob(id: string) {
    setError('')
    try {
      const created = await api.retryJob(id)
      setJobs((current) => [created, ...current].slice(0, 4))
      setFocusedJobId(created.id)
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : '重新提取失败，请稍后再试')
    }
  }

  async function retryMergedSummary() {
    if (!batchDetail) return
    setRetryingSummary(true)
    setError('')
    try {
      setBatchDetail(await api.retryBatchSummary(batchDetail.id))
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : '重试合并总结失败，请稍后再试')
    } finally {
      setRetryingSummary(false)
    }
  }

  return (
    <div className="page workbench-page">
      <header className="page-header hero-header">
        <div>
          <h1>不想看完整视频？一键剧透，化身精美文稿</h1>
          <p>粘贴链接或导入本地文件，AI 自动抓取字幕、语音识别并生成总结，全程在你这台电脑完成。</p>
        </div>
        <div className="local-chip"><ShieldCheck size={16} /> 纯本地处理</div>
      </header>

      {/* 首次使用引导：模型管理 / 平台连接未完成时显示，配好后自动消失 */}
      {pendingSetup.length > 0 && (
        <div className="setup-banner" role="note">
          <div className="setup-banner-title">
            <span className="setup-banner-mark"><Rocket size={18} /></span>
            <div>
              <strong>首次使用：先完成这两步</strong>
              <p>配置完成后这里会自动消失。</p>
            </div>
          </div>
          <div className="setup-banner-items">
            {pendingSetup.map((item) => {
              const Icon = item.icon
              return (
                <div className="setup-item" key={item.id}>
                  <span className="setup-item-icon"><Icon size={16} /></span>
                  <div className="setup-item-text">
                    <strong>{item.title}</strong>
                    <p>{item.desc}</p>
                  </div>
                  <Link className="setup-item-link" to={item.to}>{item.action} →</Link>
                </div>
              )
            })}
          </div>
          <p className="setup-banner-note">
            选择你相应的视频平台、适合你自己视频类型的模型就行。
          </p>
        </div>
      )}

      {/* 左列：提取 + 最近文案；右列：任务动态竖条 */}
      <div className="workbench-grid">
        <div className="workbench-main">
      <section className="capture-card" aria-labelledby="capture-title">
        <div className="capture-heading">
          <div>
            <h2 id="capture-title">视频总结</h2>
            <p>支持 B站、抖音、快手、小红书、视频号的链接或分享文案，也可以导入本地音视频文件</p>
          </div>
        </div>
        <div className="capture-switch-row">
        <div className="segmented-switch" role="radiogroup" aria-label="提取方式">
          <button
            type="button"
            role="radio"
            aria-checked={captureMode === 'single'}
            className={captureMode === 'single' ? 'active' : ''}
            onClick={() => selectCaptureMode('single')}
          >
            <Link2 size={16} /> 单条提取
          </button>
          <button
            type="button"
            role="radio"
            aria-checked={captureMode === 'batch'}
            className={captureMode === 'batch' ? 'active' : ''}
            onClick={() => selectCaptureMode('batch')}
          >
            <ListPlus size={16} /> 批量提取
          </button>
        </div>
        {/* Key 状态只是个提醒，不是核心组件：做成小方块贴在切换器右侧，点它去设置 */}
        {summaryStatus && (
          <Link
            className={summaryBlocked ? 'key-chip needs' : 'key-chip ok'}
            to="/settings"
            title={
              summaryBlocked
                ? `还没有配置 ${summaryLabel} API Key，点这里去设置`
                : `已配置 ${summaryLabel} API Key（只加密保存在本机），点这里可修改`
            }
          >
            {summaryBlocked ? <TriangleAlert size={13} /> : <CircleCheck size={13} />}
            {summaryBlocked ? '未配置 Key · 点击设置' : 'Key 已设置 · 点击修改'}
          </Link>
        )}
        </div>
        <form onSubmit={submit}>
          {captureMode === 'single' ? (
            <>
              <label className="sr-only" htmlFor="source-url">视频链接或分享文案</label>
              <div className="source-input-wrap">
                {/* 用 text 而不是 url：App 里复制出来的整段分享文案含中文，
                    浏览器的 url 校验会直接拦下提交；链接由后端从文案里提取。 */}
                <div className="source-input-field">
                  <input
                    id="source-url"
                    ref={sourceInput}
                    type="text"
                    value={source}
                    onChange={(event) => setSource(event.target.value)}
                    placeholder="粘贴 B站、抖音、快手、小红书、视频号链接或分享文案"
                    autoComplete="off"
                    required
                  />
                  {/* 有内容才出现：一键清空，不用一行行退格 */}
                  {source && (
                    <button
                      className="input-clear"
                      type="button"
                      onClick={() => {
                        setSource('')
                        sourceInput.current?.focus()
                      }}
                      aria-label="清空输入框"
                      title="清空"
                    >
                      <X size={16} strokeWidth={2.4} />
                    </button>
                  )}
                </div>
                <button className="primary-button" type="submit" disabled={submitting || summaryBlocked || !source.trim()}>
                  {submitting ? <LoaderCircle className="spin" size={17} /> : <Sparkles size={17} />}
                  {submitting ? '正在提交' : '开始提取'}
                </button>
              </div>
            </>
          ) : (
            <div className="batch-source-wrap">
              <label htmlFor="batch-source">每行粘贴一条视频链接或分享文案</label>
              <textarea
                id="batch-source"
                value={batchSource}
                onChange={(event) => changeBatchSource(event.target.value)}
                placeholder={'https://www.bilibili.com/video/...\nhttps://v.douyin.com/...\n每行一条，最多 50 条'}
                rows={7}
              />
              <div className="batch-submit-row">
                <span>{batchLines(batchSource).length}/50 条</span>
                <button
                  className="primary-button"
                  type="submit"
                  disabled={submitting || preflighting || summaryBlocked || !batchPreflight?.can_submit}
                >
                  {submitting ? <LoaderCircle className="spin" size={17} /> : <Sparkles size={17} />}
                  {submitting ? '正在创建批次' : `开始批量提取${batchPreflight?.can_submit ? `（${batchPreflight.valid_count}）` : ''}`}
                </button>
              </div>
              {preflighting && <p className="batch-preflight pending"><LoaderCircle className="spin" size={15} /> 正在检查链接…</p>}
              {!preflighting && batchPreflight?.can_submit && (
                <p className="batch-preflight valid"><CircleCheck size={15} /> {batchPreflight.valid_count} 条链接均可提交</p>
              )}
              {!preflighting && batchPreflight && !batchPreflight.can_submit && (
                <div className="batch-preflight issues" role="alert">
                  <p><TriangleAlert size={15} /> 请先修正以下条目</p>
                  <ul>
                    {batchPreflight.items.filter((item) => item.status !== 'valid').map((item) => (
                      <li key={`${item.position}-${item.status}`}>第 {item.position} 行：{item.message}</li>
                    ))}
                  </ul>
                </div>
              )}
              {batchLines(batchSource).length > 50 && (
                <p className="batch-preflight issues" role="alert"><TriangleAlert size={15} /> 单个批次最多 50 条，请拆成多个批次提交。</p>
              )}
              {preflightError && <p className="batch-preflight issues" role="alert"><TriangleAlert size={15} /> {preflightError}</p>}
              {batchPreflight?.summary_error && (
                <p className="batch-preflight issues" role="alert"><TriangleAlert size={15} /> {batchPreflight.summary_error}</p>
              )}
            </div>
          )}
          <div className="agent-mode-panel">
            <div className="agent-mode-head">
              <div>
                <strong>生成方式</strong>
                <small>同一条视频，可以选择更稳妥或更自主的处理方式。</small>
              </div>
            </div>
            <div className="agent-mode-options" role="radiogroup" aria-label="总结生成方式">
              <button
                type="button"
                role="radio"
                aria-checked={summaryAgentMode === 'standard'}
                className={summaryAgentMode === 'standard' ? 'agent-mode-option active' : 'agent-mode-option'}
                onClick={() => setSummaryAgentMode('standard')}
                disabled={submitting || uploading}
              >
                <strong>标准生成</strong>
                <small>按你选好的章节和格式写作，完成后检查遗漏和偏离。</small>
              </button>
              <button
                type="button"
                role="radio"
                aria-checked={summaryAgentMode === 'smart'}
                className={summaryAgentMode === 'smart' ? 'agent-mode-option active' : 'agent-mode-option'}
                onClick={() => setSummaryAgentMode('smart')}
                disabled={submitting || uploading}
              >
                <span className="agent-mode-option-title">智能 Agent</span>
                <small>自己决定查哪些视频内容、是否参考已确认的偏好，并在交付前核对。</small>
              </button>
            </div>
            {summaryAgentMode === 'smart' && (
              <p className="agent-mode-note">
                本地视频会尝试识别画面文字；在线视频主要读取语音内容。识别不到画面时会自动改用文字完成。
              </p>
            )}
          </div>

          <MergeSummaryPanel
            batchMode={captureMode === 'batch'}
            value={mergeChoice}
            onChange={setMergeChoice}
            disabled={submitting || uploading}
          />
          <SummaryOptionsPanel
            value={summaryOptions}
            onChange={setSummaryOptions}
            catalog={summaryCatalog}
            error={summaryCatalogError}
            estimate={estimateText}
            disabled={submitting || uploading}
            attention={captureMode === 'single' ? Boolean(source.trim()) : Boolean(batchSource.trim())}
          />
          <div className="capture-options">
            <details className="model-picker-disclosure">
              <summary><span>识别模型</span><strong>{selectedModel ? shortModelName(selectedModel.name) : '尚未选择'}</strong><small>更换</small></summary>
              <div className="model-picker" role="radiogroup" aria-label="识别模型">
                {models.map((model) => {
                  const ready = model.state === 'ready'
                  const name = shortModelName(model.name)
                  return (
                    <button
                      key={model.id}
                      type="button"
                      role="radio"
                      aria-checked={modelId === model.id}
                      className={modelId === model.id ? 'model-option active' : 'model-option'}
                      onClick={() => setModelId(model.id)}
                      disabled={!ready}
                      title={ready
                        ? `没有字幕时用 ${name} 识别。`
                        : `${name} 还没安装，去「模型管理」页下载后才能选中。`}
                    >
                      <span className="model-option-title">
                        {name}
                        <span className={`model-dot ${ready ? 'ready' : 'missing'}`} aria-hidden="true" />
                      </span>
                      <span className="model-option-sub">{modelSubtitle(model)}</span>
                    </button>
                  )
                })}
              </div>
            </details>
            <input
              ref={fileInput}
              hidden
              type="file"
              accept="audio/*,video/*,.mkv,.flac,.opus"
              onChange={upload}
            />
            {captureMode === 'single' ? (
              <button className="file-button" type="button" onClick={() => fileInput.current?.click()} disabled={uploading || summaryBlocked}>
                {uploading ? <LoaderCircle className="spin" size={16} /> : <FileUp size={16} />}
                {uploading ? '正在导入' : '导入本地文件'}
              </button>
            ) : <span className="batch-file-note">首版批量模式仅支持链接</span>}
          </div>
          <div className="subtitle-toggle">
            {/* 只有这一行是控件区，下面的说明是纯文本，读说明时不会误触 */}
            <label className="subtitle-toggle-head" htmlFor="prefer-subtitle">
              <strong>优先使用平台字幕</strong>
              <input
                id="prefer-subtitle"
                type="checkbox"
                checked={preferSubtitle}
                onChange={(event) => togglePreferSubtitle(event.target.checked)}
              />
              <span className="toggle" aria-hidden="true" />
            </label>
            <small>
              （{preferSubtitle
                ? '有字幕就直接读取，B 站的 AI 字幕也算，不下载音轨转写，速度最快；代价是这类字幕没有标点，文案按一行一句展示。'
                : `已关闭：跳过平台字幕，始终用 ${modelId ? shortModelName(models.find((item) => item.id === modelId)?.name ?? '') : '所选模型'} 重新转写，文案自带标点和分段。`}）
            </small>
          </div>
          {missingModels.length > 0 && (
            <p className="capture-hint">
              {readyModels.length === 0 && '还没有可用的识别模型，'}
              {missingModels.map((item) => shortModelName(item.name)).join('、')} 未安装，去 <Link to="/models">模型管理</Link> 下载后即可选中；
              {preferSubtitle ? '只提取自带字幕的视频不受影响。' : '当前已关闭平台字幕，必须先装好模型才能转写。'}
            </p>
          )}
          {/* 模型未装好时上面那条已经说了「先装模型」，不再重复第二遍 */}
          {missingModels.length === 0 && !preferSubtitle && !modelId && (
            <p className="capture-hint">
              已关闭平台字幕，但还没有选择识别模型：请到 <Link to="/models">模型管理</Link> 里选一个，或重新打开「优先使用平台字幕」。
            </p>
          )}
          {error && <p className="form-message error" role="alert">{error}</p>}
          {notice && (
            <p className="form-message success" role="status">
              {notice} {createdBatchId && <Link to={`/jobs?batch=${createdBatchId}`}>查看批次</Link>}
            </p>
          )}
        </form>
      </section>

        <section className="panel">
          <div className="section-heading">
            <div><h2>最近生成的总结文档</h2><p>这个应用的主产出，点开可继续编辑或导出</p></div>
            <Link to="/summaries">查看全部 <ArrowRight size={15} /></Link>
          </div>
          {recentSummaries.length === 0 ? (
            <div className="compact-empty">
              <span>还没有总结文档</span>
              <p>提交一条视频链接，提取完成会自动生成并显示在这里。</p>
            </div>
          ) : (
            <div className="document-list">
              {recentSummaries.map((summary) => (
                <button
                  className="document-row"
                  type="button"
                  key={summary.id}
                  onClick={() => setSummaryPreviewId(summary.id)}
                >
                  <span className="cover-thumb">
                    <FileText size={15} />
                  </span>
                  <span className="document-info">
                    <strong>{summary.title}</strong>
                    <small>
                      {timeLabel(summary.updated_at)} ·{' '}
                      {summaryCatalog?.labels.doc_type[summary.doc_type] ?? summary.doc_type}
                    </small>
                  </span>
                  <ArrowRight size={16} />
                </button>
              ))}
            </div>
          )}
        </section>
        </div>

        <section className={`panel task-panel${current || batchDetail ? '' : ' is-empty'}`}>
          <div className="section-heading">
            <div>
              <h2>任务执行</h2>
              <p>{batchDetail ? '批次里每一条的实时进度' : '当前提取任务的实时进度'}</p>
            </div>
            <Link to="/jobs">全部任务 <ArrowRight size={15} /></Link>
          </div>
          {/* 批量任务要逐条显示子任务：单任务面板（TaskExecution）只够放一条，
              批次跑起来时用它只能看到最先提交的那条，看不到其余进度。 */}
          {batchDetail ? (
            <BatchExecution
              batch={batchDetail}
              titles={titles}
              onOpenDocument={setDocPreviewId}
              onOpenSummary={setSummaryPreviewId}
              onRetrySummary={() => void retryMergedSummary()}
              retryingSummary={retryingSummary}
            />
          ) : current ? (
            <TaskExecution
              job={current}
              title={jobDisplayTitle(current, titles)}
              onOpenSummary={setSummaryPreviewId}
              onOpenDocument={setDocPreviewId}
              onRetry={retryJob}
            />
          ) : (
            <>
              <PixelWaiter />
              <div className="compact-empty"><span>没有正在执行的任务</span><p>提交提取后，这里会实时显示每一步进度。</p></div>
            </>
          )}
        </section>
      </div>
      {docPreviewId && (
        <DocumentPreviewModal key={docPreviewId} documentId={docPreviewId} backTo="/" backLabel="工作台" onClose={() => setDocPreviewId('')} />
      )}
    {summaryPreviewId && (
      <SummaryPreviewModal
        key={summaryPreviewId}
        summaryId={summaryPreviewId}
        onClose={() => setSummaryPreviewId('')}
      />
    )}
    </div>
  )
}
