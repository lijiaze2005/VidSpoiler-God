import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'

import App from './App'
import './styles.css'

// 重新构建前端后，旧页面里记着的懒加载 chunk 文件名会失效。浏览器这时会报
// preloadError，页面看起来就是「点了没反应 / 一片空白」。自动刷新一次即可接上新版本。
window.addEventListener('vite:preloadError', (event) => {
  event.preventDefault()
  window.location.reload()
})

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <App />
  </StrictMode>,
)

