# Meet Minutes

A Chrome extension + FastAPI backend that records a Google Meet call, transcribes it
(English / Hindi / Hinglish and 21 other Indian languages), writes formal **Minutes of Meeting**
with Gemini, lets you review and edit them, and exports a PDF.

## What it does
- Records tab audio (other people) and your microphone as two tracks.
- Transcribes with **Deepgram** (English / Hindi / Hinglish) or **Sarvam AI** (Tamil, Telugu, Kannada, Malayalam, Bengali, Marathi, Gujarati, Punjabi, Odia and more).
- Real participant names read from Meet's captions (turn on **CC** in Meet).
- Gemini writes: summary, key takeaways, agenda-wise discussion, decisions, action items, open questions.
- Personal talk / small talk / sensitive content is removed from the minutes and can be restored from the review page.
- Google sign-in; every recording belongs to one user and is private to them.
- Review page to edit everything before downloading the PDF (English or Hindi).

## 1. Backend setup (Windows PowerShell, inside `backend`)
```powershell
python -m venv .venv                                   # only the first time
.venv\Scripts\python -m pip install -r requirements.txt
copy .env.example .env                                 # only the first time, then add your keys
```
`.env` must be directly inside `backend` (next to `.env.example`):
```
DEEPGRAM_API_KEY=...      # English / Hindi / Hinglish
GEMINI_API_KEY=...        # aistudio.google.com -> Get API key
SARVAM_API_KEY=...        # other Indian languages (optional)
```
Other settings are explained in `.env.example`. After changing `.env`, stop (Ctrl+C) and start the backend again.

PDF rendering uses your installed **Google Chrome**. If Chrome is not installed, run once:
`.venv\Scripts\python -m playwright install chromium`

## 2. Start the backend
```powershell
.venv\Scripts\python -m uvicorn app.main:app --reload --port 8787
```
Check http://127.0.0.1:8787/health → `"deepgram": true, "gemini": true` (and `"sarvam": true` if you added that key).

## 3. Google sign-in setup (one time)
1. Google Cloud Console → **Google Auth Platform**: create the OAuth consent screen (External). While in *Testing*, add your Gmail as a **test user**. Scopes: `openid`, `email`, `profile` only.
2. **Clients → Create client → Web application**. Under **Authorised redirect URIs** add
   `https://<extension-id>.chromiumapp.org/` (with the trailing `/`). Leave *JavaScript origins* empty.
3. Put the Client ID in `extension/config.js` (`GOOGLE_CLIENT_ID`) and, if you want, in `.env` as `GOOGLE_CLIENT_ID`.

The `"key"` in `extension/manifest.json` makes the extension ID the same on every computer, so the redirect URI never changes during development. When published on the Chrome Web Store the store gives a new ID: add that redirect URI too.

## 4. Load the extension
`chrome://extensions` → turn on **Developer mode** → **Load unpacked** → choose the `extension` folder.
Open the extension, click **Sign in with Google**, and allow the microphone once.

## 5. Use it
1. Open a Google Meet call and **turn on captions (CC)** for real speaker names.
2. In the extension choose the **language spoken in the meeting**, the **minutes language**, and optionally type the **agenda**.
3. **Start recording** → talk → **Stop recording** (it also stops by itself when you leave the meeting).
4. The **review page** opens and shows progress: transcribing → writing minutes.
5. Edit anything, check the **Removed** list, then **Approve & download PDF**.
Past recordings are listed under **Recent recordings** in the popup.

## How it works
```
extension ─audio─► backend ─► transcript (Deepgram | Sarvam) ─► echo filter ─► audio deleted
                                         │
                                         ▼
                        Gemini minutes (cites transcript line numbers)
                                         │  check pass: drop uncited or personal points
                                         ▼
                        review page (/review/<id>) ─► PDF (Chrome, A4, EN/HI)
```

## Privacy and data
- **Audio** is deleted right after the transcript is made. If the transcript fails, the audio is kept only so you can press **Try again**, and a cleanup job removes any leftover audio after `AUDIO_MAX_HOURS` (default 24).
- Deepgram retries automatically on short outages; Sarvam too.
- Tell participants that the meeting is being recorded.
- `backend/data/` contains real meeting content: it is git-ignored. **Never commit `.env` or `data/`.**
- The Gemini free tier may use data to improve Google's products: move to the paid tier before real users.

## Useful endpoints (http://127.0.0.1:8787/docs)
All of them need the login token the extension uses; to try them in Swagger, sign in through the extension first.
- `GET /sessions` — your recent recordings
- `POST /sessions/{id}/minutes` — regenerate minutes (body: `{"minutesLanguage":"hi"}`)
- `POST /sessions/{id}/transcribe` — retry the transcript (only while the audio still exists)
- `GET /sessions/{id}/pdf` — download the PDF
- `GET /me` — your account and monthly usage

## Roadmap
- Rename speakers on the review page
- Landing page with extension download, extension UI/UX polish
- Deploy (backend with WebSocket + Chromium needs a real server, not serverless), Postgres + object storage
- Privacy policy, publish the OAuth app, Chrome Web Store
- Payments (Razorpay / UPI) with usage limits (`FREE_RECORDINGS_PER_MONTH` is already wired)