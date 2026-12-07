# Meet Minutes — Phase 1 starter

Records a Google Meet call (other participants from the tab + your mic as a separate track),
streams the audio to a backend, and transcribes it with Deepgram (Hindi/English/Hinglish via `multi`).

## 1. Run the backend (FastAPI)
```bash
cd backend
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env               # add DEEPGRAM_API_KEY to enable transcription (optional)
uvicorn app.main:app --reload --port 8787
```
Requires Python 3.10+. API docs: http://localhost:8787/docs

## 2. Load the extension
1. Open `chrome://extensions`, turn on **Developer mode**.
2. Click **Load unpacked** and select the `extension` folder.
3. Pin "Meet Minutes (Dev)" to the toolbar.

## 3. Record
1. Click the extension → **Allow microphone (one time)**.
2. Join a Google Meet call, click the extension → **Start recording**. Badge shows `REC`.
3. Click **Stop recording** when done.
4. Audio and transcript are in `backend/data/<session-id>/`
   (`tab.webm`, `mic.webm`, `transcript.json`), or `GET /sessions/<id>`.

## How it fits together
```
popup ──► background (service worker) ──► offscreen document
                │ POST /sessions             │ tab audio + mic → MediaRecorder (5 s chunks)
                ▼                            ▼
            backend  ◄────── WebSocket /audio?session=…&source=tab|mic
                │ on stop: transcribe each track, merge by time
                ▼
          data/<id>/transcript.json
```

## Next phases
- Speaker names: read Meet's active-speaker indicator and match it to Deepgram speakers.
- LLM structuring: summary, decisions, action items (with timestamps), JSON output.
- PDF: HTML template + Puppeteer, Noto Sans Devanagari for Hindi.
- Google sign-in, per-user usage tracking, job queue (Celery/Arq), deploy to AWS Mumbai.

## Notes
- Always tell participants the meeting is being recorded.
- `data/` contains real meeting audio — never commit it (see .gitignore).
