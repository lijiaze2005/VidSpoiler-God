// 登录态相关的本机状态。
// 「离线查看模式」是给未登录用户留的读口子：能看本机已有内容，但不能提交任务。

export const OFFLINE_KEY = 'vtw:offline-mode'

export function isOfflineMode(): boolean {
  try {
    return window.localStorage.getItem(OFFLINE_KEY) === 'yes'
  } catch {
    return false
  }
}

export function enterOfflineMode(): void {
  try {
    window.localStorage.setItem(OFFLINE_KEY, 'yes')
  } catch {
    // 隐私模式下写不了 localStorage：当作仅本次会话有效
  }
}

export function leaveOfflineMode(): void {
  try {
    window.localStorage.removeItem(OFFLINE_KEY)
  } catch {
    // 同上
  }
}
