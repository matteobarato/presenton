import '../../../../servers/nextjs/public/vendor/presenton-chart-config.js'

// Data labels on bars and slices take a readable colour against their fill, in the editor and the video.
function labelColor(position: string, type: string, fill: string) {
  const config = {
    data: { datasets: [{ backgroundColor: [fill] }] },
    options: { plugins: { datalabels: { color: '#475467', presentonOutsideColor: '#475467', presentonPosition: position } } },
  }
  window.presentonPrepareTemplateChartConfig(config as never)
  const color = (config.options.plugins.datalabels as { color: unknown }).color
  const context = { chart: { getDatasetMeta: () => ({ type }) }, datasetIndex: 0, dataIndex: 0, dataset: config.data.datasets[0] }
  return typeof color === 'function' ? color(context) : color
}

describe('template chart data label colours', () => {
  it('uses white inside a dark bar and dark text inside a light one', () => {
    expect(labelColor('mid', 'bar', '#101828')).toBe('#FFFFFF')
    expect(labelColor('mid', 'bar', '#F5F5F5')).toBe('#101828')
    expect(labelColor('top', 'doughnut', 'rgba(0, 51, 102, 1)')).toBe('#FFFFFF')
  })

  it('keeps the text colour outside the shape and on lines', () => {
    expect(labelColor('outside', 'bar', '#101828')).toBe('#475467')
    expect(labelColor('mid', 'line', '#101828')).toBe('#475467')
  })
})
