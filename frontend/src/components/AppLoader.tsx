/**
 * 进入工作台时的加载动画。
 *
 * 造型来自 Uiverse 的 santhosh_4929/helpless-fly-70（MIT License，
 * Copyright (c) 2023 Uiverse.io，https://uiverse.io/santhosh_4929/helpless-fly-70）：
 * 一圈会转着放大的小球，下面一行会呼吸的文字。颜色换成了应用自己的米白系。
 */
export function AppLoader({ label }: { label: string }) {
  return (
    <div className="app-loader">
      <div className="circle-loader" aria-hidden="true">
        {[0, 1, 2, 3, 4, 5, 6].map((index) => (
          <span className="circle" key={index} />
        ))}
      </div>
      <p className="loading-text" role="status">
        {label}
      </p>
    </div>
  )
}
