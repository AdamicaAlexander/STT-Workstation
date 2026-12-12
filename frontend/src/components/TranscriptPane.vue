<script setup lang="ts">
import { computed, shallowRef, watch } from 'vue'
import { storeToRefs } from 'pinia'
import { Check, Download, FileAudio } from 'lucide-vue-next'
import { useWorkstationStore } from '../stores/workstation'
import { EXPORT_FORMATS } from '../utils/constants'
import BaseButton from './ui/BaseButton.vue'
import BaseSelect from './ui/BaseSelect.vue'
import SegmentRow from './SegmentRow.vue'

const store = useWorkstationStore()
const {
  exportFormat,
  isLoadingTranscript,
  isSelectedTranscribing,
  saveNoticeVisible,
  segments,
  selectedSession,
  transcriptStats,
} = storeToRefs(store)

const editingSegmentId = shallowRef<string | null>(null)
const isSavingSegment = shallowRef(false)

const detectedLanguageLabel = computed(() => {
  const sel = selectedSession.value
  if (
    !sel ||
    sel.kind !== 'remote' ||
    sel.job.status !== 'COMPLETED' ||
    segments.value.length === 0 ||
    !sel.job.detected_language
  ) {
    return null
  }
  const code = sel.job.detected_language.toUpperCase()
  const prob = sel.job.detected_language_prob
    ? ` (${Math.round(sel.job.detected_language_prob * 100)}%)`
    : ''
  return `${code}${prob}`
})

const emptyStateContent = computed<{ title: string; body: string }>(() => {
  const sel = selectedSession.value
  if (!sel) {
    return {
      title: 'No transcript yet',
      body: 'Open an audio file from the sidebar, upload it to Google Drive, then click Transcribe.',
    }
  }
  if (sel.kind === 'local') {
    return {
      title: 'Opening audio',
      body: 'Reading audio metadata and generating waveform peaks.',
    }
  }

  if (sel.job.status === 'LOCAL_ONLY') {
    return {
      title: 'Ready to upload',
      body: `${sel.filename} is open locally. Click Upload above to send it to Google Drive.`,
    }
  }

  if (sel.job.status === 'UPLOADING') {
    return {
      title: 'Uploading to Google Drive',
      body: sel.job.current_stage || 'Streaming audio file to Google Drive.',
    }
  }

  if (isSelectedTranscribing.value) {
    return {
      title: 'Transcribing audio',
      body: sel.job.current_stage || 'Running faster-whisper on Google Colab.',
    }
  }

  if (sel.job.status === 'FAILED') {
    return {
      title: sel.job.drive_audio_file_id ? 'Transcription failed' : 'Upload failed',
      body: sel.job.error_message || 'Check the message above and try again.',
    }
  }

  if (sel.job.status === 'UPLOADED') {
    return {
      title: 'Ready to transcribe',
      body: `${sel.filename} is uploaded to Google Drive. Choose a runtime, model, and language above, then click Transcribe.`,
    }
  }

  return {
    title: 'No speech detected',
    body: 'This transcription returned zero speech segments.',
  }
})

function onStartEdit(segmentId: string) {
  store.requestPauseAudio()
  editingSegmentId.value = segmentId
}

function onCancelEdit() {
  editingSegmentId.value = null
}

async function onSaveEdit(segmentId: string, nextText: string) {
  isSavingSegment.value = true
  try {
    const ok = await store.saveSegmentEdit(segmentId, nextText)
    if (ok) {
      editingSegmentId.value = null
    }
  } finally {
    isSavingSegment.value = false
  }
}

watch(
  () => selectedSession.value?.id ?? null,
  () => {
    editingSegmentId.value = null
  },
)
</script>

<template>
  <main class="transcript-area">
    <!-- Compact Stats + Export Toolbar -->
    <div class="transcript-toolbar">
      <div class="stats-group tabular-nums">
        <span class="stat-item">
          <span class="stat-label">Segments</span>
          <span class="stat-val">{{ transcriptStats.segCount.toLocaleString() }}</span>
        </span>
        <span class="stat-dot" aria-hidden="true" />
        <span class="stat-item">
          <span class="stat-label">Words</span>
          <span class="stat-val">{{ transcriptStats.wordCount.toLocaleString() }}</span>
        </span>
        <span class="stat-dot" aria-hidden="true" />
        <span
          class="stat-item"
          :title="`Characters including spaces, excluding line breaks (${transcriptStats.charCountNoSpaces.toLocaleString()} without spaces)`"
        >
          <span class="stat-label">Characters</span>
          <span class="stat-val">{{ transcriptStats.charCount.toLocaleString() }}</span>
        </span>
        <template v-if="detectedLanguageLabel">
          <span class="stat-dot" aria-hidden="true" />
          <span class="stat-item">
            <span class="stat-label">Language</span>
            <span class="stat-val">{{ detectedLanguageLabel }}</span>
          </span>
        </template>

        <span v-if="saveNoticeVisible" class="saved-badge">
          <Check :size="12" :stroke-width="2.2" />
          <span>Saved</span>
        </span>
      </div>

      <div class="export-group">
        <BaseSelect
          v-model="exportFormat"
          :options="EXPORT_FORMATS"
          :disabled="segments.length === 0"
          aria-label="Export format"
          width-class="export-select"
        />
        <BaseButton
          variant="attention"
          size="md"
          :disabled="segments.length === 0"
          title="Download transcript"
          @click="store.exportSelectedTranscript()"
        >
          <Download :size="14" :stroke-width="1.75" />
          <span>Export</span>
        </BaseButton>
      </div>
    </div>

    <!-- Scrollable Transcript Body -->
    <div class="transcript-scroll">
      <div v-if="isLoadingTranscript" class="skeleton-list" aria-label="Loading transcript">
        <div v-for="n in 5" :key="n" class="skeleton-row">
          <div class="skeleton-time" />
          <div class="skeleton-line" />
        </div>
      </div>

      <div v-else-if="segments.length === 0" class="empty-state">
        <div class="empty-icon-box">
          <FileAudio :size="20" :stroke-width="1.5" />
        </div>
        <h3 class="empty-title">{{ emptyStateContent.title }}</h3>
        <p class="empty-body">{{ emptyStateContent.body }}</p>
      </div>

      <div v-else class="segments-list">
        <SegmentRow
          v-for="seg in segments"
          :key="seg.id"
          :segment="seg"
          :is-editing="editingSegmentId === seg.id"
          :is-saving="isSavingSegment && editingSegmentId === seg.id"
          @start-edit="onStartEdit"
          @cancel-edit="onCancelEdit"
          @save-edit="onSaveEdit"
        />
      </div>
    </div>
  </main>
</template>

<style scoped>
.transcript-area {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
  background: var(--bg-canvas);
}

.transcript-toolbar {
  height: 44px;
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

.stats-group {
  display: inline-flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
}

.stat-item {
  display: inline-flex;
  align-items: baseline;
  gap: 5px;
  font-size: 12px;
}

.stat-label {
  color: var(--text-muted);
}

.stat-val {
  font-family: "JetBrains Mono", ui-monospace, monospace;
  font-size: 12px;
  color: var(--text-secondary);
}

.stat-dot {
  width: 3px;
  height: 3px;
  border-radius: 9999px;
  background: rgba(255, 255, 255, 0.2);
}

.saved-badge {
  margin-left: 6px;
  height: 22px;
  padding: 0 8px;
  border-radius: var(--radius);
  background: var(--accent-green-bg);
  border: 1px solid var(--accent-green-border);
  color: var(--accent-green);
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 11.5px;
  font-weight: 500;
}

.export-group {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  flex-shrink: 0;
}

:deep(.export-select) {
  width: 122px;
}

.transcript-scroll {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  padding: 12px 14px 28px;
}

.segments-list {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.empty-state {
  height: 100%;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  text-align: center;
  padding: 24px;
}

.empty-icon-box {
  width: 40px;
  height: 40px;
  border-radius: var(--radius);
  border: 1px solid var(--accent-blue-border);
  background: var(--accent-blue-bg);
  color: var(--accent-blue);
  display: flex;
  align-items: center;
  justify-content: center;
  margin-bottom: 12px;
}

.empty-title {
  margin: 0;
  font-size: 14px;
  font-weight: 600;
  color: var(--text-primary);
}

.empty-body {
  margin: 6px 0 0;
  max-width: 460px;
  font-size: 12.5px;
  line-height: 1.5;
  color: var(--text-secondary);
}

.skeleton-list {
  display: flex;
  flex-direction: column;
  gap: 12px;
  padding: 8px 14px;
}

.skeleton-row {
  display: grid;
  grid-template-columns: 128px minmax(0, 1fr);
  gap: 16px;
  align-items: center;
}

.skeleton-time,
.skeleton-line {
  height: 14px;
  border-radius: var(--radius);
  background: var(--bg-surface);
}

.skeleton-time {
  width: 96px;
}

.skeleton-line {
  width: 72%;
}
</style>
