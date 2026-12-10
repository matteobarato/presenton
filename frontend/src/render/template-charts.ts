// Chart hydration for template-v2 slides rendered into a shadow root.
// Ported from servers/nextjs/app/(presentation-generator)/components/TemplateV2HtmlSlidePreview.tsx
import {
  loadChartBrowserRuntime,
  type ChartConfigurationLike,
  type ChartInstanceLike,
} from '@/render/legacy/lib/chart-browser'

import '../../../servers/nextjs/public/vendor/presenton-chart-config.js'

type ChartGlobalState = { status: 'pending' | 'ready' | 'error'; pending: number; rendered: number; message?: string }

declare global {
  interface Window {
    presentonPrepareTemplateChartConfig(config: ChartConfigurationLike): void
    presentonLoadChartFonts(): Promise<void>
    __PRESENTON_JSON_CHARTS__?: ChartGlobalState
  }
}

// Shared with exporters that wait for `status === 'ready'`.
function globalState(): ChartGlobalState {
  return (window.__PRESENTON_JSON_CHARTS__ ??= { status: 'ready', pending: 0, rendered: 0 })
}

function markPending(count: number) {
  if (count <= 0) return
  const state = globalState()
  state.pending += count
  state.status = 'pending'
  delete state.message
}

function markReady(count: number) {
  if (count <= 0) return
  const state = globalState()
  if (state.status === 'error') return
  state.pending = Math.max(0, state.pending - count)
  state.rendered += count
  if (state.pending === 0) state.status = 'ready'
}

function markError(message: string) {
  const state = globalState()
  state.pending = 0
  state.status = 'error'
  state.message = message
}

/**
 * Renders every `canvas[data-presenton-chart]` under `root`. Resolves once all
 * charts are drawn (or rejects); the returned `dispose` destroys the charts.
 */
export function hydrateTemplateCharts(root: ParentNode): { done: Promise<void>; dispose: () => void } {
  const charts: ChartInstanceLike[] = []
  let disposed = false
  let completed = false
  let registered = 0

  const canvases = Array.from(root.querySelectorAll<HTMLCanvasElement>('canvas[data-presenton-chart]')).filter(
    (canvas) => canvas.getAttribute('data-chart-config'),
  )

  const done = (async () => {
    if (!canvases.length) return
    registered = canvases.length
    markPending(registered)
    try {
      const { Chart } = await loadChartBrowserRuntime()
      await window.presentonLoadChartFonts()
      if (disposed) return
      canvases.forEach((canvas) => {
        Chart.getChart(canvas)?.destroy()
        const config = JSON.parse(canvas.getAttribute('data-chart-config') ?? '{}') as ChartConfigurationLike
        window.presentonPrepareTemplateChartConfig(config)
        const chart = new Chart(canvas, config)
        chart.update('none')
        canvas.dataset.presentonChartRendered = 'true'
        charts.push(chart)
      })
      completed = true
      markReady(registered)
    } catch (error) {
      if (disposed) return
      completed = true
      markError(error instanceof Error ? error.message : String(error))
      throw error
    }
  })()

  return {
    done,
    dispose() {
      disposed = true
      if (!completed) markReady(registered)
      charts.forEach((chart) => chart.destroy())
    },
  }
}
