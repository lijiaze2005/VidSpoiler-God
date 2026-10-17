/** token 用量的统一展示：低于 1 万给精确值，超过就压成「万」。 */

export function formatTokenCount(value: number): string {
  const count = Math.max(0, Math.round(Number.isFinite(value) ? value : 0))
  if (count >= 10000) {
    const tenThousands = Number((count / 10000).toFixed(1))
    return `${tenThousands} 万`
  }
  return String(count).replace(/\B(?=(\d{3})+(?!\d))/g, ',')
}

export function tokenUsageLine(promptTokens: number, completionTokens: number): string {
  const total = Math.max(0, promptTokens) + Math.max(0, completionTokens)
  if (total <= 0) return ''
  return `已用 ${formatTokenCount(total)} token（输入 ${formatTokenCount(promptTokens)} / 输出 ${formatTokenCount(completionTokens)}）`
}

export function tokenEstimateLine(lowTokens: number, highTokens: number): string {
  if (lowTokens <= 0 && highTokens <= 0) return ''
  return `预计 ${formatTokenCount(lowTokens)}–${formatTokenCount(highTokens)} token（粗估）`
}
