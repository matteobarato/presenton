import { existsSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import {
  templateV2FontFaceCss,
  templateV2UiToHtmlFragment,
} from '@/render/legacy/lib/template-v2-json-to-html'

// Office fonts imported from PowerPoint have no font file. Without a bundled metric-compatible
// face each browser substitutes its own default, so the editor and the video wrap lines differently.
function textSlide(family: string) {
  return {
    elements: [{
      type: 'text', position: { x: 0, y: 0 }, size: { width: 300, height: 40 },
      font: { family, size: 18 }, runs: [{ text: 'Nati all\'estero', font: { family, size: 18 } }],
    }],
  }
}

function faceUrls(css: string, family: string): string[] {
  const pattern = new RegExp(`@font-face\\{font-family:"?${family}"?;src:url\\("([^"]+)"\\)`, 'gi')
  return Array.from(css.matchAll(pattern), (match) => match[1])
}

describe('metric-compatible substitutes for Office fonts', () => {
  it.each([
    ['Calibri', '/vendor/fonts/sans_serif/carlito/Carlito-'],
    ['Cambria', '/vendor/fonts/serif/caladea/Caladea-'],
    ['Times New Roman', '/vendor/fonts/serif/liberation/LiberationSerif-'],
    ['Courier New', '/vendor/fonts/monospace/liberation/LiberationMono-'],
    ['Helvetica', '/vendor/fonts/sans_serif/liberation/LiberationSans-'],
  ])('declares a bundled %s for slides that use it', (family, prefix) => {
    const html = templateV2UiToHtmlFragment(textSlide(family)) ?? ''
    const urls = faceUrls(html, family)
    expect(urls).toHaveLength(4)
    expect(urls.every((url) => url.startsWith(prefix))).toBe(true)
  })

  it('reads the families of text runs, not only of the element', () => {
    const ui = {
      elements: [{
        type: 'text', position: { x: 0, y: 0 }, size: { width: 300, height: 40 },
        font: { family: 'Arial', size: 18 }, runs: [{ text: 'x', font: { family: 'Calibri', size: 18 } }],
      }],
    }
    expect(faceUrls(templateV2FontFaceCss(null, null, false, ui), 'Calibri')).toHaveLength(4)
  })

  it('always declares Arial, the slide default, and nothing for unused Office fonts', () => {
    const css = templateV2FontFaceCss(null, null, false, textSlide('Inter'))
    expect(faceUrls(css, 'Arial')).toHaveLength(4)
    expect(faceUrls(css, 'Calibri')).toHaveLength(0)
  })

  it('falls back to the bundled Arial, not the browser default, when a font has no file', () => {
    const html = templateV2UiToHtmlFragment(textSlide('Segoe UI Symbol')) ?? ''
    expect(html).toContain("font-family:'Segoe UI Symbol',Arial,sans-serif;")
    expect(faceUrls(html, 'Arial')).toHaveLength(4)
  })

  it('keeps a font file supplied by the deck instead of the substitute', () => {
    const fonts = { Calibri: '/app_data/fonts/calibri.ttf' }
    const css = templateV2FontFaceCss(fonts, null, false, textSlide('Calibri'))
    expect(css).toContain('/app_data/fonts/calibri.ttf')
    expect(css).not.toContain('Carlito')
  })

  it('ships every substitute file to both the editor and the export renderer', () => {
    const families = ['Arial', 'Calibri', 'Cambria', 'Times New Roman', 'Courier New']
    const urls = families.flatMap((family) => faceUrls(templateV2FontFaceCss(null, null, false, textSlide(family)), family))
    for (const publicDir of ['../../../public', '../../../../servers/nextjs/public']) {
      for (const url of urls) {
        expect(existsSync(fileURLToPath(new URL(publicDir + url, import.meta.url))), `${publicDir}${url}`).toBe(true)
      }
    }
  })
})
