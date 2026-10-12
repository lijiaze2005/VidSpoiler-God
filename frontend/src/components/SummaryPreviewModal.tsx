import { Copy, Download, ExternalLink, X } from 'lucide-react'
import { useCallback, useEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'

import { api } from '../lib/api'
import { copyText } from '../lib/clipboard'
import { useModalDismiss } from '../lib/useModalDismiss'
import type { SummaryDetail } from '../types'

/**
 * 总结文档预览弹窗（只读）。
 *
 * 这是应用的主产出，所以任务一完成就把它弹出来：看完可以直接进编辑页改，
 * 也可以就地导出 Word / PDF 或复制全文。
 */
export function SummaryPreviewModal({
  summaryId,
  onClose,
}: {
  summaryId: string
  onClose: () => void
}) {
  const [detail, setDetail] = useState<SummaryDetail | null>(null)
  const [error, setError] = useState('')
  const [copied, setCopied] = useState(false)
  const [closing, setClosing] = useState(false)
  const closingRef = useRef(false)

  const requestClose = useCallback(() => {
    if (closingRef.current) return
    closingRef.current = true
    setClosing(true)
    window.setTimeout(onClose, 150)
  }, [onClose])

  // Esc 关闭 + 弹窗期间锁住背景滚动，两条都由 useModalDismiss 统一处理
  useModalDismiss(true, requestClose)

  useEffect(() => {
    let active = true
    api
      .summary(summaryId)
      .then((value) => {
        if (active) setDetail(value)
      })
      .catch((reason: unknown) => {
        if (active) setError(reason instanceof Error ? reason.message : '读取总结文档失败')
      })
    return () => {
      active = false
    }
  }, [summaryId])

  // 本地取数很快：等数据到了再一次性渲染，避免闪一下「正在打开」
  if (!detail && !error) return null

  async function copyAll() {
    if (!detail) return
    const ok = await copyText(detail.content_markdown || detail.content_html)
    if (ok) {
      setCopied(true)
      window.setTimeout(() => setCopied(false), 2000)
    } else {
      setError('复制失败：浏览器没有授权剪贴板访问')
    }
  }

  return (
    <div
      className={closing ? 'modal-overlay closing' : 'modal-overlay'}
      onClick={requestClose}
      role="presentation"
    >
      <section
        className={closing ? 'modal-dialog closing' : 'modal-dialog'}
        role="dialog"
        aria-modal="true"
        aria-label="总结文档预览"
        onClick={(event) => event.stopPropagation()}
      >
        <header className="modal-head">
          <div className="modal-title">
            <strong title={detail?.title}>{detail?.title ?? '无法预览'}</strong>
          </div>
          <button className="icon-button" type="button" onClick={requestClose} aria-label="关闭预览">
            <X size={17} />
          </button>
        </header>

        {error && (
          <p className="form-message error modal-error" role="alert">
            {error}
          </p>
        )}

        {detail && (
          <>
            <div className="modal-meta">
              <span>来源：{detail.document_title}</span>
              {detail.model && <span>{detail.model}</span>}
              <span>
                {detail.prompt_tokens + detail.completion_tokens} tokens ·{' '}
                {Math.round(detail.duration_seconds)} 秒
              </span>
            </div>
            <div
              className="modal-body summary-preview-body"
              dangerouslySetInnerHTML={{ __html: detail.content_html }}
            />
            <footer className="modal-foot">
              <button className="text-button" type="button" onClick={() => void copyAll()}>
                <Copy size={15} /> {copied ? '已复制' : '复制全文'}
              </button>
              <span className="modal-export">
                <Download size={15} />
                <span className="sr-only">导出格式</span>
                <span className="format-chips">
                  <a href={api.summaryExportUrl(detail.id, 'docx')} title="导出 Word">
                    DOCX
                  </a>
                  <a href={api.summaryExportUrl(detail.id, 'pdf')} title="导出 PDF">
                    PDF
                  </a>
                </span>
              </span>
              <Link className="primary-button" to={`/summaries/${detail.id}`} onClick={requestClose}>
                <ExternalLink size={15} /> 打开编辑
              </Link>
            </footer>
          </>
        )}
      </section>
    </div>
  )
}
