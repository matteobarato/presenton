import { api, unwrap } from './client'
import type { components } from './schema'
import type { Presentation } from './types'

type SpeakerGuidanceRequest = components['schemas']['SpeakerGuidanceRequest']

const path = '/api/v1/ppt/presentation/{id}/narration/guidance'

export function saveSpeakerGuidance(id: string, body: SpeakerGuidanceRequest) {
  return unwrap(api.PUT(path, { params: { path: { id } }, body }))
}

export function getSpeakerGuidance(id: string) {
  return unwrap(api.GET(path, { params: { path: { id } } }))
}

export function pendingGuidanceSlides(deck: Presentation): Set<string> {
  return new Set(deck.speaker_guidance?.pending_slide_ids ?? [])
}
