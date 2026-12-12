import json
from typing import Optional


def build_remote_colab_python_script(
    job_id: str,
    whisper_model: str,
    language_override: Optional[str],
    drive_access_token: str,
    gcp_project_id: str,
    drive_audio_file_id: str,
    drive_export_folder_id: str,
    original_filename: str,
    export_stem: str,
    duration_ms: int = 0,
    sample_rate: int = 44100,
    expected_audio_bytes: Optional[int] = None,
    run_id: str = "",
) -> str:
    """Build the Python worker payload executed inside the remote Google Colab kernel."""
    cfg_json = json.dumps({
        "job_id": job_id,
        "whisper_model": whisper_model,
        "language_override": language_override,
        "drive_access_token": drive_access_token,
        "gcp_project_id": gcp_project_id,
        "drive_audio_file_id": drive_audio_file_id,
        "drive_export_folder_id": drive_export_folder_id,
        "original_filename": original_filename,
        "export_stem": export_stem,
        "duration_ms": duration_ms,
        "sample_rate": sample_rate,
        "expected_audio_bytes": expected_audio_bytes,
        "run_id": run_id,
    })
    return f"""
import gc, json, os, shutil, subprocess, sys, time, uuid
from datetime import datetime, timezone
import requests

CFG = json.loads({cfg_json!r})
job_id = CFG["job_id"]

stale_result_path = f"/content/result_{{job_id}}.json"
if os.path.exists(stale_result_path):
    try:
        os.remove(stale_result_path)
    except Exception:
        pass

def emit_progress(pct, stage):
    print("COLAB_PROGRESS:" + json.dumps({{"pct": round(float(pct), 1), "stage": stage}}), flush=True)

def fmt_tc(ms):
    total_ms = max(0, int(ms))
    hours = total_ms // 3600000
    rem = total_ms % 3600000
    minutes = rem // 60000
    rem = rem % 60000
    seconds = rem // 1000
    millis = rem % 1000
    return f"{{hours:02d}}:{{minutes:02d}}:{{seconds:02d}}.{{millis:03d}}"

drive_headers = {{
    "Authorization": "Bearer " + CFG["drive_access_token"],
    "X-Goog-User-Project": CFG["gcp_project_id"],
}}

# 1. Detect Colab hardware once per live kernel
_rt_env = globals().setdefault("_STT_RUNTIME_ENV", {{}})
if "hw_name" not in _rt_env:
    hw = "Colab CPU Runtime"
    try:
        out = subprocess.check_output(["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"], text=True, timeout=5).strip()
        if out:
            hw = out.splitlines()[0].strip()
    except Exception:
        pass
    _rt_env["hw_name"] = hw
hw_name = _rt_env["hw_name"]

# 2. Reuse cached audio on the Colab SSD when re-transcribing the same Drive file
cache_root = "/content/stt_audio_cache"
os.makedirs(cache_root, exist_ok=True)
file_cache_dir = os.path.join(cache_root, CFG["drive_audio_file_id"])
os.makedirs(file_cache_dir, exist_ok=True)
safe_audio_name = os.path.basename(CFG.get("original_filename") or "audio.wav") or "audio.wav"
local_audio_path = os.path.join(file_cache_dir, safe_audio_name)
expected_bytes = int(CFG.get("expected_audio_bytes") or 0)

cached_ok = (
    os.path.isfile(local_audio_path)
    and os.path.getsize(local_audio_path) > 0
    and (expected_bytes <= 0 or os.path.getsize(local_audio_path) == expected_bytes)
)

if cached_ok:
    os.utime(file_cache_dir, None)
else:
    # Keep at most 2 previous audio cache directories so the VM disk stays clean
    try:
        entries = [
            os.path.join(cache_root, d)
            for d in os.listdir(cache_root)
            if d != CFG["drive_audio_file_id"] and os.path.isdir(os.path.join(cache_root, d))
        ]
        entries.sort(key=lambda p: os.path.getmtime(p), reverse=True)
        for old_dir in entries[2:]:
            shutil.rmtree(old_dir, ignore_errors=True)
    except Exception:
        pass

    emit_progress(14.0, "Downloading audio from Google Drive...")
    dl_url = "https://www.googleapis.com/drive/v3/files/" + CFG["drive_audio_file_id"]
    dl_resp = requests.get(dl_url, params={{"alt": "media"}}, headers=drive_headers, stream=True, timeout=180)
    if dl_resp.status_code != 200:
        raise RuntimeError(f"Failed to download audio from Google Drive (HTTP {{dl_resp.status_code}}): {{dl_resp.text[:240]}}")

    total_dl = int(dl_resp.headers.get("Content-Length") or expected_bytes or 0)
    downloaded = 0
    last_emit_ratio = -1.0
    tmp_audio_path = local_audio_path + ".part"
    with open(tmp_audio_path, "wb") as af:
        for chunk in dl_resp.iter_content(chunk_size=1024 * 1024):
            if not chunk:
                continue
            af.write(chunk)
            downloaded += len(chunk)
            if total_dl > 0:
                ratio = min(1.0, downloaded / total_dl)
                if ratio - last_emit_ratio >= 0.1 or ratio >= 1.0:
                    last_emit_ratio = ratio
                    emit_progress(14.0 + ratio * 12.0, f"Downloading audio from Google Drive ({{int(ratio * 100)}}%)...")
    os.replace(tmp_audio_path, local_audio_path)

if not os.path.isfile(local_audio_path) or os.path.getsize(local_audio_path) == 0:
    raise RuntimeError("Downloaded audio file from Google Drive was empty.")

# 3. Install faster-whisper & preload CUDA 12 libraries once per kernel
if not _rt_env.get("deps_ready"):
    try:
        import faster_whisper
    except ImportError:
        emit_progress(28.0, f"Installing faster-whisper on {{hw_name}}...")
        subprocess.check_call([sys.executable, "-m", "pip", "install", "-q", "faster-whisper"])

    if hw_name != "Colab CPU Runtime":
        import ctypes, glob, site

        def _cuda12_libs_loadable():
            try:
                ctypes.CDLL("libcublas.so.12")
                ctypes.CDLL("libcublasLt.so.12")
            except OSError:
                return False
            for cudnn_name in ("libcudnn_ops.so.9", "libcudnn.so.9", "libcudnn.so.8"):
                try:
                    ctypes.CDLL(cudnn_name)
                    return True
                except OSError:
                    continue
            return False

        def _register_and_preload_cuda12():
            search_dirs = []
            pkg_roots = list(site.getsitepackages()) + [site.getusersitepackages()]
            for py_ver in ("3.10", "3.11", "3.12", "3.13"):
                pkg_roots.append(f"/usr/local/lib/python{{py_ver}}/dist-packages")
                pkg_roots.append(f"/usr/local/lib/python{{py_ver}}/site-packages")
            for root in pkg_roots:
                if root and os.path.isdir(root):
                    search_dirs.extend(glob.glob(os.path.join(root, "nvidia", "*", "lib")))
            search_dirs.extend(glob.glob("/usr/local/cuda-12*/lib*"))
            search_dirs.extend(glob.glob("/usr/local/cuda/lib*"))

            valid_dirs = []
            for d in search_dirs:
                if os.path.isdir(d) and (
                    glob.glob(os.path.join(d, "libcublas*.so.12*"))
                    or glob.glob(os.path.join(d, "libcudnn*.so*"))
                    or glob.glob(os.path.join(d, "libcudart*.so.12*"))
                ):
                    if d not in valid_dirs:
                        valid_dirs.append(d)

            if valid_dirs:
                os.environ["LD_LIBRARY_PATH"] = ":".join(valid_dirs) + ":" + os.environ.get("LD_LIBRARY_PATH", "")
                try:
                    with open("/etc/ld.so.conf.d/stt_colab_cuda12.conf", "w") as ldf:
                        ldf.write("\\n".join(valid_dirs) + "\\n")
                    subprocess.run(["ldconfig"], check=False, timeout=15)
                except Exception:
                    pass
                for pat in (
                    "libnvJitLink.so.12*",
                    "libcudart.so.12*",
                    "libcublasLt.so.12*",
                    "libcublas.so.12*",
                    "libcudnn.so.9*",
                    "libcudnn_ops.so.9*",
                    "libcudnn_cnn.so.9*",
                ):
                    for d in valid_dirs:
                        for so_path in sorted(glob.glob(os.path.join(d, pat))):
                            try:
                                ctypes.CDLL(so_path, mode=ctypes.RTLD_GLOBAL)
                            except OSError:
                                pass

        if not _cuda12_libs_loadable():
            _register_and_preload_cuda12()

        if not _cuda12_libs_loadable():
            emit_progress(32.0, f"Installing CUDA libraries on {{hw_name}}...")
            subprocess.check_call([sys.executable, "-m", "pip", "install", "-q", "nvidia-cublas-cu12", "nvidia-cudnn-cu12"])
            _register_and_preload_cuda12()

    try:
        import av
        if not getattr(av.open, "_stt_compat_patched", False):
            _real_av_open = av.open
            def _compat_av_open(*args, _orig=_real_av_open, **kwargs):
                kwargs.pop("metadata_errors", None)
                return _orig(*args, **kwargs)
            _compat_av_open._stt_compat_patched = True
            av.open = _compat_av_open
    except Exception:
        pass

    _rt_env["deps_ready"] = True

from faster_whisper import WhisperModel

# 4. Reuse loaded WhisperModel in GPU VRAM across runs when model_name has not changed
model_name = CFG["whisper_model"]
_model_cache = globals().setdefault("_STT_WHISPER_CACHE", {{}})
cache_key = (model_name, hw_name)

if _model_cache.get("key") == cache_key and _model_cache.get("model") is not None:
    model = _model_cache["model"]
else:
    if _model_cache.get("model") is not None:
        _model_cache.clear()
        gc.collect()
    emit_progress(36.0, f"Loading {{model_name}} on {{hw_name}}...")
    if hw_name != "Colab CPU Runtime":
        last_gpu_err = None
        loaded_model = None
        for ctype in ("float16", "int8_float16", "float32"):
            try:
                loaded_model = WhisperModel(model_name, device="cuda", compute_type=ctype)
                break
            except Exception as exc:
                last_gpu_err = exc
        if loaded_model is None:
            raise RuntimeError(f"Failed to initialize faster-whisper on CUDA GPU ({{hw_name}}): {{last_gpu_err}}")
    else:
        loaded_model = WhisperModel(model_name, device="cpu", compute_type="int8")
    _model_cache["key"] = cache_key
    _model_cache["model"] = loaded_model
    model = loaded_model

# 5. Transcribe from local Colab SSD
emit_progress(40.0, f"Transcribing with {{model_name}} on {{hw_name}}...")
segs_gen, info = model.transcribe(
    local_audio_path,
    language=CFG["language_override"] or None,
    beam_size=5,
    word_timestamps=True,
    vad_filter=True,
    condition_on_previous_text=False,
)

raw_dur = float(getattr(info, "duration", 0.0) or 0.0)
total_dur = max(1.0, raw_dur or (float(CFG.get("duration_ms") or 1000) / 1000.0))
resolved_duration_ms = int(CFG.get("duration_ms") or round(raw_dur * 1000))
segments_out = []

for idx, seg in enumerate(segs_gen):
    words_list = [
        {{
            "word_index": w_idx,
            "word_text": w.word.strip(),
            "start_ms": int(w.start * 1000),
            "end_ms": int(w.end * 1000),
            "probability": round(float(w.probability), 4),
        }}
        for w_idx, w in enumerate(seg.words or [])
        if w.word.strip()
    ]
    s_ms = int(seg.start * 1000)
    e_ms = int(seg.end * 1000)
    clean_txt = seg.text.strip()
    segments_out.append({{
        "segment_index": idx,
        "start_ms": s_ms,
        "end_ms": e_ms,
        "start_timecode": fmt_tc(s_ms),
        "end_timecode": fmt_tc(e_ms),
        "raw_asr_text": clean_txt,
        "display_text": clean_txt,
        "is_user_edited": False,
        "avg_logprob": round(float(seg.avg_logprob), 4),
        "no_speech_prob": round(float(seg.no_speech_prob), 4),
        "compression_ratio": round(float(seg.compression_ratio), 4),
        "words": words_list,
    }})
    ratio = min(1.0, max(0.01, float(seg.end) / total_dur))
    pct = 40.0 + ratio * 52.0
    emit_progress(pct, f"Transcribing with {{model_name}} on {{hw_name}} ({{int(ratio * 100)}}%)...")

lang_prob_raw = getattr(info, "language_probability", None)
completed_iso = datetime.now(timezone.utc).isoformat()

drive_payload = {{
    "schema_version": "1.0",
    "job_id": job_id,
    "original_filename": CFG.get("original_filename") or safe_audio_name,
    "duration_ms": resolved_duration_ms,
    "sample_rate": int(CFG.get("sample_rate") or 44100),
    "whisper_model": model_name,
    "detected_language": getattr(info, "language", None) or CFG.get("language_override") or None,
    "detected_language_prob": round(float(lang_prob_raw), 4) if lang_prob_raw is not None else None,
    "completed_at": completed_iso,
    "segments": segments_out,
}}

# 6. Save raw <stem>.json directly to STT Workstation/exports/<job_folder>/ via Drive API v3
def upsert_drive_file(folder_id, filename, content_bytes, mime_type):
    esc = filename.replace("\\\\", "\\\\\\\\").replace("'", "\\\\'")
    q = f"name='{{esc}}' and '{{folder_id}}' in parents and trashed=false"
    lr = requests.get(
        "https://www.googleapis.com/drive/v3/files",
        params={{"q": q, "fields": "files(id)", "pageSize": 1}},
        headers=drive_headers,
        timeout=30,
    )
    existing_id = None
    if lr.status_code == 200:
        files = (lr.json() or {{}}).get("files") or []
        if files:
            existing_id = files[0].get("id")
    if existing_id:
        ur = requests.patch(
            f"https://www.googleapis.com/upload/drive/v3/files/{{existing_id}}",
            params={{"uploadType": "media"}},
            headers={{**drive_headers, "Content-Type": mime_type}},
            data=content_bytes,
            timeout=60,
        )
        ur.raise_for_status()
        return existing_id

    boundary = "stt_ws_" + uuid.uuid4().hex
    meta_bytes = json.dumps({{"name": filename, "parents": [folder_id]}}).encode("utf-8")
    body = (
        f"--{{boundary}}\\r\\nContent-Type: application/json; charset=UTF-8\\r\\n\\r\\n"
    ).encode("utf-8") + meta_bytes + (
        f"\\r\\n--{{boundary}}\\r\\nContent-Type: {{mime_type}}\\r\\n\\r\\n"
    ).encode("utf-8") + content_bytes + f"\\r\\n--{{boundary}}--\\r\\n".encode("utf-8")
    cr = requests.post(
        "https://www.googleapis.com/upload/drive/v3/files",
        params={{"uploadType": "multipart", "fields": "id"}},
        headers={{**drive_headers, "Content-Type": f"multipart/related; boundary={{boundary}}"}},
        data=body,
        timeout=60,
    )
    cr.raise_for_status()
    return (cr.json() or {{}}).get("id")

emit_progress(95.0, "Saving transcript JSON to Google Drive...")
export_folder_id = CFG.get("drive_export_folder_id") or ""
stem = CFG.get("export_stem") or "transcript"
if export_folder_id:
    json_bytes = (json.dumps(drive_payload, indent=2, ensure_ascii=False) + "\\n").encode("utf-8")
    upsert_drive_file(export_folder_id, f"{{stem}}.json", json_bytes, "application/json")

result_payload = {{**drive_payload, "run_id": CFG.get("run_id", "")}}

with open(f"/content/result_{{job_id}}.json", "w", encoding="utf-8") as cf:
    json.dump(result_payload, cf, ensure_ascii=False)

print("COLAB_RESULT_JSON_START", flush=True)
print(json.dumps(result_payload), flush=True)
print("COLAB_RESULT_JSON_END", flush=True)
"""
