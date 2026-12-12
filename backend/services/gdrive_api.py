import mimetypes
import re
import threading
import urllib.parse
from pathlib import Path
from typing import Any, Callable, Dict, Optional

import requests

DRIVE_ROOT_FOLDER_NAME = "STT Workstation"
DRIVE_UPLOADS_SUBFOLDER = "uploads"
DRIVE_EXPORTS_SUBFOLDER = "exports"
UPLOAD_CHUNK_BYTES = 2 * 1024 * 1024  # 2 MiB (multiple of 256 KiB required by Google Drive API)

DRIVE_API_BASE = "https://www.googleapis.com/drive/v3"
DRIVE_UPLOAD_BASE = "https://www.googleapis.com/upload/drive/v3"
FOLDER_MIME_TYPE = "application/vnd.google-apps.folder"


class DriveUploadCancelledError(RuntimeError):
    """Raised when an in-flight Google Drive upload is cancelled by the user."""


class DriveApiError(RuntimeError):
    """Human-readable error returned by Google Drive API v3."""

    def __init__(self, message: str, status_code: Optional[int] = None, raw_body: str = ""):
        super().__init__(message)
        self.status_code = status_code
        self.raw_body = raw_body


def sanitize_drive_folder_stem(filename: str) -> str:
    stem = Path(filename or "audio").stem
    cleaned = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', "_", stem).strip(" .")
    if not cleaned:
        cleaned = "audio"
    return cleaned[:60]


def make_job_folder_name(original_filename: str, job_id: str) -> str:
    stem = sanitize_drive_folder_stem(original_filename)
    short_id = (job_id or "job").replace("-", "")[:8]
    return f"{stem} ({short_id})"


AUDIO_MIME_TYPES: Dict[str, str] = {
    "wav": "audio/wav",
    "mp3": "audio/mpeg",
    "flac": "audio/flac",
    "m4a": "audio/mp4",
    "ogg": "audio/ogg",
    "opus": "audio/ogg",
    "aac": "audio/aac",
    "webm": "audio/webm",
}


def guess_audio_mime_type(filename: str) -> str:
    ext = Path(filename).suffix.lower().lstrip(".")
    if ext in AUDIO_MIME_TYPES:
        return AUDIO_MIME_TYPES[ext]
    guessed, _ = mimetypes.guess_type(filename)
    return guessed or "application/octet-stream"


class GoogleDriveApiClient:
    """
    Direct Google Drive REST API v3 client using the signed-in Google OAuth token
    and the user's Google Cloud Project ID via the X-Goog-User-Project header.
    """

    def __init__(self, access_token: str, gcp_project_id: str):
        self.access_token = (access_token or "").strip()
        self.gcp_project_id = (gcp_project_id or "").strip()
        if not self.access_token:
            raise DriveApiError("Google account sign-in is missing or expired. Sign in again.")
        if not self.gcp_project_id:
            raise DriveApiError("Set your Google Cloud Project ID in the Google account menu first.")

    def _headers(self, extra: Optional[Dict[str, str]] = None) -> Dict[str, str]:
        headers = {
            "Authorization": f"Bearer {self.access_token}",
            "X-Goog-User-Project": self.gcp_project_id,
        }
        if extra:
            headers.update(extra)
        return headers

    def _format_error(self, resp: requests.Response, context: str) -> DriveApiError:
        raw_text = resp.text or ""
        detail_msg = ""
        try:
            parsed = resp.json()
            if isinstance(parsed, dict):
                err = parsed.get("error")
                if isinstance(err, dict):
                    detail_msg = str(err.get("message") or "")
                elif isinstance(err, str):
                    detail_msg = err
        except Exception:
            detail_msg = raw_text[:240].strip()

        lower = detail_msg.lower()
        code = resp.status_code

        if code == 401:
            return DriveApiError(
                "Google authorization expired. Sign in to your Google account again.",
                status_code=code,
                raw_body=raw_text,
            )

        if code == 403:
            if "has not been used in project" in lower or "service_disabled" in lower or "it is disabled" in lower:
                return DriveApiError(
                    f"Google Drive API is not enabled on project '{self.gcp_project_id}'. "
                    "Open Google Cloud Console, enable Google Drive API for this project, and try again.",
                    status_code=code,
                    raw_body=raw_text,
                )
            if (
                "serviceusage.services.use" in lower
                or "user project" in lower
                or "caller does not have permission" in lower
                or "does not have permission" in lower
            ):
                return DriveApiError(
                    f"This Google account does not have access to project '{self.gcp_project_id}'. "
                    "Use a project created under the same Google account (or grant it Service Usage Consumer access).",
                    status_code=code,
                    raw_body=raw_text,
                )
            if "storagequotaexceeded" in lower or "storage quota" in lower:
                return DriveApiError(
                    "Google Drive storage is full. Free up space in Google Drive and try again.",
                    status_code=code,
                    raw_body=raw_text,
                )

        if code == 400 and ("project" in lower and ("invalid" in lower or "not found" in lower or "unknown" in lower)):
            return DriveApiError(
                f"Google Cloud project '{self.gcp_project_id}' was not found. Double-check the Project ID.",
                status_code=code,
                raw_body=raw_text,
            )

        suffix = f": {detail_msg}" if detail_msg else ""
        return DriveApiError(f"Google Drive {context} failed (HTTP {code}){suffix}", status_code=code, raw_body=raw_text)

    def get_about_quota(self) -> Dict[str, Any]:
        resp = requests.get(
            f"{DRIVE_API_BASE}/about",
            params={"fields": "storageQuota,user(emailAddress,displayName)"},
            headers=self._headers(),
            timeout=20,
        )
        if resp.status_code != 200:
            raise self._format_error(resp, "account verification")
        data = resp.json() or {}
        quota = data.get("storageQuota") or {}
        user = data.get("user") or {}
        total_bytes = int(quota.get("limit") or 0)
        used_bytes = int(quota.get("usage") or quota.get("usageInDrive") or 0)
        return {
            "total_bytes": max(0, total_bytes),
            "used_bytes": max(0, used_bytes),
            "email": user.get("emailAddress") or "",
            "display_name": user.get("displayName") or "",
        }

    def folder_exists(self, folder_id: Optional[str]) -> bool:
        if not folder_id:
            return False
        try:
            resp = requests.get(
                f"{DRIVE_API_BASE}/files/{urllib.parse.quote(folder_id, safe='')}",
                params={"fields": "id,trashed,mimeType"},
                headers=self._headers(),
                timeout=15,
            )
            if resp.status_code != 200:
                return False
            data = resp.json() or {}
            return bool(data.get("id")) and not bool(data.get("trashed", False))
        except Exception:
            return False

    def find_or_create_folder(self, name: str, parent_id: Optional[str] = None) -> str:
        escaped_name = name.replace("\\", "\\\\").replace("'", "\\'")
        parent_clause = f"'{parent_id}' in parents" if parent_id else "'root' in parents"
        query = (
            f"mimeType='{FOLDER_MIME_TYPE}' and name='{escaped_name}' "
            f"and {parent_clause} and trashed=false"
        )
        list_resp = requests.get(
            f"{DRIVE_API_BASE}/files",
            params={
                "q": query,
                "fields": "files(id,name)",
                "pageSize": 5,
                "spaces": "drive",
            },
            headers=self._headers(),
            timeout=20,
        )
        if list_resp.status_code != 200:
            raise self._format_error(list_resp, f"folder lookup ({name})")
        files = (list_resp.json() or {}).get("files") or []
        if files and files[0].get("id"):
            return str(files[0]["id"])

        body: Dict[str, Any] = {
            "name": name,
            "mimeType": FOLDER_MIME_TYPE,
        }
        if parent_id:
            body["parents"] = [parent_id]

        create_resp = requests.post(
            f"{DRIVE_API_BASE}/files",
            params={"fields": "id,name"},
            headers=self._headers({"Content-Type": "application/json; charset=UTF-8"}),
            json=body,
            timeout=20,
        )
        if create_resp.status_code not in (200, 201):
            raise self._format_error(create_resp, f"folder creation ({name})")
        created_id = (create_resp.json() or {}).get("id")
        if not created_id:
            raise DriveApiError(f"Google Drive did not return an ID for folder '{name}'.")
        return str(created_id)

    def ensure_workspace_folders(self, cached_map: Optional[Dict[str, str]] = None) -> Dict[str, str]:
        cache = cached_map or {}
        root_id = cache.get("root_id")
        if not self.folder_exists(root_id):
            root_id = self.find_or_create_folder(DRIVE_ROOT_FOLDER_NAME, parent_id=None)

        uploads_id = cache.get("uploads_id")
        if not self.folder_exists(uploads_id):
            uploads_id = self.find_or_create_folder(DRIVE_UPLOADS_SUBFOLDER, parent_id=root_id)

        exports_id = cache.get("exports_id")
        if not self.folder_exists(exports_id):
            exports_id = self.find_or_create_folder(DRIVE_EXPORTS_SUBFOLDER, parent_id=root_id)

        return {
            "mode": "google_drive_api",
            "root_name": DRIVE_ROOT_FOLDER_NAME,
            "root_id": str(root_id),
            "uploads_id": str(uploads_id),
            "exports_id": str(exports_id),
        }

    def resumable_upload_file(
        self,
        local_path: Path,
        filename: str,
        parent_folder_id: str,
        mime_type: Optional[str] = None,
        progress_cb: Optional[Callable[[float, int, int], None]] = None,
        cancel_event: Optional[threading.Event] = None,
    ) -> Dict[str, Any]:
        if not local_path.exists():
            raise DriveApiError(f"Local audio file not found: {local_path.name}")

        total_size = local_path.stat().st_size
        resolved_mime = mime_type or guess_audio_mime_type(filename)

        if cancel_event is not None and cancel_event.is_set():
            raise DriveUploadCancelledError("Upload canceled by user.")

        init_headers = self._headers({
            "Content-Type": "application/json; charset=UTF-8",
            "X-Upload-Content-Type": resolved_mime,
            "X-Upload-Content-Length": str(total_size),
        })
        init_resp = requests.post(
            f"{DRIVE_UPLOAD_BASE}/files",
            params={"uploadType": "resumable", "fields": "id,name,size"},
            headers=init_headers,
            json={"name": filename, "parents": [parent_folder_id]},
            timeout=30,
        )
        if init_resp.status_code not in (200, 201):
            raise self._format_error(init_resp, "upload initialization")

        session_uri = init_resp.headers.get("Location")
        if not session_uri:
            raise DriveApiError("Google Drive did not return a resumable upload URL.")

        def _abort_resumable_session() -> None:
            try:
                requests.delete(session_uri, headers=self._headers(), timeout=10)
            except Exception:
                pass

        if total_size == 0:
            put_resp = requests.put(
                session_uri,
                headers=self._headers({
                    "Content-Type": resolved_mime,
                    "Content-Length": "0",
                }),
                data=b"",
                timeout=30,
            )
            if put_resp.status_code not in (200, 201):
                raise self._format_error(put_resp, "file upload")
            if progress_cb:
                progress_cb(100.0, 0, 0)
            return put_resp.json() or {}

        uploaded_bytes = 0
        result_data: Optional[Dict[str, Any]] = None

        with open(local_path, "rb") as fh:
            while uploaded_bytes < total_size:
                if cancel_event is not None and cancel_event.is_set():
                    _abort_resumable_session()
                    raise DriveUploadCancelledError("Upload canceled by user.")

                chunk = fh.read(UPLOAD_CHUNK_BYTES)
                if not chunk:
                    break
                start_byte = uploaded_bytes
                end_byte = uploaded_bytes + len(chunk) - 1
                chunk_headers = self._headers({
                    "Content-Type": resolved_mime,
                    "Content-Length": str(len(chunk)),
                    "Content-Range": f"bytes {start_byte}-{end_byte}/{total_size}",
                })

                put_resp = requests.put(
                    session_uri,
                    headers=chunk_headers,
                    data=chunk,
                    timeout=120,
                )

                if put_resp.status_code == 308:
                    uploaded_bytes = end_byte + 1
                    pct = min(99.0, round((uploaded_bytes / total_size) * 100.0, 1))
                    if progress_cb:
                        progress_cb(pct, uploaded_bytes, total_size)
                    continue

                if put_resp.status_code in (200, 201):
                    uploaded_bytes = end_byte + 1
                    result_data = put_resp.json() or {}
                    if cancel_event is not None and cancel_event.is_set():
                        created_id = result_data.get("id")
                        if created_id:
                            self.delete_file_or_folder(str(created_id))
                        raise DriveUploadCancelledError("Upload canceled by user.")
                    if progress_cb:
                        progress_cb(100.0, total_size, total_size)
                    break

                _abort_resumable_session()
                raise self._format_error(put_resp, "chunk upload")

        if not result_data or not result_data.get("id"):
            raise DriveApiError("Google Drive upload finished without returning a file ID.")
        return result_data

    def delete_file_or_folder(self, file_id: Optional[str]) -> bool:
        if not file_id:
            return False
        resp = requests.delete(
            f"{DRIVE_API_BASE}/files/{urllib.parse.quote(file_id, safe='')}",
            headers=self._headers(),
            timeout=20,
        )
        if resp.status_code in (200, 204, 404):
            return True
        raise self._format_error(resp, "file deletion")
