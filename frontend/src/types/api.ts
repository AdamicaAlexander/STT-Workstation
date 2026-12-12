export type JobStatus =
  | 'LOCAL_ONLY'
  | 'UPLOADING'
  | 'UPLOADED'
  | 'PROCESSING_COLAB'
  | 'SYNCING_RESULTS'
  | 'COMPLETED'
  | 'FAILED'

export interface GoogleAccount {
  id: string
  email: string
  display_name: string
  avatar_url?: string | null
  is_active: boolean
  gcp_project_id?: string | null
  drive_configured?: boolean
  quota_total_bytes: number
  quota_used_bytes: number
  colab_tier?: string | null
  colab_compute_units?: number | null
  colab_eligible_gpus?: string[] | null
  last_worker_gpu_name: string
  created_at?: string
}

export interface ActiveRuntimeInfo {
  active: boolean
  account_id: string
  runtime_label: string
  endpoint: string
  accelerator: string
  assigned_at: string
}

export interface RuntimeStatusResponse {
  selected_runtime: string
  active_runtime: ActiveRuntimeInfo | null
  valid_runtimes: string[]
}

export interface WordToken {
  id?: number
  word_index: number
  word_text: string
  start_ms: number
  end_ms: number
  probability?: number
}

export interface TranscriptSegment {
  id: string
  job_id: string
  segment_index: number
  start_ms: number
  end_ms: number
  raw_asr_text: string
  display_text: string
  is_user_edited: boolean
  avg_logprob?: number | null
  no_speech_prob?: number | null
  compression_ratio?: number | null
  words?: WordToken[]
}

export interface JobRecord {
  id: string
  account_id: string | null
  account_email?: string | null
  account_display_name?: string | null
  original_filename: string
  media_type: string
  original_format: string
  duration_ms: number
  sample_rate: number
  file_size_bytes: number
  drive_upload_folder_id?: string | null
  drive_audio_file_id?: string | null
  drive_export_folder_id?: string | null
  whisper_model: string
  language_override: string | null
  task_type: string
  status: JobStatus
  current_stage: string
  progress_pct: number
  detected_language: string | null
  detected_language_prob: number | null
  error_message: string | null
  created_at: string
  started_at?: string | null
  completed_at?: string | null
  active_runtime?: ActiveRuntimeInfo | null
}

export interface PeaksPayload {
  version: number
  channels: number
  sample_rate: number
  samples_per_pixel: number
  duration_ms: number
  peaks: number[]
}

export interface LocalStagedSession {
  kind: 'local'
  id: string
  filename: string
  file: File
  objectUrl: string
  durationMs: number
  status: 'UPLOADING'
  uploadProgressPct: number
  stageText: string
  errorMessage: string | null
}

export interface RemoteSession {
  kind: 'remote'
  id: string
  filename: string
  job: JobRecord
}

export type SessionItem = LocalStagedSession | RemoteSession

export interface ConfirmDialogState {
  title: string
  message: string
  confirmLabel: string
  cancelLabel?: string
  tone?: 'danger' | 'warning' | 'primary'
  onConfirm: () => void | Promise<void>
}
