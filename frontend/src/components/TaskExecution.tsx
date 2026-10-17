import { Film, FileText, KeyRound, RotateCcw } from 'lucide-react'
import { Link } from 'react-router-dom'

import { PlatformBadge } from './PlatformBadge'
import { api } from '../lib/api'
import { jobStatusLabels } from '../lib/labels'
import { tokenUsageLine } from '../lib/tokenUsage'
import type { Job } from '../types'

/**
 * 「任务执行」的流程步骤。后端阶段归并成四步展示：
 * fetching_subtitle（B站字幕任务）与 downloading 都算「获取内容」。
 */
const flowSteps: { keys: string[]; label: string }[] = [
  { keys: ['resolving'], label: '读取来源' },
  { keys: ['fetching_subtitle', 'downloading'], label: '获取内容' },
  { keys: ['transcribing'], label: '识别语音' },
  { keys: ['writing'], label: '整理文案' },
  // 总结是主产出，单独占一步：它要花时间，用户需要知道进度
  { keys: ['summarizing', 'done'], label: '生成总结文档' },
]

/**
 * 这几类错误都是「本机缺访问凭据」，用户能自己去平台连接页解决。
 * 后端会把「去哪儿、点什么」写进 error_message，这里再给一个直接跳过去的按钮，
 * 免得用户在文字里找路。
 */
const credentialErrorCodes = ['COOKIE_REQUIRED', 'COOKIE_INVALID']

type StepState = 'done' | 'current' | 'pending'

/**
 * 右栏的「任务执行」卡片：封面、标题，以及当前任务每一步的流程和进度。
 */
export function TaskExecution({
  job,
  title,
  onOpenSummary,
  onOpenDocument,
  onRetry,
}: {
  job: Job
  title: string
  onOpenSummary: (summaryId: string) => void
  onOpenDocument: (documentId: string) => void
  onRetry: (jobId: string) => void
}) {
  const stageIndex = flowSteps.findIndex((step) => step.keys.includes(job.stage))
  const usage = tokenUsageLine(job.prompt_tokens ?? 0, job.completion_tokens ?? 0)

  function stepState(index: number): StepState {
    if (job.status === 'completed') return 'done'
    // waiting/queued 或未知阶段：还没踏进第一步
    if (stageIndex === -1) return index === 0 ? 'current' : 'pending'
    return index < stageIndex ? 'done' : index === stageIndex ? 'current' : 'pending'
  }

  return (
    <div className={`task-exec${job.status === 'failed' ? ' failed' : ''}`}>
      <div className="task-exec-head">
        {job.document_id ? (
          <img
            className="task-exec-cover"
            src={api.coverUrl(job.document_id)}
            alt=""
            onError={(event) => { event.currentTarget.style.visibility = 'hidden' }}
          />
        ) : (
          <span className="task-exec-cover task-exec-placeholder" aria-hidden="true">
            <Film size={22} />
          </span>
        )}
        <div className="task-exec-info">
          <strong title={title}>{title}</strong>
          <div className="task-exec-meta">
            <PlatformBadge platform={job.platform} />
            <span className={`status-chip ${job.status}`}>{jobStatusLabels[job.status] ?? job.status}</span>
            {job.summary_agent_mode === 'smart' && (
              <span className="agent-inline-badge smart">智能 Agent</span>
            )}
          </div>
        </div>
      </div>

      {job.status === 'failed' && (
        <p className="task-exec-error" role="alert">{job.error_message ?? job.message}</p>
      )}
      {job.status === 'failed' && credentialErrorCodes.includes(job.error_code ?? '') && (
        <Link className="text-button task-exec-open" to="/connectors">
          <KeyRound size={15} /> 去「平台连接」获取访问权限
        </Link>
      )}

      <ol className="task-flow">
        {flowSteps.map((step, index) => {
          const state = stepState(index)
          // 每一步都带进度条：已完成=满格、进行中=真实百分比、还没开始=空条
          const percent = state === 'done' ? 100 : state === 'current' ? job.progress : 0
          return (
            <li key={step.label} className={`task-flow-step ${state}`}>
              <span className="task-flow-dot" aria-hidden="true" />
              <div className="task-flow-body">
                <strong>{step.label}</strong>
                {state === 'current' && job.status === 'running' && (
                  <small>{job.message}</small>
                )}
                {state === 'current' && job.status === 'queued' && <small>排队等待中…</small>}
                {state === 'current' && job.status === 'failed' && <small>{job.message}</small>}
                <div
                  className="step-progress"
                  role="progressbar"
                  aria-valuenow={percent}
                  aria-valuemin={0}
                  aria-valuemax={100}
                  aria-label={`${step.label} 进度 ${percent}%`}
                >
                  <span className="step-progress-fill" style={{ width: `${percent}%` }} />
                  <span className="step-progress-text">{percent}%</span>
                </div>
              </div>
            </li>
          )
        })}
      </ol>

      {usage && <p className="task-token-usage">{usage}</p>}

      {/* 主产出排在最前面：这是用户真正要的东西 */}
      {job.status === 'completed' && job.summary_id && (
        <button
          className="primary-button task-exec-open"
          type="button"
          onClick={() => onOpenSummary(job.summary_id as string)}
        >
          <FileText size={15} /> 查看总结文档
        </button>
      )}
      {job.status === 'completed' && job.document_id && (
        <button className="text-button task-exec-open" type="button" onClick={() => onOpenDocument(job.document_id as string)}>
          <FileText size={15} /> 查看原始文案
        </button>
      )}
      {job.batch_id && job.status !== 'completed' && job.status !== 'queued' && job.status !== 'running' && (
        <Link className="text-button task-exec-open" to={`/jobs?batch=${job.batch_id}`}>
          查看所属批次
        </Link>
      )}
      {!job.batch_id && job.status !== 'completed' && job.status !== 'queued' && job.status !== 'running' && (
        <button className="text-button task-exec-open" type="button" onClick={() => onRetry(job.id)}>
          <RotateCcw size={15} /> 重新提取
        </button>
      )}
    </div>
  )
}
