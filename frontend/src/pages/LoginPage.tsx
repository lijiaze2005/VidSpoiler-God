import { LoaderCircle, TriangleAlert } from 'lucide-react'
import { FormEvent, useRef, useState } from 'react'

import { api } from '../lib/api'
import { enterOfflineMode } from '../lib/account'
import type { AccountStatus } from '../types'

// 登录 / 注册：未登录时的第一屏。
// 账号服务端是本机应用代理过来的（/api/account/*），所以用户只认 8765 这一个地址。

interface Props {
  account: AccountStatus
  onLoggedIn: () => void
}

export function LoginPage({ account, onLoggedIn }: Props) {
  // 登录门户分两端：用户登录（手机号账号）和管理员登录（后端管理后台）
  const [portal, setPortal] = useState<'user' | 'admin'>('user')
  const [mode, setMode] = useState<'login' | 'register'>('login')
  const [phone, setPhone] = useState('')
  const [password, setPassword] = useState('')
  const [passwordConfirm, setPasswordConfirm] = useState('')
  const [nickname, setNickname] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [showLogin, setShowLogin] = useState(false)
  const passwordRef = useRef<HTMLInputElement>(null)

  async function submit(event: FormEvent) {
    event.preventDefault()
    if (portal !== 'user') return
    setBusy(true)
    setError('')
    try {
      if (mode === 'login') {
        await api.accountLogin({ phone: phone.trim(), password })
      } else {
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
      }
      onLoggedIn()
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : '操作失败，请稍后重试')
    } finally {
      setBusy(false)
    }
  }

  function offline() {
    enterOfflineMode()
    window.location.reload()
  }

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
          <small className="login-slogan">不想看完视频？一键剧透成稿</small>
        </div>
        {showLogin ? (
        <form className="login-card" onSubmit={submit}>
          <div className="login-tabs" role="tablist">
          <button
            type="button"
            role="tab"
            aria-selected={portal === 'user'}
            className={portal === 'user' ? 'active' : ''}
            onClick={() => {
              setPortal('user')
              setError('')
            }}
          >
            用户登录
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={portal === 'admin'}
            className={portal === 'admin' ? 'active' : ''}
            onClick={() => {
              setPortal('admin')
              setError('')
            }}
          >
            管理员登录
          </button>
        </div>

        {!account.server_reachable && (
          <p className="batch-preflight issues" role="alert">
            <TriangleAlert size={15} /> 连不上账号服务端（{account.server_base_url}）。
            请先启动服务端：在 <code>server</code> 目录执行 <code>manage.py runserver</code>。
          </p>
        )}

        {portal === 'user' ? (
          <>
            <div className="login-tabs" role="tablist">
              <button
                type="button"
                role="tab"
                aria-selected={mode === 'login'}
                className={mode === 'login' ? 'active' : ''}
                onClick={() => {
                  setMode('login')
                  setError('')
                }}
              >
                登录
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={mode === 'register'}
                className={mode === 'register' ? 'active' : ''}
                onClick={() => {
                  setMode('register')
                  setError('')
                }}
              >
                注册
              </button>
            </div>

            {error && (
              <p className="batch-preflight issues" role="alert">
                <TriangleAlert size={15} /> <span>{error}</span>
              </p>
            )}

            <label className="login-field">
              <span>手机号</span>
              <input
                value={phone}
                onChange={(event) => setPhone(event.target.value)}
                inputMode="numeric"
                autoComplete="tel"
                placeholder="11 位手机号"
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

            {mode === 'register' && (
              <p className="login-hint">
                不提供找回密码功能，请牢记你的密码。
              </p>
            )}

            <button className="primary-button login-submit" type="submit" disabled={busy}>
              {busy ? <LoaderCircle className="spin" size={17} /> : null}
              {busy ? '正在处理' : mode === 'login' ? '登录' : '注册并登录'}
            </button>

            <p className="login-hint">
              忘记密码请联系管理员重置。
              <button className="link-button" type="button" onClick={offline}>
                先看看本机已有内容（不能提交新任务）
              </button>
            </p>
          </>
        ) : (
          <div className="admin-login">
            <a className="primary-button login-submit admin-open" href="/admin/" target="_blank" rel="noreferrer">
              打开管理后台
            </a>
          </div>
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
