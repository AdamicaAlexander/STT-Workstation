import asyncio
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional

from backend.database import DEFAULT_COLAB_RUNTIME, VALID_COLAB_RUNTIMES, db
from backend.services.colab_runner import ColabRemoteKernelRunner
from backend.services.gdrive_api import (
    DRIVE_ROOT_FOLDER_NAME,
    DriveApiError,
    DriveUploadCancelledError,
    GoogleDriveApiClient,
    make_job_folder_name,
)
from backend.services.google_oauth import GoogleDriveBridge


class PipelineOrchestrator:
    """
    Executes direct Google Drive uploads and hands-free Colab transcription runs:
    - Upload: streams local audio in 2 MiB resumable chunks directly to
      STT Workstation/uploads/<stem> (<short_id>)/<original_filename>.
    - Transcribe: runs faster-whisper on the selected Colab runtime, pulling audio
      straight from Google Drive API v3 and writing <stem>.json to
      STT Workstation/exports/<stem> (<short_id>)/.
    """

    def __init__(self):
        self._subscribers: Dict[str, List[tuple[Optional[asyncio.AbstractEventLoop], asyncio.Queue]]] = {}
        self._lock = threading.Lock()
        self._upload_cancel_events: Dict[str, threading.Event] = {}

    def subscribe(self, job_id: str) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue()
        try:
            loop: Optional[asyncio.AbstractEventLoop] = asyncio.get_running_loop()
        except RuntimeError:
            loop = None
        with self._lock:
            self._subscribers.setdefault(job_id, []).append((loop, q))
        return q

    def unsubscribe(self, job_id: str, q: asyncio.Queue) -> None:
        with self._lock:
            if job_id in self._subscribers:
                remaining = [
                    (lp, item) for (lp, item) in self._subscribers[job_id] if item is not q
                ]
                if remaining:
                    self._subscribers[job_id] = remaining
                else:
                    self._subscribers.pop(job_id, None)

    def publish_event(self, job_id: str, event_type: str, payload: Dict[str, Any]) -> None:
        with self._lock:
            subs = list(self._subscribers.get(job_id, []))
        msg = {"event": event_type, "data": payload}
        for lp, q in subs:
            try:
                if lp is not None and lp.is_running():
                    lp.call_soon_threadsafe(q.put_nowait, msg)
                else:
                    q.put_nowait(msg)
            except Exception:
                pass

    def _emit_job_state(self, job_id: str) -> Optional[Dict[str, Any]]:
        job = db.get_job(job_id)
        if job:
            job = dict(job)
            active_rt = ColabRemoteKernelRunner.get_active_runtime(job.get("account_id"))
            if active_rt:
                job["active_runtime"] = active_rt
            self.publish_event(job_id, "telemetry", job)
        return job

    # --- Direct Google Drive Upload ---
    def start_drive_upload(self, job_id: str, account_id: str) -> None:
        cancel_ev = threading.Event()
        with self._lock:
            self._upload_cancel_events[job_id] = cancel_ev
        thread = threading.Thread(
            target=self._run_drive_upload_thread,
            args=(job_id, account_id, cancel_ev),
            daemon=True,
            name=f"drive-upload-{job_id[:8]}",
        )
        thread.start()

    def cancel_drive_upload(self, job_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            ev = self._upload_cancel_events.get(job_id)
        if ev is not None:
            ev.set()
            return db.get_job(job_id)
        existing = db.get_job(job_id)
        if not existing:
            return None
        if existing["status"] == "UPLOADING":
            updated = db.update_job_telemetry(
                job_id,
                status="LOCAL_ONLY",
                current_stage="Upload canceled. Ready to upload.",
                progress_pct=0.0,
                error_message=None,
            )
            self._emit_job_state(job_id)
            return updated
        return existing

    def _run_drive_upload_thread(
        self,
        job_id: str,
        account_id: str,
        cancel_ev: threading.Event,
    ) -> None:
        created_upload_folder_id: Optional[str] = None
        api_client: Optional[GoogleDriveApiClient] = None
        bridge: Optional[GoogleDriveBridge] = None
        try:
            job = db.get_job(job_id)
            if not job:
                return
            account = db.get_account_by_id(account_id)
            if not account:
                raise DriveApiError("Connected Google account was not found.")

            bridge = GoogleDriveBridge(account)
            api_client = bridge.get_drive_client()

            db.update_job_telemetry(
                job_id,
                status="UPLOADING",
                current_stage=f"Preparing '{DRIVE_ROOT_FOLDER_NAME}/uploads' on Google Drive...",
                progress_pct=2.0,
                error_message=None,
            )
            self._emit_job_state(job_id)

            if cancel_ev.is_set():
                raise DriveUploadCancelledError("Upload canceled by user.")

            folders = bridge.ensure_workspace_folders(client=api_client)
            job_folder_name = make_job_folder_name(job["original_filename"], job_id)
            created_upload_folder_id = api_client.find_or_create_folder(
                job_folder_name,
                parent_id=folders["uploads_id"],
            )
            db.update_job_drive_refs(
                job_id=job_id,
                account_id=account_id,
                drive_upload_folder_id=created_upload_folder_id,
            )

            if cancel_ev.is_set():
                raise DriveUploadCancelledError("Upload canceled by user.")

            local_audio_path = Path(job["local_norm_audio_path"])
            original_filename = job["original_filename"]

            db.update_job_telemetry(
                job_id,
                status="UPLOADING",
                current_stage="Uploading to Google Drive...",
                progress_pct=3.0,
            )
            self._emit_job_state(job_id)

            def _on_chunk_progress(pct: float, _uploaded: int, _total: int) -> None:
                scaled_pct = min(99.0, max(3.0, round(3.0 + pct * 0.95, 1)))
                db.update_job_telemetry(
                    job_id,
                    status="UPLOADING",
                    current_stage="Uploading to Google Drive...",
                    progress_pct=scaled_pct,
                )
                self._emit_job_state(job_id)

            uploaded_file = api_client.resumable_upload_file(
                local_path=local_audio_path,
                filename=original_filename,
                parent_folder_id=created_upload_folder_id,
                progress_cb=_on_chunk_progress,
                cancel_event=cancel_ev,
            )

            db.update_job_drive_refs(
                job_id=job_id,
                account_id=account_id,
                drive_upload_folder_id=created_upload_folder_id,
                drive_audio_file_id=str(uploaded_file["id"]),
            )
            db.update_job_telemetry(
                job_id,
                status="UPLOADED",
                current_stage="Uploaded to Google Drive. Ready to transcribe.",
                progress_pct=100.0,
                error_message=None,
            )
            bridge.refresh_drive_quota(client=api_client)
            self._emit_job_state(job_id)

        except DriveUploadCancelledError:
            if api_client and created_upload_folder_id:
                try:
                    api_client.delete_file_or_folder(created_upload_folder_id)
                except Exception:
                    pass
            db.update_job_drive_refs(job_id=job_id, clear_upload_refs=True)
            db.update_job_telemetry(
                job_id,
                status="LOCAL_ONLY",
                current_stage="Upload canceled. Ready to upload.",
                progress_pct=0.0,
                error_message=None,
            )
            self._emit_job_state(job_id)
        except Exception as exc:
            if api_client and created_upload_folder_id:
                try:
                    api_client.delete_file_or_folder(created_upload_folder_id)
                except Exception:
                    pass
            db.update_job_drive_refs(job_id=job_id, clear_upload_refs=True)
            db.update_job_telemetry(
                job_id,
                status="FAILED",
                current_stage=str(exc),
                progress_pct=0.0,
                error_message=str(exc),
            )
            self._emit_job_state(job_id)
        finally:
            with self._lock:
                self._upload_cancel_events.pop(job_id, None)

    # --- Direct Hands-Free Colab Transcription ---
    def start_job_pipeline(self, job_id: str, runtime_label: Optional[str] = None) -> None:
        thread = threading.Thread(
            target=self._run_job_pipeline_thread,
            args=(job_id, runtime_label),
            daemon=True,
            name=f"job-worker-{job_id[:8]}",
        )
        thread.start()

    def cancel_transcription(self, job_id: str) -> Optional[Dict[str, Any]]:
        updated = ColabRemoteKernelRunner.cancel_job_execution(job_id)
        if updated is not None:
            self._emit_job_state(job_id)
        return updated

    def _run_job_pipeline_thread(self, job_id: str, runtime_label: Optional[str] = None) -> None:
        try:
            job = db.get_job(job_id)
            if not job:
                return
            account = db.get_account_by_id(job["account_id"])
            if not account:
                raise RuntimeError("Linked Google account not found for this session.")

            drive_audio_file_id = (job.get("drive_audio_file_id") or "").strip()
            if not drive_audio_file_id:
                raise RuntimeError("Upload this audio file to Google Drive before transcribing.")

            chosen_runtime = (
                runtime_label
                if runtime_label in VALID_COLAB_RUNTIMES
                else (account.get("last_worker_gpu_name") or DEFAULT_COLAB_RUNTIME)
            )
            db.update_account_runtime_label(account["id"], chosen_runtime)

            bridge = GoogleDriveBridge(account)
            if not bridge.is_real_oauth:
                raise RuntimeError("Connect a Google account before starting transcription.")
            api_client = bridge.get_drive_client()
            access_token = api_client.access_token
            gcp_project_id = api_client.gcp_project_id

            export_folder_id = (job.get("drive_export_folder_id") or "").strip()
            if not export_folder_id or not api_client.folder_exists(export_folder_id):
                db.update_job_telemetry(
                    job_id,
                    status="PROCESSING_COLAB",
                    current_stage="Preparing Google Drive export folder...",
                    progress_pct=4.0,
                )
                self._emit_job_state(job_id)
                folders = bridge.ensure_workspace_folders(client=api_client)
                job_folder_name = make_job_folder_name(job["original_filename"], job_id)
                export_folder_id = api_client.find_or_create_folder(
                    job_folder_name,
                    parent_id=folders["exports_id"],
                )
                db.update_job_drive_refs(job_id=job_id, drive_export_folder_id=export_folder_id)

            def _on_colab_progress(pct: float, _eta: int, stage_text: str) -> None:
                db.update_job_telemetry(
                    job_id,
                    status="PROCESSING_COLAB",
                    current_stage=stage_text,
                    progress_pct=pct,
                )
                self._emit_job_state(job_id)

            result_payload = ColabRemoteKernelRunner.run_job_on_colab_gpu(
                account_row=account,
                job=job,
                access_token=access_token,
                gcp_project_id=gcp_project_id,
                drive_audio_file_id=drive_audio_file_id,
                drive_export_folder_id=export_folder_id,
                runtime_label=chosen_runtime,
                progress_cb=_on_colab_progress,
            )

            db.update_job_telemetry(
                job_id,
                status="SYNCING_RESULTS",
                current_stage="Saving transcript...",
                progress_pct=98.0,
            )
            self._emit_job_state(job_id)

            db.save_job_transcript(
                job_id=job_id,
                detected_language=result_payload["detected_language"],
                detected_language_prob=result_payload["detected_language_prob"],
                segments=result_payload["segments"],
            )
            bridge.refresh_drive_quota(client=api_client)
            ColabRemoteKernelRunner.fetch_account_colab_info(account["id"], force=True)
            final_job = self._emit_job_state(job_id)
            if final_job:
                self.publish_event(job_id, "completed", final_job)

        except Exception as exc:
            if ColabRemoteKernelRunner.is_job_cancelled(job_id) or "CANCELLED_BY_USER" in str(exc):
                return
            db.update_job_telemetry(
                job_id,
                status="FAILED",
                current_stage=str(exc),
                error_message=str(exc),
            )
            self._emit_job_state(job_id)
        finally:
            ColabRemoteKernelRunner.clear_job_cancelled(job_id)


orchestrator = PipelineOrchestrator()
