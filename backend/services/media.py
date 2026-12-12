import array
import json
import shutil
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional


class UploadCancelledError(RuntimeError):
    """Raised when an in-flight file open or FFmpeg peak extraction is cancelled by the client."""


def _terminate_process(proc: subprocess.Popen) -> None:
    proc.terminate()
    try:
        proc.wait(timeout=2.0)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=2.0)


def _run_cancellable_subprocess(
    cmd: List[str],
    cancel_event: Optional[threading.Event] = None,
) -> tuple[int, bytes, bytes]:
    if cancel_event is not None and cancel_event.is_set():
        raise UploadCancelledError("File load canceled by user.")

    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    stdout_chunks: List[bytes] = []
    stderr_chunks: List[bytes] = []

    def _drain(stream: Any, target: List[bytes]) -> None:
        if stream is None:
            return
        try:
            while True:
                chunk = stream.read(65536)
                if not chunk:
                    break
                target.append(chunk)
        except Exception:
            pass

    t_out = threading.Thread(target=_drain, args=(proc.stdout, stdout_chunks), daemon=True)
    t_err = threading.Thread(target=_drain, args=(proc.stderr, stderr_chunks), daemon=True)
    t_out.start()
    t_err.start()

    try:
        while proc.poll() is None:
            if cancel_event is not None and cancel_event.is_set():
                _terminate_process(proc)
                raise UploadCancelledError("File load canceled by user.")
            try:
                proc.wait(timeout=0.08)
            except subprocess.TimeoutExpired:
                continue
    finally:
        t_out.join(timeout=2.0)
        t_err.join(timeout=2.0)

    return proc.returncode, b"".join(stdout_chunks), b"".join(stderr_chunks)


def _probe_sample_rate(audio_path: Path, cancel_event: Optional[threading.Event] = None) -> int:
    probe_cmd = [
        "ffprobe",
        "-v",
        "error",
        "-select_streams",
        "a:0",
        "-show_entries",
        "stream=sample_rate",
        "-of",
        "default=noprint_wrappers=1:nokey=1",
        str(audio_path),
    ]
    try:
        rc, out_bytes, _ = _run_cancellable_subprocess(probe_cmd, cancel_event=cancel_event)
        if rc == 0:
            raw = out_bytes.decode("utf-8", errors="replace").strip().splitlines()
            if raw and raw[0].isdigit():
                return int(raw[0])
    except UploadCancelledError:
        raise
    except Exception:
        pass
    return 44100


def _stream_pcm_peaks(
    audio_path: Path,
    peaks_per_second: int = 50,
    cancel_event: Optional[threading.Event] = None,
) -> tuple[int, int, List[float]]:
    samples_per_bucket = max(1, 8000 // peaks_per_second)
    bucket_bytes = samples_per_bucket * 2
    read_chunk_bytes = bucket_bytes * 200  # 64,000 bytes (~4s of 8kHz PCM per read)

    pcm_cmd = [
        "ffmpeg",
        "-v",
        "error",
        "-i",
        str(audio_path),
        "-vn",
        "-f",
        "s16le",
        "-ac",
        "1",
        "-ar",
        "8000",
        "pipe:1",
    ]
    proc = subprocess.Popen(pcm_cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    stderr_chunks: List[bytes] = []

    def _drain_stderr() -> None:
        if proc.stderr is None:
            return
        try:
            while True:
                chunk = proc.stderr.read(16384)
                if not chunk:
                    break
                stderr_chunks.append(chunk)
        except Exception:
            pass

    err_thread = threading.Thread(target=_drain_stderr, daemon=True)
    err_thread.start()

    peaks: List[float] = []
    total_samples = 0
    leftover = bytearray()

    try:
        assert proc.stdout is not None
        while True:
            if cancel_event is not None and cancel_event.is_set():
                _terminate_process(proc)
                raise UploadCancelledError("File load canceled by user.")

            raw = proc.stdout.read(read_chunk_bytes)
            if not raw:
                break

            leftover.extend(raw)
            full_buckets_len = (len(leftover) // bucket_bytes) * bucket_bytes
            if full_buckets_len == 0:
                continue

            slice_bytes = bytes(leftover[:full_buckets_len])
            del leftover[:full_buckets_len]

            samples = array.array("h")
            samples.frombytes(slice_bytes)
            if sys.byteorder != "little":
                samples.byteswap()
            total_samples += len(samples)

            for idx in range(0, len(samples), samples_per_bucket):
                bucket = samples[idx : idx + samples_per_bucket]
                max_val = max(abs(min(bucket)), abs(max(bucket)))
                peaks.append(round(min(1.0, max_val / 32768.0), 4))

        if len(leftover) >= 2:
            even_len = (len(leftover) // 2) * 2
            tail = array.array("h")
            tail.frombytes(bytes(leftover[:even_len]))
            if sys.byteorder != "little":
                tail.byteswap()
            if tail:
                total_samples += len(tail)
                max_val = max(abs(min(tail)), abs(max(tail)))
                peaks.append(round(min(1.0, max_val / 32768.0), 4))

        rc = proc.wait(timeout=10.0)
    finally:
        if proc.poll() is None:
            _terminate_process(proc)
        err_thread.join(timeout=2.0)

    if cancel_event is not None and cancel_event.is_set():
        raise UploadCancelledError("File load canceled by user.")

    if rc != 0:
        err_text = b"".join(stderr_chunks).decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"FFmpeg audio read failed: {err_text or 'invalid audio stream'}")

    duration_ms = max(100, int((total_samples / 8000.0) * 1000))
    if not peaks:
        peaks = [0.05] * 25
    return duration_ms, samples_per_bucket, peaks


class MediaNormalizer:
    @staticmethod
    def normalize_and_extract_peaks_sync(
        input_path: Path,
        output_audio_path: Path,
        output_peaks_path: Path,
        peaks_per_second: int = 50,
        cancel_event: Optional[threading.Event] = None,
    ) -> Dict[str, Any]:
        """Preserve original audio file, probe native sample rate, and stream 50 waveform peaks/sec."""
        if cancel_event is not None and cancel_event.is_set():
            raise UploadCancelledError("File load canceled by user.")

        output_audio_path.parent.mkdir(parents=True, exist_ok=True)
        output_peaks_path.parent.mkdir(parents=True, exist_ok=True)

        if input_path.resolve() != output_audio_path.resolve():
            shutil.copy2(input_path, output_audio_path)

        sample_rate = _probe_sample_rate(output_audio_path, cancel_event=cancel_event)
        duration_ms, samples_per_bucket, peaks = _stream_pcm_peaks(
            output_audio_path,
            peaks_per_second=peaks_per_second,
            cancel_event=cancel_event,
        )

        peaks_payload = {
            "version": 2,
            "channels": 1,
            "sample_rate": 8000,
            "samples_per_pixel": samples_per_bucket,
            "duration_ms": duration_ms,
            "peaks": peaks,
        }
        output_peaks_path.write_text(json.dumps(peaks_payload), encoding="utf-8")

        return {
            "duration_ms": duration_ms,
            "sample_rate": sample_rate,
            "file_size_bytes": output_audio_path.stat().st_size,
            "peaks_count": len(peaks),
        }
