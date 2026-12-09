<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import {
  localFontOptionsFromUnknown,
  renderLocalFontFaceCss,
} from '@/render/legacy/components/slide-editor/text/local-fonts'
import {
  TEMPLATE_V2_HTML_HEIGHT,
  TEMPLATE_V2_HTML_WIDTH,
  type TemplateV2ItemSource,
  templateV2ItemSources,
  templateV2UiHasChart,
  templateV2UiToHtmlFragment,
} from '@/render/legacy/lib/template-v2-json-to-html'
import { registerDocumentFonts } from '@/render/font-registry'
import { hydrateTemplateCharts } from '@/render/template-charts'
import { cssVarDeclarations, themeCssVars, themeFontFaceCss } from '@/render/theme'

const props = withDefaults(
  defineProps<{
    ui: unknown
    theme?: unknown
    fonts?: unknown
    annotate?: boolean
    /**
     * Draw the avatar slot as a presenter placeholder while it has no video, so every preview looks like the
     * finished slide (where the video covers the slot). The live present view hides empty placeholders.
     */
    showPlaceholders?: boolean
    /** The slide's avatar video: shown in the placeholder layer, in place of its picture. */
    videoSrc?: string | null
    /** Null shows a still frame for editing. A boolean follows live playback. */
    videoPlaying?: boolean | null
  }>(),
  { theme: undefined, fonts: undefined, annotate: false, showPlaceholders: true, videoSrc: null, videoPlaying: null },
)
const emit = defineEmits<{ rendered: []; error: [message: string] }>()
const { t, locale } = useI18n()

const host = ref<HTMLElement | null>(null)
let shadow: ShadowRoot | null = null
let disposeCharts: (() => void) | null = null
let generation = 0
let liveVideo: HTMLVideoElement | null = null
// The item sources of the ui last written to the shadow DOM, so layerFor matches the DOM.
let renderedSources: TemplateV2ItemSource[] = []

function backgroundOnly(ui: unknown): string {
  const raw = (ui as { background?: unknown } | null)?.background
  const color = typeof raw === 'string' && /^[#\w(),.%\s-]+$/.test(raw) ? raw : '#FFFFFF'
  return `<div style="width:${TEMPLATE_V2_HTML_WIDTH}px;height:${TEMPLATE_V2_HTML_HEIGHT}px;background:${color}"></div>`
}

function syncVideo() {
  if (!liveVideo) return
  if (props.videoPlaying) void Promise.resolve(liveVideo.play()).catch(() => {})
  else liveVideo.pause()
}

// Replace the picture in place, keeping its Motion wrapper and stacking order.
function mountVideo(root: ShadowRoot, previous?: { src: string; time: number }) {
  const src = props.videoSrc
  if (!src) {
    // No video yet: the poster is transparent, so draw the slot as a presenter, filling it as the video will
    // (cover) and opaque like it: whatever the slot covers stays hidden, as in the finished slide.
    if (props.showPlaceholders) {
      root.querySelectorAll<HTMLElement>('[data-video-placeholder]').forEach((node) => {
        node.style.background =
          "url('/presenter-silhouette.png') center / cover no-repeat, #e6f3fa"
        node.style.outline = '2px dashed rgba(52, 110, 140, 0.5)'
        node.style.outlineOffset = '-2px'
        node.setAttribute('title', t('render.template.avatar'))
      })
    }
    return
  }
  root.querySelectorAll<HTMLElement>('[data-video-placeholder]').forEach((node) => {
    if (liveVideo) return
    const img = node instanceof HTMLImageElement ? node : node.querySelector('img')
    if (!img) return
    const video = document.createElement('video')
    video.setAttribute('style', img.getAttribute('style') ?? '')
    video.style.objectFit = 'cover'
    video.style.objectPosition = 'center'
    video.style.transform = ''
    video.style.background = '#000'
    video.style.pointerEvents = 'none'
    video.muted = true
    video.playsInline = true
    video.preload = props.videoPlaying === null ? 'metadata' : 'auto'
    video.src = props.videoPlaying === null ? `${src}#t=0.1` : src
    video.dataset.slideVideo = 'true'
    if (props.videoPlaying !== null) {
      video.dataset.avatar = ''
      liveVideo = video
      if (previous?.src === video.src) video.currentTime = previous.time
    }
    if (img === node) video.dataset.videoPlaceholder = 'true'
    img.replaceWith(video)
  })
  syncVideo()
}

function fail(error: unknown) {
  emit('error', error instanceof Error ? error.message : String(error))
}

function render() {
  const el = host.value
  if (!el) return
  disposeCharts?.()
  disposeCharts = null
  const current = ++generation
  try {
    const previous = liveVideo ? { src: liveVideo.src, time: liveVideo.currentTime } : undefined
    liveVideo?.pause()
    liveVideo = null
    shadow ??= el.shadowRoot ?? el.attachShadow({ mode: 'open' })
    const ui = props.ui
    const fragment = templateV2UiToHtmlFragment(ui, {
      fonts: props.fonts,
      annotateElements: props.annotate,
    })

    const fontCss =
      localFontOptionsFromUnknown(props.fonts).map(renderLocalFontFaceCss).join('') + themeFontFaceCss(props.theme)
    registerDocumentFonts(fontCss)

    renderedSources = props.annotate && fragment ? templateV2ItemSources(ui) : []
    const vars = cssVarDeclarations(themeCssVars(props.theme))
    shadow.innerHTML =
      `<style>${fontCss.replaceAll('</style', '<\\/style')}` +
      `:host{display:block;width:${TEMPLATE_V2_HTML_WIDTH}px;height:${TEMPLATE_V2_HTML_HEIGHT}px;overflow:hidden;${vars}}</style>` +
      (fragment ?? backgroundOnly(ui))
    mountVideo(shadow, previous)

    if (templateV2UiHasChart(ui)) {
      const charts = hydrateTemplateCharts(shadow)
      disposeCharts = charts.dispose
      charts.done.then(
        () => {
          if (current === generation) emit('rendered')
        },
        (error) => {
          if (current === generation) fail(error)
        },
      )
    } else {
      emit('rendered')
    }
  } catch (error) {
    fail(error)
  }
}

function layerFor(source: TemplateV2ItemSource): HTMLElement | null {
  if (!shadow) return null
  const index = renderedSources.findIndex(
    (candidate) => candidate.kind === source.kind && candidate.index === source.index,
  )
  if (index < 0) return null
  return shadow.querySelector<HTMLElement>(`[data-hf-el="e${index}"]`)
}

/** The rendered slide's shadow root (the motion preview animates inside it). */
function shadowRoot(): ShadowRoot | null {
  return shadow
}

defineExpose({ layerFor, shadowRoot })

onMounted(render)
watch(() => props.videoPlaying, syncVideo)
watch(() => [props.ui, props.theme, props.fonts, props.annotate, props.showPlaceholders, props.videoSrc, locale.value], render)
onBeforeUnmount(() => {
  generation++
  liveVideo?.pause()
  disposeCharts?.()
})
</script>

<template>
  <div ref="host" data-template-host />
</template>
