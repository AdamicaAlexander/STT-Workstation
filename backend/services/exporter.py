import json
from pathlib import Path
from typing import Any, Dict, List, Tuple


def format_timestamp_txt(ms: int) -> str:
    total_ms = max(0, int(ms))
    hours = total_ms // 3_600_000
    rem = total_ms % 3_600_000
    minutes = rem // 60_000
    rem = rem % 60_000
    seconds = rem // 1000
    millis = rem % 1000
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}.{millis:03d}"


class TranscriptExporter:
    @staticmethod
    def export(
        job: Dict[str, Any],
        segments: List[Dict[str, Any]],
        fmt: str = "json",
    ) -> Tuple[str, str, str]:
        """Return (content_string, mime_type, filename) for JSON or TXT export."""
        fmt_clean = fmt.lower().strip()
        stem = Path(job["original_filename"]).stem or "transcript"

        if fmt_clean == "txt":
            lines: List[str] = []
            for seg in segments:
                start_ts = format_timestamp_txt(seg["start_ms"])
                end_ts = format_timestamp_txt(seg["end_ms"])
                lines.append(f"[{start_ts} --> {end_ts}] {seg['display_text']}")
            return "\n".join(lines) + "\n", "text/plain; charset=utf-8", f"{stem}.txt"

        payload = {
            "schema_version": "1.0",
            "job_id": job["id"],
            "original_filename": job["original_filename"],
            "duration_ms": job["duration_ms"],
            "sample_rate": job["sample_rate"],
            "whisper_model": job["whisper_model"],
            "detected_language": job.get("detected_language") or job.get("language_override") or None,
            "detected_language_prob": job.get("detected_language_prob"),
            "completed_at": job.get("completed_at"),
            "segments": [
                {
                    "segment_index": seg["segment_index"],
                    "start_ms": seg["start_ms"],
                    "end_ms": seg["end_ms"],
                    "start_timecode": format_timestamp_txt(seg["start_ms"]),
                    "end_timecode": format_timestamp_txt(seg["end_ms"]),
                    "raw_asr_text": seg["raw_asr_text"],
                    "display_text": seg["display_text"],
                    "is_user_edited": bool(seg.get("is_user_edited")),
                    "avg_logprob": seg.get("avg_logprob"),
                    "no_speech_prob": seg.get("no_speech_prob"),
                    "compression_ratio": seg.get("compression_ratio"),
                    "words": [
                        {
                            "word_index": w["word_index"],
                            "word_text": w["word_text"],
                            "start_ms": w["start_ms"],
                            "end_ms": w["end_ms"],
                            "probability": w["probability"],
                        }
                        for w in seg.get("words", [])
                    ],
                }
                for seg in segments
            ],
        }
        return (
            json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
            "application/json; charset=utf-8",
            f"{stem}.json",
        )
