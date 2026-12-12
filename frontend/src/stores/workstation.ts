import { computed, ref, shallowRef, watch } from 'vue'
import { defineStore } from 'pinia'
import type {
  ConfirmDialogState,
  GoogleAccount,
  JobRecord,
  LocalStagedSession,
  RuntimeStatusResponse,
  SessionItem,
  TranscriptSegment,
} from '../types/api'
import {
  activateAccountApi,
  cancelDriveUploadApi,
  cancelTranscriptionApi,
  clearAllJobsApi,
  configureDriveProjectApi,
  deleteAccountApi,
  deleteJobApi,
  disconnectRuntimeApi,
  fetchAccountsApi,
  fetchJobApi,
  fetchJobsApi,
  fetchPeaksApi,
  fetchRuntimeStatusApi,
  fetchTranscriptApi,
  patchSegmentApi,
  selectRuntimeApi,
  startDriveUploadApi,
  startOAuthApi,
  startTranscriptionApi,
  UploadAbortedError,
  uploadAudioWithProgress,
  type UploadHandle,
} from '../services/api'
import {
  COLAB_RUNTIMES,
  DEFAULT_RUNTIME,
  DEFAULT_WHISPER_MODEL,
  EXPORT_FORMATS,
  LANGUAGES,
  WHISPER_MODELS,
} from '../utils/constants'

const ACTIVE_REMOTE_STATUSES = new Set([
  'UPLOADING',
  'PROCESSING_COLAB',
  'SYNCING_RESULTS',
])

const ACTIVE_TRANSCRIBE_STATUSES = new Set([
  'PROCESSING_COLAB',
  'SYNCING_RESULTS',
])

const PREFS_STORAGE_KEY = 'stt_workstation_prefs_v1'

interface StoredPrefs {
  runtime?: string
  model?: string
  language?: string
  exportFormat?: string
  sidebarCollapsed?: boolean
}

function loadStoredPrefs(): StoredPrefs {
  try {
    const raw = window.localStorage.getItem(PREFS_STORAGE_KEY)
    if (!raw) return {}
    return JSON.parse(raw) as StoredPrefs
  } catch {
    return {}
  }
}

function saveStoredPrefs(prefs: StoredPrefs) {
  try {
    window.localStorage.setItem(PREFS_STORAGE_KEY, JSON.stringify(prefs))
  } catch {
    // ignore storage quota errors
  }
}

function isValidOption(options: readonly { value: string }[], value?: string): value is string {
  return Boolean(value && options.some((o) => o.value === value))
}

export const useWorkstationStore = defineStore('workstation', () => {
  const initialPrefs = loadStoredPrefs()

  // Accounts & Runtime
  const accounts = ref<GoogleAccount[]>([])
  const runtimeStatus = ref<RuntimeStatusResponse>({
    selected_runtime: isValidOption(COLAB_RUNTIMES, initialPrefs.runtime)
      ? initialPrefs.runtime
      : DEFAULT_RUNTIME,
    active_runtime: null,
    valid_runtimes: [],
  })

  // Persisted Local Execution Controls
  const selectedRuntime = shallowRef<string>(
    isValidOption(COLAB_RUNTIMES, initialPrefs.runtime) ? initialPrefs.runtime : DEFAULT_RUNTIME,
  )
  const selectedModel = shallowRef<string>(
    isValidOption(WHISPER_MODELS, initialPrefs.model) ? initialPrefs.model : DEFAULT_WHISPER_MODEL,
  )
  const selectedLanguage = shallowRef<string>(
    isValidOption(LANGUAGES, initialPrefs.language) ? initialPrefs.language : 'auto',
  )
  const exportFormat = shallowRef<string>(
    isValidOption(EXPORT_FORMATS, initialPrefs.exportFormat) ? initialPrefs.exportFormat : 'json',
  )

  // Sessions (Transient local opening + Persisted sessions)
  const stagedSessions = ref<LocalStagedSession[]>([])
  const remoteJobs = ref<JobRecord[]>([])
  const selectedSessionId = shallowRef<string | null>(null)

  // Selected Session Media & Transcript
  const peaks = shallowRef<number[]>([])
  const segments = ref<TranscriptSegment[]>([])
  const isLoadingTranscript = shallowRef<boolean>(false)
  const saveNoticeVisible = shallowRef<boolean>(false)
  const pauseAudioSignal = shallowRef<number>(0)

  // Active Background Task Tracking (Decoupled from selectedSessionId)
  const uploadingLocalId = shallowRef<string | null>(null)
  const runningJobId = shallowRef<string | null>(null)

  // UI Chrome & Modals
  const sidebarCollapsed = shallowRef<boolean>(Boolean(initialPrefs.sidebarCollapsed))
  const isAccountModalOpen = shallowRef<boolean>(false)
  const accountModalTargetAccountId = shallowRef<string | null>(null)
  const oauthStatusMessage = shallowRef<string>('')
  const oauthErrorMessage = shallowRef<string>('')
  const isOAuthBusy = shallowRef<boolean>(false)
  const driveProjectBusy = shallowRef<boolean>(false)
  const driveProjectError = shallowRef<string>('')
  const driveProjectSuccess = shallowRef<string>('')
  const confirmDialog = ref<ConfirmDialogState | null>(null)
  const globalErrorBanner = shallowRef<string | null>(null)

  // Private handles
  let activeUploadHandle: UploadHandle | null = null
  let activeEventSource: EventSource | null = null
  let activeWatchdogTimer: number | null = null
  let runtimePollTimer: number | null = null
  let oauthPollTimer: number | null = null
  let oauthPopupRef: Window | null = null
  let saveNoticeTimer: number | null = null

  // Persist user preferences automatically
  watch(
    [selectedRuntime, selectedModel, selectedLanguage, exportFormat, sidebarCollapsed],
    ([runtime, model, language, fmt, collapsed]) => {
      saveStoredPrefs({
        runtime,
        model,
        language,
        exportFormat: fmt,
        sidebarCollapsed: collapsed,
      })
    },
  )

  // Derived State
  const activeAccount = computed<GoogleAccount | null>(
    () => accounts.value.find((a) => a.is_active) ?? accounts.value[0] ?? null,
  )

  const accountModalTargetAccount = computed<GoogleAccount | null>(() => {
    if (!accountModalTargetAccountId.value) return null
    return accounts.value.find((a) => a.id === accountModalTargetAccountId.value) ?? null
  })

  const sessions = computed<SessionItem[]>(() => [
    ...stagedSessions.value,
    ...remoteJobs.value.map((job) => ({
      kind: 'remote' as const,
      id: job.id,
      filename: job.original_filename,
      job,
    })),
  ])

  const selectedSession = computed<SessionItem | null>(() => {
    if (!selectedSessionId.value) return null
    return sessions.value.find((s) => s.id === selectedSessionId.value) ?? null
  })

  const isAnyTaskRunning = computed<boolean>(
    () => uploadingLocalId.value !== null || runningJobId.value !== null,
  )

  const isSelectedDriveUploading = computed<boolean>(
    () =>
      selectedSession.value?.kind === 'remote' &&
      selectedSession.value.job.status === 'UPLOADING',
  )

  const isSelectedTranscribing = computed<boolean>(
    () =>
      selectedSession.value?.kind === 'remote' &&
      ACTIVE_TRANSCRIBE_STATUSES.has(selectedSession.value.job.status),
  )

  const transcriptStats = computed(() => {
    const segCount = segments.value.length
    let wordCount = 0
    let charCount = 0
    let charCountNoSpaces = 0
    for (const seg of segments.value) {
      const txt = (seg.display_text || '').trim()
      if (txt.length > 0) {
        wordCount += txt.split(/\s+/).length
        charCount += Array.from(txt.replace(/[\r\n]+/g, '')).length
        charCountNoSpaces += Array.from(txt.replace(/\s+/g, '')).length
      }
    }
    return { segCount, wordCount, charCount, charCountNoSpaces }
  })

  function requestPauseAudio() {
    pauseAudioSignal.value += 1
  }

  function showSaveNotice() {
    saveNoticeVisible.value = true
    if (saveNoticeTimer !== null) window.clearTimeout(saveNoticeTimer)
    saveNoticeTimer = window.setTimeout(() => {
      saveNoticeVisible.value = false
    }, 2200)
  }

  function openConfirm(dialog: ConfirmDialogState) {
    confirmDialog.value = dialog
  }

  function closeConfirm() {
    confirmDialog.value = null
  }

  function toggleSidebar() {
    sidebarCollapsed.value = !sidebarCollapsed.value
  }

  // ---- Accounts & Runtime ----
  function syncRuntimeFromResponse(rt: RuntimeStatusResponse, allowSelectionSync = false) {
    runtimeStatus.value = rt
    if (rt.active_runtime?.runtime_label) {
      selectedRuntime.value = rt.active_runtime.runtime_label
      return
    }
    if (allowSelectionSync && accounts.value.length > 0 && rt.selected_runtime) {
      selectedRuntime.value = rt.selected_runtime
      return
    }
    if (
      rt.valid_runtimes &&
      rt.valid_runtimes.length > 0 &&
      !rt.valid_runtimes.includes(selectedRuntime.value)
    ) {
      selectedRuntime.value = rt.selected_runtime || rt.valid_runtimes[0]
    }
  }

  async function refreshAccounts(syncRuntimeChoice = false) {
    const data = await fetchAccountsApi()
    accounts.value = data.accounts || []
    if (data.runtime_status) {
      syncRuntimeFromResponse(data.runtime_status, syncRuntimeChoice)
    }
  }

  async function refreshRuntimeStatus() {
    try {
      const rt = await fetchRuntimeStatusApi()
      syncRuntimeFromResponse(rt, false)
    } catch {
      // keep previous status on transient poll failure
    }
  }

  async function activateAccount(accountId: string) {
    globalErrorBanner.value = null
    const data = await activateAccountApi(accountId)
    accounts.value = data.accounts
    if (data.runtime_status) syncRuntimeFromResponse(data.runtime_status, true)
  }

  function requestDeleteAccount(account: GoogleAccount) {
    openConfirm({
      title: 'Remove Google account',
      message: `Remove ${account.email} from this workstation? Any active Colab runtime for this account will be disconnected. Files on Google Drive will not be deleted.`,
      confirmLabel: 'Remove account',
      tone: 'danger',
      onConfirm: async () => {
        const data = await deleteAccountApi(account.id)
        accounts.value = data.accounts
        if (data.jobs) remoteJobs.value = data.jobs
        if (data.runtime_status) syncRuntimeFromResponse(data.runtime_status, false)
      },
    })
  }

  async function handleSelectRuntime(nextRuntime: string) {
    const previous = selectedRuntime.value
    selectedRuntime.value = nextRuntime
    if (!activeAccount.value) {
      return
    }
    try {
      const res = await selectRuntimeApi(nextRuntime, false)
      if (res.needsConfirmation) {
        selectedRuntime.value = previous
        openConfirm({
          title: 'Disconnect active Colab runtime',
          message:
            res.detail ||
            'A Colab runtime is currently active. Disconnect it now and switch to the new runtime?',
          confirmLabel: 'Disconnect and switch',
          tone: 'warning',
          onConfirm: async () => {
            const forced = await selectRuntimeApi(nextRuntime, true)
            if (forced.status) syncRuntimeFromResponse(forced.status, true)
          },
        })
        return
      }
      if (res.status) syncRuntimeFromResponse(res.status, true)
    } catch (err) {
      selectedRuntime.value = previous
      globalErrorBanner.value = err instanceof Error ? err.message : 'Failed to switch runtime.'
    }
  }

  function requestDisconnectRuntime() {
    const active = runtimeStatus.value.active_runtime
    if (!active) return
    openConfirm({
      title: 'Disconnect Colab runtime',
      message: `Disconnect the active ${active.runtime_label} runtime? You can start a fresh one on your next transcription.`,
      confirmLabel: 'Disconnect',
      tone: 'danger',
      onConfirm: async () => {
        const rt = await disconnectRuntimeApi()
        syncRuntimeFromResponse(rt, false)
      },
    })
  }

  // ---- OAuth & Per-Account Google Drive Project ID ----
  function stopOAuthFallbackPoll() {
    if (oauthPollTimer !== null) {
      window.clearInterval(oauthPollTimer)
      oauthPollTimer = null
    }
    oauthPopupRef = null
  }

  function openAccountModal(options?: {
    accountId?: string | null
    oauthError?: string
    driveError?: string
  }) {
    stopOAuthFallbackPoll()
    accountModalTargetAccountId.value = options?.accountId ?? null
    oauthStatusMessage.value = ''
    oauthErrorMessage.value = options?.oauthError ?? ''
    driveProjectError.value = options?.driveError ?? ''
    driveProjectSuccess.value = ''
    isOAuthBusy.value = false
    driveProjectBusy.value = false
    isAccountModalOpen.value = true
  }

  function closeAccountModal() {
    stopOAuthFallbackPoll()
    isAccountModalOpen.value = false
    accountModalTargetAccountId.value = null
    oauthStatusMessage.value = ''
    oauthErrorMessage.value = ''
    driveProjectError.value = ''
    driveProjectSuccess.value = ''
    isOAuthBusy.value = false
    driveProjectBusy.value = false
  }

  function finishOAuthTransition() {
    stopOAuthFallbackPoll()
    isOAuthBusy.value = false
    oauthStatusMessage.value = ''
    oauthErrorMessage.value = ''

    const current = activeAccount.value
    if (current && !current.drive_configured) {
      // Keep modal open on the Drive Project ID step for the newly connected account
      accountModalTargetAccountId.value = current.id
      driveProjectError.value = ''
      driveProjectSuccess.value = ''
      return
    }
    closeAccountModal()
  }

  async function startGoogleSignInLoopback() {
    stopOAuthFallbackPoll()
    oauthErrorMessage.value = ''
    driveProjectError.value = ''
    driveProjectSuccess.value = ''
    oauthStatusMessage.value = 'Opening Google sign-in window...'
    isOAuthBusy.value = true
    const knownEmailsBefore = new Set(accounts.value.map((a) => a.email))
    const activeEmailBefore = activeAccount.value?.email ?? null

    try {
      const { auth_url } = await startOAuthApi({
        gpu_name: selectedRuntime.value,
        return_origin: window.location.origin,
      })
      const popup = window.open(auth_url, 'stt_google_oauth', 'width=540,height=680')
      if (!popup) {
        oauthStatusMessage.value = ''
        oauthErrorMessage.value =
          'Pop-up was blocked by your browser. Allow pop-ups for localhost and click Sign in with Google again.'
        isOAuthBusy.value = false
        return
      }
      oauthPopupRef = popup
      oauthStatusMessage.value = 'Complete sign-in in the Google window...'

      // Fallback poll in case browser COOP policy blocks window.opener.postMessage
      oauthPollTimer = window.setInterval(async () => {
        try {
          const data = await fetchAccountsApi()
          const updatedList = data.accounts || []
          const nextActive = updatedList.find((a) => a.is_active) ?? updatedList[0] ?? null
          const addedNew =
            updatedList.length > knownEmailsBefore.size ||
            updatedList.some((a) => !knownEmailsBefore.has(a.email)) ||
            (nextActive && nextActive.email !== activeEmailBefore)
          if (addedNew) {
            accounts.value = updatedList
            if (data.runtime_status) syncRuntimeFromResponse(data.runtime_status, false)
            finishOAuthTransition()
            return
          }
        } catch {
          // ignore transient poll errors
        }
        if (oauthPopupRef && oauthPopupRef.closed && isOAuthBusy.value) {
          await refreshAccounts(false).catch(() => {})
          const nextActive = activeAccount.value
          if (
            accounts.value.length > knownEmailsBefore.size ||
            (nextActive && nextActive.email !== activeEmailBefore)
          ) {
            finishOAuthTransition()
          } else {
            stopOAuthFallbackPoll()
            oauthStatusMessage.value = ''
            isOAuthBusy.value = false
          }
        }
      }, 1200)
    } catch (err) {
      oauthStatusMessage.value = ''
      oauthErrorMessage.value = err instanceof Error ? err.message : 'Could not start Google sign-in.'
      isOAuthBusy.value = false
    }
  }

  async function saveDriveProjectId(accountId: string, projectId: string): Promise<boolean> {
    const trimmed = projectId.trim()
    if (!trimmed) {
      driveProjectError.value = 'Enter your Google Cloud Project ID first.'
      return false
    }
    driveProjectError.value = ''
    driveProjectSuccess.value = ''
    driveProjectBusy.value = true
    try {
      const res = await configureDriveProjectApi(accountId, trimmed)
      accounts.value = res.accounts
      driveProjectSuccess.value = `Google Drive verified on project "${trimmed}".`
      return true
    } catch (err) {
      driveProjectError.value =
        err instanceof Error ? err.message : 'Could not verify Google Drive API on this project.'
      return false
    } finally {
      driveProjectBusy.value = false
    }
  }

  // ---- Open File (Immediate Local Ingest + Waveform Generation) ----
  async function openLocalFile(file: File) {
    if (isAnyTaskRunning.value) {
      globalErrorBanner.value = 'Wait for the current task to finish before opening another file.'
      return
    }
    globalErrorBanner.value = null

    const localId = `local-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`
    const objectUrl = URL.createObjectURL(file)
    const openingEntry: LocalStagedSession = {
      kind: 'local',
      id: localId,
      filename: file.name,
      file,
      objectUrl,
      durationMs: 0,
      status: 'UPLOADING',
      uploadProgressPct: 5,
      stageText: 'Opening audio file...',
      errorMessage: null,
    }
    stagedSessions.value = [openingEntry, ...stagedSessions.value]
    selectedSessionId.value = localId
    peaks.value = []
    segments.value = []
    uploadingLocalId.value = localId

    const handle = uploadAudioWithProgress(file, {
      whisperModel: selectedModel.value,
      languageOverride: selectedLanguage.value,
      onProgress: (pct, stageText) => {
        const entry = stagedSessions.value.find((s) => s.id === localId)
        if (entry) {
          entry.uploadProgressPct = pct
          entry.stageText = stageText
        }
      },
    })
    activeUploadHandle = handle

    try {
      const createdJob = await handle.promise
      const entry = stagedSessions.value.find((s) => s.id === localId)
      if (entry) URL.revokeObjectURL(entry.objectUrl)
      stagedSessions.value = stagedSessions.value.filter((s) => s.id !== localId)
      remoteJobs.value = [createdJob, ...remoteJobs.value.filter((j) => j.id !== createdJob.id)]

      if (selectedSessionId.value === localId) {
        await selectSession(createdJob.id)
      }
    } catch (err) {
      const entry = stagedSessions.value.find((s) => s.id === localId)
      if (entry) URL.revokeObjectURL(entry.objectUrl)
      stagedSessions.value = stagedSessions.value.filter((s) => s.id !== localId)

      if (!(err instanceof UploadAbortedError)) {
        globalErrorBanner.value = err instanceof Error ? err.message : 'Could not open audio file.'
      }
      if (selectedSessionId.value === localId) {
        if (sessions.value.length > 0) {
          await selectSession(sessions.value[0].id)
        } else {
          selectedSessionId.value = null
          peaks.value = []
          segments.value = []
        }
      }
    } finally {
      if (uploadingLocalId.value === localId) {
        uploadingLocalId.value = null
      }
      if (activeUploadHandle === handle) {
        activeUploadHandle = null
      }
    }
  }

  function cancelActiveLocalOpen() {
    if (activeUploadHandle) {
      activeUploadHandle.abort()
    }
  }

  async function selectSession(id: string) {
    globalErrorBanner.value = null
    selectedSessionId.value = id
    requestPauseAudio()

    const item = sessions.value.find((s) => s.id === id)
    if (!item) {
      peaks.value = []
      segments.value = []
      return
    }

    if (item.kind === 'local') {
      peaks.value = []
      segments.value = []
      return
    }

    const requestedId = id
    isLoadingTranscript.value = true
    try {
      const [peaksData, transcriptData] = await Promise.all([
        fetchPeaksApi(requestedId).catch(() => null),
        item.job.status === 'COMPLETED'
          ? fetchTranscriptApi(requestedId).catch(() => null)
          : Promise.resolve(null),
      ])
      if (selectedSessionId.value !== requestedId) return
      peaks.value = peaksData?.peaks ?? []
      segments.value = transcriptData?.segments ?? []
    } finally {
      if (selectedSessionId.value === requestedId) {
        isLoadingTranscript.value = false
      }
    }
  }

  async function refreshJobs(keepSelection = true) {
    const jobs = await fetchJobsApi()
    remoteJobs.value = jobs

    const activeRemote = jobs.find((j) => ACTIVE_REMOTE_STATUSES.has(j.status))
    if (activeRemote && runningJobId.value !== activeRemote.id) {
      runningJobId.value = activeRemote.id
      subscribeToRunningJob(activeRemote.id)
    }

    if (keepSelection && selectedSessionId.value) {
      const exists = sessions.value.some((s) => s.id === selectedSessionId.value)
      if (exists) return
    }

    if (sessions.value.length > 0) {
      await selectSession(sessions.value[0].id)
    } else {
      selectedSessionId.value = null
      peaks.value = []
      segments.value = []
    }
  }

  // ---- Background Task Telemetry (Direct Drive Upload & Colab Transcription) ----
  function cleanupTelemetryListeners() {
    if (activeEventSource) {
      activeEventSource.close()
      activeEventSource = null
    }
    if (activeWatchdogTimer !== null) {
      window.clearInterval(activeWatchdogTimer)
      activeWatchdogTimer = null
    }
  }

  function upsertRemoteJob(updated: JobRecord) {
    const idx = remoteJobs.value.findIndex((j) => j.id === updated.id)
    if (idx >= 0) {
      remoteJobs.value[idx] = { ...remoteJobs.value[idx], ...updated }
    } else {
      remoteJobs.value = [updated, ...remoteJobs.value]
    }
  }

  async function applyTelemetryUpdate(jobUpdate: JobRecord) {
    upsertRemoteJob(jobUpdate)

    if (jobUpdate.active_runtime) {
      runtimeStatus.value = {
        ...runtimeStatus.value,
        active_runtime: jobUpdate.active_runtime,
      }
    }

    if (!ACTIVE_REMOTE_STATUSES.has(jobUpdate.status)) {
      if (runningJobId.value === jobUpdate.id) {
        runningJobId.value = null
        cleanupTelemetryListeners()
      }
      void refreshRuntimeStatus()
      void refreshAccounts(false).catch(() => {})

      if (jobUpdate.status === 'COMPLETED' && selectedSessionId.value === jobUpdate.id) {
        try {
          const tData = await fetchTranscriptApi(jobUpdate.id)
          if (selectedSessionId.value === jobUpdate.id) {
            segments.value = tData.segments || []
          }
        } catch {
          // ignore
        }
      }
    }
  }

  function subscribeToRunningJob(jobId: string) {
    cleanupTelemetryListeners()
    const es = new EventSource(`/api/v1/jobs/${encodeURIComponent(jobId)}/events`)
    activeEventSource = es

    const stopFallbackPoll = () => {
      if (activeWatchdogTimer !== null) {
        window.clearInterval(activeWatchdogTimer)
        activeWatchdogTimer = null
      }
    }

    const startFallbackPoll = () => {
      if (activeWatchdogTimer !== null) return
      activeWatchdogTimer = window.setInterval(async () => {
        if (runningJobId.value !== jobId) {
          cleanupTelemetryListeners()
          return
        }
        try {
          const latest = await fetchJobApi(jobId)
          await applyTelemetryUpdate(latest)
        } catch {
          // ignore transient poll failures
        }
      }, 3000)
    }

    const handleEvent = (ev: MessageEvent) => {
      stopFallbackPoll()
      try {
        const parsed = JSON.parse(ev.data) as JobRecord
        void applyTelemetryUpdate(parsed)
      } catch {
        // ignore
      }
    }

    es.addEventListener('telemetry', handleEvent)
    es.addEventListener('completed', handleEvent)
    es.onerror = () => {
      if (runningJobId.value === jobId) {
        startFallbackPoll()
      }
    }
  }

  // ---- Direct Google Drive Upload & Cancel ----
  async function performDriveUpload(jobId: string, forceRelink = false) {
    globalErrorBanner.value = null
    try {
      const started = await startDriveUploadApi(jobId, forceRelink)
      if (forceRelink && selectedSessionId.value === jobId) {
        segments.value = []
      }
      upsertRemoteJob(started)
      runningJobId.value = started.id
      subscribeToRunningJob(started.id)
    } catch (err) {
      const msg = err instanceof Error ? err.message : 'Failed to start Google Drive upload.'
      if (msg.includes('DRIVE_PROJECT_REQUIRED') && activeAccount.value) {
        openAccountModal({
          accountId: activeAccount.value.id,
          driveError: msg.replace('DRIVE_PROJECT_REQUIRED:', '').trim(),
        })
        return
      }
      globalErrorBanner.value = msg
    }
  }

  async function startSelectedDriveUpload() {
    const current = selectedSession.value
    if (!current || current.kind !== 'remote') return
    if (isAnyTaskRunning.value) return

    if (!activeAccount.value) {
      openAccountModal({ oauthError: 'Connect a Google account before uploading.' })
      return
    }
    if (!activeAccount.value.drive_configured) {
      openAccountModal({
        accountId: activeAccount.value.id,
        driveError: 'Set your Google Cloud Project ID for this account before uploading to Google Drive.',
      })
      return
    }

    const hasExistingDriveRefs = Boolean(
      current.job.drive_audio_file_id ||
        current.job.drive_upload_folder_id ||
        current.job.drive_export_folder_id,
    )
    if (
      hasExistingDriveRefs &&
      current.job.account_id &&
      current.job.account_id !== activeAccount.value.id
    ) {
      const prevOwner = current.job.account_email || 'another Google account'
      const targetEmail = activeAccount.value.email
      const targetJobId = current.id
      openConfirm({
        title: 'Upload to active Google account',
        message: `"${current.filename}" is currently linked to ${prevOwner} on Google Drive. Unlink it (removing its Drive folders from ${prevOwner}) and upload it to ${targetEmail} instead?`,
        confirmLabel: 'Unlink & Upload',
        tone: 'warning',
        onConfirm: async () => {
          await performDriveUpload(targetJobId, true)
        },
      })
      return
    }

    await performDriveUpload(current.id, false)
  }

  async function cancelSelectedDriveUpload() {
    const targetId =
      runningJobId.value ||
      (selectedSession.value?.kind === 'remote' ? selectedSession.value.id : null)
    if (!targetId) return

    try {
      const updated = await cancelDriveUploadApi(targetId)
      upsertRemoteJob(updated)
    } catch (err) {
      globalErrorBanner.value = err instanceof Error ? err.message : 'Failed to cancel upload.'
    }
  }

  // ---- Transcribe & Cancel ----
  async function startSelectedTranscription() {
    const current = selectedSession.value
    if (!current || current.kind !== 'remote') return
    if (isAnyTaskRunning.value) return

    if (!activeAccount.value) {
      openAccountModal({ oauthError: 'Connect a Google account before transcribing.' })
      return
    }
    if (!activeAccount.value.drive_configured) {
      openAccountModal({
        accountId: activeAccount.value.id,
        driveError: 'Set your Google Cloud Project ID for this account before transcribing.',
      })
      return
    }
    if (!current.job.drive_audio_file_id) {
      globalErrorBanner.value = 'Upload this audio file to Google Drive first.'
      return
    }

    requestPauseAudio()
    segments.value = []
    globalErrorBanner.value = null

    try {
      const started = await startTranscriptionApi(current.id, {
        whisper_model: selectedModel.value,
        language_override: selectedLanguage.value,
        runtime_label: selectedRuntime.value,
      })
      upsertRemoteJob(started)
      runningJobId.value = started.id
      subscribeToRunningJob(started.id)
    } catch (err) {
      globalErrorBanner.value =
        err instanceof Error ? err.message : 'Failed to start transcription.'
    }
  }

  async function cancelActiveTranscription() {
    const targetId =
      runningJobId.value ||
      (selectedSession.value?.kind === 'remote' ? selectedSession.value.id : null)
    if (!targetId) return

    try {
      const updated = await cancelTranscriptionApi(targetId)
      runningJobId.value = null
      cleanupTelemetryListeners()
      upsertRemoteJob(updated)
      void refreshRuntimeStatus()
    } catch (err) {
      globalErrorBanner.value =
        err instanceof Error ? err.message : 'Failed to cancel transcription.'
    }
  }

  // ---- Single-Segment Editing & Export ----
  async function saveSegmentEdit(segmentId: string, newText: string): Promise<boolean> {
    const current = selectedSession.value
    if (!current || current.kind !== 'remote') return false
    try {
      const updated = await patchSegmentApi(current.id, segmentId, newText)
      const idx = segments.value.findIndex((s) => s.id === segmentId)
      if (idx >= 0) {
        segments.value[idx] = updated
      }
      showSaveNotice()
      return true
    } catch (err) {
      globalErrorBanner.value = err instanceof Error ? err.message : 'Failed to save edit.'
      return false
    }
  }

  function exportSelectedTranscript() {
    const current = selectedSession.value
    if (!current || current.kind !== 'remote' || segments.value.length === 0) return
    const url = `/api/v1/jobs/${encodeURIComponent(current.id)}/export?format=${encodeURIComponent(
      exportFormat.value,
    )}`
    const link = document.createElement('a')
    link.href = url
    link.style.display = 'none'
    document.body.appendChild(link)
    link.click()
    link.remove()
  }

  // ---- Session Deletion (Local + Google Drive) ----
  function requestDeleteSession(item: SessionItem) {
    if (item.kind === 'local') {
      if (uploadingLocalId.value === item.id) {
        cancelActiveLocalOpen()
      }
      URL.revokeObjectURL(item.objectUrl)
      stagedSessions.value = stagedSessions.value.filter((s) => s.id !== item.id)
      if (selectedSessionId.value === item.id) {
        if (sessions.value.length > 0) {
          void selectSession(sessions.value[0].id)
        } else {
          selectedSessionId.value = null
          peaks.value = []
          segments.value = []
        }
      }
      return
    }

    if (runningJobId.value === item.id) {
      globalErrorBanner.value = 'Cancel the running task before deleting this session.'
      return
    }

    const hasDriveFiles = Boolean(item.job.drive_upload_folder_id || item.job.drive_export_folder_id)
    openConfirm({
      title: 'Delete session',
      message: hasDriveFiles
        ? `Delete "${item.filename}" from this workstation and remove its upload/export folders from Google Drive?`
        : `Delete "${item.filename}" and its local audio cache?`,
      confirmLabel: 'Delete',
      tone: 'danger',
      onConfirm: async () => {
        const res = await deleteJobApi(item.id)
        remoteJobs.value = res.jobs
        if (res.accounts) accounts.value = res.accounts
        if (selectedSessionId.value === item.id) {
          if (sessions.value.length > 0) {
            await selectSession(sessions.value[0].id)
          } else {
            selectedSessionId.value = null
            peaks.value = []
            segments.value = []
          }
        }
      },
    })
  }

  function requestClearAllSessions() {
    if (isAnyTaskRunning.value || sessions.value.length === 0) return
    openConfirm({
      title: 'Clear all sessions',
      message:
        'Delete all sessions and transcripts locally and remove their upload/export folders from Google Drive?',
      confirmLabel: 'Clear all',
      tone: 'danger',
      onConfirm: async () => {
        for (const s of stagedSessions.value) {
          URL.revokeObjectURL(s.objectUrl)
        }
        stagedSessions.value = []
        const res = await clearAllJobsApi()
        remoteJobs.value = res.jobs
        if (res.accounts) accounts.value = res.accounts
        selectedSessionId.value = null
        peaks.value = []
        segments.value = []
      },
    })
  }

  // ---- Lifecycle ----
  function handleWindowMessage(event: MessageEvent) {
    const expectedLoopback = `${window.location.protocol}//${window.location.hostname}:8085`
    if (
      event.origin !== 'http://localhost:8085' &&
      event.origin !== 'http://127.0.0.1:8085' &&
      event.origin !== expectedLoopback
    ) {
      return
    }
    const msg = event.data
    if (!msg || typeof msg !== 'object') return
    if (msg.type === 'GOOGLE_OAUTH_COMPLETE') {
      if (msg.status === 'error') {
        stopOAuthFallbackPoll()
        oauthStatusMessage.value = ''
        oauthErrorMessage.value = msg.message || 'Google sign-in failed.'
        isOAuthBusy.value = false
        return
      }
      void refreshAccounts(false).then(() => {
        finishOAuthTransition()
      })
    }
  }

  function handleVisibilityChange() {
    if (!document.hidden && activeAccount.value) {
      void refreshRuntimeStatus()
    }
  }

  async function init() {
    window.addEventListener('message', handleWindowMessage)
    document.addEventListener('visibilitychange', handleVisibilityChange)
    await Promise.all([refreshAccounts(true), refreshJobs(false)])

    if (runtimePollTimer === null) {
      runtimePollTimer = window.setInterval(() => {
        if (!document.hidden && activeAccount.value) {
          void refreshRuntimeStatus()
        }
      }, 15000)
    }
  }

  function dispose() {
    window.removeEventListener('message', handleWindowMessage)
    document.removeEventListener('visibilitychange', handleVisibilityChange)
    stopOAuthFallbackPoll()
    cleanupTelemetryListeners()
    if (runtimePollTimer !== null) {
      window.clearInterval(runtimePollTimer)
      runtimePollTimer = null
    }
  }

  return {
    // State
    accounts,
    runtimeStatus,
    selectedRuntime,
    selectedModel,
    selectedLanguage,
    exportFormat,
    stagedSessions,
    remoteJobs,
    selectedSessionId,
    peaks,
    segments,
    isLoadingTranscript,
    saveNoticeVisible,
    pauseAudioSignal,
    uploadingLocalId,
    runningJobId,
    sidebarCollapsed,
    isAccountModalOpen,
    accountModalTargetAccountId,
    accountModalTargetAccount,
    oauthStatusMessage,
    oauthErrorMessage,
    isOAuthBusy,
    driveProjectBusy,
    driveProjectError,
    driveProjectSuccess,
    confirmDialog,
    globalErrorBanner,
    // Derived
    activeAccount,
    sessions,
    selectedSession,
    isAnyTaskRunning,
    isSelectedDriveUploading,
    isSelectedTranscribing,
    transcriptStats,
    // Actions
    init,
    dispose,
    requestPauseAudio,
    toggleSidebar,
    openConfirm,
    closeConfirm,
    refreshAccounts,
    activateAccount,
    requestDeleteAccount,
    handleSelectRuntime,
    requestDisconnectRuntime,
    openAccountModal,
    closeAccountModal,
    startGoogleSignInLoopback,
    saveDriveProjectId,
    openLocalFile,
    selectSession,
    startSelectedDriveUpload,
    cancelSelectedDriveUpload,
    startSelectedTranscription,
    cancelActiveTranscription,
    saveSegmentEdit,
    exportSelectedTranscript,
    requestDeleteSession,
    requestClearAllSessions,
  }
})
