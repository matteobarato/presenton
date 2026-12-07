<script setup lang="ts">
import { Mic } from 'lucide-vue-next'
import { useI18n } from 'vue-i18n'
import TopicComposer from './TopicComposer.vue'

const { t } = useI18n()
defineProps<{ disabled: boolean; filesLost: boolean }>()
const text = defineModel<string>('text', { required: true })
const files = defineModel<File[]>('files', { required: true })
defineEmits<{ submit: [] }>()
</script>

<template>
  <section class="flex flex-col gap-3 border-t border-ov/[0.06] pt-5" aria-labelledby="speaker-guidance-heading">
    <div class="flex flex-col gap-1">
      <div class="flex flex-wrap items-baseline gap-x-2 gap-y-1">
        <h3 id="speaker-guidance-heading" class="inline-flex items-center gap-2 text-[13px] font-medium text-tx-e4ecf0">
          <Mic class="size-4 text-accent" aria-hidden="true" />
          <label for="speaker-guidance">{{ t('views.new.guidance.title') }}</label>
        </h3>
        <span class="text-[12px] text-tx-8e9ca4">{{ t('views.new.guidance.optional') }}</span>
      </div>
      <p id="speaker-guidance-hint" class="text-[12px] text-tx-a9c4d2">{{ t('views.new.guidance.hint') }}</p>
    </div>
    <TopicComposer v-model:prompt="text" v-model:files="files" guidance :disabled="disabled" @submit="$emit('submit')" />
    <p v-if="filesLost" role="note" class="text-[12px] text-tx-a9c4d2">{{ t('views.new.guidance.filesLost') }}</p>
  </section>
</template>
