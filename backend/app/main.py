import asyncio
import json
import logging
import os
import time
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv
from fastapi import BackgroundTasks, Depends, FastAPI, Header, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

load_dotenv(Path(__file__).resolve().parent.parent / ".env")

from . import auth, storage  # noqa: E402
from .minutes import generate_minutes  # noqa: E402
from .names import apply_names, apply_user_name, clean_renames, rename_speakers  # noqa: E402
from .pdf import make_pdf  # noqa: E402
from .transcribe import transcribe_session  # noqa: E402
from .transcribe_sarvam import SARVAM_LANGUAGES, is_sarvam_language  # noqa: E402

log = logging.getLogger("uvicorn.error")
SOURCES = {"tab", "mic"}
REVIEW_HTML = Path(__file__).with_name("review.html")


def purge_old_audio(max_hours: float) -> int:
    """Safety net: audio normally disappears right after the transcript is made. This removes
    audio that is left behind (failed transcript never retried, browser crashed mid-meeting)."""
    cutoff = time.time() - max_hours * 3600
    removed = 0
    for d in storage.DATA_DIR.iterdir():
        if not d.is_dir():
            continue
        for f in d.glob("*.webm"):
            if f.stat().st_mtime < cutoff:  # mtime = last chunk written, so live recordings are safe
                f.unlink(missing_ok=True)
                removed += 1
                log.info("[%s] deleted leftover audio %s", d.name, f.name)
    return removed


async def audio_janitor() -> None:
    while True:
        try:
            purge_old_audio(float(os.getenv("AUDIO_MAX_HOURS", "24")))
        except Exception as e:  # noqa: BLE001
            log.error("audio cleanup failed: %s", e)
        await asyncio.sleep(3600)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    task = asyncio.create_task(audio_janitor())
    yield
    task.cancel()


app = FastAPI(title="Meet Minutes API", version="0.3.0", lifespan=lifespan)
WEB_DIR = Path(__file__).resolve().parent
app.mount("/assets", StaticFiles(directory=WEB_DIR / "assets"), name="assets")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # tighten to the extension origin before launch
    allow_methods=["*"],
    allow_headers=["*"],
)


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def write_json(path: Path, data) -> None:
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def require(session_id: str, user: dict) -> Path:
    """The recording must exist AND belong to this user (otherwise 404, so ids don't leak)."""
    if not storage.exists(session_id) or not auth.owns(user["id"], session_id):
        raise HTTPException(404, "session not found")
    return storage.session_dir(session_id)


def delete_audio(directory: Path) -> None:
    if os.getenv("DELETE_AUDIO_AFTER_TRANSCRIPT", "true").lower() == "true":
        for f in directory.glob("*.webm"):
            f.unlink(missing_ok=True)


# ---------- models ----------

class CreateSession(BaseModel):
    meetUrl: str | None = None
    startedAt: str | None = None
    agenda: list[str] = []
    minutesLanguage: str = "en"
    spokenLanguage: str = "auto"  # "auto" = English/Hindi/Hinglish (Deepgram); else a Sarvam language code
    userName: str | None = None


class GoogleLogin(BaseModel):
    idToken: str
    nonce: str | None = None


class SpeakerEvent(BaseModel):
    t: float
    name: str


class SpeakerEvents(BaseModel):
    events: list[SpeakerEvent]

class RenameSpeakers(BaseModel):
    renames: dict[str, str]  # {"Speaker 1": "......"}


class MinutesOptions(BaseModel):
    agenda: list[str] | None = None
    minutesLanguage: str | None = None


# ---------- basic ----------

@app.get("/", include_in_schema=False)
def root():
    return FileResponse(WEB_DIR / "index.html", media_type="text/html")


@app.get("/health")
def health():
    return {
        "ok": True,
        "deepgram": bool(os.getenv("DEEPGRAM_API_KEY")),
        "gemini": bool(os.getenv("GEMINI_API_KEY")),
        "sarvam": bool(os.getenv("SARVAM_API_KEY")),
    }


# ---------- sign-in ----------

def usage_for(user: dict) -> dict:
    limit = int(os.getenv("FREE_RECORDINGS_PER_MONTH", "0") or 0)  # 0 = no limit yet
    used = auth.count_since(user["id"], f"{now()[:7]}-01")
    return {"recordingsThisMonth": used, "monthlyLimit": limit or None}


@app.post("/auth/google")
def google_login(body: GoogleLogin):
    """Exchange a Google ID token (from the extension) for our own login token."""
    try:
        info = auth.verify_google(body.idToken, body.nonce)
    except Exception as e:  # noqa: BLE001
        log.warning("google sign-in rejected: %s", e)
        raise HTTPException(401, f"Google sign-in could not be verified: {e}")
    user = auth.upsert_user(info)
    log.info("signed in: %s", user["email"])
    return {"token": auth.create_token(user["id"]), "user": auth.public_user(user)}


@app.post("/auth/logout")
def logout(authorization: str | None = Header(default=None)):
    auth.delete_token(auth.bearer(authorization))
    return {"ok": True}


@app.get("/languages")
def languages():
    """Spoken-language choices for the popup (the extension also has this list built in)."""
    return {"default": "auto", "sarvam": SARVAM_LANGUAGES}


@app.get("/me")
def me(user: dict = Depends(auth.current_user)):
    return {"user": auth.public_user(user), "usage": usage_for(user)}


# ---------- sessions ----------

@app.get("/sessions")
def list_sessions(limit: int = 20, user: dict = Depends(auth.current_user)):
    """The signed-in user's recent recordings (newest first)."""
    out = []
    for sid in auth.user_recording_ids(user["id"], max(1, min(limit, 50))):
        if not storage.exists(sid):
            continue
        meta = storage.read_meta(sid)
        minutes = read_json(storage.session_dir(sid) / "minutes.json")
        out.append({
            "id": sid,
            "startedAt": meta.get("startedAt"),
            "status": meta.get("status"),
            "title": ((minutes or {}).get("draft") or {}).get("title"),
        })
    return {"sessions": out}


@app.post("/sessions")
def create_session(body: CreateSession, user: dict = Depends(auth.current_user)):
    usage = usage_for(user)
    if usage["monthlyLimit"] and usage["recordingsThisMonth"] >= usage["monthlyLimit"]:
        raise HTTPException(429, f"Free limit reached ({usage['monthlyLimit']} recordings this month)")
    session_id = storage.new_session()
    auth.add_recording(user["id"], session_id)
    storage.write_meta(session_id, {
        "id": session_id,
        "meetUrl": body.meetUrl,
        "startedAt": body.startedAt or now(),
        "agenda": [a.strip() for a in body.agenda if a.strip()],
        "minutesLanguage": body.minutesLanguage if body.minutesLanguage in ("en", "hi") else "en",
        "spokenLanguage": body.spokenLanguage if is_sarvam_language(body.spokenLanguage) else "auto",
        "userName": (body.userName or "").strip()[:80] or None,
        "status": "recording",
    })
    return {"sessionId": session_id}


async def run_minutes(session_id: str) -> None:
    d = storage.session_dir(session_id)
    meta = storage.read_meta(session_id)
    transcript = read_json(d / "transcript.json")
    storage.update_meta(session_id, status="writing_minutes", error=None)
    minutes = await generate_minutes(transcript, meta.get("agenda", []), meta.get("minutesLanguage", "en"))
    write_json(d / "minutes.json", minutes)
    storage.update_meta(session_id, status="minutes_ready")


async def process_session(session_id: str) -> None:
    """stop -> transcript -> delete audio -> minutes. Later: a job queue."""
    d = storage.session_dir(session_id)
    try:
        storage.update_meta(session_id, status="transcribing", error=None)
        result = await transcribe_session(d, storage.read_meta(session_id).get("spokenLanguage", "auto"))
        if not result:
            storage.update_meta(session_id, status="audio_saved")
            log.info("[%s] audio saved (no DEEPGRAM_API_KEY)", session_id)
            return
        if not result["lines"]:
            # Keep the audio so the user can check it and retry with /transcribe.
            storage.update_meta(session_id, status="failed",
                                error="No speech detected in the recording. Audio was kept. "
                                      "Check that people spoke, the mic was allowed, and the recording was long enough.")
            log.warning("[%s] no speech detected, audio kept", session_id)
            return
        names = apply_names(d)  # real names from Meet captions, if the extension sent them
        if names:
            log.info("[%s] speaker names: %s", session_id, names)
        apply_user_name(d, storage.read_meta(session_id).get("userName"))
        storage.update_meta(session_id, status="transcribed")
        delete_audio(d)
        if os.getenv("GEMINI_API_KEY"):
            await run_minutes(session_id)
        log.info("[%s] %s", session_id, storage.read_meta(session_id)["status"])
    except Exception as e:  # noqa: BLE001
        storage.update_meta(session_id, status="failed", error=str(e))
        log.error("[%s] processing failed: %s", session_id, e)


@app.post("/sessions/{session_id}/speakers")
def save_speakers(session_id: str, body: SpeakerEvents, user: dict = Depends(auth.current_user)):
    """Who-spoke-when timeline read from Meet's captions by the extension."""
    d = require(session_id, user)
    events = [e.model_dump() for e in body.events[:50000]]
    write_json(d / "speakers.json", {"events": events})
    return {"ok": True, "events": len(events)}


@app.post("/sessions/{session_id}/stop")
def stop_session(session_id: str, tasks: BackgroundTasks, user: dict = Depends(auth.current_user)):
    require(session_id, user)
    storage.update_meta(session_id, status="processing", stoppedAt=now())
    tasks.add_task(process_session, session_id)
    return {"ok": True}


@app.post("/sessions/{session_id}/transcribe")
def retranscribe(session_id: str, tasks: BackgroundTasks, user: dict = Depends(auth.current_user)):
    d = require(session_id, user)
    if not any(d.glob("*.webm")):
        raise HTTPException(400, "audio already deleted; use /minutes to regenerate minutes")
    storage.update_meta(session_id, status="processing", error=None)
    tasks.add_task(process_session, session_id)
    return {"ok": True}


@app.get("/sessions/{session_id}")
def get_session(session_id: str, user: dict = Depends(auth.current_user)):
    d = require(session_id, user)
    meta = storage.read_meta(session_id)
    meta["hasTranscript"] = (d / "transcript.json").exists()
    meta["hasMinutes"] = (d / "minutes.json").exists()
    meta["hasAudio"] = any(d.glob("*.webm"))
    meta["hasCaptionNames"] = (d / "speakers.json").exists()  # false = Meet captions were not captured
    return meta


@app.get("/sessions/{session_id}/transcript")
def get_transcript(session_id: str, user: dict = Depends(auth.current_user)):
    t = read_json(require(session_id, user) / "transcript.json")
    if t is None:
        raise HTTPException(404, "no transcript yet")
    return t


# ---------- minutes ----------

@app.post("/sessions/{session_id}/minutes")
async def regenerate_minutes(session_id: str, body: MinutesOptions, user: dict = Depends(auth.current_user)):
    d = require(session_id, user)
    if not (d / "transcript.json").exists():
        raise HTTPException(400, "no transcript yet")
    changes = {}
    if body.agenda is not None:
        changes["agenda"] = [a.strip() for a in body.agenda if a.strip()]
    if body.minutesLanguage in ("en", "hi"):
        changes["minutesLanguage"] = body.minutesLanguage
    if changes:
        storage.update_meta(session_id, **changes)
    try:
        await run_minutes(session_id)
    except Exception as e:  # noqa: BLE001
        storage.update_meta(session_id, status="failed", error=str(e))
        raise HTTPException(502, str(e))
    return read_json(d / "minutes.json")


@app.get("/sessions/{session_id}/minutes")
def get_minutes(session_id: str, user: dict = Depends(auth.current_user)):
    m = read_json(require(session_id, user) / "minutes.json")
    if m is None:
        raise HTTPException(404, "no minutes yet")
    return m


@app.put("/sessions/{session_id}/minutes")
def save_minutes(session_id: str, minutes: dict, user: dict = Depends(auth.current_user)):
    """Saves the user's edits from the review screen."""
    d = require(session_id, user)
    if not isinstance(minutes.get("draft"), dict):
        raise HTTPException(400, "invalid minutes")
    write_json(d / "minutes.json", minutes)
    return {"ok": True}

@app.post("/sessions/{session_id}/rename-speakers")
def rename_speakers_endpoint(session_id: str, body: RenameSpeakers, user: dict = Depends(auth.current_user)):
    """Gives people their real names in the transcript AND in the minutes (summary, actions...)."""
    d = require(session_id, user)
    transcript = read_json(d / "transcript.json")
    if transcript is None:
        raise HTTPException(400, "no transcript yet")
    minutes = read_json(d / "minutes.json")
    renames = clean_renames(body.renames)
    if renames:
        transcript, minutes = rename_speakers(transcript, minutes, renames)
        write_json(d / "transcript.json", transcript)
        if minutes is not None:
            write_json(d / "minutes.json", minutes)
    return {"transcript": transcript, "minutes": minutes}

@app.get("/sessions/{session_id}/pdf")
def get_pdf(session_id: str, user: dict = Depends(auth.current_user)):
    d = require(session_id, user)
    minutes = read_json(d / "minutes.json")
    transcript = read_json(d / "transcript.json")
    if minutes is None or transcript is None:
        raise HTTPException(404, "minutes not ready")
    out = d / "minutes.pdf"
    try:
        make_pdf(storage.read_meta(session_id), minutes, transcript, out)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(500, str(e))
    title = "".join(c for c in minutes["draft"].get("title", "Minutes") if c.isalnum() or c in " -_").strip()
    return FileResponse(out, media_type="application/pdf", filename=f"{title or 'Minutes'}.pdf")


# ---------- review screen ----------

@app.get("/review/{session_id}", response_class=HTMLResponse, include_in_schema=False)
def review_page(session_id: str):
    # The page itself is just a shell; every data call it makes needs the sign-in token.
    if not storage.exists(session_id):
        raise HTTPException(404, "session not found")
    return REVIEW_HTML.read_text(encoding="utf-8")


# ---------- audio upload ----------

@app.websocket("/audio")
async def audio(ws: WebSocket, session: str | None = None, source: str | None = None):
    """One WebSocket per track (tab or mic), carrying WebM chunks.
    Appending chunks from one MediaRecorder gives a valid .webm file."""
    if not storage.exists(session) or source not in SOURCES:
        await ws.close(code=1008)
        return
    await ws.accept()
    # First message must be the login token (kept out of the URL so it never lands in logs).
    try:
        token = json.loads(await asyncio.wait_for(ws.receive_text(), timeout=10)).get("token")
    except Exception:  # noqa: BLE001
        await ws.close(code=1008)
        return
    user = auth.user_for_token(token)
    if not user or not auth.owns(user["id"], session):
        await ws.close(code=1008)
        return
    total = 0
    with open(storage.session_dir(session) / f"{source}.webm", "ab") as out:
        try:
            while True:
                chunk = await ws.receive_bytes()
                out.write(chunk)
                total += len(chunk)
        except WebSocketDisconnect:
            pass
    log.info("[%s] %s track closed, %d KB", session, source, total // 1024)