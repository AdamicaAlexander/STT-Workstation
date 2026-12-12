<script setup lang="ts">
import { nextTick, shallowRef, useTemplateRef, watch } from 'vue'
import { Check, Pencil, X } from 'lucide-vue-next'
import type { TranscriptSegment } from '../types/api'
import { formatSegmentTime } from '../utils/formatters'
import BaseButton from './ui/BaseButton.vue'

const props = defineProps<{
  segment: TranscriptSegment
  isEditing: boolean
  isSaving: boolean
}>()

const emit = defineEmits<{
  startEdit: [segmentId: string]
  cancelEdit: []
  saveEdit: [segmentId: string, text: string]
}>()

const draftText = shallowRef(props.segment.display_text)
const textareaRef = useTemplateRef<HTMLTextAreaElement>('textarea')

function autoSizeTextarea() {
  const el = textareaRef.value
  if (!el) return
  el.style.height = 'auto'
  el.style.height = `${Math.max(64, el.scrollHeight)}px`
}

watch(
  () => props.isEditing,
  async (editing) => {
    if (editing) {
      draftText.value = props.segment.display_text
      await nextTick()
      autoSizeTextarea()
      textareaRef.value?.focus()
      const len = draftText.value.length
      textareaRef.value?.setSelectionRange(len, len)
    }
  },
)

function onInput(event: Event) {
  draftText.value = (event.target as HTMLTextAreaElement).value
  autoSizeTextarea()
}

function onKeyDown(event: KeyboardEvent) {
  if (event.key === 'Escape') {
    event.preventDefault()
    emit('cancelEdit')
  } else if ((event.ctrlKey || event.metaKey) && event.key === 'Enter') {
    event.preventDefault()
    submitSave()
  }
}

function submitSave() {
  if (props.isSaving) return
  emit('saveEdit', props.segment.id, draftText.value)
}
</script>

<template>
  <div class="segment-row" :class="{ 'segment-row--editing': props.isEditing }">
    <div class="segment-gutter tabular-nums">
      <div class="segment-time">
        {{ formatSegmentTime(props.segment.start_ms) }} - {{ formatSegmentTime(props.segment.end_ms) }}
      </div>
      <span v-if="props.segment.is_user_edited" class="edited-tag">Edited</span>
    </div>

    <div class="segment-body">
      <template v-if="!props.isEditing">
        <p class="segment-text">{{ props.segment.display_text }}</p>
      </template>

      <template v-else>
        <textarea
          ref="textarea"
          class="segment-textarea"
          :value="draftText"
          :disabled="props.isSaving"
          aria-label="Edit segment text"
          @input="onInput"
          @keydown="onKeyDown"
        />
        <div class="editor-actions">
          <span class="editor-hint">Ctrl+Enter to save, Esc to cancel</span>
          <div class="editor-buttons">
            <BaseButton
              variant="danger"
              size="sm"
              :disabled="props.isSaving"
              @click="emit('cancelEdit')"
            >
              <X :size="13" :stroke-width="1.75" />
              <span>Cancel</span>
            </BaseButton>
            <BaseButton
              variant="green-soft"
              size="sm"
              :disabled="props.isSaving"
              @click="submitSave"
            >
              <Check :size="13" :stroke-width="2" />
              <span>{{ props.isSaving ? 'Saving...' : 'Save' }}</span>
            </BaseButton>
          </div>
        </div>
      </template>
    </div>

    <div class="segment-actions">
      <BaseButton
        v-if="!props.isEditing"
        variant="ghost"
        size="sm"
        icon-only
        class="edit-trigger-btn"
        title="Edit segment"
        aria-label="Edit segment"
        @click="emit('startEdit', props.segment.id)"
      >
        <Pencil :size="14" :stroke-width="1.75" />
      </BaseButton>
    </div>
  </div>
</template>

<style scoped>
.segment-row {
  display: grid;
  grid-template-columns: 128px minmax(0, 1fr) 44px;
  align-items: start;
  gap: 16px;
  padding: 10px 14px;
  border-radius: var(--radius);
  border: 1px solid transparent;
  transition: background-color 150ms ease, border-color 150ms ease;
}

.segment-row:hover {
  background: var(--bg-rail);
}

.segment-row--editing {
  background: var(--bg-surface);
  border-color: var(--border-control);
}

.segment-gutter {
  padding-top: 2px;
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 4px;
}

.segment-time {
  font-family: "JetBrains Mono", ui-monospace, monospace;
  font-size: 11.5px;
  color: var(--text-muted);
  white-space: nowrap;
}

.edited-tag {
  display: inline-flex;
  align-items: center;
  height: 18px;
  padding: 0 6px;
  border-radius: var(--radius);
  background: var(--accent-yellow-bg);
  border: 1px solid var(--accent-yellow-border);
  color: var(--accent-yellow);
  font-size: 10.5px;
  font-weight: 500;
}

.segment-body {
  min-width: 0;
}

.segment-text {
  margin: 0;
  max-width: 78ch;
  font-size: 14px;
  line-height: 1.6;
  color: var(--text-primary);
  user-select: text;
  white-space: pre-wrap;
  word-break: break-word;
}

.segment-textarea {
  width: 100%;
  min-height: 64px;
  padding: 8px 10px;
  border-radius: var(--radius);
  border: 1px solid var(--border-strong);
  background: var(--bg-canvas);
  color: var(--text-primary);
  font-size: 14px;
  line-height: 1.6;
  resize: vertical;
  overflow: hidden;
}

.editor-actions {
  margin-top: 8px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.editor-hint {
  font-size: 11.5px;
  color: var(--text-muted);
}

.editor-buttons {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.segment-actions {
  display: flex;
  justify-content: flex-end;
}

.edit-trigger-btn {
  opacity: 0;
  transition: opacity 150ms ease, background-color 150ms ease, color 150ms ease;
}

.segment-row:hover .edit-trigger-btn,
.segment-row:focus-within .edit-trigger-btn {
  opacity: 1;
}
</style>
