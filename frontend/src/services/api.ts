import type {
  GoogleAccount,
  JobRecord,
  PeaksPayload,
  RuntimeStatusResponse,
  TranscriptSegment,
} from '../types/api'

async function parseErrorDetail(res: Response, fallback: string): Promise<string> {
  try {
    const data = await res.json()
    if (typeof data?.detail === 'string' && data.detail.trim()) {
      return data.detail.trim()
    }
    if (typeof data?.error === 'string' && data.error.trim()) {
      return data.error.trim()
    }
  } catch {
    // ignore non-JSON error bodies
  }
  return `${fallback} (HTTP ${res.status})`
}

export async function fetchAccountsApi(): Promise<{
  accounts: GoogleAccount[]
  runtime_status: RuntimeStatusResponse
}> {
  const res = await fetch('/api/v1/accounts')
  if (!res.ok) throw new Error(await parseErrorDetail(res, 'Failed to load accounts'))
  return res.json()
}

export async function activateAccountApi(accountId: string): Promise<{
  active_account: GoogleAccount
  accounts: GoogleAccount[]
  runtime_status: RuntimeStatusResponse
}> {
  const res = await fetch(`/api/v1/accounts/${encodeURIComponent(accountId)}/activate`, {
    method: 'PUT',
  })
  if (!res.ok) throw new Error(await parseErrorDetail(res, 'Failed to switch account'))
  return res.json()
}

export async function configureDriveProjectApi(
  accountId: string,
  gcpProjectId: string,
): Promise<{
  account: GoogleAccount
  accounts: GoogleAccount[]
}> {
  const res = await fetch(`/api/v1/accounts/${encodeURIComponent(accountId)}/drive-project`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ gcp_project_id: gcpProjectId }),
  })
  if (!res.ok) {
    throw new Error(await parseErrorDetail(res, 'Failed to verify Google Cloud Project ID'))
  }
  return res.json()
}

export async function deleteAccountApi(accountId: string): Promise<{
  accounts: GoogleAccount[]
  jobs?: JobRecord[]
  runtime_status: RuntimeStatusResponse
}> {
  const res = await fetch(`/api/v1/accounts/${encodeURIComponent(accountId)}`, {
    method: 'DELETE',
  })
  if (!res.ok) throw new Error(await parseErrorDetail(res, 'Failed to remove account'))
  return res.json()
}

export async function startOAuthApi(payload: {
  gpu_name: string
  return_origin: string
}): Promise<{ auth_url: string; state: string }> {
  const res = await fetch('/api/v1/accounts/oauth/start', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
  if (!res.ok) throw new Error(await parseErrorDetail(res, 'Failed to start Google sign-in'))
  return res.json()
}

export async function fetchRuntimeStatusApi(): Promise<RuntimeStatusResponse> {
  const res = await fetch('/api/v1/runtime')
  if (!res.ok) throw new Error(await parseErrorDetail(res, 'Failed to load runtime status'))
  return res.json()
}

export async function selectRuntimeApi(
  runtimeLabel: string,
  forceDisconnect: boolean,
): Promise<{ ok: boolean; needsConfirmation?: boolean; status?: RuntimeStatusResponse; detail?: string }> {
  const res = await fetch('/api/v1/runtime', {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      runtime_label: runtimeLabel,
      force_disconnect: forceDisconnect,
    }),
  })
  if (res.status === 409) {
    const data = await res.json().catch(() => ({}))
    const detail =
      typeof data?.detail === 'string'
        ? data.detail
        : data?.detail?.message || 'Disconnect the active Colab runtime to switch?'
    return { ok: false, needsConfirmation: true, detail }
  }
  if (!res.ok) {
    throw new Error(await parseErrorDetail(res, 'Failed to update runtime'))
  }
  return { ok: true, status: await res.json() }
}

export async function disconnectRuntimeApi(): Promise<RuntimeStatusResponse> {
  const res = await fetch('/api/v1/runtime', { method: 'DELETE' })
  if (!res.ok) throw new Error(await parseErrorDetail(res, 'Failed to disconnect runtime'))
  return res.json()
}

export async function fetchJobsApi(): Promise<JobRecord[]> {
  const res = await fetch('/api/v1/jobs')
  if (!res.ok) throw new Error(await parseErrorDetail(res, 'Failed to load sessions'))
  const data = await res.json()
  return data.jobs || []
}

export async function fetchJobApi(jobId: string): Promise<JobRecord> {
  const res = await fetch(`/api/v1/jobs/${encodeURIComponent(jobId)}`)
  if (!res.ok) throw new Error(await parseErrorDetail(res, 'Failed to load session'))
  return res.json()
}

export async function deleteJobApi(jobId: string): Promise<{
  jobs: JobRecord[]
  accounts?: GoogleAccount[]
}> {
  const res = await fetch(`/api/v1/jobs/${encodeURIComponent(jobId)}`, { method: 'DELETE' })
  if (!res.ok) throw new Error(await parseErrorDetail(res, 'Failed to delete session'))
  const data = await res.json()
  return { jobs: data.jobs || [], accounts: data.accounts }
}

export async function clearAllJobsApi(): Promise<{
  jobs: JobRecord[]
  accounts?: GoogleAccount[]
}> {
  const res = await fetch('/api/v1/jobs', { method: 'DELETE' })
  if (!res.ok) throw new Error(await parseErrorDetail(res, 'Failed to clear sessions'))
  const data = await res.json()
  return { jobs: data.jobs || [], accounts: data.accounts }
}

export interface UploadHandle {
  promise: Promise<JobRecord>
  abort: () => void
}

export class UploadAbortedError extends Error {
  constructor() {
    super('File open canceled')
    this.name = 'UploadAbortedError'
  }
}

export function uploadAudioWithProgress(
  file: File,
  options: {
    whisperModel: string
    languageOverride: string
    onProgress: (pct: number, stageText: string) => void
  },
): UploadHandle {
  const xhr = new XMLHttpRequest()
  const formData = new FormData()
  formData.append('file', file)
  formData.append('whisper_model', options.whisperModel)
  formData.append('language_override', options.languageOverride)

  const promise = new Promise<JobRecord>((resolve, reject) => {
    xhr.upload.addEventListener('progress', (event) => {
      if (event.lengthComputable && event.total > 0) {
        const pct = Math.min(70, Math.round((event.loaded / event.total) * 70))
        options.onProgress(pct, 'Opening audio file...')
      }
    })

    xhr.upload.addEventListener('load', () => {
      options.onProgress(82, 'Generating waveform...')
    })

    xhr.addEventListener('load', () => {
      if (xhr.status >= 200 && xhr.status < 300) {
        try {
          resolve(JSON.parse(xhr.responseText) as JobRecord)
        } catch {
          reject(new Error('Invalid response from server after opening audio'))
        }
        return
      }
      if (xhr.status === 499) {
        reject(new UploadAbortedError())
        return
      }
      let msg = `Could not open audio file (HTTP ${xhr.status})`
      try {
        const parsed = JSON.parse(xhr.responseText)
        if (typeof parsed?.detail === 'string') msg = parsed.detail
      } catch {
        // ignore
      }
      reject(new Error(msg))
    })

    xhr.addEventListener('abort', () => {
      reject(new UploadAbortedError())
    })

    xhr.addEventListener('error', () => {
      reject(new Error('Network error while opening audio'))
    })

    xhr.open('POST', '/api/v1/jobs')
    xhr.send(formData)
  })

  return {
    promise,
    abort: () => xhr.abort(),
  }
}

export async function startDriveUploadApi(jobId: string, forceRelink = false): Promise<JobRecord> {
  const res = await fetch(`/api/v1/jobs/${encodeURIComponent(jobId)}/upload`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ force_relink: forceRelink }),
  })
  if (!res.ok) throw new Error(await parseErrorDetail(res, 'Failed to start Google Drive upload'))
  return res.json()
}

export async function cancelDriveUploadApi(jobId: string): Promise<JobRecord> {
  const res = await fetch(`/api/v1/jobs/${encodeURIComponent(jobId)}/upload/cancel`, {
    method: 'POST',
  })
  if (!res.ok) throw new Error(await parseErrorDetail(res, 'Failed to cancel upload'))
  return res.json()
}

export async function startTranscriptionApi(
  jobId: string,
  payload: {
    whisper_model: string
    language_override: string
    runtime_label: string
  },
): Promise<JobRecord> {
  const res = await fetch(`/api/v1/jobs/${encodeURIComponent(jobId)}/transcribe`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
  if (!res.ok) throw new Error(await parseErrorDetail(res, 'Failed to start transcription'))
  return res.json()
}

export async function cancelTranscriptionApi(jobId: string): Promise<JobRecord> {
  const res = await fetch(`/api/v1/jobs/${encodeURIComponent(jobId)}/cancel`, {
    method: 'POST',
  })
  if (!res.ok) throw new Error(await parseErrorDetail(res, 'Failed to cancel transcription'))
  return res.json()
}

export async function fetchPeaksApi(jobId: string): Promise<PeaksPayload> {
  const res = await fetch(`/api/v1/jobs/${encodeURIComponent(jobId)}/peaks`)
  if (!res.ok) throw new Error(await parseErrorDetail(res, 'Failed to load waveform peaks'))
  return res.json()
}

export async function fetchTranscriptApi(jobId: string): Promise<{
  job: JobRecord
  segments: TranscriptSegment[]
}> {
  const res = await fetch(`/api/v1/jobs/${encodeURIComponent(jobId)}/transcript`)
  if (!res.ok) throw new Error(await parseErrorDetail(res, 'Failed to load transcript'))
  return res.json()
}

export async function patchSegmentApi(
  jobId: string,
  segmentId: string,
  displayText: string,
): Promise<TranscriptSegment> {
  const res = await fetch(
    `/api/v1/jobs/${encodeURIComponent(jobId)}/segments/${encodeURIComponent(segmentId)}`,
    {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ display_text: displayText }),
    },
  )
  if (!res.ok) throw new Error(await parseErrorDetail(res, 'Failed to save edit'))
  const data = await res.json()
  return data.segment
}
