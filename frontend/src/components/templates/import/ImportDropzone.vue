<script setup lang="ts">
import { ref, useId } from 'vue'
import { useI18n } from 'vue-i18n'
import { FileUp } from 'lucide-vue-next'

/** Step 1: one .pptx, dropped or picked. Validation happens in the caller; this only hands the file up. */
const props = defineProps<{ disabled?: boolean; error?: string | null; start?: boolean }>()
const emit = defineEmits<{ select: [file: File] }>()
const { t } = useI18n()
const dragging = ref(false)
const input = ref<HTMLInputElement | null>(null)
const inputId = useId()

function onDrop(event: DragEvent) {
  dragging.value = false
  if (props.disabled) return
  const file = event.dataTransfer?.files?.[0]
  if (file) emit('select', file)
}
function onPick(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  if (file) emit('select', file)
  // Picking the same file again after an error must still fire `change`.
  input.value = ''
}
</script>

<template>
  <div class="flex flex-col gap-3">
    <input
      :id="inputId"
      ref="input"
      type="file"
      :class="start ? 'hidden' : 'peer sr-only'"
      accept=".pptx,application/vnd.openxmlformats-officedocument.presentationml.presentation"
      :disabled="disabled"
      data-testid="import-file-input"
      @change="onPick"
    />
    <component
      :is="start ? 'button' : 'label'"
      v-bind="start ? { type: 'button', disabled, 'aria-label': t('create.start.chooser.chooseFile'), 'aria-describedby': `${inputId}-hint` } : { for: inputId }"
      data-testid="import-dropzone"
      class="glass-prompt relative flex min-h-[230px] cursor-pointer flex-col items-center justify-center gap-3 rounded-card px-6 py-10 text-center transition-[border-color,box-shadow] duration-200 hover:border-lx-bee3f366 focus-visible:outline-2 focus-visible:outline-offset-3 focus-visible:outline-accent peer-focus-visible:outline-2 peer-focus-visible:outline-offset-3 peer-focus-visible:outline-accent max-[760px]:min-h-[190px]"
      :class="[dragging && 'border-accent! bg-sx-26313680', disabled && 'pointer-events-none opacity-60']"
      @click="start && input?.click()"
      @dragover.prevent="dragging = !disabled"
      @dragleave.self="dragging = false"
      @drop.prevent="onDrop"
    >
      <span class="grid size-12 place-items-center rounded-[12px] bg-sx-344c5a text-tx-c5eaff">
        <FileUp class="size-[22px]" aria-hidden="true" />
      </span>
      <span v-if="start && !dragging" class="text-[14px] font-medium text-accent">{{ t('create.start.chooser.chooseFile') }}</span>
      <span v-else class="text-[14px] font-medium text-tx-dbe7ef">
        {{ dragging ? t('templates.import.dropzone.dropNow') : t('templates.import.dropzone.label') }}
        <span v-if="!dragging" class="text-accent underline-offset-4 hover:underline">{{ t('templates.import.dropzone.browse') }}</span>
      </span>
      <span :id="`${inputId}-hint`" class="text-[12px] text-tx-95aab7">{{ start ? t('create.start.chooser.fileHint') : t('templates.import.dropzone.hint') }}</span>
    </component>
    <p v-if="error" role="alert" class="text-[12px] text-danger-text">{{ error }}</p>
  </div>
</template>
