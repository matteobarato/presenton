import { readFileSync, readdirSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it, vi } from 'vitest'
import type { NextRequest } from 'next/server'
import { GET, POST } from '@/app/api/video-composition/[id]/route'

import * as editor from '@new/render/legacy/lib/template-v2-json-to-html'
import * as exporter from '@/lib/template-v2-json-to-html'

const templatesDir = resolve(process.cwd(), '../templates')
const templates = readdirSync(templatesDir, { withFileTypes: true })
  .filter((entry) => entry.isDirectory())
  .flatMap((entry) => {
    try {
      const file = resolve(templatesDir, entry.name, 'template.json')
      const data = JSON.parse(readFileSync(file, 'utf8')) as { layouts: unknown[] }
      return [{ name: entry.name, layouts: data.layouts }]
    } catch (error) {
      if ((error as NodeJS.ErrnoException).code === 'ENOENT') return []
      throw error
    }
  })

describe('Template V2 editor and export', () => {
  for (const { name, layouts } of templates) {
    it(`renders every ${name} layout identically`, async () => {
      expect(layouts.length).toBeGreaterThan(0)
      const request = new Request('http://localhost/api/video-composition/parity') as NextRequest
      const snapshot = { slides: layouts.map((ui, index) => ({ index, ui })) }
      const fetch = vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(Response.json(snapshot))
      let composition
      try {
        composition = await (await GET(request, { params: Promise.resolve({ id: 'parity' }) })).json()
      } finally {
        fetch.mockRestore()
      }
      for (const [index, ui] of layouts.entries()) {
        expect(editor.templateV2UiToHtmlFragment(ui)).toEqual(expect.any(String))
        expect(composition.slides[index].html).toBe(editor.templateV2UiToHtmlFragment(ui, { annotateElements: true }))
        for (const annotateElements of [false, true]) {
          const options = { annotateElements }
          expect(exporter.templateV2UiToHtmlFragment(ui, options)).toBe(
            editor.templateV2UiToHtmlFragment(ui, options),
          )
        }
      }
    })
  }

  it('uses the visual centre as the pivot of an unsized group', () => {
    const ui = { elements: [{ type: 'group', children: [
      { type: 'text', position: { x: 50, y: 80 }, size: { width: 200, height: 100 }, runs: [{ text: 'Example' }] },
    ] }] }
    const options = { annotateElements: true }
    expect(exporter.templateV2UiToHtmlFragment(ui, options)).toContain('transform-origin:125px 90px')
    expect(exporter.templateV2AnimationTargets(ui)[0]?.box).toEqual({ x: 0, y: 0, width: 250, height: 180 })
  })
})

it('captures a coloured empty template and a Smart slide while preserving a legacy PDF slot', async () => {
  const ui = { background: '#112233', elements: [] }
  const slides = [{ ui }, { ui, html_content: '<p>Smart</p>' }, { layout_group: 'general', layout: 'title' }]
  const response = await POST(new Request('http://localhost/api/video-composition/parity', {
    method: 'POST', body: JSON.stringify({ slides }),
  }) as NextRequest)
  expect(response.status).toBe(200)
  const { slides: scenes } = await response.json()
  expect(scenes[0].html).toBe(editor.templateV2BackgroundHtml(ui))
  expect(scenes[0].html).toContain('#112233')
  expect(scenes[1].html).toContain('sandbox="allow-scripts"')
  expect(scenes[2].html).toBeNull()
  expect(scenes.map((scene: {animatable: boolean}) => scene.animatable)).toEqual([false, false, false])
})

it('retains tint, opacity and shadow on the same saved elements', () => {
  const box = { position: { x: 50, y: 80 }, size: { width: 200, height: 100 } }
  const ui = { elements: [
    { ...box, type: 'text', opacity: .35, runs: [{ text: 'Example' }] },
    { ...box, type: 'image', data: '/static/example.png', tint: true, color: '#338855' },
    { ...box, type: 'vector', points: [{ x: 50, y: 80 }, { x: 200, y: 150 }],
      opacity: .5, shadow: { offsetX: 3, offsetY: 3, blur: 4, color: '#000000', opacity: .6 } },
  ] }
  const render = exporter.templateV2UiToHtmlFragment(ui, { annotateElements: true }) ?? ''
  expect(render).toContain('opacity:0.35')
  expect(render).toContain('mask:')
  expect(render).toContain('opacity:0.5;filter:drop-shadow(')
})
