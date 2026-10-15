import {
  Check,
  CloudDownload,
  Download,
  ExternalLink,
  FolderOpen,
  HardDrive,
  Info,
  LoaderCircle,
  MonitorCog,
  RefreshCw,
  ShieldCheck,
  Sparkles,
  Trash2,
  X,
} from 'lucide-react'
import { FormEvent, useCallback, useEffect, useState } from 'react'

import { api } from '../lib/api'
import { formatBytes } from '../lib/format'
import { shortModelName } from '../lib/labels'
import type { AppSettings, RecognitionModel, UpdatePackage, UpdateProgress, UpdateState } from '../types'

const defaults: AppSettings = { theme: 'system', default_model: '', prefer_subtitle: false, keep_media: false, storage_path: '', fallback_api_key_set: false, fallback_api_key_length: 0, deepseek_api_key_set: false, deepseek_api_key_length: 0, auto_check_update: true, ignored_version: '' }

/** 下载与校验都算「进行中」：这期间要持续轮询进度。 */
function isRunning(progress: UpdateProgress | null) {
  return progress?.status === 'pending' || progress?.status === 'running' || progress?.status === 'verifying'
}

/** 后端给的是秒级时间戳；界面上只说「什么时候查的」。 */
function checkedLabel(value: number) {
  return new Intl.DateTimeFormat('zh-CN', { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' }).format(new Date(value * 1000))
}

function publishedLabel(value: string) {
  if (!value) return ''
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return ''
  return `发布于 ${new Intl.DateTimeFormat('zh-CN', { dateStyle: 'medium' }).format(date)}`
}

/** 没有「发现新版本」块时的状态行；跳过的那一版要明说，不能写成「已经是最新」。 */
function updateStatusText(state: UpdateState | null) {
  if (!state) return ''
  if (state.error) return state.error
  if (state.ignored_version && state.latest?.version === state.ignored_version) {
    return `已跳过 v${state.ignored_version} 的更新提示。`
  }
  return state.checked_at ? '当前已经是最新版本。' : '还没有检查过版本。'
}

export function SettingsPage() {
  const [settings, setSettings] = useState(defaults)
  const [models, setModels] = useState<RecognitionModel[]>([])
  const [saving, setSaving] = useState(false)
  const [message, setMessage] = useState('')
  const [modelsLoading, setModelsLoading] = useState(true)
  const [modelsError, setModelsError] = useState('')
  const [modelsReloadKey, setModelsReloadKey] = useState(0)
  // 两个 Key 都只写不读：明文不会回传到界面，已配置状态用黑点占位表示
  const [apiKey, setApiKey] = useState('')
  const [dsKey, setDsKey] = useState('')
  // 每个 Key 独立保存：确认/清除按钮各自调用接口，提示显示在本行
  const [apiSaving, setApiSaving] = useState(false)
  const [dsSaving, setDsSaving] = useState(false)
  const [apiHint, setApiHint] = useState('')
  const [dsHint, setDsHint] = useState('')
  // 校验没过时提示用红色，避免「已保存」被误读成「能用」
  const [dsCheckFailed, setDsCheckFailed] = useState(false)
  // 版本与更新
  const [updates, setUpdates] = useState<UpdateState | null>(null)
  const [checking, setChecking] = useState(false)
  const [notesOpen, setNotesOpen] = useState(false)
  const [updateBusy, setUpdateBusy] = useState('')
  const [updateMessage, setUpdateMessage] = useState('')

  const download = updates?.download ?? null
  const running = isRunning(download)
  // 下好的包以服务端的目录扫描为准：重开程序之后它还在
  const packageFile: UpdatePackage | null = updates?.package ?? null
  // 没有「发现新版本」块时的状态行；没有可说的内容时整行不渲染
  const statusText = updateStatusText(updates)

  /** 状态一变就广播给侧边栏：版本号与新版本提示在两个位置展示，不该各查一次。 */
  const publish = useCallback((state: UpdateState) => {
    setUpdates(state)
    window.dispatchEvent(new CustomEvent('vtw:updates', { detail: state }))
  }, [])

  const reloadUpdates = useCallback(async () => {
    publish(await api.updates())
  }, [publish])

  useEffect(() => {
    api.settings().then(setSettings).catch((reason: Error) => setMessage(reason.message))
  }, [])

  useEffect(() => {
    let active = true
    api.models()
      .then((catalog) => {
        if (active) setModels(catalog.models)
      })
      .catch(() => {
        if (active) setModelsError('模型列表读取失败，请检查本地服务后重试。')
      })
      .finally(() => {
        if (active) setModelsLoading(false)
      })
    return () => {
      active = false
    }
  }, [modelsReloadKey])

  // 首次打开就去问一次版本：后端按设置节流，关掉自动检查时连请求都不会发出去。
  useEffect(() => {
    let active = true
    api.updates()
      .then((state) => {
        if (active) publish(state)
      })
      .catch((reason: Error) => {
        // 本地服务还是旧版本时这里会 404：说出来，别让卡片一直停在「正在读取」
        if (active) setUpdateMessage(`读取版本信息失败：${reason.message}`)
      })
    return () => {
      active = false
    }
  }, [publish])

  // 下载中轮询进度；依赖布尔值，保证定时器在轮询期间保持稳定。
  useEffect(() => {
    if (!running) return
    const timer = window.setInterval(() => {
      void reloadUpdates().catch(() => undefined)
    }, 1200)
    return () => window.clearInterval(timer)
  }, [running, reloadUpdates])

  async function submit(event: FormEvent) {
    event.preventDefault()
    setSaving(true)
    setMessage('')
    // Key 由各自行内的「确认 / 清除」按钮独立保存，这里只保存其余设置
    const payload: Partial<AppSettings> = { ...settings }
    delete payload.fallback_api_key
    delete payload.deepseek_api_key
    try {
      const saved = await api.updateSettings(payload)
      setSettings(saved)
      setMessage('设置已保存在本机')
    } catch (reason) {
      setMessage(reason instanceof Error ? reason.message : '保存失败')
    } finally {
      setSaving(false)
    }
  }

  async function confirmApiKey() {
    if (!apiKey.trim()) return
    setApiSaving(true)
    setApiHint('')
    try {
      const saved = await api.updateSettings({ fallback_api_key: apiKey.trim() })
      setSettings(saved)
      setApiKey('')
      setApiHint('Key 已设置成功')
    } catch (reason) {
      setApiHint(reason instanceof Error ? reason.message : '保存失败')
    } finally {
      setApiSaving(false)
    }
  }

  async function clearApiKey() {
    setApiSaving(true)
    setApiHint('')
    try {
      const saved = await api.updateSettings({ fallback_api_key: '' })
      setSettings(saved)
      setApiKey('')
      setApiHint('Key 已清除')
    } catch (reason) {
      setApiHint(reason instanceof Error ? reason.message : '清除失败')
    } finally {
      setApiSaving(false)
    }
  }

  async function confirmDsKey() {
    if (!dsKey.trim()) return
    setDsSaving(true)
    setDsHint('')
    try {
      const saved = await api.updateSettings({ deepseek_api_key: dsKey.trim() })
      setSettings(saved)
      setDsKey('')
      const check = saved.deepseek_key_check
      if (check && !check.ok) {
        setDsCheckFailed(true)
        setDsHint(`已保存，但校验没过：${check.message}`)
      } else if (check) {
        setDsCheckFailed(false)
        setDsHint(`已保存并校验通过：${check.message}`)
      } else {
        setDsCheckFailed(false)
        setDsHint('Key 已设置成功')
      }
    } catch (reason) {
      setDsHint(reason instanceof Error ? reason.message : '保存失败')
    } finally {
      setDsSaving(false)
    }
  }

  async function clearDsKey() {
    setDsSaving(true)
    setDsHint('')
    try {
      const saved = await api.updateSettings({ deepseek_api_key: '' })
      setSettings(saved)
      setDsKey('')
      setDsHint('Key 已清除')
      setDsCheckFailed(false)
    } catch (reason) {
      setDsHint(reason instanceof Error ? reason.message : '清除失败')
    } finally {
      setDsSaving(false)
    }
  }

  /** 校验当前生效的 Key：改了 Key 之后想知道到底能不能用，点这个 */
  async function verifyDsKey() {
    setDsSaving(true)
    setDsHint('')
    try {
      const result = await api.verifyDeepseekKey()
      setDsCheckFailed(!result.ok)
      setDsHint(result.message)
    } catch (reason) {
      setDsCheckFailed(true)
      setDsHint(reason instanceof Error ? reason.message : '校验失败')
    } finally {
      setDsSaving(false)
    }
  }

  async function checkForUpdates() {
    setChecking(true)
    setUpdateMessage('')
    try {
      const state = await api.checkUpdates()
      publish(state)
      setUpdateMessage(state.error ?? (state.has_update || state.ignored_version ? '' : '已经是最新版本'))
    } catch (reason) {
      setUpdateMessage(reason instanceof Error ? reason.message : '检查更新失败')
    } finally {
      setChecking(false)
    }
  }

  /** 回填时只动这两个字段：设置页可能还有没保存的编辑，不能整份覆盖回去。 */
  async function patchUpdateSetting(payload: Partial<AppSettings>) {
    const saved = await api.updateSettings(payload)
    setSettings((current) => ({ ...current, ignored_version: saved.ignored_version, auto_check_update: saved.auto_check_update }))
    await reloadUpdates()
    return saved
  }

  async function startDownload() {
    setUpdateBusy('download')
    setUpdateMessage('')
    try {
      await api.downloadUpdate()
      await reloadUpdates()
    } catch (reason) {
      setUpdateMessage(reason instanceof Error ? reason.message : '下载失败')
    } finally {
      setUpdateBusy('')
    }
  }

  async function cancelDownload() {
    setUpdateBusy('cancel')
    setUpdateMessage('')
    try {
      await api.cancelUpdateDownload()
      await reloadUpdates()
    } catch (reason) {
      setUpdateMessage(reason instanceof Error ? reason.message : '取消失败')
    } finally {
      setUpdateBusy('')
    }
  }

  async function revealPackage() {
    try {
      const result = await api.revealUpdatePackage()
      if (!result.opened) setUpdateMessage(`请手动打开这个目录：${result.path}`)
    } catch (reason) {
      setUpdateMessage(reason instanceof Error ? reason.message : '打开目录失败')
    }
  }

  async function removePackage() {
    if (!window.confirm('删除已下载的安装包？下次要更新时需要重新下载。')) return
    setUpdateBusy('remove')
    setUpdateMessage('')
    try {
      await api.deleteUpdatePackage()
      await reloadUpdates()
    } catch (reason) {
      setUpdateMessage(reason instanceof Error ? reason.message : '删除失败')
    } finally {
      setUpdateBusy('')
    }
  }

  async function ignoreVersion() {
    const version = updates?.latest?.version
    if (!version) return
    setUpdateBusy('ignore')
    try {
      await patchUpdateSetting({ ignored_version: version })
      setUpdateMessage(`已跳过 v${version}，不再提示`)
    } catch (reason) {
      setUpdateMessage(reason instanceof Error ? reason.message : '跳过失败')
    } finally {
      setUpdateBusy('')
    }
  }

  async function restoreVersion() {
    setUpdateBusy('ignore')
    try {
      await patchUpdateSetting({ ignored_version: '' })
      setUpdateMessage('已恢复版本提示')
    } catch (reason) {
      setUpdateMessage(reason instanceof Error ? reason.message : '恢复失败')
    } finally {
      setUpdateBusy('')
    }
  }

  async function toggleAutoCheck(next: boolean) {
    setSettings((current) => ({ ...current, auto_check_update: next }))
    setUpdateMessage('')
    try {
      await patchUpdateSetting({ auto_check_update: next })
      if (next) setUpdateMessage('已开启：启动时会自动检查新版本')
    } catch (reason) {
      setSettings((current) => ({ ...current, auto_check_update: !next }))
      setUpdateMessage(reason instanceof Error ? reason.message : '保存失败')
    }
  }

  return (
    <div className="page settings-page">
      <header className="page-header"><div><h1>设置</h1><p>设置新任务的默认识别模型、外观与版本更新。</p></div></header>
      <form onSubmit={submit} className="settings-layout">
        <section className="settings-section panel">
          <div className="settings-heading"><span><MonitorCog size={19} /></span><div><h2>任务偏好</h2><p>新建提取时的默认行为。</p></div></div>
          <div className="setting-row">
            <span><label htmlFor="default-model"><strong>默认识别模型</strong></label><small>没有可用平台字幕时，默认使用这个模型；工作台可临时切换。</small></span>
            <div className="setting-control">
              <select id="default-model" value={settings.default_model} disabled={modelsLoading || Boolean(modelsError)} aria-describedby={modelsError ? 'default-model-error' : undefined} onChange={(event) => setSettings({ ...settings, default_model: event.target.value })}>
                {modelsLoading && <option value={settings.default_model}>正在读取模型…</option>}
                {/* 读不到模型清单时只显示中性说法：settings.default_model 是模型编号，不能直接给人看 */}
                {!modelsLoading && modelsError && <option value={settings.default_model}>暂不可用</option>}
                {!modelsLoading && !modelsError && models.map((model) => <option key={model.id} value={model.id} disabled={model.state !== 'ready'}>{shortModelName(model.name)}{model.state === 'ready' ? '' : '（未安装）'}</option>)}
              </select>
              {modelsError && <span className="field-error" id="default-model-error" role="alert">{modelsError}<button className="text-button" type="button" onClick={() => { setModelsLoading(true); setModelsError(''); setModelsReloadKey((value) => value + 1) }}>重试</button></span>}
            </div>
          </div>
        </section>
        <section className="settings-section panel">
          <div className="settings-heading"><span><Sparkles size={19} /></span><div><h2>AI 总结（DeepSeek）</h2><p>提取完成后自动生成成稿用的模型 Key。</p></div></div>
          <div className="setting-row">
            <span>
              <label htmlFor="deepseek-api-key"><strong>DeepSeek API Key</strong></label>
              <small>到 <a href="https://platform.deepseek.com/" target="_blank" rel="noreferrer">platform.deepseek.com</a> 申请。Key 经 Windows 加密后只保存在本机，不会上传云端。</small>
            </span>
            <div className="setting-control">
              <div className="api-key-field">
                <input
                  id="deepseek-api-key"
                  type="password"
                  autoComplete="off"
                  spellCheck={false}
                  placeholder={settings.deepseek_api_key_set ? '•'.repeat(settings.deepseek_api_key_length) : '粘贴 sk-...'}
                  value={dsKey}
                  onChange={(event) => setDsKey(event.target.value)}
                />
                <button className="text-button" type="button" disabled={!dsKey.trim() || dsSaving} onClick={() => void confirmDsKey()}>
                  {dsSaving ? '保存中' : '确认'}
                </button>
                {settings.deepseek_api_key_set && (
                  <button className="text-button" type="button" disabled={dsSaving} onClick={() => void clearDsKey()}>
                    清除
                  </button>
                )}
                <button className="text-button" type="button" disabled={dsSaving} onClick={() => void verifyDsKey()} title="校验当前 Key 能不能用（免费接口，不消耗额度）">
                  校验
                </button>
              </div>
              <small className={dsCheckFailed ? 'field-hint error' : 'field-hint'}>
                {dsHint || (settings.deepseek_api_key_set
                  ? '已设置：提交提取后会自动生成总结'
                  : '未配置：无法生成 AI 总结')}
              </small>
            </div>
          </div>
        </section>
        <section className="settings-section panel">
          <div className="settings-heading"><span><CloudDownload size={19} /></span><div><h2>兜底解析</h2><p>本机解析失败时的备用通道。</p></div></div>
          <div className="setting-row">
            <span>
              <label htmlFor="fallback-api-key"><strong>兜底解析接口 API Key</strong></label>
              <small>自建解析和 yt-dlp 拿不到视频时（多为平台风控），改用第三方接口取无水印直链继续识别；视频号必须配置。可到 <a href="https://api-new.ifphp.com/" target="_blank" rel="noreferrer">api-new.ifphp.com</a> 注册获取。Key 加密保存在本机。</small>
            </span>
            <div className="setting-control">
              <div className="api-key-field">
                <input
                  id="fallback-api-key"
                  type="password"
                  autoComplete="off"
                  spellCheck={false}
                  placeholder={settings.fallback_api_key_set ? '•'.repeat(settings.fallback_api_key_length) : '粘贴 API Key'}
                  value={apiKey}
                  onChange={(event) => setApiKey(event.target.value)}
                />
                <button className="text-button" type="button" disabled={!apiKey.trim() || apiSaving} onClick={() => void confirmApiKey()}>
                  {apiSaving ? '保存中' : '确认'}
                </button>
                {settings.fallback_api_key_set && (
                  <button className="text-button" type="button" disabled={apiSaving} onClick={() => void clearApiKey()}>
                    清除
                  </button>
                )}
              </div>
              <small className="field-hint">
                {apiHint || (settings.fallback_api_key_set
                  ? '已设置：主链路失败时会自动使用'
                  : '未配置：主链路失败时直接报错')}
              </small>
            </div>
          </div>
        </section>
        <section className="settings-section panel">
          <div className="settings-heading"><span><HardDrive size={19} /></span><div><h2>本地存储</h2><p>当前版本由工作台统一管理文件位置。</p></div></div>
          <div className="storage-summary">
            <ShieldCheck size={20} />
            <span><strong>文案和模型都保存在这台电脑上</strong><small>内容按账号分开存放：换账号登录看不到别人的东西。临时音视频默认在处理后清理。</small></span>
          </div>
          <label className="toggle-row" htmlFor="keep-media">
            <span><strong>保留原始音视频</strong><small>开启后可在编辑页对照收听，但会持续占用磁盘空间。</small></span>
            <input id="keep-media" type="checkbox" checked={settings.keep_media} onChange={(event) => setSettings({ ...settings, keep_media: event.target.checked })} />
            <span className="toggle" aria-hidden="true" />
          </label>
          <div className="settings-actions">
            <span className="save-message" role="status">{message && <><Check size={15} /> {message}</>}</span>
            <button className="primary-button" type="submit" disabled={saving}>{saving ? <LoaderCircle className="spin" size={17} /> : <Check size={17} />}{saving ? '保存中' : '保存设置'}</button>
          </div>
        </section>
        <section className="settings-section panel">
          <div className="settings-heading"><span><Info size={19} /></span><div><h2>关于与更新</h2><p>查看版本、检查并下载新版本。</p></div></div>
          <div className="setting-row">
            <span>
              <strong>当前版本</strong>
              <small>
                {updates ? `v${updates.current_version} · ${updates.packaged ? '打包版（免安装）' : '开发模式'}` : '正在读取版本信息…'}
                {updates?.checked_at ? ` · 上次检查 ${checkedLabel(updates.checked_at)}` : ''}
              </small>
            </span>
            <div className="setting-control">
              <button className="secondary-button" type="button" disabled={checking} onClick={() => void checkForUpdates()}>
                {checking ? <LoaderCircle className="spin" size={16} /> : <RefreshCw size={16} />}
                {checking ? '检查中' : '检查更新'}
              </button>
            </div>
          </div>

          {updates?.has_update && updates.latest ? (
            <div className="update-block">
              <div className="update-head">
                <strong>发现新版本 v{updates.latest.version}</strong>
                <small>{publishedLabel(updates.latest.published_at)}</small>
              </div>
              {updates.latest.notes && (
                <div className="update-notes">
                  <button className="text-button" type="button" onClick={() => setNotesOpen((value) => !value)}>
                    {notesOpen ? '收起更新说明' : '查看更新说明'}
                  </button>
                  {notesOpen && <pre className="release-notes">{updates.latest.notes}</pre>}
                </div>
              )}

              {(running || download?.status === 'ready' || download?.status === 'failed') && download && (
                <div className="update-progress" role="status" aria-live="polite">
                  <div className="progress-track"><span style={{ width: `${Math.max(download.percent, 2)}%` }} /></div>
                  <div className="update-progress-meta">
                    <span>{download.error ?? download.message}</span>
                    <span>{download.total_bytes > 0 ? `${formatBytes(download.downloaded_bytes)} / ${formatBytes(download.total_bytes)}` : ''}</span>
                  </div>
                </div>
              )}

              <div className="settings-actions">
                <span className="save-message" role="status">{updateMessage}</span>
                <div className="update-actions">
                  {running ? (
                    <button className="secondary-button" type="button" disabled={updateBusy === 'cancel'} onClick={() => void cancelDownload()}>
                      <X size={16} /> 取消下载
                    </button>
                  ) : (
                    <button className="primary-button" type="button" disabled={updateBusy === 'download'} onClick={() => void startDownload()}>
                      {updateBusy === 'download' ? <LoaderCircle className="spin" size={16} /> : <Download size={16} />}
                      {download?.status === 'failed' ? '重新下载' : '下载新版'}
                    </button>
                  )}
                  {updates.latest.page_url && (
                    <a className="text-button" href={updates.latest.page_url} target="_blank" rel="noreferrer"><ExternalLink size={15} /> 前往发布页</a>
                  )}
                  <button className="text-button" type="button" disabled={updateBusy === 'ignore'} onClick={() => void ignoreVersion()}>跳过此版本</button>
                </div>
              </div>
            </div>
          ) : (
            (statusText || updateMessage || updates?.ignored_version) && (
              <p className="update-status" role="status">
                {statusText}
                {updates?.ignored_version && (
                  <>
                    {statusText ? ' ' : ''}
                    <button className="text-button" type="button" disabled={updateBusy === 'ignore'} onClick={() => void restoreVersion()}>恢复提示</button>
                  </>
                )}
                {updateMessage ? `${statusText ? ' ' : ''}${updateMessage}` : ''}
              </p>
            )
          )}

          {packageFile && (
            <div className="update-package">
              <span>
                <strong>新版本已经下载到本机</strong>
                <small>{packageFile.file_name} · {formatBytes(packageFile.size)}</small>
              </span>
              <div className="update-actions">
                <button className="secondary-button" type="button" onClick={() => void revealPackage()}><FolderOpen size={16} /> 打开下载目录</button>
                <button className="text-button" type="button" disabled={updateBusy === 'remove'} onClick={() => void removePackage()}><Trash2 size={15} /> 删除安装包</button>
              </div>
              <p className="field-hint">
                关闭工作台后，把压缩包解压覆盖程序目录即可完成更新。文案、模型与平台凭据都在数据目录里，替换程序目录不会丢；也可以直接到发布页下载新版。
              </p>
            </div>
          )}

          <label className="toggle-row" htmlFor="auto-check-update">
            <span><strong>启动时自动检查更新</strong><small>打开界面时查一次（超过 12 小时才会真的联网），也可以在「检查更新」里手动查。</small></span>
            <input id="auto-check-update" type="checkbox" checked={settings.auto_check_update} onChange={(event) => void toggleAutoCheck(event.target.checked)} />
            <span className="toggle" aria-hidden="true" />
          </label>
        </section>
      </form>
    </div>
  )
}
