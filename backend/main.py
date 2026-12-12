import asyncio
from contextlib import asynccontextmanager
import json
import os
from pathlib import Path
import re
import shutil
import threading
from typing import Any, Dict, Iterator, Optional
import urllib.parse
import uuid

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from pydantic import BaseModel

from backend.config import CORS_ORIGINS, GOOGLE_OAUTH_REDIRECT_URI, MEDIA_CACHE_DIR
from backend.database import (
    DEFAULT_COLAB_RUNTIME,
    VALID_COLAB_RUNTIMES,
    VALID_WHISPER_MODELS,
    db,
)
from backend.services.colab_runner import ColabRemoteKernelRunner
from backend.services.exporter import TranscriptExporter
from backend.services.gdrive_api import AUDIO_MIME_TYPES, DriveApiError
from backend.services.google_oauth import (
    GoogleDriveBridge,
    ensure_oauth_loopback_server_started,
    start_oauth_flow,
)
from backend.services.media import MediaNormalizer, UploadCancelledError
from backend.services.orchestrator import orchestrator

SUPPORTED_AUDIO_EXTENSIONS = set(AUDIO_MIME_TYPES.keys())


class SegmentPatchBody(BaseModel):
    display_text: Optional[str] = None


class OAuthStartBody(BaseModel):
    gpu_name: Optional[str] = DEFAULT_COLAB_RUNTIME
    return_origin: Optional[str] = "http://localhost:3000"


class DriveProjectBody(BaseModel):
    gcp_project_id: str


class RuntimeSelectBody(BaseModel):
    runtime_label: str
    force_disconnect: Optional[bool] = False


class StartUploadBody(BaseModel):
    force_relink: Optional[bool] = False


class StartTranscribeBody(BaseModel):
    whisper_model: Optional[str] = "large-v3-turbo"
    language_override: Optional[str] = None
    runtime_label: Optional[str] = None


def _build_content_disposition(filename: str) -> str:
    clean = re.sub(r"[\r\n]+", " ", filename or "transcript.txt").strip() or "transcript.txt"
    ascii_fallback = clean.encode("ascii", "ignore").decode("ascii").replace('"', "").replace("\\", "").strip()
    if not ascii_fallback or ascii_fallback.startswith("."):
        ext = Path(clean).suffix.encode("ascii", "ignore").decode("ascii")
        ascii_fallback = f"transcript{ext or '.txt'}"
    encoded = urllib.parse.quote(clean, safe="")
    return f'attachment; filename="{ascii_fallback}"; filename*=UTF-8\'\'{encoded}'


def _iter_file_range(path: Path, start: int, length: int, chunk_size: int = 65536) -> Iterator[bytes]:
    with open(path, "rb") as f:
        f.seek(start)
        remaining = length
        while remaining > 0:
            chunk = f.read(min(chunk_size, remaining))
            if not chunk:
                break
            remaining -= len(chunk)
            yield chunk


def handle_ingest_file(
    raw_file_path: Path,
    original_filename: str,
    whisper_model: str = "large-v3-turbo",
    language_override: Optional[str] = None,
    account_id: Optional[str] = None,
    cancel_event: Optional[threading.Event] = None,
) -> Dict[str, Any]:
    ext = Path(original_filename).suffix.lower().lstrip(".")
    if ext not in SUPPORTED_AUDIO_EXTENSIONS:
        raise ValueError(
            f"Unsupported audio format '.{ext}'. Supported formats: {', '.join(sorted(SUPPORTED_AUDIO_EXTENSIONS))}."
        )

    active_acct = db.get_account_by_id(account_id) if account_id else db.get_active_account()
    resolved_account_id = active_acct["id"] if active_acct else None

    job_id = str(uuid.uuid4())
    job_media_dir = MEDIA_CACHE_DIR / job_id
    job_media_dir.mkdir(parents=True, exist_ok=True)

    stored_audio_path = job_media_dir / f"audio.{ext}"
    peaks_json_path = job_media_dir / "peaks.json"

    try:
        norm_info = MediaNormalizer.normalize_and_extract_peaks_sync(
            input_path=raw_file_path,
            output_audio_path=stored_audio_path,
            output_peaks_path=peaks_json_path,
            cancel_event=cancel_event,
        )
        if cancel_event is not None and cancel_event.is_set():
            raise UploadCancelledError("File load canceled by user.")
    except Exception:
        shutil.rmtree(job_media_dir, ignore_errors=True)
        raise

    if whisper_model not in VALID_WHISPER_MODELS:
        whisper_model = "large-v3-turbo"
    lang_clean = language_override.strip() if language_override and language_override.strip() != "auto" else None

    return db.create_job(
        job_id=job_id,
        account_id=resolved_account_id,
        original_filename=original_filename,
        media_type="audio",
        original_format=ext,
        duration_ms=norm_info["duration_ms"],
        sample_rate=norm_info["sample_rate"],
        file_size_bytes=norm_info["file_size_bytes"],
        local_norm_audio_path=str(stored_audio_path),
        local_peaks_json_path=str(peaks_json_path),
        whisper_model=whisper_model,
        language_override=lang_clean,
        initial_status="LOCAL_ONLY",
    )


def handle_configure_drive_project(account_id: str, gcp_project_id: str) -> Dict[str, Any]:
    clean_proj = (gcp_project_id or "").strip()
    if not clean_proj:
        raise ValueError("Enter a Google Cloud Project ID.")
    if not re.match(r"^[a-z0-9][a-z0-9-]{2,62}$", clean_proj):
        raise ValueError(
            "Invalid Project ID format. Copy the lowercase Project ID (letters, numbers, and hyphens) from Google Cloud Console."
        )
    acct = db.get_account_by_id(account_id)
    if not acct:
        raise LookupError("Account not found")

    bridge = GoogleDriveBridge(acct)
    api = bridge.get_drive_client(gcp_project_id_override=clean_proj)
    quota = api.get_about_quota()

    updated = db.update_account_drive_config(
        account_id=account_id,
        gcp_project_id=clean_proj,
        quota_total_bytes=quota["total_bytes"],
        quota_used_bytes=quota["used_bytes"],
    )
    return {
        "account": updated,
        "accounts": db.list_accounts(),
    }


def handle_start_drive_upload(job_id: str, force_relink: bool = False) -> Dict[str, Any]:
    job = db.get_job(job_id)
    if not job:
        raise LookupError(f"Job {job_id} not found")

    active_acct = db.get_active_account()
    if not active_acct:
        raise ValueError("Connect a Google account before uploading.")
    if not (active_acct.get("gcp_project_id") or "").strip():
        raise ValueError("DRIVE_PROJECT_REQUIRED: Set your Google Cloud Project ID for this account before uploading.")

    existing_acct_id = job.get("account_id")
    has_drive_refs = bool(
        (job.get("drive_audio_file_id") or "").strip()
        or (job.get("drive_upload_folder_id") or "").strip()
        or (job.get("drive_export_folder_id") or "").strip()
    )
    is_cross_account = bool(existing_acct_id and existing_acct_id != active_acct["id"] and has_drive_refs)

    if is_cross_account and not force_relink:
        prev_email = job.get("account_email") or "another Google account"
        raise RuntimeError(
            f"CROSS_ACCOUNT_UPLOAD: This session is currently uploaded under {prev_email}. "
            f"Confirm unlinking it from {prev_email} before uploading to {active_acct['email']}."
        )

    if is_cross_account and existing_acct_id:
        prev_acct = db.get_account_by_id(existing_acct_id)
        if prev_acct and (prev_acct.get("gcp_project_id") or "").strip():
            prev_bridge = GoogleDriveBridge(prev_acct)
            prev_bridge.delete_job_drive_folders(job)
            prev_bridge.refresh_drive_quota()

    updated = db.mark_job_uploading(
        job_id=job_id,
        account_id=active_acct["id"],
        reset_for_relink=is_cross_account,
    )
    if not updated:
        raise LookupError(f"Job {job_id} not found")
    orchestrator.start_drive_upload(job_id=job_id, account_id=active_acct["id"])
    return updated


def handle_start_transcription(
    job_id: str,
    whisper_model: Optional[str] = None,
    language_override: Optional[str] = None,
    runtime_label: Optional[str] = None,
) -> Dict[str, Any]:
    job = db.get_job(job_id)
    if not job:
        raise LookupError(f"Job {job_id} not found")

    active_acct = db.get_active_account()
    if not active_acct:
        raise ValueError("Connect a Google account before transcribing.")
    if not (active_acct.get("gcp_project_id") or "").strip():
        raise ValueError("DRIVE_PROJECT_REQUIRED: Set your Google Cloud Project ID for this account before transcribing.")
    if not (job.get("drive_audio_file_id") or "").strip():
        raise ValueError("Upload this audio file to Google Drive before transcribing.")
    if job.get("account_id") and job["account_id"] != active_acct["id"]:
        raise ValueError(
            "This file was uploaded to another Google account. Switch back to that account or upload it to the active account."
        )

    acct_id = active_acct["id"]
    chosen_runtime = (
        runtime_label
        if runtime_label in VALID_COLAB_RUNTIMES
        else (active_acct.get("last_worker_gpu_name") or DEFAULT_COLAB_RUNTIME)
    )
    if acct_id and chosen_runtime:
        db.update_account_runtime_label(acct_id, chosen_runtime)

    updated = db.configure_and_mark_job_starting(
        job_id=job_id,
        whisper_model=whisper_model,
        language_override=language_override,
        account_id=acct_id,
    )
    if not updated:
        raise LookupError(f"Job {job_id} not found")
    orchestrator.start_job_pipeline(job_id, runtime_label=chosen_runtime)
    return updated


def handle_delete_job(job_id: str) -> Dict[str, Any]:
    job = db.get_job(job_id)
    if not job:
        raise LookupError("Job not found")

    orchestrator.cancel_drive_upload(job_id)
    acct_id = job.get("account_id")
    if acct_id:
        acct = db.get_account_by_id(acct_id)
        if acct and (acct.get("gcp_project_id") or "").strip():
            bridge = GoogleDriveBridge(acct)
            bridge.delete_job_drive_folders(job)
            bridge.refresh_drive_quota()

    db.delete_job(job_id)
    return {"jobs": db.list_jobs(), "accounts": db.list_accounts()}


def handle_clear_jobs(account_id: Optional[str] = None) -> Dict[str, Any]:
    jobs_to_remove = db.list_jobs(account_id=account_id, limit=500)
    affected_accounts: set[str] = set()
    for job in jobs_to_remove:
        orchestrator.cancel_drive_upload(job["id"])
        acct_id = job.get("account_id")
        if acct_id and (job.get("drive_upload_folder_id") or job.get("drive_export_folder_id")):
            acct = db.get_account_by_id(acct_id)
            if acct and (acct.get("gcp_project_id") or "").strip():
                GoogleDriveBridge(acct).delete_job_drive_folders(job)
                affected_accounts.add(acct_id)

    removed = db.clear_all_jobs(account_id=account_id)
    for acct_id in affected_accounts:
        acct = db.get_account_by_id(acct_id)
        if acct:
            GoogleDriveBridge(acct).refresh_drive_quota()

    return {
        "removed_count": removed,
        "jobs": db.list_jobs(),
        "accounts": db.list_accounts(),
    }


def handle_get_runtime_status(verify_live: bool = False) -> Dict[str, Any]:
    active_acct = db.get_active_account()
    acct_id = active_acct["id"] if active_acct else None
    eligible_gpus: Optional[list[str]] = None
    if active_acct and active_acct.get("colab_eligible_gpus_json"):
        try:
            parsed = json.loads(active_acct["colab_eligible_gpus_json"])
            if isinstance(parsed, list):
                eligible_gpus = parsed
        except Exception:
            eligible_gpus = None
    valid_runtimes = ColabRemoteKernelRunner.filter_valid_runtimes(eligible_gpus)
    raw_selected = active_acct.get("last_worker_gpu_name") if active_acct else None
    if raw_selected in valid_runtimes:
        selected_rt = raw_selected
    elif DEFAULT_COLAB_RUNTIME in valid_runtimes:
        selected_rt = DEFAULT_COLAB_RUNTIME
    else:
        selected_rt = valid_runtimes[0]

    active_rt = ColabRemoteKernelRunner.get_active_runtime(acct_id, verify_live=verify_live)
    if active_rt and active_rt.get("runtime_label") and active_rt["runtime_label"] not in valid_runtimes:
        valid_runtimes = [*valid_runtimes, active_rt["runtime_label"]]

    return {
        "valid_runtimes": valid_runtimes,
        "selected_runtime": selected_rt,
        "active_runtime": active_rt,
    }


def handle_select_runtime(runtime_label: str, force_disconnect: bool = False) -> Dict[str, Any]:
    if runtime_label not in VALID_COLAB_RUNTIMES:
        raise ValueError(f"Invalid runtime option: {runtime_label}")
    active_acct = db.get_active_account()
    if not active_acct:
        return {
            "valid_runtimes": list(VALID_COLAB_RUNTIMES),
            "selected_runtime": runtime_label,
            "active_runtime": None,
        }
    acct_id = active_acct["id"]
    active_rt = ColabRemoteKernelRunner.get_active_runtime(acct_id)
    if active_rt and active_rt.get("runtime_label") != runtime_label:
        if not force_disconnect:
            raise RuntimeError(
                f"ACTIVE_RUNTIME_CONFLICT: A Colab runtime ('{active_rt['runtime_label']}') is currently active."
            )
        bridge = GoogleDriveBridge(active_acct)
        token = bridge.get_valid_access_token() if bridge.is_real_oauth else None
        ColabRemoteKernelRunner.disconnect_active_runtime(acct_id, access_token=token)

    db.update_account_runtime_label(acct_id, runtime_label)
    return handle_get_runtime_status()


def handle_disconnect_runtime() -> Dict[str, Any]:
    active_acct = db.get_active_account()
    if active_acct:
        bridge = GoogleDriveBridge(active_acct)
        token = bridge.get_valid_access_token() if bridge.is_real_oauth else None
        ColabRemoteKernelRunner.disconnect_active_runtime(active_acct["id"], access_token=token)
    return handle_get_runtime_status()


@asynccontextmanager
async def _lifespan(_app: FastAPI):
    ensure_oauth_loopback_server_started()
    yield


app = FastAPI(
    title="STT Workstation API",
    version="1.0.0",
    lifespan=_lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


def handle_refresh_accounts_colab_info(force_active: bool = False) -> None:
    accounts = db.list_accounts()
    for acct in accounts:
        ColabRemoteKernelRunner.fetch_account_colab_info(
            acct["id"],
            force=bool(force_active and acct.get("is_active")),
        )


@app.get("/api/v1/accounts")
async def api_list_accounts():
    await asyncio.to_thread(handle_refresh_accounts_colab_info, False)
    rt_status = await asyncio.to_thread(handle_get_runtime_status, True)
    return {
        "accounts": db.list_accounts(),
        "oauth_configured": True,
        "redirect_uri": GOOGLE_OAUTH_REDIRECT_URI,
        "runtime_status": rt_status,
    }


@app.get("/api/v1/runtime")
async def api_get_runtime():
    return await asyncio.to_thread(handle_get_runtime_status, True)


@app.put("/api/v1/runtime")
async def api_select_runtime(body: RuntimeSelectBody):
    try:
        return await asyncio.to_thread(
            handle_select_runtime,
            body.runtime_label,
            bool(body.force_disconnect),
        )
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))
    except RuntimeError as re_err:
        raise HTTPException(status_code=409, detail=str(re_err))


@app.delete("/api/v1/runtime")
async def api_disconnect_runtime():
    return await asyncio.to_thread(handle_disconnect_runtime)


@app.post("/api/v1/accounts/oauth/start")
async def api_oauth_start(body: OAuthStartBody):
    return start_oauth_flow(
        gpu_name=body.gpu_name or DEFAULT_COLAB_RUNTIME,
        return_origin=body.return_origin or "http://localhost:3000",
    )


@app.put("/api/v1/accounts/{account_id}/drive-project")
async def api_configure_drive_project(account_id: str, body: DriveProjectBody):
    try:
        return await asyncio.to_thread(
            handle_configure_drive_project,
            account_id,
            body.gcp_project_id,
        )
    except LookupError as le:
        raise HTTPException(status_code=404, detail=str(le))
    except (ValueError, DriveApiError) as err:
        raise HTTPException(status_code=400, detail=str(err))


@app.put("/api/v1/accounts/{account_id}/activate")
async def api_activate_account(account_id: str):
    updated = db.activate_account(account_id)
    if not updated:
        raise HTTPException(status_code=404, detail="Account not found")
    await asyncio.to_thread(ColabRemoteKernelRunner.fetch_account_colab_info, account_id, True)
    rt_status = await asyncio.to_thread(handle_get_runtime_status, True)
    accounts_list = db.list_accounts()
    refreshed_active = next((a for a in accounts_list if a["id"] == account_id), updated)
    return {
        "active_account": refreshed_active,
        "accounts": accounts_list,
        "runtime_status": rt_status,
    }


@app.delete("/api/v1/accounts/{account_id}")
async def api_delete_account(account_id: str):
    ColabRemoteKernelRunner.disconnect_active_runtime(account_id)
    ok = db.delete_account(account_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Account not found")
    return {
        "accounts": db.list_accounts(),
        "jobs": db.list_jobs(),
        "runtime_status": handle_get_runtime_status(),
    }


@app.get("/api/v1/jobs")
async def api_list_jobs(account_id: Optional[str] = None):
    return {"jobs": db.list_jobs(account_id=account_id)}


@app.delete("/api/v1/jobs")
async def api_clear_jobs(account_id: Optional[str] = None):
    return await asyncio.to_thread(handle_clear_jobs, account_id)


@app.delete("/api/v1/jobs/{job_id}")
async def api_delete_job(job_id: str):
    try:
        return await asyncio.to_thread(handle_delete_job, job_id)
    except LookupError as le:
        raise HTTPException(status_code=404, detail=str(le))


@app.post("/api/v1/jobs")
async def api_create_job(
    request: Request,
    file: UploadFile = File(...),
    whisper_model: str = Form("large-v3-turbo"),
    language_override: Optional[str] = Form(None),
):
    safe_name = Path(file.filename or "audio.wav").name
    tmp_upload = MEDIA_CACHE_DIR / f"upload_{uuid.uuid4().hex}_{safe_name}"
    cancel_event = threading.Event()
    try:
        with open(tmp_upload, "wb") as out_f:
            while True:
                if await request.is_disconnected():
                    cancel_event.set()
                    return Response(status_code=499)
                chunk = await file.read(262144)
                if not chunk:
                    break
                out_f.write(chunk)

        ingest_task = asyncio.create_task(
            asyncio.to_thread(
                handle_ingest_file,
                tmp_upload,
                safe_name,
                whisper_model,
                language_override,
                None,
                cancel_event,
            )
        )
        while not ingest_task.done():
            if await request.is_disconnected():
                cancel_event.set()
                break
            await asyncio.sleep(0.1)

        return await ingest_task
    except UploadCancelledError:
        return Response(status_code=499)
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))
    finally:
        cancel_event.set()
        tmp_upload.unlink(missing_ok=True)


@app.post("/api/v1/jobs/{job_id}/upload")
async def api_upload_job_to_drive(job_id: str, body: Optional[StartUploadBody] = None):
    try:
        force_relink = bool(body.force_relink) if body else False
        return await asyncio.to_thread(handle_start_drive_upload, job_id, force_relink)
    except LookupError as le:
        raise HTTPException(status_code=404, detail=str(le))
    except RuntimeError as re_err:
        raise HTTPException(status_code=409, detail=str(re_err))
    except (ValueError, DriveApiError) as err:
        raise HTTPException(status_code=400, detail=str(err))


@app.post("/api/v1/jobs/{job_id}/upload/cancel")
async def api_cancel_drive_upload(job_id: str):
    updated = await asyncio.to_thread(orchestrator.cancel_drive_upload, job_id)
    if not updated:
        raise HTTPException(status_code=404, detail="Job not found")
    return updated


@app.post("/api/v1/jobs/{job_id}/transcribe")
async def api_transcribe_job(job_id: str, body: StartTranscribeBody):
    try:
        return await asyncio.to_thread(
            handle_start_transcription,
            job_id,
            body.whisper_model,
            body.language_override,
            body.runtime_label,
        )
    except LookupError as le:
        raise HTTPException(status_code=404, detail=str(le))
    except (ValueError, DriveApiError) as ve:
        raise HTTPException(status_code=400, detail=str(ve))


@app.post("/api/v1/jobs/{job_id}/cancel")
async def api_cancel_job(job_id: str):
    updated = await asyncio.to_thread(orchestrator.cancel_transcription, job_id)
    if not updated:
        raise HTTPException(status_code=404, detail="Job not found")
    return updated


@app.get("/api/v1/jobs/{job_id}")
async def api_get_job(job_id: str):
    job = db.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    job = dict(job)
    active_rt = ColabRemoteKernelRunner.get_active_runtime(job.get("account_id"))
    if active_rt:
        job["active_runtime"] = active_rt
    return job


@app.get("/api/v1/jobs/{job_id}/events")
async def api_job_events(job_id: str, request: Request):
    job = db.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")

    q = orchestrator.subscribe(job_id)
    terminal_statuses = ("LOCAL_ONLY", "UPLOADED", "COMPLETED", "FAILED")

    async def event_generator():
        try:
            yield f"event: telemetry\ndata: {json.dumps(job)}\n\n"
            if job.get("status") in terminal_statuses:
                return
            while True:
                if await request.is_disconnected():
                    break
                try:
                    msg = await asyncio.wait_for(q.get(), timeout=10.0)
                    yield f"event: {msg['event']}\ndata: {json.dumps(msg['data'])}\n\n"
                    if msg["event"] == "completed" or msg["data"].get("status") in terminal_statuses:
                        break
                except asyncio.TimeoutError:
                    current = db.get_job(job_id)
                    if current:
                        yield f"event: telemetry\ndata: {json.dumps(current)}\n\n"
                        if current["status"] in terminal_statuses:
                            break
        finally:
            orchestrator.unsubscribe(job_id, q)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive"},
    )


@app.get("/api/v1/jobs/{job_id}/peaks")
async def api_get_peaks(job_id: str):
    job = db.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    peaks_path = Path(job["local_peaks_json_path"])
    if not peaks_path.exists():
        raise HTTPException(status_code=404, detail="Peaks file not found")
    return JSONResponse(json.loads(peaks_path.read_text(encoding="utf-8")))


@app.get("/api/v1/jobs/{job_id}/audio")
async def api_stream_audio(job_id: str, request: Request):
    job = db.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    audio_path = Path(job["local_norm_audio_path"])
    if not audio_path.exists():
        raise HTTPException(status_code=404, detail="Audio file not found")

    ext = audio_path.suffix.lower().lstrip(".") or str(job.get("original_format") or "wav").lower()
    media_type = AUDIO_MIME_TYPES.get(ext, "application/octet-stream")
    file_size = audio_path.stat().st_size
    range_header = request.headers.get("range")
    if range_header:
        m = re.match(r"bytes=(\d+)-(\d*)", range_header)
        if m:
            start = int(m.group(1))
            end = int(m.group(2)) if m.group(2) else file_size - 1
            end = min(end, file_size - 1)
            if start >= file_size or start > end:
                return Response(
                    status_code=416,
                    headers={"Content-Range": f"bytes */{file_size}"},
                )
            length = end - start + 1
            return StreamingResponse(
                _iter_file_range(audio_path, start, length),
                status_code=206,
                media_type=media_type,
                headers={
                    "Content-Range": f"bytes {start}-{end}/{file_size}",
                    "Accept-Ranges": "bytes",
                    "Content-Length": str(length),
                },
            )
    return FileResponse(audio_path, media_type=media_type, headers={"Accept-Ranges": "bytes"})


@app.get("/api/v1/jobs/{job_id}/transcript")
async def api_get_transcript(job_id: str):
    job = db.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    return {"job": job, "segments": db.get_job_transcript(job_id)}


@app.patch("/api/v1/jobs/{job_id}/segments/{segment_id}")
async def api_patch_segment(job_id: str, segment_id: str, body: SegmentPatchBody):
    updated = db.update_segment_in_place(
        job_id=job_id,
        segment_id=segment_id,
        display_text=body.display_text,
    )
    if not updated:
        raise HTTPException(status_code=404, detail="Segment not found")
    return {"segment": updated}


@app.get("/api/v1/jobs/{job_id}/export")
async def api_export_transcript(job_id: str, format: str = "json"):
    job = db.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    segments = db.get_job_transcript(job_id)
    content, mime_type, filename = TranscriptExporter.export(job, segments, fmt=format)
    return Response(
        content=content.encode("utf-8"),
        media_type=mime_type,
        headers={"Content-Disposition": _build_content_disposition(filename)},
    )


if __name__ == "__main__":
    import uvicorn

    ensure_oauth_loopback_server_started()
    uvicorn.run(app, host="0.0.0.0", port=int(os.getenv("PORT", "8000")))
