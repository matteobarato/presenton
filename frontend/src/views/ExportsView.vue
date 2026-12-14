<script setup lang="ts">
import { useMutation, useQuery, useQueryClient } from '@tanstack/vue-query'
import { Download, FileText, Film, Presentation as PresentationIcon, RefreshCw, Trash2 } from 'lucide-vue-next'
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { RouterLink } from 'vue-router'
import { toast } from 'vue-sonner'
import { extractApiErrorMessage } from '@/api/errors'
import { deleteExportTask, exportFormats, exportTaskFormat, listExportTasks, readVideoExportProgress, toDownloadUrl, type ExportFormat } from '@/api/exports'
import { listPresentations } from '@/api/presentations'
import { coverSlide, deckTitle } from '@/components/library/deckMeta'
import PageHeader from '@/components/shell/PageHeader.vue'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { useSessionStore } from '@/stores/session'
import SlideView from '@/render/SlideView.vue'

const filters = ['all', ...exportFormats] as const
const format = ref<ExportFormat | 'all'>('all')
const formatIcons = { mp4: Film, pptx: PresentationIcon, pdf: FileText }
const session = useSessionStore()
const scope = computed(() => session.user?.authDisabled ? 'local' : session.user?.id)
const { t, locale } = useI18n()
const page = ref(1)
const pageSize = 25
const offset = computed(() => (page.value - 1) * pageSize)
watch([format, scope], () => { page.value = 1 }, { flush: 'sync' })

const jobs = useQuery({
  queryKey: () => ['export-tasks', scope.value, format.value, offset.value] as const,
  queryFn: ({ queryKey }) => listExportTasks(queryKey[2], pageSize + 1, queryKey[3]),
  enabled: () => Boolean(scope.value),
  staleTime: 0,
  refetchInterval: (query) => page.value === 1 || query.state.data?.some((task) => task.status === 'pending') ? 5000 : false,
})
const presentations = useQuery({
  queryKey: () => ['export-presentations', scope.value],
  queryFn: listPresentations,
  enabled: () => Boolean(scope.value),
})
const decks = computed(() => new Map(presentations.data.value?.map((deck) => [deck.id, {
  title: deckTitle(deck), cover: coverSlide(deck), theme: deck.theme, fonts: deck.fonts,
}])))
const queryClient = useQueryClient()
const pendingDelete = ref<{ id: string, label: string } | null>(null)
const deleteDialogOpen = computed({
  get: () => pendingDelete.value !== null,
  set: (open) => { if (!open) pendingDelete.value = null },
})
const removal = useMutation({
  mutationFn: deleteExportTask,
  onSuccess: () => {
    if (rows.value.length === 1 && page.value > 1) page.value--
    return queryClient.invalidateQueries({ queryKey: ['export-tasks'] })
  },
  onError: (error) => toast.error(extractApiErrorMessage(error, t('exports.deleteFailed'))),
})
function confirmDelete() {
  const target = pendingDelete.value
  if (!target) return
  pendingDelete.value = null
  removal.mutate(target.id)
}
const hasNext = computed(() => (jobs.data.value?.length ?? 0) > pageSize)

const rows = computed(() => {
  return (jobs.data.value ?? []).slice(0, pageSize).map((task) => {
    const data = task.data ?? {}
    const jobFormat = exportTaskFormat(task.type)
    const presentationId = typeof data.presentation_id === 'string' ? data.presentation_id : ''
    const status: keyof typeof statusVariants = task.status === 'pending' || task.status === 'completed' || task.status === 'error'
      ? task.status
      : 'unknown'
    return {
      id: task.id ?? task.created_at,
      taskId: task.id,
      deletable: Boolean(task.id) && (status === 'completed' || status === 'error'),
      presentationId,
      deck: decks.value.get(presentationId),
      format: jobFormat,
      title: typeof data.title === 'string' ? data.title : undefined,
      createdAt: task.created_at,
      status,
      language: typeof data.language === 'string' ? data.language : undefined,
      progress: status === 'pending' && jobFormat === 'mp4' ? readVideoExportProgress(task) : undefined,
      error: status === 'error' ? extractApiErrorMessage(task.error, task.message || '') : undefined,
      path: status === 'completed' ? downloadPath(jobFormat === 'mp4' ? videoUrl(data.video) : data.path) : undefined,
    }
  })
})

const downloadRoots = ['/app_data/exports/', '/app_data/videos/']
const statusVariants = { pending: 'secondary', completed: 'default', error: 'destructive', unknown: 'outline' } as const
const timeFormat = computed(() => new Intl.DateTimeFormat(locale.value, { dateStyle: 'medium', timeStyle: 'short' }))

function jobLabel(job: { deck?: { title: string }, title?: string }) {
  return job.deck?.title || job.title?.trim() || t('exports.presentation')
}

function displayTime(value: string) {
  const timestamp = Date.parse(value)
  return Number.isNaN(timestamp) ? '—' : timeFormat.value.format(timestamp)
}

/** Finished video tasks keep the file under `data.video.url` (not `data.path` like PPTX/PDF). */
function videoUrl(video: unknown) {
  const url = (video as { url?: unknown } | null | undefined)?.url
  return typeof url === 'string' ? url : undefined
}

function downloadPath(raw: unknown) {
  if (typeof raw !== 'string') return undefined
  const path = toDownloadUrl(raw)
  return downloadRoots.some((root) => path.startsWith(root)) ? path : undefined
}
</script>

<template>
  <PageHeader :title="t('exports.nav')" />
  <section class="workspace-card" aria-labelledby="export-jobs-title">
    <h1 id="export-jobs-title" class="text-[30px] font-medium tracking-tight text-tx-e4ecf0 max-[760px]:text-[24px]">
      {{ t('exports.title') }}
    </h1>

    <div class="mt-6 flex flex-wrap items-center justify-between gap-3">
      <div role="group" :aria-label="t('exports.format')" class="inline-flex flex-wrap gap-1 rounded-card bg-field p-1">
        <Button
          v-for="item in filters"
          :key="item"
          size="sm"
          :variant="format === item ? 'secondary' : 'ghost'"
          :aria-pressed="format === item"
          @click="format = item"
        >
          {{ item === 'all' ? t('exports.all') : item.toUpperCase() }}
        </Button>
      </div>
      <Button v-if="scope" size="sm" variant="ghost" :disabled="jobs.isFetching.value" @click="jobs.refetch()">
        <RefreshCw class="size-3.5" :class="{ 'motion-safe:animate-spin': jobs.isFetching.value }" aria-hidden="true" />
        {{ t('exports.refresh') }}
      </Button>
    </div>

    <p v-if="!scope || jobs.isError.value" role="alert" class="mt-4 text-sm text-danger-text">
      {{ t('exports.loadFailed') }}
    </p>
    <p v-else-if="jobs.isPending.value" role="status" class="mt-4 text-sm text-muted">{{ t('common.actions.loading') }}</p>
    <p v-else-if="!rows.length" role="status" class="mt-4 rounded-card border border-ov/10 px-4 py-8 text-center text-sm text-muted">
      {{ format === 'all' ? t('exports.emptyAll') : t('exports.empty', { format: format.toUpperCase() }) }}
    </p>

    <div v-if="rows.length" class="mt-4 overflow-x-auto rounded-card border border-ov/10">
      <table :aria-label="format === 'all' ? t('exports.historyAll') : t('exports.history', { format: format.toUpperCase() })" class="w-full text-left text-xs">
        <thead class="bg-ov/[0.03] text-muted">
          <tr>
            <th scope="col" class="px-4 py-3 font-medium">{{ t('exports.presentation') }}</th>
            <th scope="col" class="px-4 py-3 font-medium">{{ t('exports.format') }}</th>
            <th scope="col" class="px-4 py-3 font-medium">{{ t('exports.started') }}</th>
            <th scope="col" class="px-4 py-3 font-medium">{{ t('exports.status') }}</th>
            <th scope="col" class="px-4 py-3 text-right font-medium">{{ t('exports.actions') }}</th>
          </tr>
        </thead>
        <tbody class="divide-y divide-ov/10 border-t border-ov/10">
          <tr v-for="job in rows" :key="job.id" class="align-top">
            <th scope="row" class="min-w-32 px-4 py-3 font-medium text-strong">
              <RouterLink
                v-if="job.deck"
                :to="{ name: 'create', params: { id: job.presentationId, step: 'export' }, query: { format: job.format } }"
                class="flex items-center gap-3 hover:text-accent hover:underline"
              >
                <div v-if="job.deck.cover" class="aspect-video w-20 shrink-0 overflow-hidden rounded-control bg-field max-[540px]:w-14" aria-hidden="true" inert>
                  <SlideView :slide="job.deck.cover" :theme="job.deck.theme" :fonts="job.deck.fonts" fit="width" lazy />
                </div>
                <span>
                  {{ job.deck.title }}
                  <span v-if="job.language" class="mt-1 block font-normal text-muted">{{ job.language }}</span>
                </span>
              </RouterLink>
              <span v-else>
                {{ job.title?.trim() || t('exports.presentation') }}
                <span v-if="job.language" class="mt-1 block font-normal text-muted">{{ job.language }}</span>
              </span>
            </th>
            <td class="px-4 py-3">
              <Badge v-if="job.format" variant="outline">
                <component :is="formatIcons[job.format]" class="size-3" aria-hidden="true" />
                {{ job.format.toUpperCase() }}
              </Badge>
              <span v-else>—</span>
            </td>
            <td class="px-4 py-3 whitespace-nowrap text-muted"><time :datetime="job.createdAt">{{ displayTime(job.createdAt) }}</time></td>
            <td class="min-w-36 px-4 py-3">
              <Badge :variant="statusVariants[job.status]">{{ t(`exports.statusLabels.${job.status}`) }}</Badge>
              <p v-if="job.progress" class="mt-1.5 text-muted">
                {{ t(`editor.export.video.phases.${job.progress.phase}`) }}<template v-if="job.progress.percent !== null"> · {{ job.progress.percent }}%</template>
              </p>
              <p v-if="job.error" class="mt-1.5 max-w-[42ch] wrap-break-word text-muted">{{ job.error }}</p>
            </td>
            <td class="px-4 py-3">
              <div class="flex items-center justify-end gap-1.5">
                <Button v-if="job.path && job.format" as-child size="sm" variant="secondary" class="hover:text-accent">
                  <a
                    :href="job.path"
                    download
                    :aria-label="t('exports.downloadFor', { format: job.format.toUpperCase(), title: jobLabel(job) })"
                    :data-testid="`export-download-${job.format}`"
                  >
                    <Download class="size-3.5" aria-hidden="true" />{{ t('exports.download', { format: job.format.toUpperCase() }) }}
                  </a>
                </Button>
                <Button
                  v-if="job.deletable && job.taskId"
                  size="sm"
                  variant="ghost"
                  class="px-2 hover:bg-danger hover:text-danger-text"
                  :disabled="removal.isPending.value && removal.variables.value === job.taskId"
                  :aria-label="t('exports.deleteFor', { format: job.format?.toUpperCase() ?? '', title: jobLabel(job) })"
                  :title="t('common.actions.delete')"
                  data-testid="export-delete"
                  @click="pendingDelete = { id: job.taskId, label: jobLabel(job) }"
                >
                  <Trash2 class="size-3.5" aria-hidden="true" />
                </Button>
              </div>
            </td>
          </tr>
        </tbody>
      </table>
    </div>

    <div v-if="page > 1 || hasNext" class="mt-4 flex flex-wrap items-center justify-end gap-3">
      <Button size="sm" variant="secondary" :disabled="page === 1" @click="page--">{{ t('exports.previous') }}</Button>
      <span class="text-xs text-muted" aria-live="polite">{{ t('exports.page', { page }) }}</span>
      <Button size="sm" variant="secondary" :disabled="!hasNext" @click="page++">{{ t('common.actions.next') }}</Button>
    </div>

    <Dialog v-model:open="deleteDialogOpen">
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{{ t('exports.deleteTitle') }}</DialogTitle>
          <DialogDescription>{{ t('exports.deleteDescription') }}</DialogDescription>
        </DialogHeader>
        <p v-if="pendingDelete" class="truncate text-sm text-strong">{{ pendingDelete.label }}</p>
        <DialogFooter>
          <Button variant="ghost" @click="pendingDelete = null">{{ t('common.actions.cancel') }}</Button>
          <Button variant="destructive" data-testid="export-delete-confirm" @click="confirmDelete">{{ t('common.actions.delete') }}</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  </section>
</template>
