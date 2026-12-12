import html
import importlib.resources
import json
import os
import threading
import time
import urllib.parse
import uuid
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, Optional

import requests

from backend.config import (
    CORS_ORIGINS,
    GOOGLE_OAUTH_LOOPBACK_PORT,
    GOOGLE_OAUTH_REDIRECT_URI,
)
from backend.database import (
    DEFAULT_COLAB_RUNTIME,
    VALID_COLAB_RUNTIMES,
    db,
    decrypt_secret,
    encrypt_secret,
)
from backend.services.gdrive_api import DriveApiError, GoogleDriveApiClient

LOOPBACK_REDIRECT_URI = "http://localhost:8085/"

PUBLIC_SCOPES = (
    "openid",
    "https://www.googleapis.com/auth/userinfo.profile",
    "https://www.googleapis.com/auth/userinfo.email",
    "https://www.googleapis.com/auth/cloud-platform",
    "https://www.googleapis.com/auth/colaboratory",
    "https://www.googleapis.com/auth/drive.file",
)


def sanitize_return_origin(return_origin: Optional[str]) -> str:
    candidate = (return_origin or "").strip().rstrip("/")
    if candidate and candidate in CORS_ORIGINS:
        return candidate
    return CORS_ORIGINS[0] if CORS_ORIGINS else "http://localhost:3000"


class PurePythonGoogleOAuth:
    """Google OAuth 2.0 loopback flow for Colab runtime assignment and Drive API v3 access."""

    _OAUTH_STATE_TTL_SECONDS = 900.0
    _state_lock = threading.Lock()
    _pending_states: Dict[str, Dict[str, Any]] = {}

    @classmethod
    def _prune_expired_states_locked(cls, now: float) -> None:
        expired = [
            key
            for key, meta in cls._pending_states.items()
            if (now - float(meta.get("created_at", 0.0))) > cls._OAUTH_STATE_TTL_SECONDS
        ]
        for key in expired:
            cls._pending_states.pop(key, None)

    @classmethod
    def register_oauth_state(
        cls,
        state: str,
        gpu_name: str = DEFAULT_COLAB_RUNTIME,
        return_origin: str = "http://localhost:3000",
        redirect_uri: str = LOOPBACK_REDIRECT_URI,
    ) -> None:
        now = time.time()
        safe_origin = sanitize_return_origin(return_origin)
        with cls._state_lock:
            cls._prune_expired_states_locked(now)
            cls._pending_states[state] = {
                "gpu_name": gpu_name if gpu_name in VALID_COLAB_RUNTIMES else DEFAULT_COLAB_RUNTIME,
                "return_origin": safe_origin,
                "redirect_uri": redirect_uri,
                "created_at": now,
            }

    @classmethod
    def peek_oauth_return_origin(cls, state: Optional[str]) -> str:
        if not state:
            return sanitize_return_origin(None)
        with cls._state_lock:
            meta = cls._pending_states.get(state)
            return sanitize_return_origin(str(meta.get("return_origin") or "")) if meta else sanitize_return_origin(None)

    @classmethod
    def consume_oauth_state(cls, state: Optional[str]) -> Dict[str, str]:
        if not state:
            raise ValueError("Invalid or expired Google sign-in session. Please try signing in again.")
        now = time.time()
        with cls._state_lock:
            cls._prune_expired_states_locked(now)
            meta = cls._pending_states.pop(state, None)
        if not meta:
            raise ValueError("Invalid or expired Google sign-in session. Please try signing in again.")
        return {
            "gpu_name": str(meta.get("gpu_name") or DEFAULT_COLAB_RUNTIME),
            "return_origin": sanitize_return_origin(str(meta.get("return_origin") or "")),
            "redirect_uri": str(meta.get("redirect_uri") or LOOPBACK_REDIRECT_URI),
        }

    @classmethod
    def load_client_credentials(cls, redirect_uri: str = LOOPBACK_REDIRECT_URI) -> Dict[str, str]:
        env_id = os.getenv("GOOGLE_OAUTH_CLIENT_ID", "").strip()
        env_secret = os.getenv("GOOGLE_OAUTH_CLIENT_SECRET", "").strip()
        if env_id and env_secret:
            return {
                "client_id": env_id,
                "client_secret": env_secret,
                "redirect_uri": redirect_uri,
            }

        try:
            res_path = importlib.resources.files("colab_cli").joinpath("oauth_config.json")
            raw_pkg = json.loads(res_path.read_text(encoding="utf-8"))
            cfg = raw_pkg.get("installed") or raw_pkg.get("web") or raw_pkg
            cid = str(cfg.get("client_id") or "").strip()
            csec = str(cfg.get("client_secret") or "").strip()
            if cid and csec:
                return {
                    "client_id": cid,
                    "client_secret": csec,
                    "redirect_uri": redirect_uri,
                }
        except Exception as exc:
            raise RuntimeError(
                "Could not load Google OAuth client config from google-colab-cli. "
                "Set GOOGLE_OAUTH_CLIENT_ID and GOOGLE_OAUTH_CLIENT_SECRET or reinstall google-colab-cli."
            ) from exc

        raise RuntimeError(
            "Google OAuth client credentials are missing. "
            "Set GOOGLE_OAUTH_CLIENT_ID and GOOGLE_OAUTH_CLIENT_SECRET."
        )

    @classmethod
    def build_authorization_url(
        cls,
        state: str,
        gpu_name: str = DEFAULT_COLAB_RUNTIME,
        return_origin: str = "http://localhost:3000",
    ) -> str:
        redirect_uri = GOOGLE_OAUTH_REDIRECT_URI
        creds = cls.load_client_credentials(redirect_uri=redirect_uri)
        cls.register_oauth_state(
            state=state,
            gpu_name=gpu_name,
            return_origin=return_origin,
            redirect_uri=redirect_uri,
        )
        params: Dict[str, str] = {
            "client_id": creds["client_id"],
            "redirect_uri": creds["redirect_uri"],
            "response_type": "code",
            "scope": " ".join(PUBLIC_SCOPES),
            "access_type": "offline",
            "prompt": "consent select_account",
            "state": state,
        }
        return f"https://accounts.google.com/o/oauth2/v2/auth?{urllib.parse.urlencode(params)}"

    @classmethod
    def exchange_code_for_tokens(
        cls,
        code: str,
        redirect_uri: Optional[str] = None,
    ) -> Dict[str, Any]:
        target_redirect = redirect_uri or GOOGLE_OAUTH_REDIRECT_URI
        creds = cls.load_client_credentials(redirect_uri=target_redirect)
        resp = requests.post(
            "https://oauth2.googleapis.com/token",
            data={
                "code": code.strip(),
                "client_id": creds["client_id"],
                "client_secret": creds["client_secret"],
                "redirect_uri": creds["redirect_uri"],
                "grant_type": "authorization_code",
            },
            timeout=20,
        )
        if not resp.ok:
            raise RuntimeError(f"Google OAuth token exchange failed ({resp.status_code}): {resp.text}")
        return resp.json()

    @classmethod
    def refresh_access_token(cls, refresh_token: str) -> Optional[tuple[str, int]]:
        if not refresh_token:
            return None
        creds = cls.load_client_credentials()
        try:
            resp = requests.post(
                "https://oauth2.googleapis.com/token",
                data={
                    "refresh_token": refresh_token,
                    "client_id": creds["client_id"],
                    "client_secret": creds["client_secret"],
                    "grant_type": "refresh_token",
                },
                timeout=15,
            )
            if not resp.ok:
                return None
            out = resp.json()
            token = out.get("access_token")
            if not token:
                return None
            expires_in = int(out.get("expires_in", 3600))
            return str(token), expires_in
        except Exception:
            return None

    @staticmethod
    def get_userinfo(access_token: str) -> Dict[str, Any]:
        resp = requests.get(
            "https://www.googleapis.com/oauth2/v2/userinfo",
            headers={"Authorization": f"Bearer {access_token}"},
            timeout=15,
        )
        resp.raise_for_status()
        return resp.json()


class GoogleDriveBridge:
    """Coordinates OAuth token caching/refresh and Google Drive API v3 calls for an account."""

    TOKEN_REFRESH_MARGIN_SECONDS = 300

    def __init__(self, account_row: Dict[str, Any]):
        self.account = account_row
        self.account_id = account_row["id"]
        self.gcp_project_id = (account_row.get("gcp_project_id") or "").strip()
        raw_map = account_row.get("drive_folder_map_json")
        if isinstance(raw_map, str):
            self.folder_map = json.loads(raw_map or "{}")
        elif isinstance(account_row.get("drive_folder_map"), dict):
            self.folder_map = dict(account_row["drive_folder_map"])
        else:
            self.folder_map = {}
        self.is_real_oauth = bool(account_row.get("encrypted_access_token"))

    def _is_cached_token_fresh(self) -> bool:
        raw_expiry = str(self.account.get("token_expiry_utc") or "").strip()
        if not raw_expiry:
            return False
        try:
            parsed = datetime.fromisoformat(raw_expiry.replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            threshold = datetime.now(timezone.utc) + timedelta(seconds=self.TOKEN_REFRESH_MARGIN_SECONDS)
            return parsed > threshold
        except ValueError:
            return False

    def get_valid_access_token(self) -> str:
        access_token = decrypt_secret(self.account["encrypted_access_token"])
        if access_token and self._is_cached_token_fresh():
            return access_token

        refresh_token = decrypt_secret(self.account["encrypted_refresh_token"])
        refreshed = PurePythonGoogleOAuth.refresh_access_token(refresh_token)
        if refreshed:
            new_token, expires_in = refreshed
            new_expiry_iso = (datetime.now(timezone.utc) + timedelta(seconds=expires_in)).isoformat()
            self.account["encrypted_access_token"] = encrypt_secret(new_token)
            self.account["token_expiry_utc"] = new_expiry_iso
            try:
                db.update_account_access_token(self.account_id, new_token, new_expiry_iso)
            except Exception:
                pass
            return new_token
        return access_token

    def get_drive_client(self, gcp_project_id_override: Optional[str] = None) -> GoogleDriveApiClient:
        project_id = (gcp_project_id_override if gcp_project_id_override is not None else self.gcp_project_id).strip()
        if not project_id:
            raise DriveApiError("Set your Google Cloud Project ID for this Google account first.")
        token = self.get_valid_access_token()
        return GoogleDriveApiClient(access_token=token, gcp_project_id=project_id)

    def ensure_workspace_folders(self, client: Optional[GoogleDriveApiClient] = None) -> Dict[str, str]:
        api = client or self.get_drive_client()
        updated_map = api.ensure_workspace_folders(self.folder_map)
        self.folder_map = updated_map
        db.update_account_drive_folder_map(self.account_id, updated_map)
        return updated_map

    def refresh_drive_quota(self, client: Optional[GoogleDriveApiClient] = None) -> Optional[Dict[str, Any]]:
        if not self.gcp_project_id and client is None:
            return None
        try:
            api = client or self.get_drive_client()
            quota = api.get_about_quota()
            db.update_account_drive_quota(
                account_id=self.account_id,
                total_bytes=quota["total_bytes"],
                used_bytes=quota["used_bytes"],
            )
            return quota
        except Exception:
            return None

    def delete_job_drive_folders(self, job: Dict[str, Any]) -> None:
        if not self.gcp_project_id:
            return
        folder_ids = []
        for key in ("drive_upload_folder_id", "drive_export_folder_id"):
            fid = (job.get(key) or "").strip()
            if fid and fid not in folder_ids:
                folder_ids.append(fid)
        if not folder_ids:
            return
        try:
            api = self.get_drive_client()
            for fid in folder_ids:
                try:
                    api.delete_file_or_folder(fid)
                except Exception as exc:
                    print(f"[DriveBridge] Non-fatal warning deleting Drive folder {fid}: {exc}")
        except Exception as exc:
            print(f"[DriveBridge] Non-fatal warning preparing Drive cleanup for job {job.get('id')}: {exc}")


def start_oauth_flow(
    gpu_name: str = DEFAULT_COLAB_RUNTIME,
    return_origin: str = "http://localhost:3000",
) -> Dict[str, Any]:
    state_token = uuid.uuid4().hex
    safe_origin = sanitize_return_origin(return_origin)
    auth_url = PurePythonGoogleOAuth.build_authorization_url(
        state=state_token,
        gpu_name=gpu_name,
        return_origin=safe_origin,
    )
    return {
        "mode": "google_oauth",
        "auth_url": auth_url,
        "state": state_token,
    }


def complete_oauth_callback(
    code: str,
    state: Optional[str] = None,
    gpu_name_override: Optional[str] = None,
    redirect_uri_override: Optional[str] = None,
) -> Dict[str, Any]:
    state_meta = PurePythonGoogleOAuth.consume_oauth_state(state)
    redirect_uri = redirect_uri_override or state_meta.get("redirect_uri") or GOOGLE_OAUTH_REDIRECT_URI
    selected_gpu = gpu_name_override or state_meta.get("gpu_name") or DEFAULT_COLAB_RUNTIME
    if selected_gpu not in VALID_COLAB_RUNTIMES:
        selected_gpu = DEFAULT_COLAB_RUNTIME

    token_data = PurePythonGoogleOAuth.exchange_code_for_tokens(
        code=code,
        redirect_uri=redirect_uri,
    )
    access_token = token_data["access_token"]
    refresh_token = token_data.get("refresh_token", "")
    expires_in = int(token_data.get("expires_in", 3600))
    expiry_iso = (datetime.now(timezone.utc) + timedelta(seconds=expires_in)).isoformat()

    userinfo = PurePythonGoogleOAuth.get_userinfo(access_token)
    email = userinfo.get("email")
    if not email:
        raise RuntimeError("Google account profile did not return an email address.")
    display_name = userinfo.get("name") or email.split("@")[0]
    avatar_url = userinfo.get("picture")

    acct = db.upsert_oauth_account(
        email=email,
        display_name=display_name,
        avatar_url=avatar_url,
        access_token=access_token,
        refresh_token=refresh_token or access_token,
        token_expiry_utc=expiry_iso,
        drive_folder_map={"mode": "google_drive_api"},
        quota_total_bytes=0,
        quota_used_bytes=0,
        gpu_name=selected_gpu,
    )
    if acct and (acct.get("gcp_project_id") or "").strip():
        GoogleDriveBridge(acct).refresh_drive_quota()
    if acct:
        try:
            from backend.services.colab_runner import ColabRemoteKernelRunner

            ColabRemoteKernelRunner.fetch_account_colab_info(acct["id"], force=True)
        except Exception:
            pass
        acct = db.get_account_by_id(acct["id"]) or acct
    return acct


def build_oauth_popup_completion_html(
    success: bool,
    message: str,
    return_origin: Optional[str] = None,
) -> bytes:
    safe_origin = sanitize_return_origin(return_origin)
    target_origin_js = json.dumps(safe_origin)
    redirect_target = (
        f"{safe_origin}/"
        if success
        else f"{safe_origin}/?oauth_error={urllib.parse.quote(message)}"
    )
    payload_json = json.dumps({
        "type": "GOOGLE_OAUTH_COMPLETE",
        "status": "ok" if success else "error",
        "message": message,
    }).replace("<", "\\u003c")

    if success:
        html_doc = f"""<!DOCTYPE html>
<html lang="en">
<head><meta charset="UTF-8" /><title>Closing...</title></head>
<body style="background:#000;margin:0;">
  <script>
    (function() {{
      var msg = {payload_json};
      try {{
        if (window.opener && !window.opener.closed) {{
          window.opener.postMessage(msg, {target_origin_js});
          window.close();
          return;
        }}
      }} catch (e) {{}}
      window.location.replace({json.dumps(redirect_target)});
    }})();
  </script>
</body>
</html>"""
        return html_doc.encode("utf-8")

    safe_message = html.escape(message, quote=True)
    safe_redirect_attr = html.escape(redirect_target, quote=True)
    html_doc = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <title>Google Sign-In Error</title>
  <style>
    body {{
      background: #000000;
      color: #ededed;
      font-family: Inter, -apple-system, BlinkMacSystemFont, sans-serif;
      display: flex;
      align-items: center;
      justify-content: center;
      height: 100vh;
      margin: 0;
    }}
    .card {{
      background: #111111;
      border: 1px solid rgba(255, 255, 255, 0.14);
      border-radius: 6px;
      padding: 24px 28px;
      max-width: 420px;
      text-align: center;
    }}
    h2 {{ font-size: 15px; margin: 0 0 10px 0; color: hsl(360 50% 60%); }}
    p {{ font-size: 13px; color: #a1a1a1; line-height: 1.5; margin: 0 0 16px 0; }}
    a {{
      display: inline-block;
      padding: 8px 14px;
      background: hsl(220 50% 60%);
      color: #ffffff;
      text-decoration: none;
      border-radius: 6px;
      font-size: 13px;
      font-weight: 500;
    }}
  </style>
</head>
<body>
  <div class="card">
    <h2>Google Sign-In Error</h2>
    <p>{safe_message}</p>
    <a href="{safe_redirect_attr}">Return to STT Workstation</a>
  </div>
  <script>
    (function() {{
      var msg = {payload_json};
      try {{
        if (window.opener && !window.opener.closed) {{
          window.opener.postMessage(msg, {target_origin_js});
        }}
      }} catch (e) {{}}
    }})();
  </script>
</body>
</html>"""
    return html_doc.encode("utf-8")


class OAuthLoopbackCallbackHandler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:
        pass

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        qs = urllib.parse.parse_qs(parsed.query)
        err = qs.get("error", [None])[0]
        code = qs.get("code", [None])[0]
        state = qs.get("state", [None])[0]
        return_origin = PurePythonGoogleOAuth.peek_oauth_return_origin(state)

        if err or not code:
            html_bytes = build_oauth_popup_completion_html(
                success=False,
                message=f"Google Sign-In was cancelled or returned an error ({err or 'missing_code'}).",
                return_origin=return_origin,
            )
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(html_bytes)))
            self.end_headers()
            self.wfile.write(html_bytes)
            return

        try:
            acct = complete_oauth_callback(code=code, state=state)
            html_bytes = build_oauth_popup_completion_html(
                success=True,
                message=f"Signed in as {acct['email']}.",
                return_origin=return_origin,
            )
        except Exception as exc:
            print(f"[OAuth] Callback error: {exc}")
            html_bytes = build_oauth_popup_completion_html(
                success=False,
                message=f"Failed to complete Google Sign-In: {exc}",
                return_origin=return_origin,
            )

        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(html_bytes)))
        self.end_headers()
        self.wfile.write(html_bytes)


_loopback_server_started = False
_loopback_lock = threading.Lock()


def ensure_oauth_loopback_server_started() -> None:
    global _loopback_server_started
    with _loopback_lock:
        if _loopback_server_started:
            return
        try:
            srv = ThreadingHTTPServer(("0.0.0.0", GOOGLE_OAUTH_LOOPBACK_PORT), OAuthLoopbackCallbackHandler)
            t = threading.Thread(target=srv.serve_forever, daemon=True, name="oauth-loopback-8085")
            t.start()
            _loopback_server_started = True
            print(f"OAuth loopback callback server listening on http://localhost:{GOOGLE_OAUTH_LOOPBACK_PORT}/")
        except Exception as exc:
            print(f"Warning: could not bind port {GOOGLE_OAUTH_LOOPBACK_PORT} for OAuth loopback ({exc}).")
