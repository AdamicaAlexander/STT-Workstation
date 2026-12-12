<script setup lang="ts">
import { computed, shallowRef, watch } from 'vue'
import { storeToRefs } from 'pinia'
import { Check, ExternalLink, HardDrive, Loader2 } from 'lucide-vue-next'
import { useWorkstationStore } from '../stores/workstation'
import { formatBytes } from '../utils/formatters'
import BaseButton from './ui/BaseButton.vue'
import BaseModal from './ui/BaseModal.vue'
import StatusDot from './ui/StatusDot.vue'

const store = useWorkstationStore()
const {
  accountModalTargetAccount,
  driveProjectBusy,
  driveProjectError,
  driveProjectSuccess,
  isAccountModalOpen,
  isOAuthBusy,
  oauthErrorMessage,
  oauthStatusMessage,
} = storeToRefs(store)

const projectIdInput = shallowRef('')

watch(
  [isAccountModalOpen, accountModalTargetAccount],
  ([open, target]) => {
    if (!open) {
      projectIdInput.value = ''
      return
    }
    projectIdInput.value = target?.gcp_project_id ?? ''
  },
  { immediate: true },
)

const modalTitle = computed(() =>
  accountModalTargetAccount.value ? 'Google Drive setup' : 'Connect Google account',
)

const modalSubtitle = computed(() =>
  accountModalTargetAccount.value
    ? `Link a free Google Cloud project for ${accountModalTargetAccount.value.email} to enable direct uploads and hands-free Colab transcription.`
    : 'Sign in once with Google for both Colab runtimes and Google Drive.',
)

const createProjectUrl = computed(() => {
  const email = accountModalTargetAccount.value?.email
  if (email) {
    return `https://console.cloud.google.com/projectcreate?authuser=${encodeURIComponent(email)}`
  }
  return 'https://console.cloud.google.com/projectcreate'
})

const enableDriveApiUrl = computed(() => {
  const params = new URLSearchParams()
  const email = accountModalTargetAccount.value?.email
  const typed = projectIdInput.value.trim()
  if (email) params.set('authuser', email)
  if (typed) params.set('project', typed)
  const qs = params.toString()
  return qs
    ? `https://console.cloud.google.com/apis/library/drive.googleapis.com?${qs}`
    : 'https://console.cloud.google.com/apis/library/drive.googleapis.com'
})

const verifiedQuotaText = computed(() => {
  const target = accountModalTargetAccount.value
  if (!target || !target.quota_total_bytes) return ''
  const freeBytes = Math.max(0, target.quota_total_bytes - target.quota_used_bytes)
  return `${formatBytes(freeBytes)} free of ${formatBytes(target.quota_total_bytes)}`
})

async function onSaveProjectId() {
  const target = accountModalTargetAccount.value
  if (!target) return
  const ok = await store.saveDriveProjectId(target.id, projectIdInput.value)
  if (ok) {
    window.setTimeout(() => {
      if (store.isAccountModalOpen && store.accountModalTargetAccountId === target.id) {
        store.closeAccountModal()
      }
    }, 900)
  }
}
</script>

<template>
  <BaseModal
    :open="isAccountModalOpen"
    :title="modalTitle"
    :subtitle="modalSubtitle"
    width="500px"
    @close="store.closeAccountModal()"
  >
    <div class="oauth-body">
      <!-- Mode 1: Sign in with Google (adding a new account) -->
      <template v-if="!accountModalTargetAccount">
        <BaseButton
          variant="primary"
          size="lg"
          class="google-signin-btn"
          :disabled="isOAuthBusy"
          @click="store.startGoogleSignInLoopback()"
        >
          <Loader2 v-if="isOAuthBusy" :size="16" :stroke-width="1.75" class="spin-icon" />
          <svg v-else width="16" height="16" viewBox="0 0 48 48" aria-hidden="true">
            <path
              fill="#EA4335"
              d="M24 9.5c3.54 0 6.71 1.22 9.21 3.6l6.85-6.85C35.9 2.38 30.47 0 24 0 14.62 0 6.51 5.38 2.56 13.22l7.98 6.19C12.43 13.72 17.74 9.5 24 9.5z"
            />
            <path
              fill="#4285F4"
              d="M46.98 24.55c0-1.57-.15-3.09-.38-4.55H24v9.02h12.94c-.58 2.96-2.26 5.48-4.78 7.18l7.73 6c4.51-4.18 7.09-10.36 7.09-17.65z"
            />
            <path
              fill="#FBBC05"
              d="M10.53 28.59c-.48-1.45-.76-2.99-.76-4.59s.27-3.14.76-4.59l-7.98-6.19C.92 16.46 0 20.12 0 24c0 3.88.92 7.54 2.56 10.78l7.97-6.19z"
            />
            <path
              fill="#34A853"
              d="M24 48c6.48 0 11.93-2.13 15.89-5.81l-7.73-6c-2.15 1.45-4.92 2.3-8.16 2.3-6.26 0-11.57-4.22-13.47-9.91l-7.98 6.19C6.51 42.62 14.62 48 24 48z"
            />
          </svg>
          <span>Sign in with Google</span>
        </BaseButton>

        <div v-if="oauthStatusMessage" class="status-banner status-banner--info">
          {{ oauthStatusMessage }}
        </div>
        <div v-if="oauthErrorMessage" class="status-banner status-banner--error">
          {{ oauthErrorMessage }}
        </div>

        <p class="signin-note">
          After signing in, you will link one free Google Cloud project for this account (takes about
          30 seconds, no OAuth consent screen required).
        </p>
      </template>

      <!-- Mode 2: Per-Account Google Drive Project ID Setup -->
      <template v-else>
        <div class="account-summary-pill">
          <div class="account-summary-left">
            <StatusDot :tone="accountModalTargetAccount.drive_configured ? 'green' : 'yellow'" size="sm" />
            <span class="account-summary-email">{{ accountModalTargetAccount.email }}</span>
          </div>
          <span
            class="account-summary-badge"
            :class="
              accountModalTargetAccount.drive_configured
                ? 'account-summary-badge--ok'
                : 'account-summary-badge--pending'
            "
          >
            {{ accountModalTargetAccount.drive_configured ? 'Drive linked' : 'Drive setup needed' }}
          </span>
        </div>

        <ol class="setup-steps">
          <li class="setup-step">
            <span class="step-num">1</span>
            <div class="step-body">
              <div class="step-text">
                Create a free Google Cloud project while signed in as
                <strong class="step-email">{{ accountModalTargetAccount.email }}</strong>, then copy
                its <strong>Project ID</strong>.
              </div>
              <a
                :href="createProjectUrl"
                target="_blank"
                rel="noopener noreferrer"
                class="step-link"
              >
                <span>Create Google Cloud project</span>
                <ExternalLink :size="12" :stroke-width="1.75" />
              </a>
            </div>
          </li>

          <li class="setup-step">
            <span class="step-num">2</span>
            <div class="step-body">
              <div class="step-text">Paste the <strong>Project ID</strong> below.</div>
              <input
                v-model="projectIdInput"
                type="text"
                class="project-input"
                placeholder="e.g. stt-workstation-123"
                spellcheck="false"
                autocomplete="off"
                :disabled="driveProjectBusy"
                @keydown.enter.prevent="onSaveProjectId"
              />
            </div>
          </li>

          <li class="setup-step">
            <span class="step-num">3</span>
            <div class="step-body">
              <div class="step-text">
                Open <strong>Google Drive API</strong> for that project and click <strong>Enable</strong>,
                then click <strong>Verify &amp; Save</strong> below. No OAuth consent screen or credentials are needed.
              </div>
              <a
                :href="enableDriveApiUrl"
                target="_blank"
                rel="noopener noreferrer"
                class="step-link"
              >
                <span>
                  {{
                    projectIdInput.trim()
                      ? `Enable Google Drive API on ${projectIdInput.trim()}`
                      : 'Open Google Drive API page'
                  }}
                </span>
                <ExternalLink :size="12" :stroke-width="1.75" />
              </a>
            </div>
          </li>
        </ol>

        <div v-if="driveProjectSuccess" class="status-banner status-banner--success">
          {{ driveProjectSuccess }}
          <span v-if="verifiedQuotaText"> ({{ verifiedQuotaText }})</span>
        </div>
        <div v-if="driveProjectError" class="status-banner status-banner--error">
          {{ driveProjectError }}
        </div>
      </template>
    </div>

    <template #footer>
      <BaseButton variant="ghost" size="md" :disabled="driveProjectBusy" @click="store.closeAccountModal()">
        Close
      </BaseButton>
      <BaseButton
        v-if="accountModalTargetAccount"
        :variant="accountModalTargetAccount.drive_configured ? 'blue-soft' : 'primary'"
        size="md"
        class="verify-btn"
        :disabled="driveProjectBusy || !projectIdInput.trim()"
        @click="onSaveProjectId"
      >
        <Loader2 v-if="driveProjectBusy" :size="14" :stroke-width="1.75" class="spin-icon" />
        <Check v-else-if="driveProjectSuccess" :size="14" :stroke-width="2" />
        <HardDrive v-else :size="14" :stroke-width="1.75" />
        <span>{{ driveProjectBusy ? 'Verifying...' : 'Verify & Save' }}</span>
      </BaseButton>
    </template>
  </BaseModal>
</template>

<style scoped>
.oauth-body {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.google-signin-btn {
  width: 100%;
  gap: 8px;
}

.signin-note {
  margin: 0;
  font-size: 12px;
  line-height: 1.5;
  color: var(--text-secondary);
}

.account-summary-pill {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 9px 11px;
  border-radius: var(--radius);
  border: 1px solid var(--border-subtle);
  background: var(--bg-canvas);
}

.account-summary-left {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

.account-summary-email {
  font-size: 12.5px;
  font-weight: 500;
  color: var(--text-primary);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.account-summary-badge {
  flex-shrink: 0;
  padding: 2px 8px;
  border-radius: var(--radius);
  font-size: 11px;
  font-weight: 500;
}

.account-summary-badge--ok {
  background: var(--accent-green-bg);
  border: 1px solid var(--accent-green-border);
  color: var(--accent-green);
}

.account-summary-badge--pending {
  background: var(--accent-yellow-bg);
  border: 1px solid var(--accent-yellow-border);
  color: var(--accent-yellow);
}

.setup-steps {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.setup-step {
  display: flex;
  align-items: flex-start;
  gap: 10px;
}

.step-num {
  width: 20px;
  height: 20px;
  border-radius: 50%;
  background: var(--accent-blue-bg);
  border: 1px solid var(--accent-blue-border);
  color: var(--accent-blue);
  font-size: 11px;
  font-weight: 600;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
  margin-top: 1px;
}

.step-body {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.step-text {
  font-size: 12.5px;
  line-height: 1.45;
  color: var(--text-secondary);
}

.step-text strong {
  color: var(--text-primary);
  font-weight: 500;
}

.step-email {
  font-family: "JetBrains Mono", ui-monospace, monospace;
  font-size: 11.5px;
}

.step-link {
  width: fit-content;
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 5px 9px;
  border-radius: var(--radius);
  border: 1px solid var(--accent-blue-border);
  background: var(--accent-blue-bg);
  color: var(--text-primary);
  font-size: 12px;
  font-weight: 500;
  text-decoration: none;
  transition: background-color 150ms ease, border-color 150ms ease;
}

.step-link:hover {
  background: rgba(102, 136, 204, 0.24);
  border-color: var(--accent-blue);
}

.project-input {
  width: 100%;
  min-width: 0;
  height: var(--ctrl-height);
  padding: 0 10px;
  border-radius: var(--radius);
  border: 1px solid var(--border-control);
  background: var(--bg-canvas);
  color: var(--text-primary);
  font-family: "JetBrains Mono", ui-monospace, monospace;
  font-size: 12px;
}

.project-input:focus {
  outline: none;
  border-color: var(--accent-blue);
}

.verify-btn {
  flex-shrink: 0;
}

.status-banner {
  padding: 9px 11px;
  border-radius: var(--radius);
  font-size: 12px;
  line-height: 1.45;
}

.status-banner--info {
  background: var(--accent-blue-bg);
  border: 1px solid var(--accent-blue-border);
  color: var(--text-primary);
}

.status-banner--success {
  background: var(--accent-green-bg);
  border: 1px solid var(--accent-green-border);
  color: var(--accent-green);
}

.status-banner--error {
  background: var(--accent-red-bg);
  border: 1px solid var(--accent-red-border);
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
