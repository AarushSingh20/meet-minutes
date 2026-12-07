"""Sarvam AI speech-to-text (Saaras) for Indian languages that Deepgram does not cover well.

Uses Sarvam's Batch API through the official `sarvamai` SDK: create job -> upload the tab and
mic recordings -> start -> wait -> download the JSON results. Diarization (who spoke) is on,
so the other people on the call become "Speaker 1, Speaker 2 ..." exactly like with Deepgram,
and the mic track is "You".
"""
import asyncio
import json
import os
import re
import tempfile
from pathlib import Path

# Language the user says is spoken in the meeting -> shown in the popup.
# "unknown" lets Sarvam detect the language by itself.
SARVAM_LANGUAGES = {
    "unknown": "Not sure / mixed (auto-detect)",
    "ta-IN": "Tamil",
    "te-IN": "Telugu",
    "kn-IN": "Kannada",
    "ml-IN": "Malayalam",
    "bn-IN": "Bengali",
    "mr-IN": "Marathi",
    "gu-IN": "Gujarati",
    "pa-IN": "Punjabi",
    "od-IN": "Odia",
    "as-IN": "Assamese",
    "ur-IN": "Urdu",
    "ne-IN": "Nepali",
    "kok-IN": "Konkani",
    "ks-IN": "Kashmiri",
    "sd-IN": "Sindhi",
    "sa-IN": "Sanskrit",
    "sat-IN": "Santali",
    "mni-IN": "Manipuri",
    "brx-IN": "Bodo",
    "mai-IN": "Maithili",
    "doi-IN": "Dogri",
}

RETRY_WAITS = [5, 15]  # seconds before attempt 2 and 3


def is_sarvam_language(code: str | None) -> bool:
    return bool(code) and code in SARVAM_LANGUAGES


def _speaker_label(raw) -> str:
    m = re.search(r"\d+", str(raw))
    return f"Speaker {int(m.group()) + 1}" if m else "Speaker 1"


def parse_output(data: dict, source: str) -> list[dict]:
    """One Sarvam result file -> transcript lines (same shape the Deepgram path produces)."""
    lines = []
    entries = ((data.get("diarized_transcript") or {}).get("entries")) or []
    for e in entries:
        text = (e.get("transcript") or "").strip()
        if not text:
            continue
        lines.append({
            "start": float(e.get("start_time_seconds") or 0),
            "end": float(e.get("end_time_seconds") or 0),
            "speaker": "You" if source == "mic" else _speaker_label(e.get("speaker_id")),
            "source": source,
            "text": text,
            "confidence": None,
        })
    if lines:
        return lines

    # No diarization in the output: use the timestamped chunks, or the whole text as one line.
    ts = data.get("timestamps") or {}
    chunks, starts, ends = ts.get("chunks") or [], ts.get("start_time_seconds") or [], ts.get("end_time_seconds") or []
    for i, text in enumerate(chunks):
        if str(text).strip():
            lines.append({
                "start": float(starts[i]) if i < len(starts) else 0.0,
                "end": float(ends[i]) if i < len(ends) else 0.0,
                "speaker": "You" if source == "mic" else "Speaker 1",
                "source": source,
                "text": str(text).strip(),
                "confidence": None,
            })
    if not lines and (data.get("transcript") or "").strip():
        lines.append({
            "start": 0.0, "end": 0.0,
            "speaker": "You" if source == "mic" else "Speaker 1",
            "source": source, "text": data["transcript"].strip(), "confidence": None,
        })
    return lines


def _retryable(e: Exception) -> bool:
    code = getattr(e, "status_code", None)
    if code is not None:
        return code in (408, 429, 500, 502, 503, 504)
    name = type(e).__name__
    return name in ("ConnectError", "ReadTimeout", "WriteTimeout", "ConnectTimeout", "RemoteProtocolError", "TimeoutError")


async def _run_job(client, files: list[Path], language_code: str, out_dir: str) -> None:
    job = await client.speech_to_text_job.create_job(
        model=os.getenv("SARVAM_MODEL", "saaras:v4"),
        mode="transcribe",
        language_code=language_code,
        with_diarization=True,
    )
    await job.upload_files(file_paths=[str(f) for f in files])
    await job.start()
    await job.wait_until_complete(poll_interval=5, timeout=int(os.getenv("SARVAM_TIMEOUT_SECONDS", "1800")))
    results = await job.get_file_results()
    if results["failed"] or not results["successful"]:
        why = "; ".join(f"{f['file_name']}: {f.get('error_message') or f.get('status')}" for f in results["failed"])
        raise RuntimeError(f"Sarvam could not transcribe the audio ({why or 'no result'})")
    await job.download_outputs(output_dir=out_dir)


async def sarvam_lines(directory: Path, language_code: str) -> tuple[list[dict], str]:
    """Transcribes tab.webm / mic.webm with Sarvam. Returns (lines, detected_or_requested_language)."""
    key = os.getenv("SARVAM_API_KEY")
    if not key:
        raise RuntimeError("SARVAM_API_KEY is missing. Add it to backend/.env and restart the backend.")
    from sarvamai import AsyncSarvamAI

    files = [directory / f"{s}.webm" for s in ("tab", "mic")]
    files = [f for f in files if f.exists() and f.stat().st_size > 0]
    if not files:
        return [], language_code

    client = AsyncSarvamAI(api_subscription_key=key)
    lines, language = [], language_code
    with tempfile.TemporaryDirectory() as out_dir:  # holds meeting text: removed automatically
        for attempt in range(len(RETRY_WAITS) + 1):
            try:
                await _run_job(client, files, language_code, out_dir)
                break
            except Exception as e:  # noqa: BLE001
                if attempt == len(RETRY_WAITS) or not _retryable(e):
                    msg = str(e)
                    raise RuntimeError(msg if msg.startswith("Sarvam") else f"Sarvam: {msg}") from e
                await asyncio.sleep(RETRY_WAITS[attempt])

        for f in files:
            result_file = Path(out_dir) / f"{f.name}.json"
            if not result_file.exists():
                continue
            data = json.loads(result_file.read_text(encoding="utf-8"))
            lines += parse_output(data, f.stem)
            if f.stem == "tab" and data.get("language_code"):
                language = data["language_code"]
    return lines, language