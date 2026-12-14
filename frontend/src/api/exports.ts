import { api, unwrap } from './client'
import { ApiError } from './errors'
import type { components } from './schema'
import type { AsyncTask } from './types'

export type VideoRequest = components['schemas']['PresentationVideoRequest']
export type VideoExport = components['schemas']['PresentationVideoResponse']
export type FileExportFormat = 'pptx' | 'pdf'
export type ExportFormat = FileExportFormat | 'mp4'

/**
 * Turn whatever the backend returned for a file (absolute URL, absolute file-system
 * path, or already a served path) into a same-origin path the proxy serves.
 * Mirrors `toBackendServedPath` of the old app.
 */
export function toDownloadUrl(raw: string): string {
  let p = raw
  if (/^[a-z][a-z0-9+.-]*:\/\//i.test(p)) {
    try {
      const u = new URL(p)
      p = u.pathname + u.search
    } catch {
      /* keep as is */
    }
  }
  p = p.replace(/\\/g, '/')
  for (const marker of ['/app_data/', '/static/']) {
    const i = p.indexOf(marker)
    if (i !== -1) return p.slice(i)
  }
  for (const dir of ['/images/', '/uploads/', '/fonts/']) {
    const i = p.lastIndexOf(dir)
    if (i !== -1) return `/app_data${p.slice(i)}`
  }
  return p
}

export async function exportPresentation(id: string, export_as: FileExportFormat): Promise<{ path: string }> {
  const res = await unwrap(
    api.POST('/api/v1/ppt/presentation/{id}/export', {
      params: { path: { id } },
      body: { export_as } as never,
    }),
  )
  return { path: toDownloadUrl((res as { path: string }).path) }
}

const exportTaskTypes: Record<ExportFormat, string> = {
  mp4: 'presentation.video',
  pptx: 'presentation.export.pptx',
  pdf: 'presentation.export.pdf',
}
export const exportFormats = ['mp4', 'pptx', 'pdf'] as const

export function exportTaskFormat(type: string): ExportFormat | undefined {
  return exportFormats.find((format) => exportTaskTypes[format] === type)
}

export function listExportTasks(format: ExportFormat | 'all', limit: number, offset: number): Promise<AsyncTask[]> {
  const type = format === 'all' ? Object.values(exportTaskTypes).join(',') : exportTaskTypes[format]
  return unwrap(api.GET('/api/v1/async-tasks', {
    params: { query: { type, limit, offset } },
  }))
}

/** Remove a finished export from the history (and its PPTX/PDF file; a rendered MP4 stays with the deck). */
export async function deleteExportTask(id: string): Promise<void> {
  await unwrap(api.DELETE('/api/v1/async-tasks/{id}', { params: { path: { id } } }))
}

const VIDEO_PHASES = ['queued', 'animation-plan', 'narration', 'render', 'animate', 'encode']

export function readVideoExportProgress(task?: AsyncTask | null) {
  const { phase, completed, total } = task?.data ?? {}
  return {
    phase: typeof phase === 'string' && VIDEO_PHASES.includes(phase) ? phase : 'working',
    percent: typeof total === 'number' && total > 0 && typeof completed === 'number' && Number.isFinite(completed)
      ? Math.min(100, Math.max(0, Math.round((completed / total) * 100)))
      : null,
  }
}

export function startVideoExport(id: string, req: VideoRequest): Promise<AsyncTask> {
  return unwrap(api.POST('/api/v1/ppt/presentation/{id}/video-export/async', { params: { path: { id } }, body: req }))
}

export function startSlideVideoPreview(id: string, slideId: string, req: VideoRequest): Promise<AsyncTask> {
  return unwrap(api.POST('/api/v1/ppt/presentation/{id}/video-preview/{slide_id}/async', {
    params: { path: { id, slide_id: slideId } }, body: req,
  }))
}

/** The stored video for one language, or `null` when none was rendered yet (404). */
export async function getVideoExport(id: string, language?: string): Promise<VideoExport | null> {
  try {
    const res = await unwrap(
      api.GET('/api/v1/ppt/presentation/{id}/video-export', {
        params: { path: { id }, query: language ? { language } : {} },
      }),
    )
    return res.videos.reduce<VideoExport | null>((latest, item) =>
      !latest || Date.parse(item.updated_at) > Date.parse(latest.updated_at) ? item : latest, null)
  } catch (e) {
    if (e instanceof ApiError && e.status === 404) return null
    throw e
  }
}

export async function deleteVideoExport(id: string, language?: string): Promise<void> {
  await unwrap(
    api.DELETE('/api/v1/ppt/presentation/{id}/video-export', {
      params: { path: { id }, query: language ? { language } : {} },
    }),
  )
}
