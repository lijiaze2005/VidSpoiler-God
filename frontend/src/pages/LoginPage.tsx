import { LoaderCircle, LockKeyhole, TriangleAlert } from 'lucide-react'
import { FormEvent, useState } from 'react'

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
  const [mode, setMode] = useState<'login' | 'register'>('login')
  const [phone, setPhone] = useState('')
  const [password, setPassword] = useState('')
  const [passwordConfirm, setPasswordConfirm] = useState('')
  const [nickname, setNickname] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  async function submit(event: FormEvent) {
    event.preventDefault()
    setBusy(true)
    setError('')
    try {
      if (mode === 'login') {
        await api.accountLogin({ phone: phone.trim(), password })
      } else {
        if (password !== passwordConfirm) {
          throw new Error('两次输入的密码不一致')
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
      <form className="login-card" onSubmit={submit}>
        <div className="login-brand">
          <LockKeyhole size={20} />
          <div>
            <strong>视频总结助手</strong>
            <small>登录后即可提交任务并生成总结文档</small>
          </div>
        </div>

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

        {!account.server_reachable && (
          <p className="batch-preflight issues" role="alert">
            <TriangleAlert size={15} /> 连不上账号服务端（{account.server_base_url}）。
            请先启动服务端：在 <code>server</code> 目录执行 <code>manage.py runserver</code>。
          </p>
        )}
        {error && (
          <p className="batch-preflight issues" role="alert">
            <TriangleAlert size={15} /> {error}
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

        <button className="primary-button login-submit" type="submit" disabled={busy}>
          {busy ? <LoaderCircle className="spin" size={17} /> : null}
          {busy ? '正在处理' : mode === 'login' ? '登录' : '注册并登录'}
        </button>

        <p className="login-hint">
          忘记密码请联系管理员重置；管理员就在软件里「管理后台」。
          <button className="link-button" type="button" onClick={offline}>
            先看看本机已有内容（不能提交新任务）
          </button>
        </p>
      </form>
    </div>
  )
}
