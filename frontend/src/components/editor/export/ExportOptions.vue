<script setup lang="ts">
import { useI18n } from 'vue-i18n'
import { computed, reactive, ref, watch, type Component } from 'vue'
import { useQuery, useQueryClient } from '@tanstack/vue-query'
import { Check, FileText, Film, Loader2, Presentation as PresentationIcon } from 'lucide-vue-next'
import { exportTaskFormat, listExportTasks, type ExportFormat, type FileExportFormat } from '@/api/exports'
import type { Presentation } from '@/api/types'
import FileExportCard from './FileExportCard.vue'
import VideoExportCard from './VideoExportCard.vue'

/** `videoNote` is a hint shown above the video export's options (the wizard says what narration is still missing). */
const props = withDefaults(
  defineProps<{ presentationId: string; presentation: Presentation; videoNote?: string; initialFormat?: ExportFormat }>(),
  { initialFormat: 'mp4' },
)

const formats: { id: ExportFormat; icon: Component }[] = [
  { id: 'mp4', icon: Film },
  { id: 'pptx', icon: PresentationIcon },
  { id: 'pdf', icon: FileText },
]
const format = ref(props.initialFormat)
watch(() => props.initialFormat, (initialFormat) => { format.value = initialFormat })

const running = reactive({ pptx: false, pdf: false })
const anyRunning = computed(() => running.pptx || running.pdf)
const { t } = useI18n()

// This deck's past and running exports, so each format can say what it already has.
const queryClient = useQueryClient()
const queryKey = computed(() => ['export-tasks', 'deck', props.presentationId])
const history = useQuery({
  queryKey,
  queryFn: () => listExportTasks('all', 200, 0),
  select: (tasks) => tasks.filter((task) => task.data?.presentation_id === props.presentationId),
  staleTime: 0,
  refetchInterval: (query) => query.state.data?.some((task) => task.status === 'pending') ? 5000 : false,
})
const refreshHistory = () => queryClient.invalidateQueries({ queryKey: ['export-tasks'] })

const video = reactive({ ready: false, generating: false })
function onVideoState(state: { ready: boolean; generating: boolean }) {
  const finished = video.generating && !state.generating
  Object.assign(video, state)
  if (finished) void refreshHistory()
}
function onFileRunning(format: FileExportFormat, value: boolean) {
  running[format] = value
  if (!value) void refreshHistory()
}

function formatStatus(id: ExportFormat): 'ready' | 'generating' | null {
  const jobs = history.data.value?.filter((task) => exportTaskFormat(task.type) === id) ?? []
  const busy = id === 'mp4' ? video.generating : running[id]
  if (busy || jobs.some((task) => task.status === 'pending')) return 'generating'
  // The stored video is the authority for MP4: it can be deleted while its history entry stays.
  const ready = id === 'mp4' ? video.ready : jobs.some((task) => task.status === 'completed')
  return ready ? 'ready' : null
}
const statuses = computed(() => ({ pptx: formatStatus('pptx'), pdf: formatStatus('pdf'), mp4: formatStatus('mp4') }))
</script>

<template>
  <div class="flex flex-col" data-testid="export-options">
    <div role="radiogroup" :aria-label="t('editor.export.format')" class="grid grid-cols-3 gap-2.5 max-[520px]:grid-cols-1">
      <button
        v-for="f in formats"
        :key="f.id"
        type="button"
        role="radio"
        :aria-checked="format === f.id"
        :data-testid="`format-${f.id}`"
        class="flex items-center gap-3 rounded-card border px-3.5 py-3 text-left transition-[background,border-color] duration-200 max-[520px]:py-2.5"
        :class="
          format === f.id
            ? 'border-lx-a4d2e77a bg-sx-303c42 text-tx-e4f2f9'
            : 'border-ov/[0.05] bg-field text-tx-c0cdd5 hover:bg-sx-2e373b'
        "
        @click="format = f.id"
      >
        <span
          class="grid size-9 flex-none place-items-center rounded-[10px]"
          :class="format === f.id ? 'bg-sx-badbef1f text-tx-c4e4f4' : 'bg-ov/[0.04] text-tx-9fb2bd'"
          aria-hidden="true"
        >
          <component :is="f.icon" class="size-[18px]" />
        </span>
        <span class="min-w-0">
          <span class="block text-[13px] font-medium">{{ t(`editor.export.formats.${f.id}.name`) }}</span>
          <span class="mt-0.5 block truncate text-[12px] text-tx-97acb8">{{ t(`editor.export.formats.${f.id}.detail`) }}</span>
        </span>
        <span
          v-if="statuses[f.id]"
          class="ml-auto grid size-5 flex-none place-items-center rounded-full"
          :class="statuses[f.id] === 'ready' ? 'bg-sx-bad4cd text-tx-2d5146' : 'bg-ov/[0.06] text-tx-c4e4f4'"
          :title="t(`editor.export.status.${statuses[f.id]}`)"
          :data-status="statuses[f.id]"
          data-testid="format-status"
        >
          <Check v-if="statuses[f.id] === 'ready'" :size="12" :stroke-width="3" aria-hidden="true" />
          <Loader2 v-else :size="13" class="animate-spin motion-reduce:animate-none" aria-hidden="true" />
          <span class="sr-only">{{ t(`editor.export.status.${statuses[f.id]}`) }}</span>
        </span>
      </button>
    </div>

    <!-- v-show keeps every format mounted, so a running export survives switching tabs. -->
    <div class="mt-6 border-t border-lx-a7cbe012 pt-6">
      <div v-show="format === 'pptx'">
        <FileExportCard :presentation-id="presentationId" format="pptx" :busy="anyRunning" @running="onFileRunning('pptx', $event)" />
      </div>
      <div v-show="format === 'pdf'">
        <FileExportCard :presentation-id="presentationId" format="pdf" :busy="anyRunning" @running="onFileRunning('pdf', $event)" />
      </div>
      <div v-show="format === 'mp4'">
        <p v-if="videoNote" class="mb-3 text-[12px] leading-[1.6] text-tx-a9c4d2" data-testid="mp4-note">{{ videoNote }}</p>
        <VideoExportCard :presentation-id="presentationId" :presentation="presentation" @state="onVideoState" />
      </div>
    </div>
  </div>
</template>
