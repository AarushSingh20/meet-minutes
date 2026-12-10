import asyncio
import json
import logging
import os
import shutil
import time
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv
from fastapi import BackgroundTasks, Depends, FastAPI, Header, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from starlette.background import BackgroundTask
from pydantic import BaseModel

load_dotenv(Path(__file__).resolve().parent.parent / ".env")

from . import auth, storage  # noqa: E402
from .db import close_pool  # noqa: E402
from .minutes import generate_minutes  # noqa: E402
from .names import apply_names, apply_user_name, clean_renames, rename_speakers  # noqa: E402
from .pdf import make_pdf  # noqa: E402
from . import security  # noqa: E402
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
    close_pool()


# The auto-generated API docs are switched off in production (set ENV=dev locally to get /docs).
_DEV = os.getenv("ENV", "").lower() == "dev"
app = FastAPI(title="Meet Minutes API", version="0.4.0", lifespan=lifespan,
              docs_url="/docs" if _DEV else None, redoc_url=None, openapi_url="/openapi.json" if _DEV else None)
WEB_DIR = Path(__file__).resolve().parent
app.mount("/assets", StaticFiles(directory=WEB_DIR / "assets"), name="assets")

# CORS: the extension talks to us with host_permissions (no CORS needed) and the review page is
# same-origin, so by default NO other website may call this API from a browser.
# Optional: CORS_ORIGINS="chrome-extension://<your-store-id>" (comma separated).
_ORIGINS = [o.strip() for o in os.getenv("CORS_ORIGINS", "").split(",") if o.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_ORIGINS,
    allow_methods=["GET", "POST", "PUT", "DELETE"],
    allow_headers=["Authorization", "Content-Type"],
)
# Reject requests whose Host header is not ours, e.g. ALLOWED_HOSTS="api.example.com,*.onrender.com"
_HOSTS = [h.strip() for h in os.getenv("ALLOWED_HOSTS", "").split(",") if h.strip()]
if _HOSTS:
    from starlette.middleware.trustedhost import TrustedHostMiddleware
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=_HOSTS)
app.add_middleware(security.BodyLimitMiddleware)
app.add_middleware(security.RateLimitMiddleware)
app.add_middleware(security.SecurityHeadersMiddleware)  # added last = outermost, so even 429/413 carry the headers


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def require(session_id: str, user: dict) -> None:
    """The recording must exist AND belong to this user (otherwise 404, so ids don't leak)."""
    if not storage.exists(session_id) or not auth.owns(user["id"], session_id):
        raise HTTPException(404, "session not found")


def delete_audio(directory: Path) -> None:
    if os.getenv("DELETE_AUDIO_AFTER_TRANSCRIPT", "true").lower() == "true":
        for f in directory.glob("*.webm"):
            f.unlink(missing_ok=True)
        try:
            directory.rmdir()  # drop the now-empty folder
        except OSError:
            pass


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
    return {"ok": True}  # nothing about which keys/services are configured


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
        log.warning("google sign-in rejected: %s", type(e).__name__)  # reason stays in the log, not in the reply
        raise HTTPException(401, "Google sign-in could not be verified")
    user = auth.upsert_user(info)
    log.info("signed in: user %s", user["id"])  # no email in logs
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


@app.delete("/me")
def delete_account(user: dict = Depends(auth.current_user)):
    """Deletes the account and every recording, transcript and minutes it owns."""
    for sid in auth.all_recording_ids(user["id"]):
        storage.delete_session(sid)
    auth.delete_user(user["id"])
    log.info("account %s deleted", user["id"])
    return {"ok": True}


# ---------- sessions ----------

@app.get("/sessions")
def list_sessions(limit: int = 20, user: dict = Depends(auth.current_user)):
    """The signed-in user's recent recordings (newest first)."""
    out = []
    for sid in auth.user_recording_ids(user["id"], max(1, min(limit, 50))):
        if not storage.exists(sid):
            continue
        meta = storage.read_meta(sid)
        minutes = storage.get_doc(sid, "minutes")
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
    security.limit_user("create", user["id"], 40)  # at most 40 new recordings per hour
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
    meta = storage.read_meta(session_id)
    transcript = storage.get_doc(session_id, "transcript")
    storage.update_meta(session_id, status="writing_minutes", error=None)
    minutes = await generate_minutes(transcript, meta.get("agenda", []), meta.get("minutesLanguage", "en"))
    storage.put_doc(session_id, "minutes", minutes)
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
        storage.put_doc(session_id, "transcript", result)
        if not result["lines"]:
            # Keep the audio so the user can check it and retry with /transcribe.
            storage.update_meta(session_id, status="failed",
                                error="No speech detected in the recording. Audio was kept. "
                                      "Check that people spoke, the mic was allowed, and the recording was long enough.")
            log.warning("[%s] no speech detected, audio kept", session_id)
            return
        speakers = storage.get_doc(session_id, "speakers")
        names = apply_names(result, (speakers or {}).get("events", []))  # real names from Meet captions
        if names:
            log.info("[%s] speaker names: %s", session_id, names)
        apply_user_name(result, storage.read_meta(session_id).get("userName"))
        storage.put_doc(session_id, "transcript", result)
        storage.update_meta(session_id, status="transcribed")
        delete_audio(d)
        if os.getenv("GEMINI_API_KEY"):
            await run_minutes(session_id)
        log.info("[%s] %s", session_id, storage.read_meta(session_id)["status"])
    except Exception as e:  # noqa: BLE001
        log.error("[%s] processing failed: %s", session_id, e)
        try:
            storage.update_meta(session_id, status="failed", error=str(e))
        except KeyError:
            pass  # the recording was deleted while it was being processed


@app.post("/sessions/{session_id}/speakers")
def save_speakers(session_id: str, body: SpeakerEvents, user: dict = Depends(auth.current_user)):
    """Who-spoke-when timeline read from Meet's captions by the extension."""
    require(session_id, user)
    events = [e.model_dump() for e in body.events[:50000]]
    storage.put_doc(session_id, "speakers", {"events": events})
    return {"ok": True, "events": len(events)}


@app.post("/sessions/{session_id}/stop")
def stop_session(session_id: str, tasks: BackgroundTasks, user: dict = Depends(auth.current_user)):
    require(session_id, user)
    security.limit_user("stop", user["id"], 30)
    storage.update_meta(session_id, status="processing", stoppedAt=now())
    tasks.add_task(process_session, session_id)
    return {"ok": True}


@app.post("/sessions/{session_id}/transcribe")
def retranscribe(session_id: str, tasks: BackgroundTasks, user: dict = Depends(auth.current_user)):
    require(session_id, user)
    security.limit_user("retranscribe", user["id"], 6)  # each run costs Deepgram/Sarvam money
    if not any(storage.session_dir(session_id).glob("*.webm")):
        raise HTTPException(400, "audio already deleted; use /minutes to regenerate minutes")
    storage.update_meta(session_id, status="processing", error=None)
    tasks.add_task(process_session, session_id)
    return {"ok": True}


@app.delete("/sessions/{session_id}")
def remove_session(session_id: str, user: dict = Depends(auth.current_user)):
    """Permanently deletes one recording: transcript, minutes and any leftover audio."""
    require(session_id, user)
    storage.delete_session(session_id)
    auth.remove_recording(session_id)
    return {"ok": True}


@app.get("/sessions/{session_id}")
def get_session(session_id: str, user: dict = Depends(auth.current_user)):
    require(session_id, user)
    meta = storage.read_meta(session_id)
    meta["hasTranscript"] = storage.has_doc(session_id, "transcript")
    meta["hasMinutes"] = storage.has_doc(session_id, "minutes")
    meta["hasAudio"] = any(storage.session_dir(session_id).glob("*.webm"))
    meta["hasCaptionNames"] = storage.has_doc(session_id, "speakers")  # false = Meet captions were not captured
    return meta


@app.get("/sessions/{session_id}/transcript")
def get_transcript(session_id: str, user: dict = Depends(auth.current_user)):
    require(session_id, user)
    t = storage.get_doc(session_id, "transcript")
    if t is None:
        raise HTTPException(404, "no transcript yet")
    return t


# ---------- minutes ----------

@app.post("/sessions/{session_id}/minutes")
async def regenerate_minutes(session_id: str, body: MinutesOptions, user: dict = Depends(auth.current_user)):
    require(session_id, user)
    security.limit_user("minutes", user["id"], 20)  # each run costs a Gemini call
    if not storage.has_doc(session_id, "transcript"):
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
    return storage.get_doc(session_id, "minutes")


@app.get("/sessions/{session_id}/minutes")
def get_minutes(session_id: str, user: dict = Depends(auth.current_user)):
    require(session_id, user)
    m = storage.get_doc(session_id, "minutes")
    if m is None:
        raise HTTPException(404, "no minutes yet")
    return m


@app.put("/sessions/{session_id}/minutes")
def save_minutes(session_id: str, minutes: dict, user: dict = Depends(auth.current_user)):
    """Saves the user's edits from the review screen."""
    require(session_id, user)
    if not isinstance(minutes.get("draft"), dict):
        raise HTTPException(400, "invalid minutes")
    if len(json.dumps(minutes)) > 1_000_000:
        raise HTTPException(413, "minutes too large")
    storage.put_doc(session_id, "minutes", minutes)
    return {"ok": True}

@app.post("/sessions/{session_id}/rename-speakers")
def rename_speakers_endpoint(session_id: str, body: RenameSpeakers, user: dict = Depends(auth.current_user)):
    """Gives people their real names in the transcript AND in the minutes (summary, actions...)."""
    require(session_id, user)
    transcript = storage.get_doc(session_id, "transcript")
    if transcript is None:
        raise HTTPException(400, "no transcript yet")
    minutes = storage.get_doc(session_id, "minutes")
    renames = clean_renames(body.renames)
    if renames:
        transcript, minutes = rename_speakers(transcript, minutes, renames)
        storage.put_doc(session_id, "transcript", transcript)
        if minutes is not None:
            storage.put_doc(session_id, "minutes", minutes)
    return {"transcript": transcript, "minutes": minutes}

@app.get("/sessions/{session_id}/pdf")
def get_pdf(session_id: str, user: dict = Depends(auth.current_user)):
    require(session_id, user)
    security.limit_user("pdf", user["id"], 30)  # a PDF launches a browser: keep it bounded
    minutes = storage.get_doc(session_id, "minutes")
    transcript = storage.get_doc(session_id, "transcript")
    if minutes is None or transcript is None:
        raise HTTPException(404, "minutes not ready")
    out = storage.session_dir(session_id, create=True) / f"minutes-{os.urandom(4).hex()}.pdf"  # unique: two clicks never clash
    try:
        make_pdf(storage.read_meta(session_id), minutes, transcript, out)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(500, str(e))
    title = "".join(c for c in minutes["draft"].get("title", "Minutes") if c.isalnum() or c in " -_").strip()
    # the PDF is made on demand and removed from the server's disk right after it is sent
    return FileResponse(out, media_type="application/pdf", filename=f"{title or 'Minutes'}.pdf",
                        background=BackgroundTask(out.unlink, missing_ok=True))


# ---------- review screen ----------

@app.get("/review/{session_id}", response_class=HTMLResponse, include_in_schema=False)
def review_page(session_id: str):
    # The page itself is just a shell; every data call it makes needs the sign-in token.
    # It is served the same way for every id, so nobody can probe which recording ids exist.
    return REVIEW_HTML.read_text(encoding="utf-8")


# ---------- audio upload ----------

MAX_CHUNK = 2 * 1024 * 1024                                           # one WebSocket message (a 5 s chunk is ~40 KB)
MAX_TRACK_BYTES = security.env_int("MAX_TRACK_MB", 700) * 1024 * 1024  # one track; 5 h of audio is ~100-300 MB
MAX_RECORDING_SECONDS = security.env_int("MAX_RECORDING_HOURS", 8) * 3600
IDLE_SECONDS = 120                                                    # no chunk for this long = dead connection
MIN_FREE_BYTES = security.env_int("MIN_FREE_DISK_MB", 500) * 1024 * 1024
MAX_SOCKETS_PER_USER = 4                                              # 2 tracks + a reconnect overlap
_open_sockets: dict[int, int] = {}


@app.websocket("/audio")
async def audio(ws: WebSocket, session: str | None = None, source: str | None = None):
    """One WebSocket per track (tab or mic), carrying WebM chunks.
    Appending chunks from one MediaRecorder gives a valid .webm file."""
    ip = security.client_ip(ws.scope)
    if (not session or not security.SESSION_ID_RE.match(session) or source not in SOURCES
            or not security.allow("ws", ip, 60, 60)):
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
    # Same close code for "no such recording", "not yours" and "not accepting audio": no probing.
    if (not user or not storage.exists(session) or not auth.owns(user["id"], session)
            or storage.read_meta(session).get("status") not in ("recording", "processing")):
        await ws.close(code=1008)
        return
    uid = user["id"]
    if _open_sockets.get(uid, 0) >= MAX_SOCKETS_PER_USER:
        await ws.close(code=1008)
        return
    _open_sockets[uid] = _open_sockets.get(uid, 0) + 1
    path = storage.session_dir(session, create=True) / f"{source}.webm"
    total = path.stat().st_size if path.exists() else 0  # a reconnect continues the same file, so count what is there
    try:
        await ws.send_json({"stored": total})  # how much we already have
    except Exception:  # noqa: BLE001
        _open_sockets[uid] = max(0, _open_sockets.get(uid, 1) - 1)
        return
    started = time.monotonic()
    chunks = 0
    reason = ""
    try:
        with open(path, "ab") as out:
            while True:
                try:
                    chunk = await asyncio.wait_for(ws.receive_bytes(), timeout=IDLE_SECONDS)
                except asyncio.TimeoutError:
                    reason = "idle"
                    break
                if len(chunk) > MAX_CHUNK:
                    reason = "chunk too large"
                    break
                if total + len(chunk) > MAX_TRACK_BYTES:
                    reason = "track size limit"
                    break
                if time.monotonic() - started > MAX_RECORDING_SECONDS:
                    reason = "time limit"
                    break
                chunks += 1
                if chunks % 50 == 0 and shutil.disk_usage(storage.DATA_DIR).free < MIN_FREE_BYTES:
                    reason = "server disk almost full"
                    break
                out.write(chunk)
                total += len(chunk)
    except WebSocketDisconnect:
        pass
    except Exception as e:  # noqa: BLE001  (e.g. a text frame instead of bytes)
        reason = type(e).__name__
    finally:
        _open_sockets[uid] = max(0, _open_sockets.get(uid, 1) - 1)
    if reason:
        log.warning("[%s] %s track stopped: %s", session, source, reason)
        try:
            await ws.close(code=1008)
        except Exception:  # noqa: BLE001
            pass
    log.info("[%s] %s track closed, %d KB", session, source, total // 1024)