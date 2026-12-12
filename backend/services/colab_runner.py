import base64
import html
import json
import re
import threading
import time
import urllib.parse
import uuid
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional

import requests

from backend.database import DEFAULT_COLAB_RUNTIME, VALID_COLAB_RUNTIMES, db
from backend.services.colab_worker_script import build_remote_colab_python_script
from backend.services.gdrive_api import sanitize_drive_folder_stem
from backend.services.google_oauth import GoogleDriveBridge


class ColabRemoteKernelRunner:
    """
    Manages Google Colab Runtime lifecycle (only starting when Transcribe is clicked),
    strictly maps the 7 runtime options without silent fallback, downloads audio directly
    from Google Drive API v3 onto the Colab VM, runs faster-whisper, and saves
    <stem>.json directly back to STT Workstation/exports/ via Drive API v3.
    """

    COLAB_DOMAIN = "https://colab.research.google.com"
    COLAB_API_DOMAIN = "https://colab.pa.googleapis.com"
    TUN_ENDPOINT = "/tun/m"

    _runtime_lock = threading.RLock()
    _active_runtimes: Dict[str, Dict[str, Any]] = {}
    _job_runtimes: Dict[str, Any] = {}
    _active_job_accounts: Dict[str, str] = {}
    _last_assignments_poll: Dict[str, float] = {}
    _last_colab_info_poll: Dict[str, float] = {}
    _cancelled_jobs: set[str] = set()
    RUNTIME_LIVENESS_TTL_SECONDS = 15.0
    COLAB_INFO_TTL_SECONDS = 60.0

    class ColabHTTPError(RuntimeError):
        def __init__(self, status_code: int, reason: str, raw_body: str, message: str):
            super().__init__(message)
            self.status_code = status_code
            self.reason = reason
            self.raw_body = raw_body

    @staticmethod
    def _uuid_to_web_safe_base64(u: uuid.UUID) -> str:
        s = str(u).replace("-", "_")
        return s + ("." * (44 - len(s)))

    @classmethod
    def _strip_xssi(cls, text: str) -> str:
        for prefix in (")]}'\n", ")]}'"):
            if text.startswith(prefix):
                return text[len(prefix):].strip()
        return text.strip()

    @staticmethod
    def map_gpu_label_to_colab_spec(runtime_label: str) -> Dict[str, Optional[str]]:
        """
        Strictly maps each of the 7 user-selectable runtime options to its exact Colab hardware spec.
        Never falls back to another tier automatically.
        """
        label = (runtime_label or DEFAULT_COLAB_RUNTIME).strip()
        mapping: Dict[str, Dict[str, Optional[str]]] = {
            "CPU (Free)": {"variant": None, "accelerator": None, "shape": None},
            "GPU - T4 16GB VRAM (Free)": {"variant": "GPU", "accelerator": "T4", "shape": None},
            "GPU - L4 24GB VRAM (Pro)": {"variant": "GPU", "accelerator": "L4", "shape": None},
            "GPU - A100 40GB VRAM (Pro)": {"variant": "GPU", "accelerator": "A100", "shape": None},
            "GPU - A100 80GB VRAM (Pro)": {"variant": "GPU", "accelerator": "A100", "shape": "hm"},
            "GPU - G4 96GB VRAM (Pro+)": {"variant": "GPU", "accelerator": "G4", "shape": None},
            "GPU - H100 80GB VRAM (Pro+)": {"variant": "GPU", "accelerator": "H100", "shape": None},
        }
        if label in mapping:
            return mapping[label]
        upper = label.upper()
        if "CPU" in upper:
            return {"variant": None, "accelerator": None, "shape": None}
        if "H100" in upper:
            return {"variant": "GPU", "accelerator": "H100", "shape": None}
        if "G4" in upper:
            return {"variant": "GPU", "accelerator": "G4", "shape": None}
        if "80GB" in upper and "A100" in upper:
            return {"variant": "GPU", "accelerator": "A100", "shape": "hm"}
        if "A100" in upper:
            return {"variant": "GPU", "accelerator": "A100", "shape": None}
        if "L4" in upper:
            return {"variant": "GPU", "accelerator": "L4", "shape": None}
        return {"variant": "GPU", "accelerator": "T4", "shape": None}

    @classmethod
    def filter_valid_runtimes(cls, eligible_gpus: Optional[List[str]]) -> List[str]:
        if eligible_gpus is None:
            return list(VALID_COLAB_RUNTIMES)
        allowed = {str(g).strip().upper() for g in eligible_gpus if str(g).strip()}
        filtered: List[str] = []
        for label in VALID_COLAB_RUNTIMES:
            spec = cls.map_gpu_label_to_colab_spec(label)
            acc = spec.get("accelerator")
            if acc is None or acc.upper() in allowed:
                filtered.append(label)
        return filtered or ["CPU (Free)"]

    @staticmethod
    def _parse_colab_tier(raw_tier: Any, compute_units: Optional[float]) -> Optional[str]:
        if raw_tier is None:
            if compute_units is not None and compute_units > 0:
                return "Pay-as-you-go"
            return None
        if isinstance(raw_tier, int):
            if raw_tier == 2:
                return "Pro+"
            if raw_tier == 1:
                return "Pro"
            if raw_tier == 0:
                return "Pay-as-you-go" if (compute_units is not None and compute_units > 0) else "Free"
        s = str(raw_tier).strip().upper()
        if "PRO_PLUS" in s or "PRO+" in s or s == "2":
            return "Pro+"
        if "PRO" in s or s == "1":
            return "Pro"
        if "FREE" in s or "NONE" in s or "UNSPECIFIED" in s or s == "0":
            return "Pay-as-you-go" if (compute_units is not None and compute_units > 0) else "Free"
        return str(raw_tier).strip()

    @staticmethod
    def _extract_eligible_gpus(payload: Dict[str, Any]) -> Optional[List[str]]:
        gpus: List[str] = []
        found_key = False

        elig_acc = payload.get("eligibleAccelerators")
        if isinstance(elig_acc, list):
            found_key = True
            for item in elig_acc:
                if not isinstance(item, dict):
                    continue
                variant = str(item.get("variant") or "").upper()
                if variant in ("GPU", "VARIANT_GPU", "1", ""):
                    models = item.get("models")
                    if isinstance(models, list):
                        for m in models:
                            clean = str(m).strip().upper()
                            if clean and clean not in gpus:
                                gpus.append(clean)

        elig_gpus = payload.get("eligibleGpus")
        if isinstance(elig_gpus, list):
            found_key = True
            for m in elig_gpus:
                clean = str(m).strip().upper()
                if clean and clean not in gpus:
                    gpus.append(clean)

        return gpus if found_key else None

    @classmethod
    def fetch_account_colab_info(
        cls,
        account_id: str,
        force: bool = False,
    ) -> Optional[Dict[str, Any]]:
        now = time.time()
        with cls._runtime_lock:
            last_poll = cls._last_colab_info_poll.get(account_id, 0.0)
        if not force and (now - last_poll) < cls.COLAB_INFO_TTL_SECONDS:
            return None

        acct = db.get_account_by_id(account_id)
        if not acct or not acct.get("encrypted_access_token"):
            return None

        try:
            token = GoogleDriveBridge(acct).get_valid_access_token()
            if not token:
                return None
            with cls._runtime_lock:
                cls._last_colab_info_poll[account_id] = time.time()

            data: Dict[str, Any] = {}
            try:
                user_info_resp = requests.get(
                    f"{cls.COLAB_API_DOMAIN}/v1/user-info",
                    params={"get_ccu_consumption_info": "true"},
                    headers={
                        "Authorization": f"Bearer {token}",
                        "Accept": "application/json",
                        "X-Colab-Client-Agent": "colab-cli",
                    },
                    timeout=10,
                )
                if user_info_resp.ok:
                    cleaned_ui = cls._strip_xssi(user_info_resp.text)
                    parsed_ui = json.loads(cleaned_ui) if cleaned_ui else {}
                    if isinstance(parsed_ui, dict):
                        data = parsed_ui
            except Exception:
                data = {}

            ccu_data: Dict[str, Any] = {}
            missing_balance = (
                "paidComputeUnitsBalance" not in data
                and "currentBalance" not in data
                and not (
                    isinstance(data.get("consumptionUserInfo"), dict)
                    and "currentBalance" in data["consumptionUserInfo"]
                )
            )
            missing_gpus = "eligibleAccelerators" not in data and "eligibleGpus" not in data
            if not data or missing_balance or missing_gpus:
                try:
                    ccu_url = f"{cls.COLAB_DOMAIN}{cls.TUN_ENDPOINT}/ccu-info?authuser=0"
                    ccu_data = cls._colab_http_json(ccu_url, access_token=token, method="GET", timeout=10)
                except Exception:
                    ccu_data = {}

            merged: Dict[str, Any] = {}
            if isinstance(ccu_data, dict):
                merged.update(ccu_data)
            if isinstance(data, dict):
                merged.update(data)
            if not merged:
                return None

            raw_cu = merged.get("paidComputeUnitsBalance")
            if raw_cu is None:
                raw_cu = merged.get("currentBalance")
            if raw_cu is None and isinstance(merged.get("consumptionUserInfo"), dict):
                raw_cu = merged["consumptionUserInfo"].get("currentBalance")
            compute_units: Optional[float] = None
            if raw_cu is not None:
                try:
                    compute_units = max(0.0, round(float(raw_cu), 1))
                except (TypeError, ValueError):
                    compute_units = None

            tier = cls._parse_colab_tier(merged.get("subscriptionTier"), compute_units)
            eligible_gpus = cls._extract_eligible_gpus(merged)

            if tier is None and compute_units is None and eligible_gpus is None:
                return None

            db.update_account_colab_info(
                account_id=account_id,
                colab_tier=tier,
                colab_compute_units=compute_units,
                colab_eligible_gpus=eligible_gpus,
            )
            return {
                "colab_tier": tier,
                "colab_compute_units": compute_units,
                "colab_eligible_gpus": eligible_gpus,
            }
        except Exception:
            return None

    @staticmethod
    def _proxy_headers(proxy_token: str) -> Dict[str, str]:
        return {
            "X-Colab-Client-Agent": "colab-cli",
            "X-Colab-Runtime-Proxy-Token": proxy_token,
        }

    @staticmethod
    def _map_assignment_to_runtime_label(
        accelerator: Optional[str],
        machine_shape: Any = None,
    ) -> str:
        acc = str(accelerator or "").strip().upper()
        shape_str = str(machine_shape if machine_shape is not None else "").strip().upper()
        is_high_ram = shape_str in ("1", "HIGH_RAM", "HM")
        if not acc or acc == "NONE":
            return "CPU (Free)"
        if acc == "H100":
            return "GPU - H100 80GB VRAM (Pro+)"
        if acc == "G4":
            return "GPU - G4 96GB VRAM (Pro+)"
        if acc == "A100":
            return "GPU - A100 80GB VRAM (Pro)" if is_high_ram else "GPU - A100 40GB VRAM (Pro)"
        if acc == "L4":
            return "GPU - L4 24GB VRAM (Pro)"
        if acc == "T4":
            return "GPU - T4 16GB VRAM (Free)"
        return DEFAULT_COLAB_RUNTIME

    @classmethod
    def _unassign_endpoint(cls, endpoint: str, access_token: str, timeout: int = 20) -> None:
        unassign_url = f"{cls.COLAB_DOMAIN}{cls.TUN_ENDPOINT}/unassign/{urllib.parse.quote(endpoint)}?authuser=0"
        get_res = cls._colab_http_json(unassign_url, access_token=access_token, method="GET", timeout=timeout)
        xsrf = get_res.get("token", "")
        extra = {"X-Goog-Colab-Token": xsrf} if xsrf else None
        cls._colab_http_json(
            unassign_url,
            access_token=access_token,
            method="POST",
            extra_headers=extra,
            timeout=timeout,
        )

    @classmethod
    def sync_active_runtime_from_colab(
        cls,
        account_id: str,
        force: bool = False,
    ) -> Optional[Dict[str, Any]]:
        """
        Queries Google Colab's authoritative /tun/m/assignments endpoint using a valid OAuth
        access token so the active runtime pill stays accurate across idle periods, proxy token
        rotations, and Docker container restarts.
        """
        with cls._runtime_lock:
            account_busy = account_id in cls._active_job_accounts.values()
            cached = dict(cls._active_runtimes[account_id]) if account_id in cls._active_runtimes else None
            last_poll = cls._last_assignments_poll.get(account_id, 0.0)

        if account_busy and not force:
            return cached

        now = time.time()
        if not force and (now - last_poll) < cls.RUNTIME_LIVENESS_TTL_SECONDS:
            return cached

        acct = db.get_account_by_id(account_id)
        if not acct or not acct.get("encrypted_access_token"):
            return cached

        try:
            token = GoogleDriveBridge(acct).get_valid_access_token()
            if not token:
                return cached
            with cls._runtime_lock:
                cls._last_assignments_poll[account_id] = time.time()

            url = f"{cls.COLAB_DOMAIN}{cls.TUN_ENDPOINT}/assignments?authuser=0"
            data = cls._colab_http_json(url, access_token=token, method="GET", timeout=12)
            assignments = data.get("assignments") if isinstance(data, dict) else None
            if not isinstance(assignments, list):
                return cached

            if not assignments:
                with cls._runtime_lock:
                    if account_id not in cls._active_job_accounts.values():
                        cls._active_runtimes.pop(account_id, None)
                return None

            cached_ep = cached.get("endpoint") if cached else None
            chosen = next(
                (a for a in assignments if isinstance(a, dict) and a.get("endpoint") == cached_ep),
                assignments[0],
            )
            if not isinstance(chosen, dict):
                return cached

            endpoint = str(chosen.get("endpoint") or "")
            acc = str(chosen.get("accelerator") or "NONE")
            shape = chosen.get("machineShape")
            proxy_info = chosen.get("runtimeProxyInfo") or {}
            proxy_url = str(proxy_info.get("url") or (cached.get("proxy_url") if cached else "") or "").rstrip("/")
            proxy_token = str(proxy_info.get("token") or (cached.get("proxy_token") if cached else "") or "")
            label = (
                cached["runtime_label"]
                if cached and cached.get("endpoint") == endpoint and cached.get("runtime_label")
                else cls._map_assignment_to_runtime_label(acc, shape)
            )

            with cls._runtime_lock:
                existing = cls._active_runtimes.get(account_id)
                same_ep = bool(existing and existing.get("endpoint") == endpoint)
                updated_record: Dict[str, Any] = {
                    "account_id": account_id,
                    "runtime_label": label,
                    "proxy_url": proxy_url,
                    "proxy_token": proxy_token,
                    "endpoint": endpoint,
                    "accelerator": acc,
                    "access_token": token,
                    "assigned_at": (
                        existing["assigned_at"]
                        if same_ep and existing and existing.get("assigned_at")
                        else datetime.now(timezone.utc).isoformat()
                    ),
                    "last_checked_ts": time.time(),
                }
                if same_ep and existing:
                    if existing.get("kernel_id"):
                        updated_record["kernel_id"] = existing["kernel_id"]
                    if existing.get("session_id"):
                        updated_record["session_id"] = existing["session_id"]
                cls._active_runtimes[account_id] = updated_record
                return dict(updated_record)
        except Exception:
            return cached

    @classmethod
    def get_active_runtime(cls, account_id: Optional[str], verify_live: bool = False) -> Optional[Dict[str, Any]]:
        if not account_id:
            return None
        if verify_live:
            rt = cls.sync_active_runtime_from_colab(account_id, force=False)
        else:
            with cls._runtime_lock:
                rt = dict(cls._active_runtimes[account_id]) if account_id in cls._active_runtimes else None
        if not rt:
            return None

        return {
            "active": True,
            "account_id": rt["account_id"],
            "runtime_label": rt["runtime_label"],
            "endpoint": rt["endpoint"],
            "accelerator": rt["accelerator"],
            "assigned_at": rt["assigned_at"],
        }

    @classmethod
    def disconnect_active_runtime(cls, account_id: Optional[str], access_token: Optional[str] = None) -> bool:
        if not account_id:
            return False
        with cls._runtime_lock:
            rt = cls._active_runtimes.pop(account_id, None)
            cls._last_assignments_poll[account_id] = time.time()
        if not rt:
            return False

        endpoint = rt.get("endpoint")
        token = access_token or rt.get("access_token")
        if endpoint and token:
            try:
                cls._unassign_endpoint(endpoint, token, timeout=20)
            except Exception as exc:
                print(f"[ColabRunner] Non-fatal warning unassigning runtime {endpoint}: {exc}")
        return True

    @classmethod
    def is_job_cancelled(cls, job_id: str) -> bool:
        return job_id in cls._cancelled_jobs

    @classmethod
    def clear_job_cancelled(cls, job_id: str) -> None:
        cls._cancelled_jobs.discard(job_id)

    @classmethod
    def cancel_job_execution(cls, job_id: str) -> Optional[Dict[str, Any]]:
        cls._cancelled_jobs.add(job_id)
        rt = cls._job_runtimes.pop(job_id, None)
        if rt is not None:
            try:
                if getattr(rt, "_kernel_client", None) is not None:
                    try:
                        rt._kernel_client._manager.interrupt_kernel()
                    except Exception:
                        pass
                rt.stop(shutdown_kernel=False)
            except Exception:
                pass
        existing = db.get_job(job_id)
        if not existing:
            return None
        has_drive_audio = bool((existing.get("drive_audio_file_id") or "").strip())
        next_status = "UPLOADED" if has_drive_audio else "LOCAL_ONLY"
        next_stage = (
            "Transcription canceled. Ready to transcribe."
            if has_drive_audio
            else "Transcription canceled. Ready to upload."
        )
        return db.update_job_telemetry(
            job_id,
            status=next_status,
            current_stage=next_stage,
            progress_pct=0.0,
            error_message=None,
        )

    @classmethod
    def _build_assign_url(
        cls,
        notebook_hash: uuid.UUID,
        variant: Optional[str],
        accelerator: Optional[str],
        shape: Optional[str],
    ) -> str:
        params: Dict[str, str] = {
            "nbh": cls._uuid_to_web_safe_base64(notebook_hash),
            "authuser": "0",
        }
        if variant:
            params["variant"] = variant
        if accelerator:
            params["accelerator"] = accelerator
        if shape:
            params["shape"] = shape
        return f"{cls.COLAB_DOMAIN}{cls.TUN_ENDPOINT}/assign?{urllib.parse.urlencode(params)}"

    @classmethod
    def _sanitize_error_body(cls, raw_text: str) -> str:
        """Strip XSSI prefixes, scripts/styles, and HTML tags from Colab error responses."""
        cleaned = cls._strip_xssi(raw_text or "").strip()
        if not cleaned:
            return ""
        if cleaned.startswith("{") or cleaned.startswith("["):
            try:
                parsed = json.loads(cleaned)
                if isinstance(parsed, dict):
                    for key in ("error_description", "message", "detail", "error"):
                        val = parsed.get(key)
                        if isinstance(val, str) and val.strip():
                            cleaned = val.strip()
                            break
                        if isinstance(val, dict):
                            sub = val.get("message") or val.get("status")
                            if isinstance(sub, str) and sub.strip():
                                cleaned = sub.strip()
                                break
            except Exception:
                pass

        lower = cleaned.lower()
        if "<html" in lower or "<!doctype" in lower or "<body" in lower or "<title" in lower:
            title_m = re.search(r"<title[^>]*>(.*?)</title>", cleaned, flags=re.IGNORECASE | re.DOTALL)
            title_txt = ""
            if title_m:
                title_txt = html.unescape(re.sub(r"<[^>]+>", " ", title_m.group(1)))
                title_txt = re.sub(r"\s+", " ", title_txt).strip()
            no_blocks = re.sub(
                r"<(script|style)[^>]*>.*?</\1>",
                " ",
                cleaned,
                flags=re.IGNORECASE | re.DOTALL,
            )
            body_txt = html.unescape(re.sub(r"<[^>]+>", " ", no_blocks))
            body_txt = re.sub(r"\s+", " ", body_txt).strip()
            body_txt = re.sub(r"That[’']?s an error\.", "", body_txt, flags=re.IGNORECASE)
            body_txt = re.sub(r"That[’']?s all we know\.?", "", body_txt, flags=re.IGNORECASE)
            body_txt = re.sub(r"\b\d{3}\.\s*", "", body_txt)
            body_txt = re.sub(r"\s+", " ", body_txt).strip()
            if title_txt and title_txt.lower() not in body_txt.lower():
                cleaned = f"{title_txt}: {body_txt}".strip(" :")
            else:
                cleaned = body_txt or title_txt
            cleaned = cleaned.replace("!!1", "").strip()

        if len(cleaned) > 220:
            cleaned = cleaned[:217].rstrip() + "..."
        return cleaned

    @classmethod
    def _format_colab_http_error(
        cls,
        status_code: int,
        reason: str,
        raw_body: str,
        runtime_label: str = "",
    ) -> str:
        """Translate raw Colab HTTP errors into concise, readable diagnostics without HTML."""
        snippet = cls._sanitize_error_body(raw_body)
        target = f"'{runtime_label}'" if runtime_label else "the requested Colab runtime"

        if status_code == 400:
            detail = (
                f"Colab rejected {target}. Your Google account may not have entitlement "
                f"for this GPU tier (for example Pro+ for H100/G4) or that accelerator spec is unavailable right now."
            )
            if (
                snippet
                and "malformed" not in snippet.lower()
                and "bad request" not in snippet.lower()
                and "error 400" not in snippet.lower()
            ):
                detail = f"{detail} ({snippet})"
            return detail

        if status_code in (401, 403):
            return (
                f"Google Colab authorization failed or expired (HTTP {status_code}). "
                "Please reconnect your Google account and retry."
            )

        if status_code == 412:
            extra = snippet or "Too many active Colab runtimes on this account."
            return f"Colab precondition failed / active runtime limit reached (HTTP 412): {extra}"

        if status_code == 429:
            extra = snippet or "Compute quota or rate limit reached. Try another runtime or wait before retrying."
            return f"Google Colab quota exceeded (HTTP 429): {extra}"

        if status_code in (502, 503, 504):
            return (
                f"Google Colab reported {target} is temporarily unavailable (HTTP {status_code} {reason}). "
                "This GPU may currently be out of capacity on Colab. Try another runtime (such as L4) or retry shortly."
            )

        return f"Colab HTTP {status_code} ({reason})" + (f": {snippet}" if snippet else "")

    @classmethod
    def _colab_http_json(
        cls,
        url: str,
        access_token: str,
        method: str = "GET",
        extra_headers: Optional[Dict[str, str]] = None,
        body_bytes: Optional[bytes] = None,
        timeout: int = 90,
    ) -> Dict[str, Any]:
        headers = {
            "Authorization": f"Bearer {access_token}",
            "Accept": "application/json",
            "X-Colab-Client-Agent": "colab-cli",
            "X-Colab-Tunnel": "Google",
        }
        if extra_headers:
            headers.update(extra_headers)
        data = b"" if (method == "POST" and body_bytes is None) else body_bytes
        if method == "POST" and body_bytes is None:
            headers.setdefault("Content-Length", "0")

        resp = requests.request(method, url, headers=headers, data=data, timeout=timeout)
        if not resp.ok:
            friendly = cls._format_colab_http_error(resp.status_code, resp.reason or "", resp.text)
            raise cls.ColabHTTPError(
                status_code=resp.status_code,
                reason=resp.reason or "",
                raw_body=resp.text,
                message=friendly,
            )
        cleaned = cls._strip_xssi(resp.text)
        return json.loads(cleaned) if cleaned else {}

    @staticmethod
    def _select_live_kernel_id(
        kernels: Any,
        preferred_kernel_id: Optional[str] = None,
    ) -> Optional[str]:
        if not isinstance(kernels, list):
            return preferred_kernel_id
        live_kernels = [
            k
            for k in kernels
            if isinstance(k, dict)
            and str(k.get("id") or "").strip()
            and str(k.get("execution_state") or "").lower() != "dead"
        ]
        if not live_kernels:
            return None
        if preferred_kernel_id and any(str(k["id"]) == preferred_kernel_id for k in live_kernels):
            return preferred_kernel_id
        live_kernels.sort(key=lambda k: str(k.get("last_activity") or ""), reverse=True)
        return str(live_kernels[0]["id"])

    @classmethod
    def _probe_runtime_kernels(
        cls,
        proxy_url: str,
        proxy_token: str,
        preferred_kernel_id: Optional[str] = None,
        attempts: int = 2,
        timeout: int = 10,
    ) -> tuple[bool, Optional[str]]:
        clean_url = str(proxy_url or "").rstrip("/")
        clean_token = str(proxy_token or "")
        if not clean_url or not clean_token:
            return False, None
        for attempt in range(max(1, attempts)):
            try:
                resp = requests.get(
                    f"{clean_url}/api/kernels",
                    params={"authuser": "0"},
                    headers=cls._proxy_headers(clean_token),
                    timeout=timeout,
                )
                if resp.status_code == 200:
                    kernels = resp.json() if resp.text else []
                    return True, cls._select_live_kernel_id(kernels, preferred_kernel_id)
                if resp.status_code in (401, 403, 404, 410):
                    return False, None
            except Exception:
                pass
            if attempt < attempts - 1:
                time.sleep(1.0)
        return False, None

    @classmethod
    def _is_cached_runtime_alive(cls, runtime_record: Dict[str, Any]) -> tuple[bool, Optional[str]]:
        proxy_url = str(runtime_record.get("proxy_url") or "").rstrip("/")
        proxy_token = str(runtime_record.get("proxy_token") or "")
        kernel_id = str(runtime_record.get("kernel_id") or "").strip() or None
        return cls._probe_runtime_kernels(
            proxy_url=proxy_url,
            proxy_token=proxy_token,
            preferred_kernel_id=kernel_id,
            attempts=2,
            timeout=10,
        )

    @classmethod
    def assign_colab_runtime(
        cls,
        account_id: str,
        access_token: str,
        runtime_label: str,
        progress_cb: Callable[[float, int, str], None],
    ) -> Dict[str, Any]:
        with cls._runtime_lock:
            existing = dict(cls._active_runtimes[account_id]) if account_id in cls._active_runtimes else None

        prev_kernel_id: Optional[str] = None
        if existing and existing.get("runtime_label") == runtime_label:
            prev_kernel_id = str(existing.get("kernel_id") or "").strip() or None
            alive, resolved_kernel_id = cls._is_cached_runtime_alive(existing)
            if not alive:
                refreshed = cls.sync_active_runtime_from_colab(account_id, force=True)
                if refreshed and refreshed.get("runtime_label") == runtime_label:
                    if not prev_kernel_id:
                        prev_kernel_id = str(refreshed.get("kernel_id") or "").strip() or None
                    alive, resolved_kernel_id = cls._is_cached_runtime_alive(refreshed)
                    if alive:
                        existing = refreshed
            if alive:
                with cls._runtime_lock:
                    live_ref = cls._active_runtimes.get(account_id)
                    if live_ref and live_ref.get("runtime_label") == runtime_label:
                        live_ref["access_token"] = access_token
                        live_ref["proxy_url"] = existing.get("proxy_url", live_ref.get("proxy_url", ""))
                        live_ref["proxy_token"] = existing.get("proxy_token", live_ref.get("proxy_token", ""))
                        live_ref["last_checked_ts"] = time.time()
                        if resolved_kernel_id:
                            live_ref["kernel_id"] = resolved_kernel_id
                        else:
                            live_ref.pop("kernel_id", None)
                            live_ref.pop("session_id", None)
                        reused = dict(live_ref)
                        reused["reused"] = True
                        return reused
            else:
                with cls._runtime_lock:
                    if cls._active_runtimes.get(account_id, {}).get("runtime_label") == runtime_label:
                        cls._active_runtimes.pop(account_id, None)
        elif existing and existing.get("runtime_label") != runtime_label:
            cls.disconnect_active_runtime(account_id, access_token=access_token)

        spec = cls.map_gpu_label_to_colab_spec(runtime_label)
        acc_display = spec["accelerator"] or "CPU"
        progress_cb(8.0, 0, f"Requesting Google Colab runtime ({runtime_label})...")

        nb_seed = f"stt-workstation-v1-{account_id}-{runtime_label}"
        nb_hash = uuid.uuid5(uuid.NAMESPACE_DNS, nb_seed)
        assign_url = cls._build_assign_url(
            notebook_hash=nb_hash,
            variant=spec["variant"],
            accelerator=spec["accelerator"],
            shape=spec["shape"],
        )

        try:
            proxy_info: Dict[str, Any] = {}
            assigned_acc = acc_display
            endpoint = ""
            reused_existing_vm = False

            for attempt in range(3):
                try:
                    get_data = cls._colab_http_json(assign_url, access_token=access_token, method="GET")
                    if "runtimeProxyInfo" in get_data and isinstance(get_data["runtimeProxyInfo"], dict):
                        reused_existing_vm = True
                        proxy_info = get_data["runtimeProxyInfo"]
                        assigned_acc = get_data.get("accelerator") or acc_display
                        endpoint = get_data.get("endpoint", "")
                    else:
                        xsrf_token = get_data.get("token")
                        if not xsrf_token:
                            raise RuntimeError(
                                f"Colab did not grant runtime '{runtime_label}'. Response: {get_data}"
                            )
                        post_data = cls._colab_http_json(
                            assign_url,
                            access_token=access_token,
                            method="POST",
                            extra_headers={"X-Goog-Colab-Token": xsrf_token},
                        )
                        proxy_info = post_data.get("runtimeProxyInfo") or {}
                        if not proxy_info.get("url") or not proxy_info.get("token"):
                            raise RuntimeError(
                                f"Colab refused '{runtime_label}' for this account tier (no runtime allocated): {post_data}"
                            )
                        assigned_acc = post_data.get("accelerator") or acc_display
                        endpoint = post_data.get("endpoint", "")
                    break
                except cls.ColabHTTPError as http_err:
                    if http_err.status_code in (502, 503, 504) and attempt < 2:
                        progress_cb(
                            8.0,
                            0,
                            f"Colab {runtime_label} temporarily busy (HTTP {http_err.status_code}), retrying ({attempt + 2}/3)...",
                        )
                        time.sleep(1.5 if attempt == 0 else 2.5)
                        continue
                    raise

            if spec["accelerator"] and assigned_acc and assigned_acc.upper() != spec["accelerator"].upper():
                if endpoint:
                    try:
                        cls._unassign_endpoint(endpoint, access_token, timeout=15)
                    except Exception:
                        pass
                raise RuntimeError(
                    f"Colab could not allocate '{runtime_label}' for this account (Colab offered '{assigned_acc}' instead). "
                    f"Verify your Colab subscription tier or select '{DEFAULT_COLAB_RUNTIME}'."
                )

            rt_record: Dict[str, Any] = {
                "account_id": account_id,
                "runtime_label": runtime_label,
                "proxy_url": proxy_info["url"].rstrip("/"),
                "proxy_token": proxy_info["token"],
                "endpoint": endpoint,
                "accelerator": assigned_acc,
                "access_token": access_token,
                "assigned_at": datetime.now(timezone.utc).isoformat(),
                "last_checked_ts": time.time(),
            }
            reused_flag = False
            if reused_existing_vm:
                vm_alive, adopted_kernel_id = cls._probe_runtime_kernels(
                    proxy_url=rt_record["proxy_url"],
                    proxy_token=rt_record["proxy_token"],
                    preferred_kernel_id=prev_kernel_id,
                    attempts=2,
                    timeout=8,
                )
                if vm_alive:
                    reused_flag = True
                    if adopted_kernel_id:
                        rt_record["kernel_id"] = adopted_kernel_id

            with cls._runtime_lock:
                cls._active_runtimes[account_id] = rt_record
            result = dict(rt_record)
            result["reused"] = reused_flag
            return result
        except cls.ColabHTTPError as http_err:
            detail = cls._format_colab_http_error(
                http_err.status_code,
                http_err.reason,
                http_err.raw_body,
                runtime_label=runtime_label,
            )
            raise RuntimeError(f"Failed to start Colab runtime '{runtime_label}': {detail}") from http_err
        except Exception as exc:
            raise RuntimeError(f"Failed to start Colab runtime '{runtime_label}': {exc}") from exc

    @classmethod
    def _download_file_from_jupyter_contents(
        cls,
        proxy_url: str,
        proxy_token: str,
        remote_filename: str,
    ) -> Optional[bytes]:
        remote_path = f"content/{remote_filename.lstrip('/')}"
        quoted_path = urllib.parse.quote(remote_path, safe="/")
        url = f"{proxy_url.rstrip('/')}/api/contents/{quoted_path}"
        try:
            resp = requests.get(
                url,
                params={"authuser": "0", "content": "1"},
                headers=cls._proxy_headers(proxy_token),
                timeout=60,
            )
            if resp.status_code != 200:
                return None
            data = resp.json()
            content = data.get("content")
            fmt = data.get("format")
            if content is None:
                return None
            if fmt == "base64":
                return base64.b64decode(content)
            if fmt == "json" or isinstance(content, dict):
                return json.dumps(content).encode("utf-8")
            return str(content).encode("utf-8")
        except Exception:
            return None

    @classmethod
    def _wait_for_runtime_proxy_ready(
        cls,
        proxy_url: str,
        proxy_token: str,
        runtime_label: str,
        job_id: str,
        progress_cb: Callable[[float, int, str], None],
        max_attempts: int = 10,
    ) -> Optional[str]:
        """
        Newly allocated Google Colab runtimes (*.prod.r.colab.dev) often take 2-8 seconds
        for DNS propagation and Jupyter proxy startup right after /tun/m/assign returns.
        Wait cleanly with retry before creating or attaching to a kernel, and return an
        existing live kernel ID if one is already running on the VM.
        """
        last_err_text = ""
        for attempt in range(max_attempts):
            if cls.is_job_cancelled(job_id):
                raise RuntimeError("CANCELLED_BY_USER")
            try:
                resp = requests.get(
                    f"{proxy_url.rstrip('/')}/api/kernels",
                    params={"authuser": "0"},
                    headers=cls._proxy_headers(proxy_token),
                    timeout=8,
                )
                if resp.status_code == 200:
                    kernels = resp.json() if resp.text else []
                    return cls._select_live_kernel_id(kernels)
                if resp.status_code in (502, 503, 504):
                    last_err_text = f"HTTP {resp.status_code}"
                else:
                    last_err_text = f"HTTP {resp.status_code}: {cls._sanitize_error_body(resp.text)}"
            except requests.exceptions.RequestException as exc:
                last_err_text = str(exc)

            if attempt < max_attempts - 1:
                if attempt >= 1:
                    progress_cb(
                        11.0,
                        0,
                        f"Waiting for {runtime_label} to finish booting ({attempt + 1}/{max_attempts})...",
                    )
                time.sleep(2.0)

        lower = last_err_text.lower()
        if "nameresolutionerror" in lower or "no address associated" in lower or "failed to resolve" in lower:
            raise RuntimeError(
                f"Could not resolve the new Colab runtime address for '{runtime_label}'. "
                "Google Colab's DNS for this VM did not propagate in time. Disconnect the runtime or click Transcribe to retry."
            )
        raise RuntimeError(
            f"Colab runtime '{runtime_label}' did not become reachable after startup ({last_err_text[:160]}). "
            "Try clicking Transcribe again."
        )

    @classmethod
    def run_job_on_colab_gpu(
        cls,
        account_row: Dict[str, Any],
        job: Dict[str, Any],
        access_token: str,
        gcp_project_id: str,
        drive_audio_file_id: str,
        drive_export_folder_id: str,
        runtime_label: str,
        progress_cb: Callable[[float, int, str], None],
    ) -> Dict[str, Any]:
        from colab_cli.runtime import ColabRuntime

        job_id = job["id"]
        account_id = account_row["id"]
        run_id = uuid.uuid4().hex
        original_filename = job.get("original_filename") or "audio.wav"
        export_stem = sanitize_drive_folder_stem(original_filename)
        audio_bytes_len = int(job.get("file_size_bytes") or 0)
        cls._cancelled_jobs.discard(job_id)

        with cls._runtime_lock:
            cls._active_job_accounts[job_id] = account_id

        stop_keepalive = threading.Event()
        runtime: Optional[ColabRuntime] = None
        try:
            runtime_info = cls.assign_colab_runtime(
                account_id=account_id,
                access_token=access_token,
                runtime_label=runtime_label,
                progress_cb=progress_cb,
            )
            proxy_url = runtime_info["proxy_url"]
            proxy_token = runtime_info["proxy_token"]
            endpoint = runtime_info["endpoint"]
            allocated_acc = runtime_info["accelerator"]

            if not runtime_info.get("reused"):
                progress_cb(10.0, 0, f"Connecting to {runtime_label}...")
                try:
                    discovered_kernel_id = cls._wait_for_runtime_proxy_ready(
                        proxy_url=proxy_url,
                        proxy_token=proxy_token,
                        runtime_label=runtime_label,
                        job_id=job_id,
                        progress_cb=progress_cb,
                    )
                except Exception:
                    with cls._runtime_lock:
                        if cls._active_runtimes.get(account_id, {}).get("endpoint") == endpoint:
                            cls._active_runtimes.pop(account_id, None)
                    raise
                if discovered_kernel_id:
                    runtime_info["kernel_id"] = discovered_kernel_id
                    with cls._runtime_lock:
                        if account_id in cls._active_runtimes:
                            cls._active_runtimes[account_id]["kernel_id"] = discovered_kernel_id
                    progress_cb(12.0, 0, f"Connected to {runtime_label}.")
                else:
                    progress_cb(12.0, 0, f"Connected to {runtime_label}. Starting kernel...")
            else:
                progress_cb(12.0, 0, f"Connected to {runtime_label}.")

            def _keepalive_loop() -> None:
                while not stop_keepalive.wait(45.0):
                    if not endpoint:
                        break
                    try:
                        ka_url = f"{cls.COLAB_DOMAIN}{cls.TUN_ENDPOINT}/{endpoint}/keep-alive/?authuser=0"
                        requests.get(
                            ka_url,
                            headers={
                                "Authorization": f"Bearer {access_token}",
                                "X-Colab-Tunnel": "Google",
                                "X-Colab-Client-Agent": "colab-cli",
                            },
                            timeout=15,
                        )
                    except Exception:
                        pass

            ka_thread = threading.Thread(target=_keepalive_loop, daemon=True)
            ka_thread.start()

            if cls.is_job_cancelled(job_id):
                raise RuntimeError("CANCELLED_BY_USER")

            cached_kernel_id = runtime_info.get("kernel_id")

            def _connect_kernel(k_id: Optional[str]) -> ColabRuntime:
                nonlocal proxy_url, proxy_token
                target_kernel_id = k_id
                last_conn_err: Optional[Exception] = None
                for k_attempt in range(3):
                    if cls.is_job_cancelled(job_id):
                        raise RuntimeError("CANCELLED_BY_USER")
                    rt_obj: Optional[ColabRuntime] = None
                    try:
                        rt_obj = ColabRuntime(proxy_url, proxy_token, kernel_id=target_kernel_id)
                        cls._job_runtimes[job_id] = rt_obj
                        kc = rt_obj.kernel_client
                        ws_inner = getattr(getattr(kc, "_manager", None), "client", None)
                        if ws_inner is not None and hasattr(ws_inner, "connection_ready"):
                            if not ws_inner.connection_ready.wait(timeout=30.0):
                                raise TimeoutError("Timed out waiting for Colab kernel WebSocket handshake.")
                        return rt_obj
                    except Exception as exc:
                        last_conn_err = exc
                        try:
                            if rt_obj is not None:
                                rt_obj.stop(shutdown_kernel=False)
                        except Exception:
                            pass
                        if k_attempt < 2:
                            time.sleep(1.5 if target_kernel_id else 2.0)
                            if target_kernel_id is not None:
                                # Refresh proxy token if stale and verify whether the kernel is still alive
                                alive_now, live_k_id = cls._probe_runtime_kernels(
                                    proxy_url=proxy_url,
                                    proxy_token=proxy_token,
                                    preferred_kernel_id=target_kernel_id,
                                    attempts=1,
                                    timeout=8,
                                )
                                if not alive_now:
                                    refreshed_rt = cls.sync_active_runtime_from_colab(account_id, force=True)
                                    if refreshed_rt and refreshed_rt.get("endpoint") == endpoint:
                                        proxy_url = refreshed_rt["proxy_url"]
                                        proxy_token = refreshed_rt["proxy_token"]
                                        alive_now, live_k_id = cls._probe_runtime_kernels(
                                            proxy_url=proxy_url,
                                            proxy_token=proxy_token,
                                            preferred_kernel_id=target_kernel_id,
                                            attempts=1,
                                            timeout=8,
                                        )
                                if alive_now and not live_k_id:
                                    break
                                if alive_now and live_k_id:
                                    target_kernel_id = live_k_id
                assert last_conn_err is not None
                raise last_conn_err

            try:
                runtime = _connect_kernel(cached_kernel_id)
            except Exception as attach_exc:
                if not cached_kernel_id:
                    raise
                print(
                    f"[ColabRunner] Could not attach to cached kernel {cached_kernel_id} on {endpoint} "
                    f"({attach_exc}); starting a fresh kernel."
                )
                with cls._runtime_lock:
                    live_ref = cls._active_runtimes.get(account_id)
                    if live_ref:
                        live_ref.pop("kernel_id", None)
                        live_ref.pop("session_id", None)
                runtime = _connect_kernel(None)

            resolved_live_kernel_id = (
                getattr(getattr(runtime, "_kernel_client", None), "id", None)
                or runtime.kernel_id
            )
            with cls._runtime_lock:
                if account_id in cls._active_runtimes:
                    cls._active_runtimes[account_id]["kernel_id"] = resolved_live_kernel_id
                    cls._active_runtimes[account_id]["session_id"] = runtime.session_id
                    cls._active_runtimes[account_id]["proxy_url"] = proxy_url
                    cls._active_runtimes[account_id]["proxy_token"] = proxy_token
                    cls._active_runtimes[account_id]["last_checked_ts"] = time.time()

            if cls.is_job_cancelled(job_id):
                raise RuntimeError("CANCELLED_BY_USER")

            script_code = build_remote_colab_python_script(
                job_id=job_id,
                whisper_model=job["whisper_model"],
                language_override=job.get("language_override"),
                drive_access_token=access_token,
                gcp_project_id=gcp_project_id,
                drive_audio_file_id=drive_audio_file_id,
                drive_export_folder_id=drive_export_folder_id,
                original_filename=original_filename,
                export_stem=export_stem,
                duration_ms=int(job.get("duration_ms") or 0),
                sample_rate=int(job.get("sample_rate") or 44100),
                expected_audio_bytes=audio_bytes_len,
                run_id=run_id,
            )

            def _on_stream_output(out_item: Dict[str, Any]) -> None:
                text_chunk = out_item.get("text", "")
                if not text_chunk:
                    return
                last_progress_data = None
                for line in str(text_chunk).splitlines():
                    line_s = line.strip()
                    if line_s.startswith("COLAB_PROGRESS:"):
                        try:
                            last_progress_data = json.loads(line_s[len("COLAB_PROGRESS:"):])
                        except Exception:
                            pass
                if last_progress_data:
                    progress_cb(
                        float(last_progress_data.get("pct", 50.0)),
                        0,
                        str(last_progress_data.get("stage", f"Transcribing on Colab ({allocated_acc})...")),
                    )

            exec_outputs = runtime.execute_code(
                script_code,
                allow_stdin=False,
                output_hook=_on_stream_output,
                timeout=900,
            )

            if cls.is_job_cancelled(job_id):
                raise RuntimeError("CANCELLED_BY_USER")

            error_accum: List[str] = []
            stdout_parts: List[str] = []
            for out_item in exec_outputs:
                if "text" in out_item:
                    stdout_parts.append(str(out_item["text"]))
                elif out_item.get("output_type") == "error":
                    error_accum.append(f"{out_item.get('ename', 'Error')}: {out_item.get('evalue', '')}")

            if error_accum:
                raise RuntimeError("Colab runtime error: " + "; ".join(error_accum))

            full_stdout = "".join(stdout_parts)
            if "COLAB_RESULT_JSON_START" in full_stdout and "COLAB_RESULT_JSON_END" in full_stdout:
                json_part = full_stdout.split("COLAB_RESULT_JSON_START", 1)[1].split("COLAB_RESULT_JSON_END", 1)[0].strip()
                parsed_result = json.loads(json_part)
                if parsed_result.get("run_id") == run_id:
                    return parsed_result

            dl_bytes = cls._download_file_from_jupyter_contents(
                proxy_url=proxy_url,
                proxy_token=proxy_token,
                remote_filename=f"result_{job_id}.json",
            )
            if dl_bytes:
                parsed_dl = json.loads(dl_bytes.decode("utf-8"))
                if parsed_dl.get("run_id") == run_id:
                    return parsed_dl
                raise RuntimeError("Colab runtime returned stale transcript output from an earlier run.")

            raise RuntimeError("Colab runtime finished without returning transcript output.")
        finally:
            stop_keepalive.set()
            cls._job_runtimes.pop(job_id, None)
            with cls._runtime_lock:
                cls._active_job_accounts.pop(job_id, None)
                if account_id in cls._active_runtimes:
                    cls._active_runtimes[account_id]["last_checked_ts"] = time.time()
            if runtime is not None:
                try:
                    runtime.stop(shutdown_kernel=False)
                except Exception:
                    pass
