<script setup lang="ts">
import { computed, shallowRef } from 'vue'
import { storeToRefs } from 'pinia'
import { Loader2, Play, Power, RotateCw, Square, Upload } from 'lucide-vue-next'
import { useWorkstationStore } from '../stores/workstation'
import { COLAB_RUNTIMES, LANGUAGES, WHISPER_MODELS } from '../utils/constants'
import { shortRuntimeTag } from '../utils/formatters'
import BaseButton from './ui/BaseButton.vue'
import BaseSelect from './ui/BaseSelect.vue'
import StatusDot from './ui/StatusDot.vue'

const store = useWorkstationStore()
const {
  activeAccount,
  isAnyTaskRunning,
  isSelectedDriveUploading,
  isSelectedTranscribing,
  runtimeStatus,
  selectedLanguage,
  selectedModel,
  selectedRuntime,
  selectedSession,
} = storeToRefs(store)

const isUploadHovered = shallowRef(false)
const isTranscribeHovered = shallowRef(false)

const isRemoteSession = computed(() => selectedSession.value?.kind === 'remote')

const isUploadedOnOtherAccount = computed(() => {
  if (!selectedSession.value || selectedSession.value.kind !== 'remote') return false
  const job = selectedSession.value.job
  return Boolean(
    job.drive_audio_file_id &&
      activeAccount.value &&
      job.account_id &&
      job.account_id !== activeAccount.value.id,
  )
})

const isUploadedForActiveAccount = computed(() => {
  if (!selectedSession.value || selectedSession.value.kind !== 'remote') return false
  const job = selectedSession.value.job
  if (!job.drive_audio_file_id) return false
  if (isUploadedOnOtherAccount.value) return false
  return true
})

const isCompletedRemote = computed(
  () =>
    selectedSession.value?.kind === 'remote' &&
    selectedSession.value.job.status === 'COMPLETED' &&
    isUploadedForActiveAccount.value,
)

const canUpload = computed(() => {
  if (isSelectedDriveUploading.value) return true
  if (!isRemoteSession.value) return false
  if (isUploadedForActiveAccount.value) return false
  return !isAnyTaskRunning.value
})

const uploadVariant = computed<'default' | 'primary' | 'attention'>(() => {
  if (isSelectedDriveUploading.value) return 'primary'
  if (isUploadedOnOtherAccount.value) return 'attention'
  if (canUpload.value) return 'primary'
  return 'attention'
})

const uploadTitle = computed(() => {
  if (isSelectedDriveUploading.value) return 'Cancel Google Drive upload'
  if (!selectedSession.value) return 'Open an audio file first'
  if (selectedSession.value.kind === 'local') return 'Waiting for file to finish loading'
  if (isUploadedForActiveAccount.value) return 'Already uploaded to Google Drive'
  if (isAnyTaskRunning.value) return 'Wait for the current task to finish'
  if (!activeAccount.value) return 'Connect a Google account to upload to Google Drive'
  if (!activeAccount.value.drive_configured) {
    return 'Set your Google Cloud Project ID to upload to Google Drive'
  }
  if (isUploadedOnOtherAccount.value && selectedSession.value.kind === 'remote') {
    const owner = selectedSession.value.job.account_email || 'another Google account'
    return `Uploaded under ${owner}. Click to unlink and upload to ${activeAccount.value.email}.`
  }
  return 'Upload audio file to Google Drive'
})

const canTranscribe = computed(() => {
  if (isSelectedTranscribing.value) return true
  if (!isUploadedForActiveAccount.value) return false
  return !isAnyTaskRunning.value
})

const transcribeVariant = computed<'primary' | 'blue-soft'>(() => {
  if (isSelectedTranscribing.value) return 'primary'
  if (isUploadedForActiveAccount.value && !isCompletedRemote.value && !isAnyTaskRunning.value) {
    return 'primary'
  }
  return 'blue-soft'
})

const transcribeTitle = computed(() => {
  if (isSelectedTranscribing.value) return 'Cancel transcription'
  if (!selectedSession.value) return 'Open an audio file first'
  if (selectedSession.value.kind === 'local') return 'Waiting for file to finish loading'
  if (!isUploadedForActiveAccount.value) return 'Upload the audio file to Google Drive first'
  if (isAnyTaskRunning.value) return 'Wait for the current task to finish'
  return isCompletedRemote.value
    ? 'Re-transcribe using the selected runtime, model, and language'
    : 'Start transcription on Google Colab'
})

const activeRuntimeTag = computed(() => {
  const active = runtimeStatus.value.active_runtime
  if (!active) return null
  return shortRuntimeTag(active.runtime_label)
})

const availableRuntimes = computed(() => {
  const valid = runtimeStatus.value.valid_runtimes
  if (!valid || valid.length === 0) return COLAB_RUNTIMES
  const allowed = new Set(valid)
  const filtered = COLAB_RUNTIMES.filter((opt) => allowed.has(opt.value))
  return filtered.length > 0 ? filtered : COLAB_RUNTIMES
})

function onUploadClick() {
  if (isSelectedDriveUploading.value) {
    void store.cancelSelectedDriveUpload()
    return
  }
  void store.startSelectedDriveUpload()
}

function onTranscribeClick() {
  if (isSelectedTranscribing.value) {
    void store.cancelActiveTranscription()
    return
  }
  void store.startSelectedTranscription()
}

function onRuntimeChange(nextValue: string) {
  void store.handleSelectRuntime(nextValue)
}
</script>

<template>
  <header class="top-bar">
    <!-- Left: Fixed-width Upload & Transcribe (both support hover-to-cancel) -->
    <div class="bar-group">
      <BaseButton
        :variant="uploadVariant"
        :hover-danger="isSelectedDriveUploading"
        :disabled="!canUpload"
        :title="uploadTitle"
        class="action-upload-btn"
        @click="onUploadClick"
        @mouseenter="isUploadHovered = true"
        @mouseleave="isUploadHovered = false"
      >
        <template v-if="isSelectedDriveUploading">
          <Square v-if="isUploadHovered" :size="13" :stroke-width="2" />
          <Loader2 v-else :size="14" :stroke-width="1.75" class="spin-icon" />
          <span>{{ isUploadHovered ? 'Cancel' : 'Uploading...' }}</span>
        </template>
        <template v-else>
          <Upload :size="14" :stroke-width="1.75" />
          <span>Upload</span>
        </template>
      </BaseButton>

      <BaseButton
        :variant="transcribeVariant"
        :hover-danger="isSelectedTranscribing"
        :disabled="!canTranscribe"
        :title="transcribeTitle"
        class="action-transcribe-btn"
        @click="onTranscribeClick"
        @mouseenter="isTranscribeHovered = true"
        @mouseleave="isTranscribeHovered = false"
      >
        <template v-if="isSelectedTranscribing">
          <Square v-if="isTranscribeHovered" :size="13" :stroke-width="2" />
          <Loader2 v-else :size="14" :stroke-width="1.75" class="spin-icon" />
          <span>{{ isTranscribeHovered ? 'Cancel' : 'Transcribing...' }}</span>
        </template>
        <template v-else-if="isCompletedRemote">
          <RotateCw :size="14" :stroke-width="1.75" class="retranscribe-icon" />
          <span>Re-transcribe</span>
        </template>
        <template v-else>
          <Play :size="14" :stroke-width="1.75" />
          <span>Transcribe</span>
        </template>
      </BaseButton>
    </div>

    <!-- Right: Execution Settings (Runtime + pill, Model, Alphabetical Language) -->
    <div class="bar-group bar-group--settings">
      <div class="control-pair">
        <span class="control-label">Runtime</span>
        <BaseSelect
          v-model="selectedRuntime"
          :options="availableRuntimes"
          :disabled="isAnyTaskRunning"
          aria-label="Colab runtime"
          title="Select Colab runtime (starts only when you click Transcribe)"
          width-class="runtime-select"
          @change="onRuntimeChange"
        />

        <div
          v-if="activeRuntimeTag"
          class="runtime-pill runtime-pill--active"
          :title="`Active runtime: ${runtimeStatus.active_runtime?.runtime_label}`"
        >
          <StatusDot tone="green" size="sm" />
          <span>{{ activeRuntimeTag }}</span>
          <button
            type="button"
            class="runtime-disconnect-btn"
            title="Disconnect active Colab runtime"
            aria-label="Disconnect active Colab runtime"
            @click="store.requestDisconnectRuntime()"
          >
            <Power :size="12" :stroke-width="1.75" />
          </button>
        </div>
        <div
          v-else
          class="runtime-pill"
          title="Colab runtime starts when you click Transcribe"
        >
          <StatusDot tone="neutral" size="sm" />
          <span>Idle</span>
        </div>
      </div>

      <div class="bar-divider" aria-hidden="true" />

      <div class="control-pair">
        <span class="control-label">Model</span>
        <BaseSelect
          v-model="selectedModel"
          :options="WHISPER_MODELS"
          :disabled="isAnyTaskRunning"
          aria-label="Whisper model"
          title="Whisper transcription model"
          width-class="model-select"
        />
      </div>

      <div class="control-pair">
        <span class="control-label">Language</span>
        <BaseSelect
          v-model="selectedLanguage"
          :options="LANGUAGES"
          :disabled="isAnyTaskRunning"
          aria-label="Audio language"
          title="Audio language (Auto-detect or choose alphabetically)"
          width-class="lang-select"
        />
      </div>
    </div>
  </header>
</template>

<style scoped>
.top-bar {
  height: 48px;
  padding: 0 14px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  background: var(--bg-rail);
  border-bottom: 1px solid var(--border-subtle);
  flex-shrink: 0;
  user-select: none;
}

.bar-group {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

.bar-group--settings {
  gap: 10px;
}

.action-upload-btn {
  width: 118px;
}

.action-transcribe-btn {
  width: 132px;
}

.retranscribe-icon {
  color: var(--accent-blue);
}

.control-pair {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.control-label {
  font-size: 12px;
  color: var(--text-secondary);
  white-space: nowrap;
}

.bar-divider {
  width: 1px;
  height: 18px;
  background: var(--border-subtle);
}

:deep(.runtime-select) {
  width: 148px;
}

:deep(.model-select) {
  width: 130px;
}

:deep(.lang-select) {
  width: 144px;
}

.runtime-pill {
  height: var(--ctrl-height);
  padding: 0 9px;
  border-radius: var(--radius);
  border: 1px solid var(--border-subtle);
  background: var(--bg-surface);
  color: var(--text-muted);
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 11.5px;
  font-weight: 500;
  white-space: nowrap;
}

.runtime-pill--active {
  border-color: var(--accent-green-border);
  background: var(--accent-green-bg);
  color: var(--text-primary);
  padding-right: 5px;
}

.runtime-disconnect-btn {
  width: 22px;
  height: 22px;
  border-radius: 4px;
  border: none;
  background: transparent;
  color: var(--text-secondary);
  display: inline-flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
  transition: background-color 150ms ease, color 150ms ease;
}

.runtime-disconnect-btn:hover {
  background: var(--accent-red-bg);
  color: var(--accent-red);
}

.spin-icon {
  animation: spin 1s linear infinite;
}

@keyframes spin {
  from {
    transform: rotate(0deg);
  }
  to {
    transform: rotate(360deg);
  }
}
</style>
