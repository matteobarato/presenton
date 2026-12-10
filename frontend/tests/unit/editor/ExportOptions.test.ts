import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'
import { createPinia, setActivePinia } from 'pinia'
import { useEditorStore } from '@/stores/editor'
import { ttsLangKey } from '@/composables/useTtsLanguage'
import { ApiError } from '@/api/errors'
import type { Presentation, SlideAnimation } from '@/api/types'
import ExportOptions from '@/components/editor/export/ExportOptions.vue'

const m = vi.hoisted(() => ({
  exportPresentation: vi.fn(),
  listExportTasks: vi.fn(),
  startVideoExport: vi.fn(),
  startSlideVideoPreview: vi.fn(),
  getVideoExport: vi.fn(),
  deleteVideoExport: vi.fn(),
  listTtsLanguages: vi.fn(),
  getTask: vi.fn(),
  getAnimations: vi.fn(),
}))
vi.mock('@/api/exports', async (orig) => ({
  ...(await orig<typeof import('@/api/exports')>()),
  exportPresentation: m.exportPresentation,
  listExportTasks: m.listExportTasks,
  startVideoExport: m.startVideoExport,
  startSlideVideoPreview: m.startSlideVideoPreview,
  getVideoExport: m.getVideoExport,
  deleteVideoExport: m.deleteVideoExport,
}))
vi.mock('@/api/tts', async (orig) => ({ ...(await orig<typeof import('@/api/tts')>()), listTtsLanguages: m.listTtsLanguages }))
vi.mock('@/api/tasks', () => ({ getTask: m.getTask }))
vi.mock('@/api/animations', async (orig) => ({ ...(await orig<typeof import('@/api/animations')>()), getAnimations: m.getAnimations }))

const ID = 'p1'
const presentation = { id: ID, language: 'English', slides: [] } as unknown as Presentation
const video = { id: 'v1', language: 'it', url: '/app_data/exports/v.mp4' }

function mountTab(deck = presentation) {
  return mount(ExportOptions, {
    props: { presentationId: ID, presentation: deck },
    global: { plugins: [[VueQueryPlugin, { queryClient: new QueryClient({ defaultOptions: { queries: { retry: false } } }) }]] },
    attachTo: document.body,
  })
}

beforeEach(() => {
  setActivePinia(createPinia())
  Object.values(m).forEach((f) => f.mockReset())
  m.getAnimations.mockResolvedValue({ slides: [] })
  m.listTtsLanguages.mockResolvedValue([{ code: 'it', name: 'Italian' }])
  m.getVideoExport.mockResolvedValue(null)
  m.listExportTasks.mockResolvedValue([])
  localStorage.clear()
  sessionStorage.clear()
  document.body.innerHTML = ''
})

describe('ExportOptions files', () => {
  it('exports and shows a download link, disabling both buttons meanwhile', async () => {
    let resolve!: (v: { path: string }) => void
    m.exportPresentation.mockReturnValue(new Promise((r) => (resolve = r)))
    const w = mountTab()
    await flushPromises()
    await w.get('[data-testid="export-pptx-button"]').trigger('click')
    expect(m.exportPresentation).toHaveBeenCalledWith(ID, 'pptx')
    expect(w.get('[data-testid="export-pptx-button"]').attributes('disabled')).toBeDefined()
    expect(w.get('[data-testid="export-pdf-button"]').attributes('disabled')).toBeDefined()
    resolve({ path: '/app_data/exports/deck.pptx' })
    await flushPromises()
    const a = w.get('[data-testid="download-pptx"]')
    expect(a.attributes('href')).toBe('/app_data/exports/deck.pptx')
    expect(a.attributes('download')).toBeDefined()
    expect(w.get('[data-testid="export-pdf-button"]').attributes('disabled')).toBeUndefined()
  })

  it('shows an export failure inline', async () => {
    m.exportPresentation.mockRejectedValue(new ApiError('Chromium crashed', 500))
    const w = mountTab()
    await w.get('[data-testid="export-pdf-button"]').trigger('click')
    await flushPromises()
    expect(w.text()).toContain('Chromium crashed')
  })
})

describe('ExportOptions video', () => {
  it('shows only resolution, hides the other options until advanced is expanded', async () => {
    localStorage.setItem(ttsLangKey(ID), 'it')
    const w = mountTab()
    await flushPromises()
    expect(w.text()).toContain('Resolution')
    expect(w.text()).not.toContain('Subtitles')
    expect(w.find('[data-testid="mp4-advanced"]').exists()).toBe(false)
    await w.get('[data-testid="mp4-advanced-toggle"]').trigger('click')
    const adv = w.get('[data-testid="mp4-advanced"]').text()
    for (const label of ['Language', 'Subtitles', 'Avatars', 'Voice', 'Frames per second', 'Minimum seconds per slide', 'Padding seconds', 'Crossfade seconds', 'Generate missing audio', 'Speaker indicator', 'Animate', 'Regenerate']) {
      expect(adv).toContain(label)
    }
  })

  it('starts with the narration language, persists the task and shows its message', async () => {
    localStorage.setItem(ttsLangKey(ID), 'it')
    m.startVideoExport.mockResolvedValue({ id: 't1', type: 'x', status: 'pending' })
    m.getTask.mockResolvedValue({ id: 't1', status: 'pending', message: 'Rendering presentation video (encode): 12.3456 of 63.2', data: { phase: 'encode', completed: 12.3456, total: 63.2 } })
    const w = mountTab()
    await flushPromises()
    await w.get('[data-testid="mp4-start"]').trigger('click')
    await flushPromises()
    const body = m.startVideoExport.mock.calls[0][1]
    expect(body).toMatchObject({ language: 'it', resolution: '1080p', subtitles: 'soft', avatars: true, animate: true })
    expect(sessionStorage.getItem(`slideshows.task.mp4.${ID}`)).toBe('t1')
    await vi.waitFor(() => expect(w.get('[data-testid="mp4-message"]').text()).toBe('Encoding video · 20%'))
  })

  it('shows the progress as a whole-number percentage, not the raw backend counts', async () => {
    m.startVideoExport.mockResolvedValue({ id: 't1', type: 'x', status: 'pending' })
    m.getTask.mockResolvedValue({ id: 't1', status: 'pending', message: 'Rendering presentation video (encode): 12.3456 of 63.2', data: { phase: 'encode', completed: 12.3456, total: 63.2 } })
    const w = mountTab()
    await flushPromises()
    await w.get('[data-testid="mp4-start"]').trigger('click')
    await vi.waitFor(() => expect(w.get('[data-testid="mp4-message"]').text()).toBe('Encoding video · 20%'))
  })

  it('plays and downloads the exact result returned by its job', async () => {
    m.getVideoExport.mockResolvedValue({ ...video, url: '/app_data/exports/older.mp4' })
    m.startVideoExport.mockResolvedValue({ id: 't1', type: 'x', status: 'pending' })
    m.getTask.mockResolvedValue({ id: 't1', status: 'completed', message: 'done', data: { video } })
    const w = mountTab()
    await flushPromises()
    await w.get('[data-testid="mp4-start"]').trigger('click')
    await vi.waitFor(() => {
      expect(w.get('[data-testid="mp4-video"]').attributes('src')).toBe(video.url)
    })
    expect(sessionStorage.getItem(`slideshows.task.mp4.${ID}`)).toBeNull()
    expect(w.get('[data-testid="mp4-download"]').attributes('href')).toBe(video.url)
  })

  it('sends the selected slide ID and plays only its preview interval', async () => {
    useEditorStore().select('s1')
    m.startSlideVideoPreview.mockResolvedValue({ id: 't1', status: 'pending' })
    m.getTask.mockResolvedValue({
      id: 't1',
      status: 'completed',
      data: { video, preview: { slide_id: 's1', start: 3, end: 6.25 } },
    })
    const w = mountTab({ ...presentation, slides: [{ id: 's1', index: 0 }] } as Presentation)
    await flushPromises()
    await w.get('[data-testid="mp4-preview"]').trigger('click')
    await vi.waitFor(() => {
      expect(w.get('[data-testid="mp4-video"]').attributes('src')).toBe(`${video.url}#t=3,6.25`)
    })
    expect(m.startSlideVideoPreview).toHaveBeenCalledWith(ID, 's1', expect.objectContaining({ resolution: '1080p' }))
    expect(m.startVideoExport).not.toHaveBeenCalled()
    expect(w.find('[data-testid="mp4-download"]').exists()).toBe(false)
  })

  it('loads an existing export on mount and deletes it after confirmation', async () => {
    m.getVideoExport.mockResolvedValue(video)
    m.deleteVideoExport.mockResolvedValue(undefined)
    const w = mountTab()
    await flushPromises()
    expect(m.getVideoExport).toHaveBeenCalled()
    expect(w.find('[data-testid="mp4-video"]').exists()).toBe(true)
    await w.get('[data-testid="mp4-delete"]').trigger('click')
    await flushPromises()
    expect(m.deleteVideoExport).not.toHaveBeenCalled()
    const confirm = document.body.querySelector('[data-testid="mp4-delete-confirm"]') as HTMLElement
    expect(confirm).not.toBeNull()
    confirm.click()
    await flushPromises()
    expect(m.deleteVideoExport).toHaveBeenCalledWith(ID, 'it')
    expect(w.find('[data-testid="mp4-video"]').exists()).toBe(false)
  })

  it('plays soft subtitles as a track and toggles them with the captions button', async () => {
    m.getVideoExport.mockResolvedValue({ ...video, language_name: 'Italian', subtitles_mode: 'soft', subtitle_url: '/app_data/exports/v.vtt' })
    const w = mountTab()
    await flushPromises()
    const track = w.get('[data-testid="mp4-video"] track')
    expect(track.attributes('src')).toBe('/app_data/exports/v.vtt')
    expect(track.attributes('srclang')).toBe('it')
    const btn = w.get('[data-testid="mp4-captions"]')
    expect(track.attributes('default')).toBeUndefined()
    expect(btn.attributes('aria-pressed')).toBe('false')
    expect(btn.text()).toContain('Show captions')
    await btn.trigger('click')
    expect(btn.attributes('aria-pressed')).toBe('true')
    expect(btn.text()).toContain('Hide captions')
  })

  it('has no captions button when the video has no subtitle file', async () => {
    m.getVideoExport.mockResolvedValue({ ...video, subtitles_mode: 'burned', subtitle_url: null })
    const w = mountTab()
    await flushPromises()
    expect(w.find('[data-testid="mp4-video"]').exists()).toBe(true)
    expect(w.find('[data-testid="mp4-video"] track').exists()).toBe(false)
    expect(w.find('[data-testid="mp4-captions"]').exists()).toBe(false)
  })

  it('shows a validation error inline', async () => {
    m.startVideoExport.mockRejectedValue(new ApiError('Unsupported language', 422))
    const w = mountTab()
    await flushPromises()
    await w.get('[data-testid="mp4-start"]').trigger('click')
    await flushPromises()
    expect(w.get('[data-testid="mp4-start-error"]').text()).toContain('Unsupported language')
  })
})

describe('ExportOptions formats', () => {
  it('lists video first, starts on it and switches the visible panel by format', async () => {
    const w = mountTab()
    await flushPromises()
    const visible = (id: string) => (w.get(`[data-testid="${id}"]`).element.parentElement as HTMLElement).style.display !== 'none'
    expect(w.findAll('[role="radio"]').map((b) => b.attributes('data-testid'))).toEqual(['format-mp4', 'format-pptx', 'format-pdf'])
    expect(w.get('[data-testid="format-mp4"]').attributes('aria-checked')).toBe('true')
    expect(visible('export-mp4')).toBe(true)
    expect(visible('export-pptx')).toBe(false)
    await w.get('[data-testid="format-pptx"]').trigger('click')
    expect(w.get('[data-testid="format-pptx"]').attributes('aria-checked')).toBe('true')
    expect(visible('export-pptx')).toBe(true)
    expect(visible('export-mp4')).toBe(false)
  })
})

describe('ExportOptions animation summary', () => {
  const anim = (index: number, over: Partial<SlideAnimation> = {}): SlideAnimation => ({
    slide_id: `s${index}`, index, status: 'fresh', source: 'llm', reset_from_user: false,
    tweens: [{ target: 'e0', from_values: { opacity: 0 }, duration: 0.6, delay: 0, ease: 'power2.out' }],
    targets: [{ id: 'e0', kind: 'title', text: 'Hi' }],
    ...over,
  })

  it('warns about animatable slides without animation, leaving smart and empty slides out', async () => {
    m.getAnimations.mockResolvedValue({
      slides: [
        anim(0),
        anim(1, { status: 'stale_content' }),
        anim(2, { status: 'missing', tweens: [] }),
        anim(3, { tweens: [] }),
        anim(4, { status: 'unsupported', targets: [], tweens: [] }),
        anim(5, { targets: [], tweens: [] }),
      ],
    })
    const w = mountTab()
    await flushPromises()
    expect(w.get('[data-testid="mp4-animations"]').text()).toContain('Animations are missing on 2 of 4 slides.')
  })

  it('shows no warning when every animatable slide is animated', async () => {
    m.getAnimations.mockResolvedValue({ slides: [anim(0), anim(1)] })
    const w = mountTab()
    await flushPromises()
    expect(w.find('[data-testid="mp4-animations"]').exists()).toBe(false)
  })

  it('shows no warning while loading or when the plans cannot be read', async () => {
    m.getAnimations.mockReturnValue(new Promise(() => {}))
    const loading = mountTab()
    await flushPromises()
    expect(loading.find('[data-testid="mp4-animations"]').exists()).toBe(false)
    expect(loading.find('[data-testid="mp4-start"]').exists()).toBe(true)
    loading.unmount()

    m.getAnimations.mockRejectedValue(new Error('boom'))
    const failed = mountTab()
    await flushPromises()
    expect(failed.find('[data-testid="mp4-animations"]').exists()).toBe(false)
    expect(failed.find('[data-testid="mp4-start"]').exists()).toBe(true)
  })
})

describe('ExportOptions format status', () => {
  const job = (type: string, status: string, presentation_id = ID) =>
    ({ id: `${type}-${status}`, type, status, data: { presentation_id } })
  const badge = (w: ReturnType<typeof mountTab>, format: string) =>
    w.find(`[data-testid="format-${format}"] [data-testid="format-status"]`)

  it('marks the formats this deck already has, or is generating', async () => {
    m.listExportTasks.mockResolvedValue([
      job('presentation.export.pptx', 'completed'),
      job('presentation.export.pdf', 'pending'),
      job('presentation.video', 'completed', 'other'),
    ])
    const w = mountTab()
    await flushPromises()
    expect(badge(w, 'pptx').attributes('data-status')).toBe('ready')
    expect(badge(w, 'pdf').attributes('data-status')).toBe('generating')
    expect(badge(w, 'mp4').exists()).toBe(false)
  })

  it('ignores failed exports and other decks', async () => {
    m.listExportTasks.mockResolvedValue([
      job('presentation.export.pptx', 'error'),
      job('presentation.export.pdf', 'completed', 'other'),
    ])
    const w = mountTab()
    await flushPromises()
    expect(badge(w, 'pptx').exists()).toBe(false)
    expect(badge(w, 'pdf').exists()).toBe(false)
  })

  it('spins while exporting, then shows the check', async () => {
    let resolve!: (v: { path: string }) => void
    m.exportPresentation.mockReturnValue(new Promise((r) => (resolve = r)))
    const w = mountTab()
    await flushPromises()
    await w.get('[data-testid="export-pptx-button"]').trigger('click')
    expect(badge(w, 'pptx').attributes('data-status')).toBe('generating')
    m.listExportTasks.mockResolvedValue([job('presentation.export.pptx', 'completed')])
    resolve({ path: '/app_data/exports/deck.pptx' })
    await flushPromises()
    expect(badge(w, 'pptx').attributes('data-status')).toBe('ready')
  })

  it('marks a stored video, and spins while a new one renders but not for a slide preview', async () => {
    useEditorStore().select('s1')
    m.getVideoExport.mockResolvedValue(video)
    m.startSlideVideoPreview.mockResolvedValue({ id: 't1', status: 'pending' })
    m.startVideoExport.mockResolvedValue({ id: 't2', status: 'pending' })
    m.getTask.mockImplementation(async (id: string) => ({
      id, status: 'pending', data: {}, type: id === 't1' ? 'presentation.video.preview' : 'presentation.video',
    }))
    const w = mountTab({ ...presentation, slides: [{ id: 's1', index: 0 }] } as Presentation)
    await flushPromises()
    expect(badge(w, 'mp4').attributes('data-status')).toBe('ready')
    await w.get('[data-testid="mp4-preview"]').trigger('click')
    await flushPromises()
    expect(badge(w, 'mp4').attributes('data-status')).toBe('ready')
    w.unmount()

    sessionStorage.clear()
    const again = mountTab()
    await flushPromises()
    await again.get('[data-testid="mp4-start"]').trigger('click')
    await flushPromises()
    expect(badge(again, 'mp4').attributes('data-status')).toBe('generating')
  })
})
