<script setup lang="ts">
import { computed, onMounted, onBeforeUnmount, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { buildSmartSrcdoc, smartFrameFonts } from '@/render/smart-html'

const props = withDefaults(
  defineProps<{ html: string; fonts?: unknown; theme?: unknown; title?: string; interactive?: boolean }>(),
  { fonts: undefined, theme: undefined, title: undefined, interactive: false },
)
const emit = defineEmits<{ rendered: []; error: [message: string] }>()
const { t } = useI18n()

const frame = ref<HTMLIFrameElement>()
const srcdoc = computed(() => buildSmartSrcdoc(props.html, { fonts: props.fonts, theme: props.theme, parentFonts: true }))

async function onMessage(event: MessageEvent) {
  const child = frame.value?.contentWindow
  if (!child || event.source !== child || !event.data) return
  if (event.data.presentonFontRequest === true) {
    const source = srcdoc.value
    try {
      const fonts = await smartFrameFonts(props.fonts, props.theme)
      if (frame.value?.contentWindow === child && srcdoc.value === source) child.postMessage({ presentonFontResponse: true, fonts }, '*')
    } catch (error) {
      if (frame.value?.contentWindow === child && srcdoc.value === source) child.postMessage({ presentonFontResponse: true, error: String(error) }, '*')
    }
  } else if (event.data.presentonSmartReady === true) emit('rendered')
  else if (event.data.presentonSmartReady === false) emit('error', event.data.error || t('render.smart.loadFailed'))
}
onMounted(() => window.addEventListener('message', onMessage))
onBeforeUnmount(() => window.removeEventListener('message', onMessage))
</script>

<template>
  <iframe
    ref="frame"
    :key="srcdoc"
    class="block h-[720px] w-[1280px] border-0 bg-white"
    :class="interactive ? '' : 'pointer-events-none'"
    sandbox="allow-scripts"
    :srcdoc="srcdoc"
    tabindex="-1"
    :title="title ?? t('render.smart.title')"
    @error="emit('error', t('render.smart.loadFailed'))"
  />
</template>
