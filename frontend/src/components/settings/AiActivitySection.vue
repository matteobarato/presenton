<script setup lang="ts">
import { computed, ref, shallowRef, watch } from 'vue'
import { useEventListener } from '@vueuse/core'
import { useI18n } from 'vue-i18n'
import {
  activityRevision, activityTypes, activityWriteFailure, aiActivityScope, listAiActivity,
  type ActivityEntry, type ActivityType,
} from '@/api/aiActivity'
import { Alert } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { useSessionStore } from '@/stores/session'

const { t, locale } = useI18n()
const label = (key: string) => t(`settings.activity.${key}`)
const session = useSessionStore()
const scope = computed(() => aiActivityScope(session.user))
const entries = shallowRef<ActivityEntry[]>([])
const loading = ref(true)
const loadFailed = ref(false)
const refresh = ref(0)
useEventListener('focus', () => refresh.value++)

watch([scope, activityRevision, refresh], async ([owner], previous, onCleanup) => {
  let stale = false
  onCleanup(() => { stale = true })
  if (owner !== previous?.[0]) entries.value = []
  loading.value = true
  loadFailed.value = false
  try {
    const result = owner ? await listAiActivity(owner) : []
    if (!stale) entries.value = result
  } catch {
    if (!stale) loadFailed.value = true
  } finally {
    if (!stale) loading.value = false
  }
}, { immediate: true })

function localDay(date: Date): string {
  const local = new Date(date.getTime() - date.getTimezoneOffset() * 60_000)
  return local.toISOString().slice(0, 10)
}

const firstDay = new Date()
firstDay.setDate(firstDay.getDate() - 6)
const from = ref(localDay(firstDay))
const to = ref('')
const type = ref<ActivityType | ''>('')
const invalidDates = computed(() => Boolean(from.value && to.value && to.value < from.value))
const page = ref(1)
const pageSize = 25

interface DailyActivity {
  day: string
  count: number
  tokens: number
  withTokens: number
  estimated: boolean
}

const filtered = computed(() => {
  const rows: ActivityEntry[] = []
  const daily = new Map<string, DailyActivity>()
  let tokens = 0
  let withTokens = 0
  let estimated = false
  if (invalidDates.value) return { rows, days: [], tokens, withTokens, estimated }

  for (const entry of entries.value) {
    const day = localDay(new Date(entry.startedAt))
    if ((from.value && day < from.value) || (to.value && day > to.value) || (type.value && entry.type !== type.value)) continue
    rows.push(entry)
    const totals = daily.get(day) ?? { day, count: 0, tokens: 0, withTokens: 0, estimated: false }
    totals.count++
    if (entry.tokens !== undefined) {
      totals.tokens += entry.tokens
      totals.withTokens++
      totals.estimated ||= Boolean(entry.estimated)
      tokens += entry.tokens
      withTokens++
      estimated ||= Boolean(entry.estimated)
    }
    daily.set(day, totals)
  }
  return { rows, days: [...daily.values()], tokens, withTokens, estimated }
})

const pages = computed(() => Math.max(1, Math.ceil(filtered.value.rows.length / pageSize)))
const pageRows = computed(() => filtered.value.rows.slice((page.value - 1) * pageSize, page.value * pageSize))
watch([from, to, type, scope], () => { page.value = 1 })
watch(pages, (count) => { page.value = Math.min(page.value, count) })

const number = computed(() => new Intl.NumberFormat(locale.value))
const dayFormat = computed(() => new Intl.DateTimeFormat(locale.value, { dateStyle: 'medium' }))
const timeFormat = computed(() => new Intl.DateTimeFormat(locale.value, { dateStyle: 'medium', timeStyle: 'short' }))
const formatTokens = (tokens: number | undefined, estimated?: boolean) => {
  if (tokens === undefined) return '—'
  const value = number.value.format(tokens)
  return estimated ? t('settings.activity.estimated', { value }) : value
}
</script>

<template>
  <div class="space-y-5 text-xs text-tx-9aabb4">
    <p class="max-w-[72ch] leading-relaxed">{{ label('description') }}</p>

    <Alert v-if="!scope || loadFailed" variant="destructive" class="flex items-center justify-between gap-3">
      {{ label('unavailable') }}
      <Button v-if="scope" variant="secondary" size="sm" @click="refresh++">{{ t('views.settings.retry') }}</Button>
    </Alert>

    <template v-else>
      <Alert v-if="activityWriteFailure === scope" variant="destructive">{{ label('writeFailed') }}</Alert>
      <div class="grid gap-3 sm:grid-cols-3">
        <label class="grid gap-1.5">
          {{ label('from') }}
          <Input v-model="from" type="date" :max="to || undefined" />
        </label>
        <label class="grid gap-1.5">
          {{ label('to') }}
          <Input v-model="to" type="date" :min="from || undefined" />
        </label>
        <label class="grid gap-1.5">
          {{ label('type') }}
          <select v-model="type" class="h-9 min-w-0 rounded-button border border-transparent bg-field px-3 text-tx-dce6ec focus-visible:border-accent focus-visible:outline-none">
            <option value="">{{ label('allTypes') }}</option>
            <option v-for="kind in activityTypes" :key="kind" :value="kind">{{ label(`types.${kind}`) }}</option>
          </select>
        </label>
      </div>

      <p v-if="invalidDates" role="status">{{ label('invalidDates') }}</p>
      <p v-else-if="loading && entries.length === 0" role="status">{{ label('loading') }}</p>
      <p v-else-if="filtered.rows.length === 0" role="status">{{ label('empty') }}</p>
      <template v-else>
        <dl class="grid grid-cols-2 gap-3">
          <div class="rounded-card border border-ov/10 bg-ov/[0.03] p-3">
            <dt>{{ label('requests') }}</dt>
            <dd class="mt-1 text-xl font-medium tabular-nums text-tx-e4ecf0">{{ number.format(filtered.rows.length) }}</dd>
          </div>
          <div class="rounded-card border border-ov/10 bg-ov/[0.03] p-3">
            <dt>{{ label('tokens') }}</dt>
            <dd class="mt-1 text-xl font-medium tabular-nums text-tx-e4ecf0">
              {{ formatTokens(filtered.withTokens ? filtered.tokens : undefined, filtered.estimated) }}
            </dd>
            <dd>{{ t('settings.activity.coverage', { count: number.format(filtered.withTokens), total: number.format(filtered.rows.length) }) }}</dd>
          </div>
        </dl>

        <section>
          <h3 id="ai-activity-daily" class="mb-2 font-medium text-tx-e4ecf0">{{ label('daily') }}</h3>
          <div class="max-h-64 overflow-auto rounded-card border border-ov/10">
            <table aria-labelledby="ai-activity-daily">
              <thead>
                <tr>
                  <th scope="col">{{ label('date') }}</th>
                  <th scope="col">{{ label('requests') }}</th>
                  <th scope="col">{{ label('tokens') }}</th>
                  <th scope="col">{{ label('withTokens') }}</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="day in filtered.days" :key="day.day">
                  <th scope="row"><time :datetime="day.day">{{ dayFormat.format(new Date(day.day + 'T12:00:00')) }}</time></th>
                  <td>{{ number.format(day.count) }}</td>
                  <td>{{ formatTokens(day.withTokens ? day.tokens : undefined, day.estimated) }}</td>
                  <td>{{ number.format(day.withTokens) }}</td>
                </tr>
              </tbody>
            </table>
          </div>
        </section>

        <section>
          <h3 id="ai-activity-requests" class="mb-2 font-medium text-tx-e4ecf0">{{ label('log') }}</h3>
          <div class="overflow-x-auto rounded-card border border-ov/10">
            <table aria-labelledby="ai-activity-requests">
              <thead>
                <tr>
                  <th scope="col">{{ label('dateTime') }}</th>
                  <th scope="col">{{ label('type') }}</th>
                  <th scope="col">{{ label('model') }}</th>
                  <th scope="col">{{ label('tokens') }}</th>
                  <th scope="col">{{ label('status') }}</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="entry in pageRows" :key="entry.id">
                  <td><time :datetime="entry.startedAt">{{ timeFormat.format(new Date(entry.startedAt)) }}</time></td>
                  <td>{{ label(`types.${entry.type}`) }}</td>
                  <td>{{ entry.model ?? '—' }}</td>
                  <td>{{ formatTokens(entry.tokens, entry.estimated) }}</td>
                  <td>{{ label(`statusLabels.${entry.status}`) }}</td>
                </tr>
              </tbody>
            </table>
          </div>
          <div v-if="pages > 1" class="mt-3 flex items-center justify-end gap-3">
            <Button size="sm" variant="secondary" :disabled="page === 1" @click="page--">{{ label('previous') }}</Button>
            <span aria-live="polite">{{ t('settings.activity.page', { page, pages }) }}</span>
            <Button size="sm" variant="secondary" :disabled="page === pages" @click="page++">{{ label('next') }}</Button>
          </div>
        </section>
      </template>
    </template>
  </div>
</template>

<style scoped>
@reference "../../styles/base.css";

table {
  @apply w-full border-collapse text-left tabular-nums;
}
th, td {
  @apply border-b border-ov/10 px-3 py-2 align-top;
}
th {
  @apply font-medium text-tx-e4ecf0;
}
time {
  @apply whitespace-nowrap;
}
tbody tr:last-child > * {
  @apply border-b-0;
}
</style>
