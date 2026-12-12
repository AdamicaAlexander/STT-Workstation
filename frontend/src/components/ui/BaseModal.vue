<script setup lang="ts">
import { onBeforeUnmount, watch } from 'vue'
import { X } from 'lucide-vue-next'
import BaseButton from './BaseButton.vue'

const props = withDefaults(
  defineProps<{
    open: boolean
    title: string
    subtitle?: string
    width?: string
    closeOnBackdrop?: boolean
  }>(),
  {
    subtitle: '',
    width: '460px',
    closeOnBackdrop: true,
  },
)

const emit = defineEmits<{
  close: []
}>()

function onKeyDown(event: KeyboardEvent) {
  if (event.key === 'Escape') {
    emit('close')
  }
}

watch(
  () => props.open,
  (isOpen) => {
    if (isOpen) {
      window.addEventListener('keydown', onKeyDown)
    } else {
      window.removeEventListener('keydown', onKeyDown)
    }
  },
  { immediate: true },
)

onBeforeUnmount(() => {
  window.removeEventListener('keydown', onKeyDown)
})

function onBackdropClick() {
  if (props.closeOnBackdrop) {
    emit('close')
  }
}
</script>

<template>
  <Teleport to="body">
    <div
      v-if="props.open"
      class="modal-backdrop"
      role="dialog"
      aria-modal="true"
      :aria-label="props.title"
      @click.self="onBackdropClick"
    >
      <div class="modal-card" :style="{ width: props.width }">
        <div class="modal-header">
          <div class="modal-heading-group">
            <h2 class="modal-title">{{ props.title }}</h2>
            <p v-if="props.subtitle" class="modal-subtitle">{{ props.subtitle }}</p>
          </div>
          <BaseButton variant="ghost" size="sm" icon-only aria-label="Close dialog" @click="emit('close')">
            <X :size="15" :stroke-width="1.75" />
          </BaseButton>
        </div>

        <div class="modal-body">
          <slot />
        </div>

        <div v-if="$slots.footer" class="modal-footer">
          <slot name="footer" />
        </div>
      </div>
    </div>
  </Teleport>
</template>

<style scoped>
.modal-backdrop {
  position: fixed;
  inset: 0;
  z-index: 500;
  display: flex;
  align-items: center;
  justify-content: center;
  background: rgba(0, 0, 0, 0.78);
  padding: 20px;
}

.modal-card {
  max-width: 92vw;
  background: var(--bg-surface);
  border: 1px solid var(--border-control);
  border-radius: var(--radius);
  box-shadow: 0 24px 64px rgba(0, 0, 0, 0.85);
  overflow: hidden;
}

.modal-header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  padding: 16px 18px 12px;
  border-bottom: 1px solid var(--border-subtle);
}

.modal-heading-group {
  min-width: 0;
}

.modal-title {
  margin: 0;
  font-size: 14px;
  font-weight: 600;
  color: var(--text-primary);
  line-height: 1.35;
}

.modal-subtitle {
  margin: 4px 0 0;
  font-size: 12.5px;
  color: var(--text-secondary);
  line-height: 1.45;
}

.modal-body {
  padding: 16px 18px;
}

.modal-footer {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 8px;
  padding: 12px 18px;
  border-top: 1px solid var(--border-subtle);
  background: var(--bg-rail);
}
</style>
