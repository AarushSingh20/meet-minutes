"""Transcribes each recorded track with Deepgram or Sarvam and merges them into one timeline.

Mic lines are labelled "You"; tab lines keep Deepgram's speaker numbers until
name-matching is added (phase 3). Returns None when no API key is configured.
"""
import asyncio
import json
import os
import re
from datetime import datetime, timezone
from difflib import SequenceMatcher
from pathlib import Path

import httpx

DEEPGRAM_URL = "https://api.deepgram.com/v1/listen"
RETRY_CODES = {408, 429, 500, 502, 503, 504}
WAITS = [3, 8, 20]  # seconds to wait before attempt 2, 3, 4


async def _post_with_retry(client: httpx.AsyncClient, source: str, **kwargs) -> httpx.Response:
    """A short Deepgram or network hiccup must not lose a meeting: try up to 4 times."""
    for attempt in range(len(WAITS) + 1):
        try:
            res = await client.post(DEEPGRAM_URL, **kwargs)
            if res.status_code == 200 or res.status_code not in RETRY_CODES:
                return res
            problem = f"{res.status_code} {res.text[:200]}"
        except httpx.TransportError as e:  # timeouts, dropped connections
            problem = f"{type(e).__name__} {e}"
        if attempt == len(WAITS):
            raise RuntimeError(f"Deepgram {source}: still failing after {attempt + 1} tries ({problem})")
        await asyncio.sleep(WAITS[attempt])


def _norm(text: str) -> str:
    return re.sub(r"[^\w\s]", "", text.lower()).strip()


def remove_echo(lines: list[dict], window: float = 2.0, threshold: float = 0.6) -> list[dict]:
    """Drop mic lines that are just the other people's voice leaking from the
    laptop speakers into the mic (same words as a nearby tab line)."""
    tab_lines = [l for l in lines if l["source"] == "tab"]
    kept = []
    for line in lines:
        if line["source"] == "mic":
            mic = _norm(line["text"])
            echo = False
            for t in tab_lines:
                if t["start"] > line["end"] + window or t["end"] < line["start"] - window:
                    continue
                tab = _norm(t["text"])
                if mic and (mic in tab or SequenceMatcher(None, mic, tab).ratio() >= threshold):
                    echo = True
                    break
            if echo:
                continue
        kept.append(line)
    return kept


async def _deepgram_lines(directory: Path) -> tuple[list[dict], str] | None:
    key = os.getenv("DEEPGRAM_API_KEY")
    if not key:
        return None

    language = os.getenv("DEEPGRAM_LANGUAGE", "multi")
    params = {
        "model": "nova-3",
        "language": language,
        "diarize": "true",
        "smart_format": "true",
        "punctuate": "true",
        "utterances": "true",
    }

    lines = []
    async with httpx.AsyncClient(timeout=600) as client:
        for source in ("tab", "mic"):
            file = directory / f"{source}.webm"
            if not file.exists() or file.stat().st_size == 0:
                continue
            res = await _post_with_retry(
                client, source,
                params=params,
                headers={"Authorization": f"Token {key}", "Content-Type": "audio/webm"},
                content=file.read_bytes(),
            )
            if res.status_code != 200:
                raise RuntimeError(f"Deepgram {source}: {res.status_code} {res.text}")

            for u in res.json().get("results", {}).get("utterances", []):
                lines.append({
                    "start": u["start"],
                    "end": u["end"],
                    "speaker": "You" if source == "mic" else f"Speaker {u.get('speaker', 0) + 1}",
                    "source": source,
                    "text": u["transcript"],
                    "confidence": u.get("confidence"),
                })

    return lines, language


async def transcribe_session(directory: Path, spoken_language: str = "auto") -> dict | None:
    """Select the requested provider and keep the common transcript shape."""
    from .transcribe_sarvam import is_sarvam_language, sarvam_lines

    if is_sarvam_language(spoken_language):
        lines, language = await sarvam_lines(directory, spoken_language)
    else:
        result = await _deepgram_lines(directory)
        if result is None:
            return None
        lines, language = result
    lines.sort(key=lambda l: l["start"])
    before = len(lines)
    lines = remove_echo(lines)
    result = {
        "createdAt": datetime.now(timezone.utc).isoformat(),
        "language": language,
        "echoLinesRemoved": before - len(lines),
        "lines": lines,
    }
    (directory / "transcript.json").write_text(
        json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    return result
