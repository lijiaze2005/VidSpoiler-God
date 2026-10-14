import { Download, LoaderCircle, X } from 'lucide-react'
import { useCallback, useEffect, useRef, useState } from 'react'

import { api } from '../lib/api'
import { useModalDismiss } from '../lib/useModalDismiss'
import type { DocumentDetail, SummaryDetail } from '../types'

/**
 * 导出前的预览弹窗。
 *
 * 规则：Word / PDF 这类「导出去的文件」一律先看后下——预览里看到的就是文件里的内容，
 * 确认无误再点下面的下载按钮，避免点错格式、或改完没保存就导出。
 */

export interface ExportOption {
  label: string
  url: string
}

export function ExportPreviewModal({
  title,
  subtitle,
  previewUrl,
  exports,
  onClose,
}: {
  title: string
  subtitle?: string
  /** 内联的 PDF 预览地址：渲染出来的就是导出文件本身的页面 */
  previewUrl: string
  exports: ExportOption[]
  onClose: () => void
}) {
  const [closing, setClosing] = useState(false)
  const closingRef = useRef(false)

  const requestClose = useCallback(() => {
    if (closingRef.current) return
    closingRef.current = true
    setClosing(true)
    window.setTimeout(onClose, 150)
  }, [onClose])

  useModalDismiss(true, requestClose)

  function download(url: string) {
    // 用临时链接触发下载：后端现场生成文件，浏览器直接存到本机
    const anchor = document.createElement('a')
    anchor.href = url
    anchor.download = ''
    anchor.click()
  }

  return (
    <div
      className={closing ? 'modal-overlay closing' : 'modal-overlay'}
      onClick={requestClose}
      role="presentation"
    >
      <section
        className={closing ? 'modal-dialog export-preview-dialog closing' : 'modal-dialog export-preview-dialog'}
        role="dialog"
        aria-modal="true"
        aria-label="导出预览"
        onClick={(event) => event.stopPropagation()}
      >
        <header className="modal-head">
          <div className="modal-title">
            <strong title={title}>{title}</strong>
          </div>
          <button className="icon-button" type="button" onClick={requestClose} aria-label="关闭预览">
            <X size={17} />
          </button>
        </header>

        {subtitle && <div className="modal-meta"><span>{subtitle}</span></div>}

        {/* 直接内嵌后端生成的 PDF：页面尺寸、页边距、分页都与导出文件逐页一致 */}
        <div className="modal-body export-preview-body">
          <iframe className="export-preview-frame" src={previewUrl} title="导出预览" />
          <p className="export-preview-note">
            上面就是导出的 PDF 页面本身（A4、页边距、分页一致）；Word 版式与它相同，只是由 Word 排版。
          </p>
        </div>

        <footer className="modal-foot export-preview-foot">
          <span className="export-preview-tip">确认内容无误后下载：</span>
          {exports.map((item) => (
            <button
              key={item.url}
              className="primary-button"
              type="button"
              onClick={() => download(item.url)}
            >
              <Download size={15} /> {item.label}
            </button>
          ))}
        </footer>
      </section>
    </div>
  )
}

/** 总结稿：按 id 取回正文再预览，列表页用 */
export function SummaryExportPreview({
  summaryId,
  onClose,
}: {
  summaryId: string
  onClose: () => void
}) {
  const [detail, setDetail] = useState<SummaryDetail | null>(null)
  const [error, setError] = useState('')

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

  if (error) {
    return (
      <div className="modal-overlay" onClick={onClose} role="presentation">
        <section className="modal-dialog" onClick={(event) => event.stopPropagation()}>
          <p className="form-message error modal-error" role="alert">{error}</p>
        </section>
      </div>
    )
  }
  if (!detail) {
    return (
      <div className="modal-overlay" role="presentation">
        <section className="modal-dialog" onClick={(event) => event.stopPropagation()}>
          <p className="export-preview-tip">
            <LoaderCircle className="spin" size={15} /> 正在准备预览…
          </p>
        </section>
      </div>
    )
  }
  return (
    <ExportPreviewModal
      title={detail.title}
      subtitle={`来源：${detail.document_title}`}
      previewUrl={api.summaryPreviewUrl(summaryId)}
      exports={[
        { label: '下载 Word', url: api.summaryExportUrl(summaryId, 'docx') },
        { label: '下载 PDF', url: api.summaryExportUrl(summaryId, 'pdf') },
      ]}
      onClose={onClose}
    />
  )
}

/** 文案（语音转写稿）：按 id 取回正文再预览，编辑页的导出按钮用 */
export function DocumentExportPreview({
  documentId,
  onClose,
}: {
  documentId: string
  onClose: () => void
}) {
  const [detail, setDetail] = useState<DocumentDetail | null>(null)
  const [error, setError] = useState('')

  useEffect(() => {
    let active = true
    api
      .document(documentId)
      .then((value) => {
        if (active) setDetail(value)
      })
      .catch((reason: unknown) => {
        if (active) setError(reason instanceof Error ? reason.message : '读取文案失败')
      })
    return () => {
      active = false
    }
  }, [documentId])

  if (error) {
    return (
      <div className="modal-overlay" onClick={onClose} role="presentation">
        <section className="modal-dialog" onClick={(event) => event.stopPropagation()}>
          <p className="form-message error modal-error" role="alert">{error}</p>
        </section>
      </div>
    )
  }
  if (!detail) {
    return (
      <div className="modal-overlay" role="presentation">
        <section className="modal-dialog" onClick={(event) => event.stopPropagation()}>
          <p className="export-preview-tip">
            <LoaderCircle className="spin" size={15} /> 正在准备预览…
          </p>
        </section>
      </div>
    )
  }
  return (
    <ExportPreviewModal
      title={detail.title}
      subtitle={`${detail.word_count} 字 · ${detail.segments.length} 段`}
      previewUrl={api.documentPreviewUrl(documentId)}
      exports={[
        { label: '下载 Word', url: api.exportUrl(documentId, 'docx') },
        { label: '下载 PDF', url: api.exportUrl(documentId, 'pdf') },
      ]}
      onClose={onClose}
    />
  )
}
