// 复制文本：优先剪贴板 API，不可用或未授权时退回临时 textarea。
// 「复制全文」这类出口都用它，保证各处的降级行为一致。
export async function copyText(text: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text)
    return true
  } catch {
    // 常见于非安全上下文或用户拒绝授权，继续尝试兜底方案
  }
  try {
    const holder = document.createElement('textarea')
    holder.value = text
    holder.setAttribute('readonly', '')
    holder.style.position = 'fixed'
    holder.style.top = '0'
    holder.style.opacity = '0'
    document.body.appendChild(holder)
    holder.select()
    const ok = document.execCommand('copy')
    document.body.removeChild(holder)
    return ok
  } catch {
    return false
  }
}
