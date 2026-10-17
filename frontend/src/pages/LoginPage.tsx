import { LoaderCircle, TriangleAlert } from 'lucide-react'
import { FormEvent, useRef, useState } from 'react'

import { api } from '../lib/api'
import type { AccountStatus, PasswordResetState } from '../types'

// 登录 / 注册 / 修改密码 / 找回密码：未登录时的第一屏。
// 账号由本机应用代理到 Supabase（/api/account/*），所以用户只认 8765 这一个地址。
// 管理员后台是另一套东西，入口压成卡片底部的一行小链接，不跟用户登录并列。

type Mode = 'login' | 'register' | 'change' | 'reset'

interface Props {
  account: AccountStatus
  onLoggedIn: () => void
}

/** 提交后给用户看的一条提示；kind 决定用哪种底色。 */
interface Notice {
  kind: 'info' | 'success' | 'warn'
  text: string
}

export function LoginPage({ account, onLoggedIn }: Props) {
  const [mode, setMode] = useState<Mode>('login')
  const [phone, setPhone] = useState('')
  const [password, setPassword] = useState('')
  const [passwordConfirm, setPasswordConfirm] = useState('')
  const [nickname, setNickname] = useState('')
  const [oldPassword, setOldPassword] = useState('')
  const [newPassword, setNewPassword] = useState('')
  const [newPasswordConfirm, setNewPasswordConfirm] = useState('')
  const [error, setError] = useState('')
  const [notice, setNotice] = useState<Notice | null>(null)
  const [resetState, setResetState] = useState<PasswordResetState | null>(null)
  const [busy, setBusy] = useState(false)
  const [showLogin, setShowLogin] = useState(false)
  const passwordRef = useRef<HTMLInputElement>(null)
  const newPasswordRef = useRef<HTMLInputElement>(null)

  function switchMode(next: Mode) {
    setMode(next)
    setError('')
    setNotice(null)
    if (next !== 'reset') setResetState(null)
  }

  async function submit(event: FormEvent) {
    event.preventDefault()
    setBusy(true)
    setError('')
    setNotice(null)
    try {
      if (mode === 'login') {
        await api.accountLogin({ phone: phone.trim(), password })
        onLoggedIn()
      } else if (mode === 'register') {
        if (password !== passwordConfirm) {
          // 不一致：清空两个密码框，让用户重新输入
          setPassword('')
          setPasswordConfirm('')
          passwordRef.current?.focus()
          throw new Error('两次输入的密码不一致，请重新输入')
        }
        await api.accountRegister({
          phone: phone.trim(),
          password,
          password_confirm: passwordConfirm,
          nickname: nickname.trim(),
        })
        onLoggedIn()
      } else if (mode === 'change') {
        if (newPassword !== newPasswordConfirm) {
          setNewPassword('')
          setNewPasswordConfirm('')
          newPasswordRef.current?.focus()
          throw new Error('两次输入的新密码不一致，请重新输入')
        }
        const result = await api.accountChangePassword({
          phone: phone.trim(),
          old_password: oldPassword,
          new_password: newPassword,
          new_password_confirm: newPasswordConfirm,
        })
        // 改完回到登录：手机号留着，用户只要再输一遍新密码
        setOldPassword('')
        setNewPassword('')
        setNewPasswordConfirm('')
        setPassword('')
        setMode('login')
        setNotice({
          kind: 'success',
          text: `${result.detail}（手机号已保留，输入新密码即可登录）`,
        })
      } else {
        const status = await api.accountRequestPasswordReset({ phone: phone.trim() })
        setResetState(status.state)
        setNotice({
          kind: status.state === 'done' ? 'success' : status.state === 'unknown' ? 'warn' : 'info',
          text: status.detail,
        })
      }
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : '操作失败，请稍后重试')
    } finally {
      setBusy(false)
    }
  }

  const showTabs = mode === 'login' || mode === 'register'
  const noticeClass =
    notice?.kind === 'success' ? 'valid' : notice?.kind === 'warn' ? 'issues' : 'pending'
  const submitLabel =
    mode === 'login' ? '登录' : mode === 'register' ? '注册并登录' : mode === 'change' ? '确认修改' : '提交申请'

  return (
    <div className="login-screen">
      <video
        className="login-bg"
        src="/assets/burst-paper.mp4"
        autoPlay
        loop
        muted
        playsInline
      />
      <div className="login-overlay">
        <div className="login-hero">
          <strong className="login-brandname">VidSpoiler</strong>
          <small className="login-slogan">不想看完视频？一键剧透，化身精美文稿</small>
        </div>
        {showLogin ? (
          <form className="login-card" onSubmit={submit}>
            {showTabs ? (
              <div className="login-tabs" role="tablist">
                <button
                  type="button"
                  role="tab"
                  aria-selected={mode === 'login'}
                  className={mode === 'login' ? 'active' : ''}
                  onClick={() => switchMode('login')}
                >
                  登录
                </button>
                <button
                  type="button"
                  role="tab"
                  aria-selected={mode === 'register'}
                  className={mode === 'register' ? 'active' : ''}
                  onClick={() => switchMode('register')}
                >
                  注册
                </button>
              </div>
            ) : (
              <div className="login-subhead">
                <strong>{mode === 'change' ? '修改密码' : '找回密码'}</strong>
                <button type="button" className="link-button" onClick={() => switchMode('login')}>
                  返回登录
                </button>
              </div>
            )}

            {!account.server_reachable && (
              <p className="batch-preflight issues" role="alert">
                <TriangleAlert size={15} /> 连不上 Supabase（{account.server_base_url || '未配置'}）。
                请检查网络，并在 <code>.env.local</code> 填写 <code>VTW_SUPABASE_URL</code> 与
                <code>VTW_SUPABASE_ANON_KEY</code>。
              </p>
            )}

            {error && (
              <p className="batch-preflight issues" role="alert">
                <TriangleAlert size={15} /> <span>{error}</span>
              </p>
            )}

            {notice && (
              <p className={`batch-preflight ${noticeClass}`} role="status">
                <span>{notice.text}</span>
              </p>
            )}

            <label className="login-field">
              <span>{mode === 'reset' ? '注册时的手机号' : '手机号'}</span>
              <input
                value={phone}
                onChange={(event) => setPhone(event.target.value)}
                inputMode="text"
                autoComplete="username"
                placeholder="手机号 / 账号"
                required
              />
            </label>

            {mode === 'register' && (
              <label className="login-field">
                <span>昵称（可选）</span>
                <input
                  value={nickname}
                  onChange={(event) => setNickname(event.target.value)}
                  maxLength={40}
                  placeholder="怎么称呼你"
                />
              </label>
            )}

            {(mode === 'login' || mode === 'register') && (
              <label className="login-field">
                <span>密码</span>
                <input
                  ref={passwordRef}
                  type="password"
                  value={password}
                  onChange={(event) => setPassword(event.target.value)}
                  autoComplete={mode === 'login' ? 'current-password' : 'new-password'}
                  placeholder={mode === 'register' ? '至少 8 位，不要用纯数字' : ''}
                  required
                />
              </label>
            )}

            {mode === 'register' && (
              <label className="login-field">
                <span>再输一次密码</span>
                <input
                  type="password"
                  value={passwordConfirm}
                  onChange={(event) => setPasswordConfirm(event.target.value)}
                  autoComplete="new-password"
                  required
                />
              </label>
            )}

            {mode === 'change' && (
              <>
                <label className="login-field">
                  <span>原密码</span>
                  <input
                    type="password"
                    value={oldPassword}
                    onChange={(event) => setOldPassword(event.target.value)}
                    autoComplete="current-password"
                    placeholder="现在用的密码"
                    required
                  />
                </label>
                <label className="login-field">
                  <span>新密码</span>
                  <input
                    ref={newPasswordRef}
                    type="password"
                    value={newPassword}
                    onChange={(event) => setNewPassword(event.target.value)}
                    autoComplete="new-password"
                    placeholder="至少 8 位，不要用纯数字"
                    required
                  />
                </label>
                <label className="login-field">
                  <span>再输一次新密码</span>
                  <input
                    type="password"
                    value={newPasswordConfirm}
                    onChange={(event) => setNewPasswordConfirm(event.target.value)}
                    autoComplete="new-password"
                    required
                  />
                </label>
              </>
            )}

            {mode === 'register' && (
              <p className="login-hint">
                不提供自助找回密码，请牢记密码；忘记了可以在登录页联系管理员重置。
              </p>
            )}

            <button className="primary-button login-submit" type="submit" disabled={busy}>
              {busy ? <LoaderCircle className="spin" size={17} /> : null}
              {busy ? '正在处理' : submitLabel}
            </button>

            {mode === 'change' && (
              <p className="login-hint">需要原密码才能改；改完密码后，其它设备要重新登录。</p>
            )}

            {mode === 'reset' && resetState === 'done' && (
              <button
                type="button"
                className="secondary-button full login-submit"
                onClick={() => switchMode('change')}
              >
                去修改密码
              </button>
            )}

            {mode === 'reset' && (
              <p className="login-hint">
                重置需要管理员在后台操作，提交后请耐心等待；管理员重置完，再回到这里点一次就能看到结果。
              </p>
            )}

            {showTabs && (
              <p className="login-hint login-links">
                <button type="button" className="link-button" onClick={() => switchMode('change')}>
                  修改密码
                </button>
                <span className="login-links-sep" aria-hidden="true">
                  ·
                </span>
                <button type="button" className="link-button" onClick={() => switchMode('reset')}>
                  忘记密码？联系管理员重置
                </button>
              </p>
            )}
          </form>
        ) : (
          <button type="button" className="login-trigger" onClick={() => setShowLogin(true)}>
            登录
          </button>
        )}
      </div>
    </div>
  )
}
