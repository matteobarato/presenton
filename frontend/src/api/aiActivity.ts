import { ref } from 'vue'
import type { AuthUser } from './auth'

const routes = [
  { type: 'outline', method: 'GET', path: /^outlines\/stream\/[^/]+$/, stream: true },
  { type: 'slides', method: 'GET', path: /^presentation\/stream\/[^/]+$/, stream: true },
  { type: 'chat', method: 'POST', path: /^chat\/message\/stream$/, stream: true },
  { type: 'image', method: 'GET', path: /^images\/generate$/ },
  { type: 'plan', method: 'POST', path: /^presentation\/prepare$/ },
  { type: 'slide', method: 'POST', path: /^(presentation\/[^/]+\/slides\/[^/]+\/regenerate|slide\/edit(-html)?)$/ },
  { type: 'presenter', method: 'POST', path: /^presentation\/[^/]+\/presenter-slides$/ },
  { type: 'notes', method: 'POST', path: /^presentation\/[^/]+\/speaker-notes$/ },
  { type: 'speech', method: 'POST', path: /^presentation\/[^/]+\/speaker-notes\/tts\/async$/, queued: true },
  { type: 'animation', method: 'POST', path: /^presentation\/[^/]+\/animations$/ },
  { type: 'animation', method: 'POST', path: /^presentation\/[^/]+\/animations\/async$/, queued: true },
  { type: 'template', method: 'POST', path: /^template\/async(\/[^/]+\/retry)?$/, queued: true },
] as const

export type ActivityType = (typeof routes)[number]['type']
export const activityTypes = [...new Set(routes.map((route) => route.type))]
export type ActivityStatus = 'completed' | 'submitted' | 'failed' | 'interrupted'

export interface ActivityEntry {
  id: number
  scope: string
  startedAt: string
  type: ActivityType
  status: ActivityStatus
  model?: string
  tokens?: number
  estimated?: boolean
}

export function aiActivityScope(user: AuthUser | null): string | null {
  if (user?.authDisabled) return 'local'
  return user?.id ? `user:${user.id}` : null
}

let currentScope: () => string | null = () => null

export function setAiActivityScope(getScope: () => string | null): void {
  currentScope = getScope
}

const storeName = 'requests'
export const activityRevision = ref(0)
export const activityWriteFailure = ref<string | null>(null)
let database: Promise<IDBDatabase> | undefined

function openDatabase(): Promise<IDBDatabase> {
  database ??= new Promise<IDBDatabase>((resolve, reject) => {
    const request = indexedDB.open('presenton-ai-activity', 1)
    request.onupgradeneeded = () => {
      const store = request.result.createObjectStore(storeName, { keyPath: 'id', autoIncrement: true })
      store.createIndex('scope', 'scope')
    }
    request.onsuccess = () => {
      const db = request.result
      db.onversionchange = () => {
        db.close()
        database = undefined
      }
      resolve(db)
    }
    request.onerror = () => reject(request.error)
  }).catch((error: unknown) => {
    database = undefined
    throw error
  })
  return database
}

export async function listAiActivity(scope: string): Promise<ActivityEntry[]> {
  const db = await openDatabase()
  return new Promise((resolve, reject) => {
    const request = db.transaction(storeName).objectStore(storeName).index('scope').getAll(scope)
    request.onsuccess = () => resolve((request.result as ActivityEntry[]).sort((a, b) => b.startedAt.localeCompare(a.startedAt) || b.id - a.id))
    request.onerror = () => reject(request.error)
  })
}

async function saveEntry(entry: Omit<ActivityEntry, 'id'>): Promise<void> {
  try {
    const db = await openDatabase()
    await new Promise<void>((resolve, reject) => {
      const transaction = db.transaction(storeName, 'readwrite')
      transaction.oncomplete = () => resolve()
      transaction.onabort = () => reject(transaction.error)
      transaction.objectStore(storeName).add(entry)
    })
    activityRevision.value++
  } catch {
    // Activity storage must never change the outcome of an API request.
    activityWriteFailure.value = entry.scope
  }
}

/** Match known generation operations. Only the operation label, never the URL, is persisted. */
export function beginAiActivity(url: string, method: string, stream: boolean) {
  const scope = currentScope()
  if (!scope) return
  let parsed: URL
  try {
    parsed = new URL(url, window.location.href)
  } catch {
    return
  }
  const prefix = '/api/v1/ppt/'
  if (parsed.origin !== window.location.origin || !parsed.pathname.startsWith(prefix)) return
  const path = parsed.pathname.slice(prefix.length)
  const route = routes.find((candidate) =>
    candidate.method === method.toUpperCase() && ('stream' in candidate) === stream && candidate.path.test(path),
  )
  if (!route) return

  const entry: Omit<ActivityEntry, 'id'> = {
    scope,
    startedAt: new Date().toISOString(),
    type: route.type,
    status: 'interrupted',
  }
  return {
    queued: 'queued' in route,
    observeMetrics(event: Record<string, unknown>) {
      if (event.type !== 'generation_metrics') return
      if (typeof event.model === 'string' && event.model) entry.model = event.model
      if (typeof event.total_tokens !== 'number' || !Number.isSafeInteger(event.total_tokens) || event.total_tokens < 0) return
      // Each event is a snapshot, including the estimates emitted while a stream is running.
      entry.tokens = event.total_tokens
      entry.estimated = event.estimated !== false
    },
    finish(status: ActivityStatus) {
      void saveEntry({ ...entry, status })
    },
  }
}
