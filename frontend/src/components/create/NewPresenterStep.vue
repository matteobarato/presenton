<script setup lang="ts">
import { useI18n } from 'vue-i18n'
import { computed } from 'vue'
import GenerationOptions from './GenerationOptions.vue'
import PresenterPicker from './PresenterPicker.vue'
import VoicePicker from './VoicePicker.vue'
import type { CreateOptions } from './options'
import { importPresenterNote, presenterNote } from './setupSummary'

const { t } = useI18n()
const props = defineProps<{ disabled?: boolean; error?: string; photoLost?: boolean; slideCount?: number }>()
const portrait = defineModel<File | null>({ required: true })
const options = defineModel<CreateOptions>('options', { required: true })
const emit = defineEmits<{ error: [message: string] }>()
const voice = computed({
  get: () => options.value.voice,
  set: (value: string) => (options.value = { ...options.value, voice: value }),
})
const note = computed(() =>
  props.slideCount === undefined
    ? presenterNote(portrait.value !== null, options.value.videos)
    : importPresenterNote(portrait.value !== null, options.value.videos, props.slideCount),
)
</script>

<template>
  <div class="flex flex-col gap-5 rounded-card border border-ov/[0.07] bg-ov/[0.02] p-5 max-[559px]:p-4" data-testid="new-presenter-step">
    <div class="grid items-start gap-5 min-[640px]:has-[>section+section]:grid-cols-[minmax(0,1fr)_minmax(0,1.25fr)] min-[640px]:gap-6">
      <section class="flex min-w-0 flex-col gap-2.5" aria-labelledby="create-avatar-heading">
        <div class="flex flex-col">
          <div class="flex flex-wrap items-baseline gap-x-2">
            <h3 id="create-avatar-heading" class="text-[13px] font-semibold text-tx-eef4f7">{{ t('create.presenter.avatarTitle') }}</h3>
            <span class="text-[12px] text-tx-9aabb4">{{ t('create.presenter.optional') }}</span>
          </div>
          <p class="text-[12px] text-tx-9aabb4">{{ t('create.presenter.avatarHint') }}</p>
        </div>
        <PresenterPicker v-model="portrait" :disabled="disabled" @error="emit('error', $event)" />
        <p v-if="error" role="alert" class="text-[12px] text-tx-e8a2a2">{{ error }}</p>
        <p v-if="photoLost" role="note" class="text-[12px] text-tx-a9c4d2">{{ t('create.presenter.photoAgain') }}</p>
      </section>
      <VoicePicker v-model="voice" :disabled="disabled" wizard class="min-w-0 max-[639px]:border-t max-[639px]:border-ov/[0.06] max-[639px]:pt-5" />
    </div>
    <div v-if="portrait" class="flex flex-col gap-2.5 border-t border-ov/[0.06] pt-5">
      <GenerationOptions v-model="options" has-photo :disabled="disabled" :sections="['videos']" :max-videos="slideCount" bare />
      <p v-if="note" role="note" data-testid="presenter-note" class="text-[12px] text-tx-a9c4d2">{{ note }}</p>
    </div>
  </div>
</template>
