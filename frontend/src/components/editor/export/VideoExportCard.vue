<script setup lang="ts">
import { useI18n } from 'vue-i18n'
import { computed, onMounted, reactive, ref, toRef, watch } from 'vue'
import { Captions, CaptionsOff, Download, Film, Loader2, Trash2, TriangleAlert } from 'lucide-vue-next'
import { toast } from 'vue-sonner'
import { extractApiErrorMessage } from '@/api/errors'
import { deleteVideoExport, getVideoExport, readVideoExportProgress, startSlideVideoPreview, startVideoExport, toDownloadUrl, type VideoExport, type VideoRequest } from '@/api/exports'
import { listTtsLanguages, type TtsLanguage } from '@/api/tts'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Progress } from '@/components/ui/progress'
import type { Presentation } from '@/api/types'
import { useAsyncTask } from '@/composables/useAsyncTask'
import { useTtsLanguage } from '@/composables/useTtsLanguage'
import { useAnimations, useSlideAnimationContext } from '@/composables/useSlideAnimation'
import { deckSaveSucceeded } from '@/composables/useSlideMutations'
import { useSlideEditingContextOptional } from '@/slide-editor/useSlideEditing'
import { useEditorStore } from '@/stores/editor'
import VideoExportOptions from './VideoExportOptions.vue'

const props = defineProps<{ presentationId: string; presentation: Presentation }>()
const emit = defineEmits<{ (e: 'state', value: { ready: boolean; generating: boolean }): void }>()

const { language: ttsLanguage } = useTtsLanguage(
  toRef(() => props.presentationId),
  toRef(() => props.presentation),
)

// Missing-animation warning. Animatable: a template slide with elements to animate (smart slides are "unsupported").
// Animated: one of those with a stored plan that moves something.
const { t } = useI18n()
const editor = useEditorStore()
const editing = useSlideEditingContextOptional()
const slideAnimation = useSlideAnimationContext()
const selectedSlideId = computed(() => props.presentation.slides?.find((slide) => slide.id === editor.activeSlideId)?.id)
const animations = useAnimations(toRef(() => props.presentationId))
const motion = computed(() => {
  const list = animations.data.value?.slides
  if (!list) return null
  const animatable = list.filter((a) => a.status !== 'unsupported' && a.targets.length > 0)
  const animated = animatable.filter((a) => a.status !== 'missing' && a.tweens.length > 0)
  return animated.length < animatable.length ? { missing: animatable.length - animated.length, total: animatable.length } : null
})

const form = reactive<VideoRequest>({
  language: ttsLanguage.value || 'en',
  regenerate: false,
  voice: '',
  resolution: '1080p',
  fps: 24,
  subtitles: 'soft',
  min_slide_seconds: 3,
  padding_seconds: 0.4,
  generate_missing_audio: true,
  animate: true,
  speaker_indicator: true,
  crossfade_seconds: 0.5,
  avatars: true,
})
const languages = ref<TtsLanguage[]>([])
const video = ref<VideoExport | null>(null)
type PreviewWindow = { slide_id: string; start: number; end: number }
const preview = ref<{ video: VideoExport; window: PreviewWindow; settings: string | null } | null>(null)
const exportSettings = computed(() => JSON.stringify([
  props.presentation.slides,
  props.presentation.theme,
  props.presentation.fonts,
  props.presentation.updated_at,
  props.presentation.speaker_guidance,
  animations.data.value?.slides,
  form,
]))
const settings = computed(() => JSON.stringify([selectedSlideId.value, exportSettings.value]))
let submittedSettings: string | null = null
let submittedExportSettings: string | null = null
const previous = ref(false)
const startError = ref<string | null>(null)
const starting = ref(false)
const confirmDelete = ref(false)
const taskId = ref<string | null>(null)

// Soft subtitles come with a sidecar .vtt: the preview plays it as a track the captions button shows or hides (off until asked).
// (Burned subtitles are part of the picture and can't be turned off.)
const videoEl = ref<HTMLVideoElement | null>(null)
const captionsOn = ref(false)
const playback = computed(() => preview.value?.video ?? video.value)
const playbackUrl = computed(() => {
  if (!playback.value) return undefined
  const url = toDownloadUrl(playback.value.url)
  const window = preview.value?.window
  return window ? `${url}#t=${window.start},${window.end}` : url
})
const subtitleSrc = computed(() => (playback.value?.subtitle_url ? toDownloadUrl(playback.value.subtitle_url) : null))
function applyCaptions() {
  const track = videoEl.value?.textTracks?.[0]
  if (track) track.mode = captionsOn.value ? 'showing' : 'hidden'
}
function keepPreviewInRange(event: Event) {
  const element = event.currentTarget as HTMLVideoElement
  const window = preview.value?.window
  if (!window) return
  if (element.currentTime < window.start) element.currentTime = window.start
  if (element.currentTime >= window.end && !element.paused) element.pause()
}
watch(captionsOn, applyCaptions)

async function refetch() {
  const language = form.language
  const currentVideo = video.value
  try {
    const stored = await getVideoExport(props.presentationId, language)
    if (form.language === language && video.value === currentVideo) {
      video.value = stored
      previous.value = Boolean(stored)
    }
  } catch {
    if (form.language === language && video.value === currentVideo) video.value = null
  }
}

const { task, status, error, start, clear } = useAsyncTask(taskId, {
  storageKey: `slideshows.task.mp4.${props.presentationId}`,
  onDone: (completed) => {
    const data = completed.data as { video?: VideoExport; preview?: PreviewWindow } | null
    if (data?.video && data.preview) {
      preview.value = { video: data.video, window: data.preview, settings: submittedSettings }
    } else if (data?.video) {
      preview.value = null
      video.value = data.video
      previous.value = submittedExportSettings != null && submittedExportSettings !== exportSettings.value
    }
    clear()
  },
})

const progress = computed(() => readVideoExportProgress(task.value))

// What the format picker shows. A one-slide preview is not an export of the deck.
const requestedFull = ref(false)
const generating = computed(() => {
  if (starting.value) return requestedFull.value
  if (status.value !== 'pending') return false
  return task.value ? task.value.type !== 'presentation.video.preview' : requestedFull.value
})
watch(
  () => [Boolean(video.value), generating.value] as const,
  ([ready, busy]) => emit('state', { ready, generating: busy }),
  { immediate: true },
)
const progressMessage = computed(() => {
  const { phase, percent } = progress.value
  if (percent === null) return task.value?.message || t('editor.export.video.queued')
  return `${t(`editor.export.video.phases.${phase}`)} · ${percent}%`
})

async function run(slideId?: string) {
  requestedFull.value = !slideId
  starting.value = true
  startError.value = null
  try {
    if (editing?.inlineEdit.value) await editing.closeInlineEdit(true)
    if (!await deckSaveSucceeded(props.presentationId)) {
      throw new Error(t('editor.export.video.saveFailed'))
    }
    await slideAnimation?.save()
    if (slideAnimation?.error.value) throw new Error(slideAnimation.error.value)
    const body: VideoRequest = { ...form, voice: form.voice || null }
    submittedSettings = JSON.stringify([slideId, exportSettings.value])
    submittedExportSettings = exportSettings.value
    if (video.value) previous.value = true
    const queued = slideId
      ? await startSlideVideoPreview(props.presentationId, slideId, body)
      : await startVideoExport(props.presentationId, body)
    if (queued.id) start(queued.id)
  } catch (e) {
    startError.value = extractApiErrorMessage(e, t('editor.export.video.couldNotStart'))
  } finally {
    starting.value = false
  }
}

async function remove() {
  confirmDelete.value = false
  try {
    await deleteVideoExport(props.presentationId, video.value?.language ?? form.language)
    video.value = null
  } catch (e) {
    toast.error(extractApiErrorMessage(e, t('editor.export.video.couldNotDelete')))
  }
}

// Follow the narration language (it may settle after the list loads, or change in the Voice tab).
watch(ttsLanguage, (code) => {
  if (code) form.language = code
})
watch(() => form.language, () => void refetch())
watch(exportSettings, () => { if (video.value) previous.value = true })

onMounted(async () => {
  void refetch()
  try {
    languages.value = await listTtsLanguages()
  } catch {
    /* the language stays at the stored default */
  }
})
</script>

<template>
  <div class="flex flex-col gap-3" data-testid="export-mp4">
    <VideoExportOptions :model-value="form" :languages="languages" :disabled="status === 'pending' || starting" />

    <p v-if="motion" class="flex items-start gap-1.5 text-[11px] text-danger-text" data-testid="mp4-animations">
      <TriangleAlert :size="13" class="mt-px shrink-0" />
      <span>{{ t('editor.export.video.animationsMissing', { missing: motion.missing, total: motion.total }) }}</span>
    </p>

    <Button :disabled="status === 'pending' || starting" data-testid="mp4-start" @click="run()">
      <Loader2 v-if="status === 'pending' || starting" :size="14" class="animate-spin motion-reduce:animate-none" />
      <Film v-else :size="14" />
      {{ video ? t('editor.export.video.renderAgain') : t('editor.export.video.renderMp4') }}
    </Button>

    <Button
      v-if="selectedSlideId"
      variant="secondary"
      :disabled="status === 'pending' || starting"
      data-testid="mp4-preview"
      @click="run(selectedSlideId)"
    >
      {{ t('editor.export.video.previewSlide') }}
    </Button>

    <p v-if="startError" role="alert" class="text-[11px] text-danger-text" data-testid="mp4-start-error">{{ startError }}</p>

    <div v-if="status === 'pending'" class="flex flex-col gap-1.5" data-testid="mp4-progress">
      <Progress :model-value="progress.percent ?? 0" />
      <p class="text-[11px] text-muted" data-testid="mp4-message">{{ progressMessage }}</p>
    </div>
    <div v-if="status === 'error'" role="alert" class="text-[11px] text-danger-text" data-testid="mp4-task-error">
      {{ error }}
      <button type="button" class="ml-1 underline" @click="clear">{{ t('editor.export.video.dismiss') }}</button>
    </div>

    <div v-if="playback" class="flex flex-col gap-2" data-testid="mp4-result">
      <div v-if="preview" class="flex items-center justify-between gap-2 text-xs">
        <span>{{ t(preview.settings !== settings ? 'editor.export.video.previewPrevious' : 'editor.export.video.previewSlide') }}</span>
        <Button size="sm" variant="ghost" @click="preview = null">{{ t('common.actions.close') }}</Button>
      </div>
      <p v-else-if="previous" class="text-xs text-muted">{{ t('editor.export.video.previousExport') }}</p>
      <video
        ref="videoEl"
        :src="playbackUrl"
        controls
        preload="metadata"
        class="w-full rounded-button bg-black"
        data-testid="mp4-video"
        @loadedmetadata="applyCaptions"
        @seeking="keepPreviewInRange"
        @timeupdate="keepPreviewInRange"
      >
        <track v-if="subtitleSrc" kind="subtitles" :src="subtitleSrc" :srclang="playback.language" :label="playback.language_name || playback.language" />
      </video>
      <Button v-if="preview && subtitleSrc" size="sm" variant="ghost" @click="captionsOn = !captionsOn">
        {{ t(captionsOn ? 'editor.export.video.hideCaptions' : 'editor.export.video.showCaptions') }}
      </Button>
      <div v-if="video && !preview" class="flex items-center gap-2">
        <a
          :href="toDownloadUrl(video.url)"
          download
          class="inline-flex items-center gap-1.5 text-[12px] text-accent underline-offset-2 hover:underline"
          data-testid="mp4-download"
        >
          <Download :size="13" /> {{ t('editor.export.video.downloadMp4') }}
        </a>
        <Button
          v-if="subtitleSrc"
          variant="ghost"
          size="sm"
          class="ml-auto"
          :aria-pressed="captionsOn"
          data-testid="mp4-captions"
          @click="captionsOn = !captionsOn"
        >
          <Captions v-if="captionsOn" :size="13" />
          <CaptionsOff v-else :size="13" />
          {{ captionsOn ? t('editor.export.video.hideCaptions') : t('editor.export.video.showCaptions') }}
        </Button>
        <Button variant="ghost" size="sm" :class="subtitleSrc ? '' : 'ml-auto'" data-testid="mp4-delete" @click="confirmDelete = true">
          <Trash2 :size="13" /> {{ t('common.actions.delete') }}
        </Button>
      </div>
    </div>

    <Dialog v-model:open="confirmDelete">
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{{ t('editor.export.video.deleteTitle') }}</DialogTitle>
          <DialogDescription>{{ t('editor.export.video.deleteDescription') }}</DialogDescription>
        </DialogHeader>
        <DialogFooter>
          <Button variant="ghost" @click="confirmDelete = false">{{ t('common.actions.cancel') }}</Button>
          <Button variant="destructive" data-testid="mp4-delete-confirm" @click="remove">{{ t('common.actions.delete') }}</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  </div>
</template>
