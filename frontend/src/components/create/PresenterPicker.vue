<script setup lang="ts">
import { onBeforeUnmount, ref, watch } from 'vue'
import PresenterPhotoControl from './PresenterPhotoControl.vue'

defineProps<{ disabled?: boolean }>()
const model = defineModel<File | null>({ required: true })
const emit = defineEmits<{ error: [message: string] }>()
const url = ref<string | null>(null)

function revoke() {
  if (url.value) URL.revokeObjectURL(url.value)
}

watch(
  model,
  (file) => {
    revoke()
    url.value = file ? URL.createObjectURL(file) : null
  },
  { immediate: true },
)
onBeforeUnmount(revoke)

</script>

<template>
  <PresenterPhotoControl :url="url" :disabled="disabled" @change="model = $event" @error="emit('error', $event)" />
</template>
