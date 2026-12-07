"""Quick check of the Sarvam AI connection, without the extension.

    .venv\\Scripts\\python try_sarvam.py my_audio.m4a ta-IN
    .venv\\Scripts\\python try_sarvam.py my_audio.mp3 unknown        (let Sarvam detect the language)

Run it from the `backend` folder. Any audio file works (m4a, mp3, wav, webm ...).
It prints who spoke when, the detected language, and the SHAPE of Sarvam's answer.
It never prints or saves anything except what you see on the screen.
"""
import asyncio
import json
import os
import sys
import tempfile
import time
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parent / ".env")

from app.transcribe_sarvam import SARVAM_LANGUAGES, _run_job, parse_output  # noqa: E402


def fmt(sec: float) -> str:
    sec = int(sec)
    return f"{sec // 60:02d}:{sec % 60:02d}"


async def main(path: Path, language: str) -> int:
    from sarvamai import AsyncSarvamAI

    client = AsyncSarvamAI(api_subscription_key=os.environ["SARVAM_API_KEY"])
    started = time.time()
    with tempfile.TemporaryDirectory() as out_dir:
        print(f"Sending {path.name} ({path.stat().st_size // 1024} KB) to Sarvam, language={language} ...")
        await _run_job(client, [path], language, out_dir)
        result = Path(out_dir) / f"{path.name}.json"
        if not result.exists():
            found = list(Path(out_dir).glob("*.json"))
            if not found:
                print("FAILED: Sarvam finished but returned no result file.")
                return 1
            result = found[0]
        data = json.loads(result.read_text(encoding="utf-8"))

    print(f"\nDone in {time.time() - started:.0f} s")
    print("Answer contains:", ", ".join(sorted(data.keys())))
    print("Detected language:", data.get("language_code"))
    entries = (data.get("diarized_transcript") or {}).get("entries") or []
    print(f"Speaker-labelled segments: {len(entries)}  <- should be more than 0 for a conversation\n")

    lines = parse_output(data, "tab")
    for l in lines[:40]:
        print(f"[{fmt(l['start'])}] {l['speaker']}: {l['text']}")
    if len(lines) > 40:
        print(f"... and {len(lines) - 40} more lines")
    speakers = sorted({l["speaker"] for l in lines})
    print(f"\nSpeakers found: {', '.join(speakers) or 'none'}")
    return 0 if lines else 1


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    audio = Path(sys.argv[1])
    lang = sys.argv[2] if len(sys.argv) > 2 else "unknown"
    if not audio.exists():
        sys.exit(f"File not found: {audio}")
    if lang not in SARVAM_LANGUAGES:
        sys.exit("Unknown language code. Use one of: " + ", ".join(SARVAM_LANGUAGES))
    if not os.getenv("SARVAM_API_KEY"):
        sys.exit("SARVAM_API_KEY is missing in backend/.env (restart is not needed for this script).")
    try:
        sys.exit(asyncio.run(main(audio, lang)))
    except Exception as e:  # noqa: BLE001
        sys.exit(f"FAILED: {type(e).__name__}: {e}")