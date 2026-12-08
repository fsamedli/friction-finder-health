import { useEffect, useRef } from 'react'

// Two families of survey-like traces meet, diverge, and settle across the hero.
// The illustration is decorative and deliberately carries no data labels.
export default function SignalField() {
  const ref = useRef<HTMLCanvasElement>(null)
  useEffect(() => {
    const canvas = ref.current
    if (!canvas) return
    const draw = () => {
      const ctx = canvas.getContext('2d')
      if (!ctx) return
      const { width, height } = canvas.getBoundingClientRect()
      const scale = Math.min(window.devicePixelRatio || 1, 2)
      canvas.width = Math.round(width * scale)
      canvas.height = Math.round(height * scale)
      ctx.scale(scale, scale)
      for (let row = 0; row < 68; row++) {
        const depth = row / 67
        ctx.beginPath()
        for (let x = -4; x <= width + 4; x += 4) {
          const u = x / width
          const fold = Math.sin(u * 6.6 + depth * 3.2 - 0.3)
          const swell = Math.sin(u * 7.4 - depth * 1.7)
          const y = height * (0.52 + fold * 0.13 + swell * 0.12 + depth * 0.34)
          if (x === -4) ctx.moveTo(x, y)
          else ctx.lineTo(x, y)
        }
        ctx.strokeStyle = row === 26 ? 'rgba(22,115,201,.58)' : 'rgba(22,115,201,' + (0.10 + depth * 0.26) + ')'
        ctx.lineWidth = row === 26 ? 1.4 : 0.8
        ctx.stroke()
      }
    }
    const size = new ResizeObserver(draw)
    size.observe(canvas)
    draw()
    return () => size.disconnect()
  }, [])
  return <canvas ref={ref} aria-hidden="true" className="ff-traces" />
}
