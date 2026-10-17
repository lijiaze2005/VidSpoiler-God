import { Component, type ErrorInfo, type ReactNode } from 'react'
import { useLocation } from 'react-router-dom'

/**
 * 兜底：任何页面渲染出错时给一张能操作的错误页，而不是整块白屏。
 * 白屏最容易让人以为「数据没了」，这里至少说清是哪段文字出错、能回工作台。
 */
export class ErrorBoundary extends Component<
  { children: ReactNode },
  { error: Error | null }
> {
  state = { error: null as Error | null }

  static getDerivedStateFromError(error: Error) {
    return { error }
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error('页面渲染出错', error, info)
  }

  render() {
    if (!this.state.error) return this.props.children
    return (
      <div className="page error-page">
        <h1>这个页面没能打开</h1>
        <p className="form-message error" role="alert">
          {this.state.error.message || '页面渲染出错'}
        </p>
        <p className="error-page-tip">你的文案和总结稿都还在本机，没有丢。</p>
        <div className="error-actions">
          <button
            className="secondary-button"
            type="button"
            onClick={() => {
              this.setState({ error: null })
              window.location.hash = '#/'
            }}
          >
            回到工作台
          </button>
          <button className="secondary-button" type="button" onClick={() => window.location.reload()}>
            重新加载
          </button>
        </div>
      </div>
    )
  }
}

/** 换路由时重建边界：上一个页面的错误不该把下一个页面也卡住。 */
export function RouteErrorBoundary({ children }: { children: ReactNode }) {
  const location = useLocation()
  return <ErrorBoundary key={location.pathname}>{children}</ErrorBoundary>
}
