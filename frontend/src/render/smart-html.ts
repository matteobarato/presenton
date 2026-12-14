import DOMPurify from 'dompurify'
import { buildSmartSrcdoc as buildDocument } from '@/render/legacy/lib/smart-html'
import { templateV2FontFaceCss } from '@/render/legacy/lib/template-v2-json-to-html'

export function buildSmartSrcdoc(html: string, opts: { fonts?: unknown; theme?: unknown; parentFonts?: boolean } = {}): string {
  return buildDocument(html, opts, (source, config) => String(DOMPurify.sanitize(source, config)))
}

const pending = new Map<string, Promise<Blob>>()

async function fetchFont(url: URL): Promise<Blob> {
  const response = await fetch(url.href, { credentials: 'same-origin', redirect: 'error' })
  if (!response.ok) throw new Error(`Font could not be loaded: ${url.pathname}`)
  const bytes = await response.arrayBuffer()
  const signature = String.fromCharCode(...new Uint8Array(bytes).subarray(0, 4))
  if (!['OTTO', 'wOFF', 'wOF2', 'ttcf', 'true', '\u0000\u0001\u0000\u0000'].includes(signature)) {
    throw new Error(`Invalid font file: ${url.pathname}`)
  }
  return new Blob([bytes])
}

export async function smartFrameFonts(fonts: unknown, theme: unknown): Promise<[string, Blob][]> {
  const css = templateV2FontFaceCss(fonts, theme)
  const sources = new Set(Array.from(css.matchAll(/url\("([^"]+)"\)/g), match => match[1]!))
  const result: Promise<[string, Blob]>[] = []
  for (const source of sources) {
    const url = new URL(source, location.href)
    if (url.origin !== location.origin || !/^\/(?:vendor\/fonts|app_data\/(?:uploads|fonts))\//.test(url.pathname)) continue
    let loading = pending.get(url.href)
    if (!loading) {
      loading = fetchFont(url).finally(() => pending.delete(url.href))
      pending.set(url.href, loading)
    }
    result.push(loading.then(blob => [source, blob]))
  }
  return Promise.all(result)
}
