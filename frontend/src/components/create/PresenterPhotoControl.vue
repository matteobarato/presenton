<script setup lang="ts">
import { useI18n } from 'vue-i18n'
import { nextTick, ref } from 'vue'
import { ImagePlus, ImageUp, Trash2 } from 'lucide-vue-next'
import { Button } from '@/components/ui/button'
import { validatePortrait } from './options'

const { t } = useI18n()
defineProps<{ url?: string | null; disabled?: boolean; readonly?: boolean }>()
const emit = defineEmits<{ error: [message: string]; change: [photo: File | null] }>()

const input = ref<HTMLInputElement | null>(null)
const pickerAction = ref<InstanceType<typeof Button> | null>(null)
async function picked(event: Event) {
  const target = event.target as HTMLInputElement
  const file = target.files?.[0]
  target.value = ''
  if (!file) return

  const problem = validatePortrait(file)
  emit('error', problem ?? '')
  if (problem) return
  emit('change', file)
  await nextTick()
  pickerAction.value?.$el.focus()
}

async function remove() {
  emit('change', null)
  emit('error', '')
  await nextTick()
  pickerAction.value?.$el.focus()
}
</script>

<template>
  <div data-testid="presenter-picker">
    <div v-if="url" class="w-40 max-w-full rounded-control border border-ov/15 bg-field">
      <img
        :src="url"
        :alt="t('editorInspector.avatar.portrait.ariaLabel')"
        class="aspect-[4/3] w-full rounded-t-control object-contain"
      />
      <div v-if="!readonly" class="flex items-center border-t border-ov/10">
        <Button
          ref="pickerAction"
          type="button"
          variant="ghost"
          class="h-11 min-w-0 flex-1 gap-1.5 rounded-none rounded-bl-control px-2 text-tx-eef4f7 focus-visible:outline-2 focus-visible:outline-accent"
          :disabled="disabled"
          data-testid="presenter-replace-photo"
          @click="input?.click()"
        >
          <ImageUp class="size-4" aria-hidden="true" />
          {{ t('create.presenter.replacePhoto') }}
        </Button>
        <span class="h-5 w-px bg-ov/15" aria-hidden="true" />
        <Button
          type="button"
          size="icon"
          variant="ghost"
          class="size-11 rounded-none rounded-br-control hover:bg-danger hover:text-danger-text focus-visible:outline-2 focus-visible:outline-accent"
          :aria-label="t('editorInspector.avatar.portrait.removeAria')"
          :title="t('editorInspector.avatar.portrait.removeAria')"
          :disabled="disabled"
          data-testid="presenter-remove-photo"
          @click="remove"
        >
          <Trash2 class="size-4" aria-hidden="true" />
        </Button>
      </div>
    </div>
    <Button
      v-else-if="!readonly"
      ref="pickerAction"
      type="button"
      size="sm"
      variant="outline"
      class="max-[559px]:min-h-11"
      :disabled="disabled"
      data-testid="presenter-add-photo"
      @click="input?.click()"
    >
      <ImagePlus class="size-4" aria-hidden="true" />
      {{ t('create.presenter.addPhoto') }}
    </Button>
    <input
      ref="input"
      type="file"
      accept="image/jpeg,image/png,image/webp"
      hidden
      :disabled="disabled"
      data-testid="portrait-input"
      @change="picked"
    />
  </div>
</template>
