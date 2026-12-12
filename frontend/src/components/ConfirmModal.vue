<script setup lang="ts">
import { shallowRef } from 'vue'
import { storeToRefs } from 'pinia'
import { useWorkstationStore } from '../stores/workstation'
import BaseButton from './ui/BaseButton.vue'
import BaseModal from './ui/BaseModal.vue'

const store = useWorkstationStore()
const { confirmDialog } = storeToRefs(store)
const isRunning = shallowRef(false)

function handleClose() {
  if (!isRunning.value) {
    store.closeConfirm()
  }
}

async function handleConfirm() {
  if (!confirmDialog.value || isRunning.value) return
  isRunning.value = true
  try {
    await confirmDialog.value.onConfirm()
  } catch (err) {
    store.globalErrorBanner = err instanceof Error ? err.message : 'Action failed.'
  } finally {
    isRunning.value = false
    store.closeConfirm()
  }
}
</script>

<template>
  <BaseModal
    :open="Boolean(confirmDialog)"
    :title="confirmDialog?.title || 'Confirm action'"
    :close-on-backdrop="!isRunning"
    width="420px"
    @close="handleClose"
  >
    <p class="confirm-message">{{ confirmDialog?.message }}</p>

    <template #footer>
      <BaseButton variant="ghost" size="md" :disabled="isRunning" @click="store.closeConfirm()">
        {{ confirmDialog?.cancelLabel || 'Cancel' }}
      </BaseButton>
      <BaseButton
        :variant="confirmDialog?.tone === 'danger' ? 'danger' : 'primary'"
        size="md"
        :disabled="isRunning"
        @click="handleConfirm"
      >
        {{ isRunning ? 'Working...' : confirmDialog?.confirmLabel || 'Confirm' }}
      </BaseButton>
    </template>
  </BaseModal>
</template>

<style scoped>
.confirm-message {
  margin: 0;
  font-size: 13px;
  line-height: 1.55;
  color: var(--text-secondary);
}
</style>
