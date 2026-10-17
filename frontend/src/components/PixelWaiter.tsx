/**
 * 等待中的像素小人：没有任务在跑时，替掉任务面板底下那排装饰柱状图。
 *
 * 画法是「一个字符 = 一个像素」：把形象写成一张字符表，运行时铺成 SVG 方格子，
 * 想改形象只动这张表，不用碰动画与布局。颜色代号见 PALETTE。
 *
 * 它纯装饰（aria-hidden）：文案仍由外面那两行字负责，读屏用户不会听到多余内容。
 * 跳动的动画在 CSS 里（.pixel-waiter-*），并且遵守 prefers-reduced-motion。
 */

const PALETTE: Record<string, string> = {
  h: '#4a3941', // 头发与鞋
  s: '#f4c9a4', // 脸、手臂
  e: '#4a3941', // 眼睛
  m: '#c4586f', // 嘴
  b: '#e67a9e', // 上身（品牌粉）
  p: '#b98a99', // 裤子
  f: '#4a3941', // 鞋
  d: '#7fb3d5', // 等得着急的那滴汗
}

const ART = [
  '...hhhhhh...',
  '..hhhhhhhh..',
  '..hssssssh..',
  '..hsessesh..',
  '..hssssssh..',
  '...smmmms...',
  '....ssss....',
  '..bbbbbbbb..',
  '.sbbbbbbbbs.',
  '.sbbbbbbbbs.',
  '..bbbbbbbb..',
  '...bbbbbb...',
  '...pp..pp...',
  '...pp..pp...',
  '..ff....ff..',
]

type Pixel = { x: number; y: number; color: string }

function toPixels(): Pixel[] {
  const pixels: Pixel[] = []
  ART.forEach((row, y) => {
    Array.from(row).forEach((char, x) => {
      const color = PALETTE[char]
      if (color) pixels.push({ x, y, color })
    })
  })
  return pixels
}

const PIXELS = toPixels()
const WIDTH = ART[0].length
const HEIGHT = ART.length

export function PixelWaiter() {
  return (
    <div className="pixel-waiter" aria-hidden="true">
      <div className="pixel-waiter-stage">
        {/* 跳动的是外层这个 div，不是 svg：HTML 元素的 transform 用 CSS 像素，
            而 SVG 元素里的 translate 走的是 viewBox 单位，差一个数量级容易踩坑 */}
        <div className="pixel-waiter-figure">
          <svg
            className="pixel-waiter-art"
            viewBox={`0 0 ${WIDTH} ${HEIGHT}`}
            shapeRendering="crispEdges"
            focusable="false"
          >
            {PIXELS.map((pixel) => (
              <rect
                key={`${pixel.x}-${pixel.y}`}
                x={pixel.x}
                y={pixel.y}
                width={1}
                height={1}
                fill={pixel.color}
              />
            ))}
          </svg>
        </div>
        <span className="pixel-waiter-drop" />
        <span className="pixel-waiter-shadow" />
      </div>
    </div>
  )
}
