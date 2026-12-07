<script setup lang="ts">
import { useI18n } from 'vue-i18n'
import { computed, ref } from 'vue'
import { useMutation, useQuery, useQueryClient } from '@tanstack/vue-query'
import type { Presentation } from '@/api/types'
import { deckVoiceKey, getDeckVoice, setDeckVoice } from '@/api/tts'
import VoicePicker from '@/components/create/VoicePicker.vue'
import { injectDeckNarration } from '@/components/editor/inspector/narration/useDeckNarration'
import PresenterPhotoControl from '../PresenterPhotoControl.vue'
import { injectDeckAvatars } from '@/components/editor/inspector/video/useDeckAvatars'
const { t } = useI18n()

/**
 * Step 2 (Presenter) of a created deck: the narration voice and the presenter photo, editable. The language is not here:
 * it was chosen once on the Topic step (and is shown in its summary), and the slides, notes and voice all use it.
 * Generation (Narration step, step 5) only reads these. Without presenter slides the deck is narrated by voice only, and
 * says so. Locked while a narration run is going, because it uses both.
 */
const props = defineProps<{ deckId: string; running: boolean; avatarWork: boolean; presenterSlides?: number; beforeSlides?: boolean; guidance?: Presentation['speaker_guidance'] }>()

const narration = injectDeckNarration()
const avatars = injectDeckAvatars()
const { videos, portraitMut } = avatars
const portraitOk = computed(() => Boolean(videos.value?.portrait))
const photoError = ref('')

// The narration voice, as picked on the new-deck Presenter step. Fixed once narration is recorded: a new voice would
// leave the recorded slides looking current to the Narration step, read by the old one.
const qc = useQueryClient()
const deckVoice = useQuery({ queryKey: () => deckVoiceKey(props.deckId), queryFn: () => getDeckVoice(props.deckId) })
const saveVoice = useMutation({
  mutationFn: (voice: string) => setDeckVoice(props.deckId, voice || null),
  onSuccess: (data) => qc.setQueryData(deckVoiceKey(props.deckId), data),
})
const recorded = computed(() => (narration.tts.value?.audios?.length ?? 0) > 0)
const voice = computed({
  get: () => (saveVoice.isPending.value ? saveVoice.variables.value : deckVoice.data.value?.voice) ?? '',
  set: (v: string) => saveVoice.mutate(v),
})
</script>

<template>
  <div class="flex w-full flex-col gap-5" data-testid="avatar-setup">
    <div class="grid items-start gap-5 rounded-card border border-ov/[0.07] bg-ov/[0.02] p-5 max-[559px]:p-4 min-[640px]:has-[.voice-column:not(:empty)]:grid-cols-[minmax(0,1fr)_minmax(0,1.25fr)] min-[640px]:gap-6">
      <section class="flex min-w-0 flex-col gap-2.5" aria-labelledby="saved-avatar-heading">
        <div>
          <h3 id="saved-avatar-heading" class="text-[13px] font-semibold text-tx-eef4f7">{{ t('create.presenter.avatarTitle') }}</h3>
          <p v-if="!avatarWork" class="text-[12px] text-muted" data-testid="setup-voice-only">
            {{ t(presenterSlides ? 'create.presenterStep.unavailable' : beforeSlides ? 'create.presenterStep.beforeSlides' : 'create.presenterStep.voiceOnlyReason') }}
          </p>
          <p v-else-if="presenterSlides" class="text-[12px] text-muted">
            {{ t('create.presenterStep.slideCount', { count: presenterSlides }, presenterSlides) }}
          </p>
        </div>
        <div v-if="avatarWork || portraitOk" data-testid="setup-portrait">
          <PresenterPhotoControl
            :url="videos?.portrait?.url"
            :readonly="!avatarWork"
            :disabled="running || portraitMut.isPending.value"
            @change="portraitMut.mutate($event)"
            @error="photoError = $event"
          />
          <p v-if="photoError" role="alert" class="mt-2 text-[12px] text-tx-e8a2a2">{{ photoError }}</p>
        </div>
      </section>
      <section v-if="deckVoice.isSuccess.value" class="voice-column min-w-0 empty:hidden max-[639px]:border-t max-[639px]:border-ov/[0.06] max-[639px]:pt-5" data-testid="setup-voice">
        <VoicePicker v-model="voice" wizard :disabled="running || recorded || saveVoice.isPending.value" />
        <p v-if="recorded" role="note" class="mt-2 text-[12px] text-muted" data-testid="setup-voice-locked">{{ t('create.voice.locked') }}</p>
        <p v-if="saveVoice.isError.value" role="alert" class="mt-2 text-[12px] text-tx-e8a2a2">{{ t('create.voice.saveFailed') }}</p>
      </section>
    </div>
    <section v-if="guidance?.text || guidance?.material.length" class="flex flex-col gap-2 border-t border-ov/[0.06] pt-5">
      <h3 class="text-[13px] font-semibold text-tx-eef4f7">{{ t('views.new.guidance.title') }}</h3>
      <p v-if="guidance.text" class="whitespace-pre-wrap break-words text-[13px] text-tx-e4ecf0">{{ guidance.text }}</p>
      <ul v-if="guidance.material.length" class="text-[12px] text-muted">
        <li v-for="(file, index) in guidance.material" :key="index" class="break-words">{{ file.name }}</li>
      </ul>
    </section>
  </div>
</template>
