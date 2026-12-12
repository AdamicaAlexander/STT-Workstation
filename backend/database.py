import difflib
import json
import re
import shutil
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from cryptography.fernet import Fernet

from backend.config import DATABASE_PATH, DERIVED_FERNET_KEY, MEDIA_CACHE_DIR

_FERNET = Fernet(DERIVED_FERNET_KEY)

VALID_WHISPER_MODELS = (
    "large-v3-turbo",
    "large-v3",
    "medium",
    "small",
    "base",
    "tiny",
)

VALID_COLAB_RUNTIMES = (
    "CPU (Free)",
    "GPU - T4 16GB VRAM (Free)",
    "GPU - L4 24GB VRAM (Pro)",
    "GPU - A100 40GB VRAM (Pro)",
    "GPU - A100 80GB VRAM (Pro)",
    "GPU - G4 96GB VRAM (Pro+)",
    "GPU - H100 80GB VRAM (Pro+)",
)
DEFAULT_COLAB_RUNTIME = "GPU - T4 16GB VRAM (Free)"


def encrypt_secret(plaintext: str) -> str:
    if not plaintext:
        return ""
    return _FERNET.encrypt(plaintext.encode("utf-8")).decode("ascii")


def decrypt_secret(ciphertext: str) -> str:
    if not ciphertext:
        return ""
    return _FERNET.decrypt(ciphertext.encode("ascii")).decode("utf-8")


SCHEMA_DDL = """
PRAGMA journal_mode = WAL;
PRAGMA synchronous = NORMAL;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS google_accounts (
    id TEXT PRIMARY KEY,
    email TEXT NOT NULL UNIQUE,
    display_name TEXT,
    avatar_url TEXT,
    encrypted_access_token TEXT NOT NULL,
    encrypted_refresh_token TEXT NOT NULL,
    token_expiry_utc DATETIME NOT NULL,
    gcp_project_id TEXT,
    drive_folder_map_json TEXT NOT NULL,
    quota_total_bytes INTEGER DEFAULT 0,
    quota_used_bytes INTEGER DEFAULT 0,
    colab_tier TEXT,
    colab_compute_units REAL,
    colab_eligible_gpus_json TEXT,
    last_worker_heartbeat_utc DATETIME,
    last_worker_gpu_name TEXT,
    is_active INTEGER NOT NULL DEFAULT 0 CHECK (is_active IN (0, 1)),
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_google_accounts_active ON google_accounts(is_active);

CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    account_id TEXT REFERENCES google_accounts(id) ON DELETE SET NULL,
    batch_id TEXT,
    original_filename TEXT NOT NULL,
    media_type TEXT NOT NULL CHECK (media_type IN ('audio', 'video')),
    original_format TEXT NOT NULL,
    duration_ms INTEGER NOT NULL,
    sample_rate INTEGER NOT NULL DEFAULT 44100,
    file_size_bytes INTEGER NOT NULL,
    local_norm_audio_path TEXT NOT NULL,
    local_vocals_audio_path TEXT,
    local_peaks_json_path TEXT NOT NULL,
    drive_job_folder_id TEXT,
    drive_upload_folder_id TEXT,
    drive_audio_file_id TEXT,
    drive_export_folder_id TEXT,

    whisper_model TEXT NOT NULL DEFAULT 'large-v3-turbo',
    language_override TEXT,
    task_type TEXT NOT NULL DEFAULT 'transcribe',
    enable_demucs INTEGER NOT NULL DEFAULT 0,
    enable_diarization INTEGER NOT NULL DEFAULT 0,
    enable_llm_polish INTEGER NOT NULL DEFAULT 0,

    status TEXT NOT NULL DEFAULT 'LOCAL_ONLY',
    current_stage TEXT NOT NULL DEFAULT 'Opened locally. Ready to upload.',
    progress_pct REAL NOT NULL DEFAULT 0.0,
    eta_seconds INTEGER,
    detected_language TEXT,
    detected_language_prob REAL,
    error_message TEXT,
    retry_count INTEGER NOT NULL DEFAULT 0,

    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    started_at DATETIME,
    completed_at DATETIME
);

CREATE INDEX IF NOT EXISTS idx_jobs_account_status ON jobs(account_id, status);

CREATE TABLE IF NOT EXISTS segments (
    id TEXT PRIMARY KEY,
    job_id TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    segment_index INTEGER NOT NULL,
    start_ms INTEGER NOT NULL,
    end_ms INTEGER NOT NULL,
    speaker_label TEXT,
    raw_asr_text TEXT NOT NULL,
    llm_polished_text TEXT,
    display_text TEXT NOT NULL,
    is_user_edited INTEGER NOT NULL DEFAULT 0 CHECK (is_user_edited IN (0, 1)),
    avg_logprob REAL,
    no_speech_prob REAL,
    compression_ratio REAL,
    llm_flagged INTEGER NOT NULL DEFAULT 0,
    llm_flag_reason TEXT,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(job_id, segment_index)
);

CREATE INDEX IF NOT EXISTS idx_segments_job_time ON segments(job_id, start_ms, end_ms);

CREATE TABLE IF NOT EXISTS words (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    segment_id TEXT NOT NULL REFERENCES segments(id) ON DELETE CASCADE,
    job_id TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    word_index INTEGER NOT NULL,
    word_text TEXT NOT NULL,
    start_ms INTEGER NOT NULL,
    end_ms INTEGER NOT NULL,
    probability REAL NOT NULL DEFAULT 1.0,
    speaker_label TEXT
);

CREATE INDEX IF NOT EXISTS idx_words_segment ON words(segment_id, word_index);
CREATE INDEX IF NOT EXISTS idx_words_job_time ON words(job_id, start_ms);
"""


class DatabaseManager:
    def __init__(self, db_path: Path = DATABASE_PATH):
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self.init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=30.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.execute("PRAGMA foreign_keys = ON;")
        return conn

    def init_db(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(SCHEMA_DDL)

            # Ensure at least one account is marked active
            active_left = conn.execute("SELECT id FROM google_accounts WHERE is_active = 1").fetchone()
            if not active_left:
                first = conn.execute("SELECT id FROM google_accounts ORDER BY created_at ASC, rowid ASC LIMIT 1").fetchone()
                if first:
                    conn.execute("UPDATE google_accounts SET is_active = 1 WHERE id = ?", (first["id"],))

            # Migrate legacy jobs table if account_id was previously NOT NULL
            cols = conn.execute("PRAGMA table_info(jobs)").fetchall()
            acct_col = next((c for c in cols if c["name"] == "account_id"), None)
            if acct_col and int(acct_col["notnull"]) == 1:
                conn.commit()
                conn.execute("PRAGMA foreign_keys = OFF;")
                conn.executescript(
                    """
                    CREATE TABLE jobs_new (
                        id TEXT PRIMARY KEY,
                        account_id TEXT REFERENCES google_accounts(id) ON DELETE SET NULL,
                        batch_id TEXT,
                        original_filename TEXT NOT NULL,
                        media_type TEXT NOT NULL CHECK (media_type IN ('audio', 'video')),
                        original_format TEXT NOT NULL,
                        duration_ms INTEGER NOT NULL,
                        sample_rate INTEGER NOT NULL DEFAULT 44100,
                        file_size_bytes INTEGER NOT NULL,
                        local_norm_audio_path TEXT NOT NULL,
                        local_vocals_audio_path TEXT,
                        local_peaks_json_path TEXT NOT NULL,
                        drive_job_folder_id TEXT,
                        whisper_model TEXT NOT NULL DEFAULT 'large-v3-turbo',
                        language_override TEXT,
                        task_type TEXT NOT NULL DEFAULT 'transcribe',
                        enable_demucs INTEGER NOT NULL DEFAULT 0,
                        enable_diarization INTEGER NOT NULL DEFAULT 0,
                        enable_llm_polish INTEGER NOT NULL DEFAULT 0,
                        status TEXT NOT NULL DEFAULT 'UPLOADED',
                        current_stage TEXT NOT NULL DEFAULT 'Ready to transcribe.',
                        progress_pct REAL NOT NULL DEFAULT 0.0,
                        eta_seconds INTEGER,
                        detected_language TEXT,
                        detected_language_prob REAL,
                        error_message TEXT,
                        retry_count INTEGER NOT NULL DEFAULT 0,
                        created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                        started_at DATETIME,
                        completed_at DATETIME
                    );
                    INSERT INTO jobs_new (
                        id, account_id, batch_id, original_filename, media_type, original_format,
                        duration_ms, sample_rate, file_size_bytes, local_norm_audio_path,
                        local_vocals_audio_path, local_peaks_json_path, drive_job_folder_id,
                        whisper_model, language_override, task_type, enable_demucs,
                        enable_diarization, enable_llm_polish, status, current_stage,
                        progress_pct, eta_seconds, detected_language, detected_language_prob,
                        error_message, retry_count, created_at, started_at, completed_at
                    )
                    SELECT
                        id, account_id, batch_id, original_filename, media_type, original_format,
                        duration_ms, sample_rate, file_size_bytes, local_norm_audio_path,
                        local_vocals_audio_path, local_peaks_json_path, drive_job_folder_id,
                        whisper_model, language_override, task_type, enable_demucs,
                        enable_diarization, enable_llm_polish, status, current_stage,
                        progress_pct, eta_seconds, detected_language, detected_language_prob,
                        error_message, retry_count, created_at, started_at, completed_at
                    FROM jobs;
                    DROP TABLE jobs;
                    ALTER TABLE jobs_new RENAME TO jobs;
                    CREATE INDEX IF NOT EXISTS idx_jobs_account_status ON jobs(account_id, status);
                    """
                )
                conn.execute("PRAGMA foreign_keys = ON;")

            acct_cols = {c["name"] for c in conn.execute("PRAGMA table_info(google_accounts)").fetchall()}
            if "gcp_project_id" not in acct_cols:
                conn.execute("ALTER TABLE google_accounts ADD COLUMN gcp_project_id TEXT")
            if "colab_tier" not in acct_cols:
                conn.execute("ALTER TABLE google_accounts ADD COLUMN colab_tier TEXT")
            if "colab_compute_units" not in acct_cols:
                conn.execute("ALTER TABLE google_accounts ADD COLUMN colab_compute_units REAL")
            if "colab_eligible_gpus_json" not in acct_cols:
                conn.execute("ALTER TABLE google_accounts ADD COLUMN colab_eligible_gpus_json TEXT")

            job_cols = {c["name"] for c in conn.execute("PRAGMA table_info(jobs)").fetchall()}
            if "drive_upload_folder_id" not in job_cols:
                conn.execute("ALTER TABLE jobs ADD COLUMN drive_upload_folder_id TEXT")
            if "drive_audio_file_id" not in job_cols:
                conn.execute("ALTER TABLE jobs ADD COLUMN drive_audio_file_id TEXT")
            if "drive_export_folder_id" not in job_cols:
                conn.execute("ALTER TABLE jobs ADD COLUMN drive_export_folder_id TEXT")

            conn.execute(
                """
                UPDATE jobs
                SET status = 'LOCAL_ONLY',
                    current_stage = 'Opened locally. Ready to upload.',
                    progress_pct = 0.0
                WHERE status = 'UPLOADED'
                  AND (drive_audio_file_id IS NULL OR drive_audio_file_id = '')
                """
            )

            # Recover any jobs that were in flight when the server last stopped
            conn.execute(
                """
                UPDATE jobs
                SET status = 'LOCAL_ONLY',
                    current_stage = 'Upload interrupted by server restart. Ready to upload.',
                    progress_pct = 0.0,
                    drive_upload_folder_id = NULL,
                    drive_audio_file_id = NULL
                WHERE status = 'UPLOADING'
                """
            )
            conn.execute(
                """
                UPDATE jobs
                SET status = 'FAILED',
                    current_stage = 'Interrupted by server restart.',
                    error_message = 'Transcription was interrupted when the server restarted. Click Transcribe to run again.',
                    progress_pct = 0.0
                WHERE status IN ('PROCESSING_COLAB', 'SYNCING_RESULTS')
                """
            )
            conn.commit()

    def _sanitize_account_row(self, r: sqlite3.Row) -> Dict[str, Any]:
        d = dict(r)
        d.pop("encrypted_access_token", None)
        d.pop("encrypted_refresh_token", None)
        d["drive_folder_map"] = json.loads(d.pop("drive_folder_map_json", "{}") or "{}")
        d["is_active"] = bool(d["is_active"])
        proj = (d.get("gcp_project_id") or "").strip()
        d["gcp_project_id"] = proj or None
        d["drive_configured"] = bool(proj)
        raw_gpus = d.pop("colab_eligible_gpus_json", None)
        if raw_gpus:
            try:
                parsed_gpus = json.loads(raw_gpus)
                d["colab_eligible_gpus"] = parsed_gpus if isinstance(parsed_gpus, list) else None
            except Exception:
                d["colab_eligible_gpus"] = None
        else:
            d["colab_eligible_gpus"] = None
        return d

    def list_accounts(self) -> List[Dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM google_accounts ORDER BY created_at ASC, rowid ASC"
            ).fetchall()
            return [self._sanitize_account_row(r) for r in rows]

    def get_active_account(self) -> Optional[Dict[str, Any]]:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM google_accounts WHERE is_active = 1 LIMIT 1"
            ).fetchone()
            if not row:
                row = conn.execute("SELECT * FROM google_accounts ORDER BY created_at ASC, rowid ASC LIMIT 1").fetchone()
            return dict(row) if row else None

    def get_account_by_id(self, account_id: str) -> Optional[Dict[str, Any]]:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM google_accounts WHERE id = ?", (account_id,)).fetchone()
            return dict(row) if row else None

    def upsert_oauth_account(
        self,
        email: str,
        display_name: str,
        avatar_url: Optional[str],
        access_token: str,
        refresh_token: str,
        token_expiry_utc: str,
        drive_folder_map: Dict[str, str],
        quota_total_bytes: int = 0,
        quota_used_bytes: int = 0,
        gpu_name: str = DEFAULT_COLAB_RUNTIME,
    ) -> Dict[str, Any]:
        with self._lock, self._connect() as conn:
            existing = conn.execute(
                """
                SELECT id, quota_total_bytes, quota_used_bytes, last_worker_gpu_name,
                       gcp_project_id, drive_folder_map_json
                FROM google_accounts WHERE email = ?
                """,
                (email,),
            ).fetchone()
            acct_id = existing["id"] if existing else f"acct-{uuid.uuid4().hex[:12]}"
            now_iso = datetime.now(timezone.utc).isoformat()
            q_total = quota_total_bytes if quota_total_bytes > 0 else (existing["quota_total_bytes"] if existing else 0)
            q_used = quota_used_bytes if quota_total_bytes > 0 else (existing["quota_used_bytes"] if existing else 0)
            runtime_val = gpu_name or (existing["last_worker_gpu_name"] if existing else DEFAULT_COLAB_RUNTIME)
            existing_proj = (existing["gcp_project_id"] if existing else None) or None
            existing_map_json = (
                existing["drive_folder_map_json"]
                if existing and existing["drive_folder_map_json"]
                else json.dumps(drive_folder_map)
            )

            conn.execute("UPDATE google_accounts SET is_active = 0")
            if existing:
                conn.execute(
                    """
                    UPDATE google_accounts
                    SET display_name = ?, avatar_url = ?,
                        encrypted_access_token = ?, encrypted_refresh_token = ?,
                        token_expiry_utc = ?, drive_folder_map_json = ?,
                        quota_total_bytes = ?, quota_used_bytes = ?,
                        last_worker_heartbeat_utc = ?, last_worker_gpu_name = ?,
                        is_active = 1, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        display_name, avatar_url,
                        encrypt_secret(access_token), encrypt_secret(refresh_token),
                        token_expiry_utc, existing_map_json,
                        q_total, q_used,
                        now_iso, runtime_val, now_iso, acct_id,
                    ),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO google_accounts (
                        id, email, display_name, avatar_url,
                        encrypted_access_token, encrypted_refresh_token, token_expiry_utc,
                        gcp_project_id, drive_folder_map_json, quota_total_bytes, quota_used_bytes,
                        last_worker_heartbeat_utc, last_worker_gpu_name, is_active, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
                    """,
                    (
                        acct_id, email, display_name, avatar_url,
                        encrypt_secret(access_token), encrypt_secret(refresh_token),
                        token_expiry_utc, existing_proj, json.dumps(drive_folder_map),
                        q_total, q_used,
                        now_iso, runtime_val, now_iso,
                    ),
                )
            conn.commit()
        return self.get_account_by_id(acct_id)  # type: ignore

    def update_account_drive_config(
        self,
        account_id: str,
        gcp_project_id: Optional[str],
        drive_folder_map: Optional[Dict[str, str]] = None,
        quota_total_bytes: Optional[int] = None,
        quota_used_bytes: Optional[int] = None,
    ) -> Optional[Dict[str, Any]]:
        now_iso = datetime.now(timezone.utc).isoformat()
        clean_proj = (gcp_project_id or "").strip() or None
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT id FROM google_accounts WHERE id = ?", (account_id,)).fetchone()
            if not row:
                return None
            fields = ["gcp_project_id = ?", "updated_at = ?"]
            params: List[Any] = [clean_proj, now_iso]
            if drive_folder_map is not None:
                fields.append("drive_folder_map_json = ?")
                params.append(json.dumps(drive_folder_map))
            if quota_total_bytes is not None:
                fields.append("quota_total_bytes = ?")
                params.append(max(0, int(quota_total_bytes)))
            if quota_used_bytes is not None:
                fields.append("quota_used_bytes = ?")
                params.append(max(0, int(quota_used_bytes)))
            params.append(account_id)
            conn.execute(f"UPDATE google_accounts SET {', '.join(fields)} WHERE id = ?", params)
            conn.commit()
            updated = conn.execute("SELECT * FROM google_accounts WHERE id = ?", (account_id,)).fetchone()
            return self._sanitize_account_row(updated) if updated else None

    def update_account_access_token(
        self,
        account_id: str,
        access_token: str,
        token_expiry_utc: str,
    ) -> None:
        now_iso = datetime.now(timezone.utc).isoformat()
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                UPDATE google_accounts
                SET encrypted_access_token = ?, token_expiry_utc = ?, updated_at = ?
                WHERE id = ?
                """,
                (encrypt_secret(access_token), token_expiry_utc, now_iso, account_id),
            )
            conn.commit()

    def update_account_drive_folder_map(self, account_id: str, drive_folder_map: Dict[str, str]) -> None:
        now_iso = datetime.now(timezone.utc).isoformat()
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE google_accounts SET drive_folder_map_json = ?, updated_at = ? WHERE id = ?",
                (json.dumps(drive_folder_map), now_iso, account_id),
            )
            conn.commit()

    def update_account_drive_quota(self, account_id: str, total_bytes: int, used_bytes: int) -> None:
        if total_bytes < 0:
            return
        now_iso = datetime.now(timezone.utc).isoformat()
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE google_accounts SET quota_total_bytes = ?, quota_used_bytes = ?, updated_at = ? WHERE id = ?",
                (int(total_bytes), int(max(0, used_bytes)), now_iso, account_id),
            )
            conn.commit()

    def update_account_colab_info(
        self,
        account_id: str,
        colab_tier: Optional[str],
        colab_compute_units: Optional[float],
        colab_eligible_gpus: Optional[List[str]],
    ) -> None:
        now_iso = datetime.now(timezone.utc).isoformat()
        gpus_json = json.dumps(colab_eligible_gpus) if colab_eligible_gpus is not None else None
        cu_val = round(float(colab_compute_units), 2) if colab_compute_units is not None else None
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                UPDATE google_accounts
                SET colab_tier = ?,
                    colab_compute_units = ?,
                    colab_eligible_gpus_json = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (colab_tier, cu_val, gpus_json, now_iso, account_id),
            )
            conn.commit()

    def update_account_runtime_label(self, account_id: str, runtime_label: str) -> None:
        now_iso = datetime.now(timezone.utc).isoformat()
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE google_accounts SET last_worker_gpu_name = ?, updated_at = ? WHERE id = ?",
                (runtime_label, now_iso, account_id),
            )
            conn.commit()

    def activate_account(self, account_id: str) -> Optional[Dict[str, Any]]:
        with self._lock, self._connect() as conn:
            target = conn.execute("SELECT id FROM google_accounts WHERE id = ?", (account_id,)).fetchone()
            if not target:
                return None
            now_iso = datetime.now(timezone.utc).isoformat()
            conn.execute("UPDATE google_accounts SET is_active = 0")
            conn.execute(
                "UPDATE google_accounts SET is_active = 1, updated_at = ? WHERE id = ?",
                (now_iso, account_id),
            )
            conn.commit()
        for a in self.list_accounts():
            if a["id"] == account_id:
                return a
        return None

    def delete_account(self, account_id: str) -> bool:
        with self._lock, self._connect() as conn:
            # Unlink sessions locally without deleting user audio/transcripts or Google Drive files.
            # Clear Drive IDs for jobs that belonged to this removed account so they can be uploaded
            # cleanly under another account if needed.
            conn.execute(
                """
                UPDATE jobs
                SET account_id = NULL,
                    drive_upload_folder_id = NULL,
                    drive_audio_file_id = NULL,
                    drive_export_folder_id = NULL,
                    status = CASE WHEN status = 'UPLOADED' THEN 'LOCAL_ONLY' ELSE status END,
                    current_stage = CASE
                        WHEN status = 'UPLOADED' THEN 'Opened locally. Ready to upload.'
                        ELSE current_stage
                    END,
                    progress_pct = CASE WHEN status = 'UPLOADED' THEN 0.0 ELSE progress_pct END
                WHERE account_id = ?
                """,
                (account_id,),
            )
            cur = conn.execute("DELETE FROM google_accounts WHERE id = ?", (account_id,))
            if cur.rowcount == 0:
                return False
            active_left = conn.execute("SELECT id FROM google_accounts WHERE is_active = 1").fetchone()
            if not active_left:
                first = conn.execute("SELECT id FROM google_accounts ORDER BY created_at ASC, rowid ASC LIMIT 1").fetchone()
                if first:
                    conn.execute("UPDATE google_accounts SET is_active = 1 WHERE id = ?", (first["id"],))
            conn.commit()
            return True

    # --- Job / Session Operations ---
    def create_job(
        self,
        job_id: str,
        account_id: Optional[str],
        original_filename: str,
        media_type: str,
        original_format: str,
        duration_ms: int,
        sample_rate: int,
        file_size_bytes: int,
        local_norm_audio_path: str,
        local_peaks_json_path: str,
        whisper_model: str = "large-v3-turbo",
        language_override: Optional[str] = None,
        initial_status: str = "LOCAL_ONLY",
    ) -> Dict[str, Any]:
        now_iso = datetime.now(timezone.utc).isoformat()
        if initial_status == "LOCAL_ONLY":
            stage_msg = "Opened locally. Ready to upload."
        elif initial_status == "UPLOADED":
            stage_msg = "Uploaded to Google Drive. Ready to transcribe."
        else:
            stage_msg = "Queued for transcription."
        pct_val = 0.0
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO jobs (
                    id, account_id, original_filename, media_type, original_format,
                    duration_ms, sample_rate, file_size_bytes, local_norm_audio_path, local_peaks_json_path,
                    whisper_model, language_override, task_type,
                    status, current_stage, progress_pct,
                    detected_language, detected_language_prob, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'transcribe', ?, ?, ?, NULL, NULL, ?)
                """,
                (
                    job_id, account_id, original_filename, media_type, original_format,
                    duration_ms, sample_rate, file_size_bytes, local_norm_audio_path, local_peaks_json_path,
                    whisper_model, language_override or None,
                    initial_status, stage_msg, pct_val, now_iso,
                ),
            )
            conn.commit()
        return self.get_job(job_id)  # type: ignore

    def mark_job_uploading(
        self,
        job_id: str,
        account_id: str,
        reset_for_relink: bool = False,
    ) -> Optional[Dict[str, Any]]:
        with self._lock, self._connect() as conn:
            job = conn.execute("SELECT id FROM jobs WHERE id = ?", (job_id,)).fetchone()
            if not job:
                return None
            if reset_for_relink:
                conn.execute("DELETE FROM words WHERE job_id = ?", (job_id,))
                conn.execute("DELETE FROM segments WHERE job_id = ?", (job_id,))
                conn.execute(
                    """
                    UPDATE jobs
                    SET account_id = ?,
                        drive_upload_folder_id = NULL,
                        drive_audio_file_id = NULL,
                        drive_export_folder_id = NULL,
                        detected_language = NULL,
                        detected_language_prob = NULL,
                        completed_at = NULL,
                        status = 'UPLOADING',
                        current_stage = 'Preparing Google Drive upload...',
                        progress_pct = 1.0,
                        error_message = NULL
                    WHERE id = ?
                    """,
                    (account_id, job_id),
                )
            else:
                conn.execute(
                    """
                    UPDATE jobs
                    SET account_id = ?,
                        status = 'UPLOADING',
                        current_stage = 'Preparing Google Drive upload...',
                        progress_pct = 1.0,
                        error_message = NULL
                    WHERE id = ?
                    """,
                    (account_id, job_id),
                )
            conn.commit()
        return self.get_job(job_id)

    def update_job_drive_refs(
        self,
        job_id: str,
        account_id: Optional[str] = None,
        drive_upload_folder_id: Optional[str] = None,
        drive_audio_file_id: Optional[str] = None,
        drive_export_folder_id: Optional[str] = None,
        clear_upload_refs: bool = False,
    ) -> Optional[Dict[str, Any]]:
        fields: List[str] = []
        params: List[Any] = []
        if clear_upload_refs:
            fields.extend([
                "drive_upload_folder_id = NULL",
                "drive_audio_file_id = NULL",
            ])
        else:
            if drive_upload_folder_id is not None:
                fields.append("drive_upload_folder_id = ?")
                params.append(drive_upload_folder_id)
            if drive_audio_file_id is not None:
                fields.append("drive_audio_file_id = ?")
                params.append(drive_audio_file_id)
        if drive_export_folder_id is not None:
            fields.append("drive_export_folder_id = ?")
            params.append(drive_export_folder_id)
        if account_id is not None:
            fields.append("account_id = ?")
            params.append(account_id)
        if not fields:
            return self.get_job(job_id)
        params.append(job_id)
        with self._lock, self._connect() as conn:
            conn.execute(f"UPDATE jobs SET {', '.join(fields)} WHERE id = ?", params)
            conn.commit()
        return self.get_job(job_id)

    def configure_and_mark_job_starting(
        self,
        job_id: str,
        whisper_model: Optional[str] = None,
        language_override: Optional[str] = None,
        account_id: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        now_iso = datetime.now(timezone.utc).isoformat()
        with self._lock, self._connect() as conn:
            job = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
            if not job:
                return None
            model_val = whisper_model if whisper_model in VALID_WHISPER_MODELS else job["whisper_model"]
            lang_val = (
                (None if language_override in ("auto", "") else language_override)
                if language_override is not None
                else job["language_override"]
            )
            acct_val = account_id if account_id else job["account_id"]

            # Clear previous transcript segments/words and reset detected_language while running
            conn.execute("DELETE FROM words WHERE job_id = ?", (job_id,))
            conn.execute("DELETE FROM segments WHERE job_id = ?", (job_id,))
            conn.execute(
                """
                UPDATE jobs
                SET account_id = ?, whisper_model = ?, language_override = ?,
                    status = 'PROCESSING_COLAB', current_stage = 'Starting Colab runtime...',
                    progress_pct = 2.0,
                    detected_language = NULL, detected_language_prob = NULL,
                    error_message = NULL, started_at = ?, completed_at = NULL
                WHERE id = ?
                """,
                (acct_val, model_val, lang_val, now_iso, job_id),
            )
            conn.commit()
        return self.get_job(job_id)

    def _cleanup_job_disk_artifacts(self, job_id: str, account_id: Optional[str] = None) -> None:
        shutil.rmtree(MEDIA_CACHE_DIR / job_id, ignore_errors=True)

    def delete_job(self, job_id: str) -> bool:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT id, account_id FROM jobs WHERE id = ?", (job_id,)).fetchone()
            if not row:
                return False
            acct_id = row["account_id"]
            conn.execute("DELETE FROM words WHERE job_id = ?", (job_id,))
            conn.execute("DELETE FROM segments WHERE job_id = ?", (job_id,))
            conn.execute("DELETE FROM jobs WHERE id = ?", (job_id,))
            conn.commit()
        self._cleanup_job_disk_artifacts(job_id, acct_id)
        return True

    def clear_all_jobs(self, account_id: Optional[str] = None) -> int:
        with self._lock, self._connect() as conn:
            if account_id:
                rows = conn.execute("SELECT id, account_id FROM jobs WHERE account_id = ?", (account_id,)).fetchall()
            else:
                rows = conn.execute("SELECT id, account_id FROM jobs").fetchall()
            for r in rows:
                jid = r["id"]
                conn.execute("DELETE FROM words WHERE job_id = ?", (jid,))
                conn.execute("DELETE FROM segments WHERE job_id = ?", (jid,))
                conn.execute("DELETE FROM jobs WHERE id = ?", (jid,))
                self._cleanup_job_disk_artifacts(jid, r["account_id"])
            conn.commit()
            return len(rows)

    def update_job_telemetry(
        self,
        job_id: str,
        status: Optional[str] = None,
        current_stage: Optional[str] = None,
        progress_pct: Optional[float] = None,
        detected_language: Optional[str] = None,
        detected_language_prob: Optional[float] = None,
        error_message: Optional[str] = None,
        completed: bool = False,
    ) -> Optional[Dict[str, Any]]:
        fields = []
        params: List[Any] = []
        if status is not None:
            fields.append("status = ?")
            params.append(status)
        if current_stage is not None:
            fields.append("current_stage = ?")
            params.append(current_stage)
        if progress_pct is not None:
            fields.append("progress_pct = ?")
            params.append(round(float(progress_pct), 1))
        if detected_language is not None:
            fields.append("detected_language = ?")
            params.append(detected_language)
        if detected_language_prob is not None:
            fields.append("detected_language_prob = ?")
            params.append(float(detected_language_prob))
        if error_message is not None:
            fields.append("error_message = ?")
            params.append(error_message)
        if completed:
            fields.append("completed_at = ?")
            params.append(datetime.now(timezone.utc).isoformat())

        if not fields:
            return self.get_job(job_id)

        params.append(job_id)
        with self._lock, self._connect() as conn:
            conn.execute(f"UPDATE jobs SET {', '.join(fields)} WHERE id = ?", params)
            conn.commit()
        return self.get_job(job_id)

    def get_job(self, job_id: str) -> Optional[Dict[str, Any]]:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                """
                SELECT j.*, a.email AS account_email, a.display_name AS account_display_name,
                       a.last_worker_gpu_name AS worker_gpu_name
                FROM jobs j
                LEFT JOIN google_accounts a ON j.account_id = a.id
                WHERE j.id = ?
                """,
                (job_id,),
            ).fetchone()
            return dict(row) if row else None

    def list_jobs(self, account_id: Optional[str] = None, limit: int = 50) -> List[Dict[str, Any]]:
        with self._lock, self._connect() as conn:
            if account_id:
                rows = conn.execute(
                    """
                    SELECT j.*, a.email AS account_email, a.display_name AS account_display_name,
                           a.last_worker_gpu_name AS worker_gpu_name
                    FROM jobs j
                    LEFT JOIN google_accounts a ON j.account_id = a.id
                    WHERE j.account_id = ?
                    ORDER BY j.created_at DESC LIMIT ?
                    """,
                    (account_id, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT j.*, a.email AS account_email, a.display_name AS account_display_name,
                           a.last_worker_gpu_name AS worker_gpu_name
                    FROM jobs j
                    LEFT JOIN google_accounts a ON j.account_id = a.id
                    ORDER BY j.created_at DESC LIMIT ?
                    """,
                    (limit,),
                ).fetchall()
            return [dict(r) for r in rows]

    # --- Transcript Segments & Words Persistence ---
    def save_job_transcript(
        self,
        job_id: str,
        detected_language: str,
        detected_language_prob: float,
        segments: List[Dict[str, Any]],
    ) -> None:
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM words WHERE job_id = ?", (job_id,))
            conn.execute("DELETE FROM segments WHERE job_id = ?", (job_id,))

            for idx, seg in enumerate(segments):
                seg_id = seg.get("id") or f"seg-{uuid.uuid4().hex[:12]}"
                raw_text = seg.get("raw_asr_text") or seg.get("text") or ""
                display = seg.get("display_text") or raw_text

                conn.execute(
                    """
                    INSERT INTO segments (
                        id, job_id, segment_index, start_ms, end_ms,
                        raw_asr_text, display_text, is_user_edited,
                        avg_logprob, no_speech_prob, compression_ratio
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?)
                    """,
                    (
                        seg_id,
                        job_id,
                        idx,
                        int(seg["start_ms"]),
                        int(seg["end_ms"]),
                        raw_text,
                        display,
                        float(seg["avg_logprob"]) if seg.get("avg_logprob") is not None else None,
                        float(seg["no_speech_prob"]) if seg.get("no_speech_prob") is not None else None,
                        float(seg["compression_ratio"]) if seg.get("compression_ratio") is not None else None,
                    ),
                )

                words = seg.get("words", [])
                for w_idx, w in enumerate(words):
                    conn.execute(
                        """
                        INSERT INTO words (
                            segment_id, job_id, word_index, word_text, start_ms, end_ms, probability
                        ) VALUES (?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            seg_id,
                            job_id,
                            w_idx,
                            w["word_text"],
                            int(w["start_ms"]),
                            int(w["end_ms"]),
                            float(w["probability"]) if w.get("probability") is not None else 1.0,
                        ),
                    )

            conn.execute(
                """
                UPDATE jobs
                SET status = 'COMPLETED',
                    current_stage = 'Transcription complete.',
                    progress_pct = 100.0,
                    detected_language = ?,
                    detected_language_prob = ?,
                    completed_at = ?
                WHERE id = ?
                """,
                (
                    detected_language,
                    detected_language_prob,
                    datetime.now(timezone.utc).isoformat(),
                    job_id,
                ),
            )
            conn.commit()

    def get_job_transcript(self, job_id: str) -> List[Dict[str, Any]]:
        with self._lock, self._connect() as conn:
            seg_rows = conn.execute(
                "SELECT * FROM segments WHERE job_id = ? ORDER BY segment_index ASC",
                (job_id,),
            ).fetchall()
            word_rows = conn.execute(
                "SELECT * FROM words WHERE job_id = ? ORDER BY segment_id, word_index ASC",
                (job_id,),
            ).fetchall()

            words_by_seg: Dict[str, List[Dict[str, Any]]] = {}
            for wr in word_rows:
                wd = dict(wr)
                words_by_seg.setdefault(wd["segment_id"], []).append(wd)

            segments: List[Dict[str, Any]] = []
            for sr in seg_rows:
                sd = dict(sr)
                sd["is_user_edited"] = bool(sd["is_user_edited"])
                sd["words"] = words_by_seg.get(sd["id"], [])
                segments.append(sd)
            return segments

    def update_segment_in_place(
        self,
        job_id: str,
        segment_id: str,
        display_text: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        with self._lock, self._connect() as conn:
            seg_row = conn.execute(
                "SELECT * FROM segments WHERE id = ? AND job_id = ?",
                (segment_id, job_id),
            ).fetchone()
            if not seg_row:
                return None

            seg = dict(seg_row)
            new_text = display_text.strip() if display_text is not None else seg["display_text"]
            now_iso = datetime.now(timezone.utc).isoformat()

            conn.execute(
                """
                UPDATE segments
                SET display_text = ?, is_user_edited = 1, updated_at = ?
                WHERE id = ? AND job_id = ?
                """,
                (new_text, now_iso, segment_id, job_id),
            )

            if display_text is not None:
                old_words = conn.execute(
                    "SELECT * FROM words WHERE segment_id = ? ORDER BY word_index ASC",
                    (segment_id,),
                ).fetchall()
                reconciled = self._reconcile_words(
                    old_words=[dict(w) for w in old_words],
                    new_text=new_text,
                    seg_start_ms=seg["start_ms"],
                    seg_end_ms=seg["end_ms"],
                )
                conn.execute("DELETE FROM words WHERE segment_id = ?", (segment_id,))
                for idx, w in enumerate(reconciled):
                    conn.execute(
                        """
                        INSERT INTO words (
                            segment_id, job_id, word_index, word_text, start_ms, end_ms, probability
                        ) VALUES (?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            segment_id,
                            job_id,
                            idx,
                            w["word_text"],
                            w["start_ms"],
                            w["end_ms"],
                            w["probability"],
                        ),
                    )
            conn.commit()

        all_segs = self.get_job_transcript(job_id)
        for s in all_segs:
            if s["id"] == segment_id:
                return s
        return None

    @staticmethod
    def _reconcile_words(
        old_words: List[Dict[str, Any]],
        new_text: str,
        seg_start_ms: int,
        seg_end_ms: int,
    ) -> List[Dict[str, Any]]:
        tokens = [t for t in re.split(r"\s+", new_text.strip()) if t]
        if not tokens:
            return []

        old_tokens = [w["word_text"] for w in old_words]
        matcher = difflib.SequenceMatcher(
            None,
            [re.sub(r"\W+", "", t.lower()) for t in old_tokens],
            [re.sub(r"\W+", "", t.lower()) for t in tokens],
        )

        result: List[Optional[Dict[str, Any]]] = [None] * len(tokens)
        for tag, i1, i2, j1, j2 in matcher.get_opcodes():
            if tag == "equal":
                for offset in range(j2 - j1):
                    ow = old_words[i1 + offset]
                    result[j1 + offset] = {
                        "word_text": tokens[j1 + offset],
                        "start_ms": ow["start_ms"],
                        "end_ms": ow["end_ms"],
                        "probability": ow.get("probability", 0.99),
                    }

        idx = 0
        while idx < len(tokens):
            if result[idx] is not None:
                idx += 1
                continue
            span_start = idx
            while idx < len(tokens) and result[idx] is None:
                idx += 1
            span_end = idx

            t_start = result[span_start - 1]["end_ms"] if span_start > 0 and result[span_start - 1] else seg_start_ms
            t_end = result[span_end]["start_ms"] if span_end < len(tokens) and result[span_end] else seg_end_ms
            if t_end <= t_start:
                t_end = t_start + max(100, (span_end - span_start) * 180)

            count = span_end - span_start
            step = max(20, (t_end - t_start) // count)
            for k in range(count):
                w_start = t_start + k * step
                w_end = t_end if k == count - 1 else (w_start + step)
                result[span_start + k] = {
                    "word_text": tokens[span_start + k],
                    "start_ms": int(w_start),
                    "end_ms": int(w_end),
                    "probability": 1.0,
                }

        return [r for r in result if r is not None]


db = DatabaseManager()
