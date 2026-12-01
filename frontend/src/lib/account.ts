// 登录态相关的本机状态。
//
// 这里曾经有「离线查看模式」（未登录也能看本机已有内容）。数据改成按账号分空间
// 之后它没有意义了：没登录就没有任何账号的数据可看，留着反而会被当成能绕过的口子。
// 前端只保留一句清理代码，把老用户浏览器里残留的标记抹掉。

import type { AccountStatus } from '../types'

const LEGACY_OFFLINE_KEY = 'vtw:offline-mode'

export function clearLegacyOfflineMode(): void {
  try {
    window.localStorage.removeItem(LEGACY_OFFLINE_KEY)
  } catch {
    // 隐私模式下读不到 localStorage：忽略
  }
}

/** 登录后才需要持续检查账号是否被封；登录页不做后台轮询。 */
export function shouldWatchAccount(account: AccountStatus | null): boolean {
  return Boolean(account?.logged_in)
}
