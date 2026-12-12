<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, shallowRef, useTemplateRef } from 'vue'
import { storeToRefs } from 'pinia'
import {
  Check,
  ChevronsUpDown,
  FolderOpen,
  HardDrive,
  PanelLeftClose,
  PanelLeftOpen,
  Plus,
  Trash2,
  User,
} from 'lucide-vue-next'
import { useWorkstationStore } from '../stores/workstation'
import type { GoogleAccount, SessionItem } from '../types/api'
import { SUPPORTED_AUDIO_ACCEPT } from '../utils/constants'
import { formatBytes } from '../utils/formatters'
import BaseButton from './ui/BaseButton.vue'
import StatusDot from './ui/StatusDot.vue'

const store = useWorkstationStore()
const {
  accounts,
  activeAccount,
  isAnyTaskRunning,
  selectedSessionId,
  sessions,
  sidebarCollapsed,
} = storeToRefs(store)

const fileInputRef = useTemplateRef<HTMLInputElement>('fileInput')
const accountTriggerRef = useTemplateRef<HTMLButtonElement>('accountTrigger')
const isAccountMenuOpen = shallowRef(false)
const popoverStyle = shallowRef<{ left: string; bottom: string }>({ left: '12px', bottom: '56px' })

const canClearAll = computed(() => sessions.value.length > 0 && !isAnyTaskRunning.value)

function triggerOpenFile() {
  fileInputRef.value?.click()
}

function onFileChange(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  if (file) {
    store.openLocalFile(file)
  }
  input.value = ''
}

function sessionDotTone(item: SessionItem): 'neutral' | 'blue' | 'green' | 'yellow' | 'red' {
  if (item.kind === 'local') {
    return 'blue'
  }
  switch (item.job.status) {
    case 'COMPLETED':
      return 'green'
    case 'FAILED':
      return 'red'
    case 'UPLOADED':
      return 'yellow'
    case 'UPLOADING':
    case 'PROCESSING_COLAB':
    case 'SYNCING_RESULTS':
      return 'blue'
    default:
      return 'neutral'
  }
}

function isSessionActiveTask(item: SessionItem): boolean {
  if (item.kind === 'local') return true
  return (
    item.job.status === 'UPLOADING' ||
    item.job.status === 'PROCESSING_COLAB' ||
    item.job.status === 'SYNCING_RESULTS'
  )
}

function sessionMetaLabel(item: SessionItem): string {
  if (item.kind === 'local') {
    return `Opening ${Math.round(item.uploadProgressPct)}%`
  }
  switch (item.job.status) {
    case 'LOCAL_ONLY':
      return 'Local'
    case 'UPLOADING':
      return `Uploading ${Math.round(item.job.progress_pct || 0)}%`
    case 'UPLOADED':
      return 'Uploaded'
    case 'PROCESSING_COLAB':
    case 'SYNCING_RESULTS':
      return `Transcribing ${Math.round(item.job.progress_pct || 0)}%`
    case 'COMPLETED':
      return 'Done'
    case 'FAILED':
      return 'Failed'
    default:
      return 'Local'
  }
}

const activeAccountDotTone = computed<'neutral' | 'green' | 'yellow'>(() => {
  if (!activeAccount.value) return 'neutral'
  return activeAccount.value.drive_configured ? 'green' : 'yellow'
})

function accountQuotaText(acct: GoogleAccount): string {
  if (!acct.drive_configured) return 'Google Drive not configured'
  if (!acct.quota_total_bytes || acct.quota_total_bytes <= 0) return 'Google Drive connected'
  const freeBytes = Math.max(0, acct.quota_total_bytes - acct.quota_used_bytes)
  return `${formatBytes(freeBytes)} free of ${formatBytes(acct.quota_total_bytes)}`
}

function accountColabText(acct: GoogleAccount): string {
  const tier = acct.colab_tier?.trim()
  const cu = typeof acct.colab_compute_units === 'number' ? acct.colab_compute_units : null
  if (!tier && cu === null) return ''
  const tierLabel = `Colab ${tier || 'Free'}`
  if (cu !== null && (cu > 0 || (tier && tier !== 'Free'))) {
    return `${tierLabel} · ${cu.toFixed(1)} CU`
  }
  return tierLabel
}

function onConfigureDriveProject(accountId: string) {
  closeAccountMenu()
  store.openAccountModal({ accountId })
}

async function toggleAccountMenu() {
  isAccountMenuOpen.value = !isAccountMenuOpen.value
  if (isAccountMenuOpen.value) {
    await nextTick()
    const rect = accountTriggerRef.value?.getBoundingClientRect()
    if (rect) {
      popoverStyle.value = {
        left: `${Math.max(8, rect.left)}px`,
        bottom: `${window.innerHeight - rect.top + 8}px`,
      }
    }
    window.addEventListener('pointerdown', onOutsidePointerDown)
  } else {
    window.removeEventListener('pointerdown', onOutsidePointerDown)
  }
}

function closeAccountMenu() {
  isAccountMenuOpen.value = false
  window.removeEventListener('pointerdown', onOutsidePointerDown)
}

function onOutsidePointerDown(event: PointerEvent) {
  const target = event.target as HTMLElement | null
  if (!target) return
  if (accountTriggerRef.value?.contains(target)) return
  if (target.closest('.account-popover')) return
  closeAccountMenu()
}

function onSelectAccount(accountId: string) {
  closeAccountMenu()
  void store.activateAccount(accountId)
}

function onOpenAddAccount() {
  closeAccountMenu()
  store.openAccountModal()
}

onBeforeUnmount(() => {
  window.removeEventListener('pointerdown', onOutsidePointerDown)
})
</script>

<template>
  <aside class="sidebar" :class="{ 'sidebar--collapsed': sidebarCollapsed }">
    <input
      ref="fileInput"
      type="file"
      class="sr-only-input"
      :accept="SUPPORTED_AUDIO_ACCEPT"
      @change="onFileChange"
    />

    <template v-if="!sidebarCollapsed">
      <!-- Expanded Header -->
      <div class="sidebar-header">
        <span class="sidebar-title">Sessions</span>
        <div class="sidebar-header-actions">
          <button
            type="button"
            class="clear-all-btn"
            :disabled="!canClearAll"
            title="Clear all sessions"
            aria-label="Clear all sessions"
            @click="store.requestClearAllSessions()"
          >
            <Trash2 :size="15" :stroke-width="1.75" />
          </button>
          <BaseButton
            variant="ghost"
            size="sm"
            icon-only
            title="Collapse sidebar"
            aria-label="Collapse sidebar"
            @click="store.toggleSidebar()"
          >
            <PanelLeftClose :size="15" :stroke-width="1.75" />
          </BaseButton>
        </div>
      </div>

      <!-- Open File CTA -->
      <div class="sidebar-open-wrap">
        <BaseButton
          :variant="sessions.length === 0 ? 'primary' : 'blue-soft'"
          size="md"
          class="open-file-btn"
          :disabled="isAnyTaskRunning"
          title="Open an audio file (.wav, .mp3, .flac, .m4a, .ogg, .aac, .opus, .webm)"
          @click="triggerOpenFile"
        >
          <FolderOpen :size="15" :stroke-width="1.75" />
          <span>Open file</span>
        </BaseButton>
      </div>

      <!-- Unified Session List -->
      <div class="sidebar-list" role="listbox" aria-label="Audio sessions">
        <div v-if="sessions.length === 0" class="sidebar-empty">
          No audio files open yet.
        </div>

        <div
          v-for="item in sessions"
          :key="item.id"
          class="session-row"
          :class="{ 'session-row--selected': item.id === selectedSessionId }"
          role="option"
          :aria-selected="item.id === selectedSessionId"
          tabindex="0"
          @click="store.selectSession(item.id)"
          @keydown.enter.prevent="store.selectSession(item.id)"
        >
          <StatusDot
            :tone="sessionDotTone(item)"
            :pulse="isSessionActiveTask(item)"
            size="sm"
            class="session-row-dot"
          />

          <div class="session-row-body">
            <div class="session-row-name" :title="item.filename">{{ item.filename }}</div>
            <div class="session-row-meta">{{ sessionMetaLabel(item) }}</div>
          </div>

          <button
            type="button"
            class="session-row-delete"
            :title="item.kind === 'local' ? 'Remove file' : 'Delete session'"
            :aria-label="item.kind === 'local' ? `Remove ${item.filename}` : `Delete ${item.filename}`"
            @click.stop="store.requestDeleteSession(item)"
          >
            <Trash2 :size="13" :stroke-width="1.75" />
          </button>
        </div>
      </div>

      <!-- Account Footer -->
      <div class="sidebar-footer">
        <button
          ref="accountTrigger"
          type="button"
          class="account-trigger"
          :aria-expanded="isAccountMenuOpen"
          title="Switch or manage Google accounts"
          @click="toggleAccountMenu"
        >
          <StatusDot :tone="activeAccountDotTone" size="sm" />
          <span class="account-trigger-email">
            {{ activeAccount ? activeAccount.email : 'Connect Google account' }}
          </span>
          <ChevronsUpDown :size="14" :stroke-width="1.75" class="account-trigger-chevron" />
        </button>
      </div>
    </template>

    <!-- Collapsed 44px Strip -->
    <template v-else>
      <div class="collapsed-stack">
        <BaseButton
          variant="ghost"
          size="md"
          icon-only
          title="Expand sessions sidebar"
          aria-label="Expand sessions sidebar"
          @click="store.toggleSidebar()"
        >
          <PanelLeftOpen :size="16" :stroke-width="1.75" />
        </BaseButton>

        <BaseButton
          variant="ghost"
          size="md"
          icon-only
          title="Open audio file"
          aria-label="Open audio file"
          @click="triggerOpenFile"
        >
          <FolderOpen :size="16" :stroke-width="1.75" />
        </BaseButton>
      </div>

      <div class="collapsed-footer">
        <button
          ref="accountTrigger"
          type="button"
          class="collapsed-account-btn"
          :title="activeAccount ? activeAccount.email : 'Connect Google account'"
          aria-label="Google accounts"
          @click="toggleAccountMenu"
        >
          <User :size="15" :stroke-width="1.75" />
          <StatusDot
            :tone="activeAccountDotTone"
            size="sm"
            class="collapsed-account-dot"
          />
        </button>
      </div>
    </template>

    <!-- Account Switcher Popover (Teleported to avoid overflow clipping) -->
    <Teleport to="body">
      <div
        v-if="isAccountMenuOpen"
        class="account-popover"
        :style="popoverStyle"
        role="menu"
        aria-label="Google accounts"
      >
        <div class="popover-header">Google accounts</div>

        <div v-if="accounts.length === 0" class="popover-empty">
          No Google account connected yet.
        </div>

        <div v-else class="popover-list">
          <div
            v-for="acct in accounts"
            :key="acct.id"
            class="popover-account-row"
            :class="{ 'popover-account-row--active': acct.is_active }"
            role="menuitem"
            tabindex="0"
            @click="onSelectAccount(acct.id)"
            @keydown.enter.prevent="onSelectAccount(acct.id)"
          >
            <div class="popover-account-info">
              <div class="popover-account-top">
                <Check
                  v-if="acct.is_active"
                  :size="13"
                  :stroke-width="2"
                  class="popover-check-icon"
                />
                <span class="popover-account-email" :title="acct.email">{{ acct.email }}</span>
              </div>
              <div class="popover-account-sub">
                {{ accountQuotaText(acct) }}
              </div>
              <div v-if="accountColabText(acct)" class="popover-account-sub popover-account-colab">
                {{ accountColabText(acct) }}
              </div>
              <button
                type="button"
                class="popover-drive-chip"
                :class="
                  acct.drive_configured
                    ? 'popover-drive-chip--linked'
                    : 'popover-drive-chip--pending'
                "
                :title="
                  acct.drive_configured
                    ? `Google Cloud Project: ${acct.gcp_project_id} (click to change)`
                    : 'Set Google Cloud Project ID for Google Drive uploads'
                "
                @click.stop="onConfigureDriveProject(acct.id)"
              >
                <HardDrive :size="11" :stroke-width="1.75" />
                <span>{{ acct.gcp_project_id || 'Set Drive project' }}</span>
              </button>
            </div>
            <button
              type="button"
              class="popover-remove-btn"
              title="Remove account"
              :aria-label="`Remove ${acct.email}`"
              @click.stop="
                () => {
                  closeAccountMenu()
                  store.requestDeleteAccount(acct)
                }
              "
            >
              <Trash2 :size="13" :stroke-width="1.75" />
            </button>
          </div>
        </div>

        <div class="popover-footer">
          <BaseButton variant="blue-soft" size="sm" class="add-account-btn" @click="onOpenAddAccount">
            <Plus :size="14" :stroke-width="1.75" />
            <span>Add Google account</span>
          </BaseButton>
        </div>
      </div>
    </Teleport>
  </aside>
</template>

<style scoped>
.sr-only-input {
  display: none;
}

.sidebar {
  width: 248px;
  flex-shrink: 0;
  height: 100%;
  display: flex;
  flex-direction: column;
  background: var(--bg-rail);
  border-right: 1px solid var(--border-subtle);
  transition: width 150ms ease;
  user-select: none;
}

.sidebar--collapsed {
  width: 44px;
  align-items: center;
  justify-content: space-between;
  padding: 10px 0;
}

.sidebar-header {
  height: 48px;
  padding: 0 10px 0 14px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  border-bottom: 1px solid var(--border-subtle);
  flex-shrink: 0;
}

.sidebar-title {
  font-size: 13px;
  font-weight: 600;
  color: var(--text-primary);
  letter-spacing: -0.01em;
}

.sidebar-header-actions {
  display: inline-flex;
  align-items: center;
  gap: 2px;
}

.clear-all-btn {
  width: var(--ctrl-height-sm);
  height: var(--ctrl-height-sm);
  border-radius: var(--radius);
  border: 1px solid transparent;
  background: transparent;
  color: var(--text-secondary);
  display: inline-flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
  transition: background-color 150ms ease, color 150ms ease, opacity 150ms ease;
}

.clear-all-btn:hover:not(:disabled) {
  background: var(--accent-red-bg);
  color: var(--accent-red);
}

.clear-all-btn:disabled {
  opacity: 0.42;
  cursor: not-allowed;
}

.sidebar-open-wrap {
  padding: 10px;
  border-bottom: 1px solid var(--border-subtle);
  flex-shrink: 0;
}

.open-file-btn {
  width: 100%;
}

.open-icon-accent {
  color: var(--accent-blue);
}

.sidebar-list {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  padding: 8px;
  display: flex;
  flex-direction: column;
  gap: 3px;
}

.sidebar-empty {
  padding: 20px 10px;
  text-align: center;
  font-size: 12px;
  color: var(--text-muted);
}

.session-row {
  position: relative;
  display: flex;
  align-items: center;
  gap: 9px;
  padding: 8px 8px 8px 10px;
  border-radius: var(--radius);
  border: 1px solid transparent;
  cursor: pointer;
  transition: background-color 150ms ease, border-color 150ms ease;
}

.session-row:hover {
  background: var(--bg-control);
}

.session-row--selected {
  background: var(--bg-row-selected);
  border-color: var(--accent-blue-border);
}

.session-row-dot {
  margin-top: 1px;
}

.session-row-body {
  flex: 1;
  min-width: 0;
}

.session-row-name {
  font-size: 12.5px;
  font-weight: 500;
  color: var(--text-primary);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.session-row-meta {
  margin-top: 2px;
  font-size: 11px;
  color: var(--text-secondary);
}

.session-row-delete {
  width: 24px;
  height: 24px;
  border-radius: var(--radius);
  border: 1px solid transparent;
  background: transparent;
  color: var(--text-muted);
  display: inline-flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
  opacity: 0;
  flex-shrink: 0;
  transition: opacity 150ms ease, color 150ms ease, background-color 150ms ease;
}

.session-row:hover .session-row-delete,
.session-row:focus-within .session-row-delete {
  opacity: 1;
}

.session-row-delete:hover {
  background: var(--accent-red-bg);
  color: var(--accent-red);
}

.sidebar-footer {
  padding: 8px 10px;
  border-top: 1px solid var(--border-subtle);
  flex-shrink: 0;
}

.account-trigger {
  width: 100%;
  height: 34px;
  padding: 0 9px;
  border-radius: var(--radius);
  border: 1px solid var(--border-control);
  background: var(--bg-control);
  color: var(--text-primary);
  display: flex;
  align-items: center;
  gap: 8px;
  cursor: pointer;
  transition: background-color 150ms ease, border-color 150ms ease;
}

.account-trigger:hover {
  background: var(--bg-control-hover);
  border-color: var(--border-strong);
}

.account-trigger-email {
  flex: 1;
  min-width: 0;
  text-align: left;
  font-size: 12px;
  font-weight: 500;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.account-trigger-chevron {
  color: var(--text-secondary);
  flex-shrink: 0;
}

.collapsed-stack {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 6px;
}

.collapsed-footer {
  display: flex;
  flex-direction: column;
  align-items: center;
}

.collapsed-account-btn {
  position: relative;
  width: 32px;
  height: 32px;
  border-radius: var(--radius);
  border: 1px solid var(--border-control);
  background: var(--bg-control);
  color: var(--text-secondary);
  display: inline-flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
  transition: background-color 150ms ease, color 150ms ease;
}

.collapsed-account-btn:hover {
  background: var(--bg-control-hover);
  color: var(--text-primary);
}

.collapsed-account-dot {
  position: absolute;
  right: 4px;
  bottom: 4px;
}
</style>

<style>
.account-popover {
  position: fixed;
  z-index: 400;
  width: 280px;
  background: var(--bg-surface);
  border: 1px solid var(--border-control);
  border-radius: var(--radius);
  box-shadow: 0 18px 48px rgba(0, 0, 0, 0.85);
  overflow: hidden;
}

.popover-header {
  padding: 10px 12px 8px;
  font-size: 11.5px;
  font-weight: 600;
  color: var(--text-secondary);
  border-bottom: 1px solid var(--border-subtle);
}

.popover-empty {
  padding: 14px 12px;
  font-size: 12px;
  color: var(--text-muted);
}

.popover-list {
  max-height: 220px;
  overflow-y: auto;
  padding: 6px;
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.popover-account-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 7px 8px;
  border-radius: var(--radius);
  border: 1px solid transparent;
  cursor: pointer;
  transition: background-color 150ms ease, border-color 150ms ease;
}

.popover-account-row:hover {
  background: var(--bg-control);
}

.popover-account-row--active {
  background: var(--bg-control);
  border-color: var(--border-control);
}

.popover-account-info {
  flex: 1;
  min-width: 0;
}

.popover-account-top {
  display: flex;
  align-items: center;
  gap: 6px;
}

.popover-check-icon {
  color: var(--accent-green);
  flex-shrink: 0;
}

.popover-account-email {
  font-size: 12px;
  font-weight: 500;
  color: var(--text-primary);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.popover-account-sub {
  margin-top: 2px;
  font-size: 11px;
  color: var(--text-muted);
}

.popover-account-colab {
  color: var(--text-secondary);
  font-variant-numeric: tabular-nums;
}

.popover-drive-chip {
  margin-top: 5px;
  display: inline-flex;
  align-items: center;
  gap: 5px;
  max-width: 100%;
  padding: 2px 7px;
  border-radius: 4px;
  font-size: 10.5px;
  font-weight: 500;
  cursor: pointer;
  transition: background-color 150ms ease, border-color 150ms ease;
}

.popover-drive-chip span {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.popover-drive-chip--linked {
  border: 1px solid var(--accent-green-border);
  background: var(--accent-green-bg);
  color: var(--accent-green);
  font-family: "JetBrains Mono", ui-monospace, monospace;
}

.popover-drive-chip--linked:hover {
  background: rgba(102, 204, 102, 0.22);
}

.popover-drive-chip--pending {
  border: 1px solid var(--accent-yellow-border);
  background: var(--accent-yellow-bg);
  color: var(--accent-yellow);
}

.popover-drive-chip--pending:hover {
  background: rgba(204, 204, 102, 0.24);
}

.popover-remove-btn {
  width: 24px;
  height: 24px;
  border-radius: var(--radius);
  border: 1px solid transparent;
  background: transparent;
  color: var(--text-muted);
  display: inline-flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
  flex-shrink: 0;
  transition: background-color 150ms ease, color 150ms ease;
}

.popover-remove-btn:hover {
  background: var(--accent-red-bg);
  color: var(--accent-red);
}

.popover-footer {
  padding: 8px;
  border-top: 1px solid var(--border-subtle);
  background: var(--bg-rail);
}

.add-account-btn {
  width: 100%;
}
</style>
