# CrewBoss — AI voice agent for P&L Mechanical (HVAC)

CrewBoss answers P&L Mechanical's phone line with a Retell AI voice agent.
The agent's voice/LLM lives in the Retell dashboard; this repo is the
**server side**: a FastAPI app that Retell calls over HTTPS to check the
schedule, book jobs on Google Calendar, and log every call/lead to a
Google Sheet.

```
Caller ──► Retell (voice agent, configured in dashboard)
                │
                │ HTTPS (webhook + custom functions)
                ▼
        FastAPI server (this repo)
                │
                ├─► Google Calendar  (open slots, bookings)
                └─► Google Sheets    (call log / leads)
```

## Layout

| Path                 | Purpose                                                        |
| -------------------- | -------------------------------------------------------------- |
| `server/main.py`     | FastAPI app: `/health`, `/webhook/retell`, `/functions/*`      |
| `server/google_io.py`| Calendar + Sheets helpers (graceful when creds are missing)    |
| `server/config.py`   | `.env` + `client_config.yaml` loading                          |
| `client_config.yaml` | Business hours, timezone, slot length, call-log columns        |
| `agent/prompt.md`    | Reference copy of the agent prompt (live prompt is in Retell)  |
| `.env.example`       | Template for secrets — copy to `.env`, never commit `.env`     |
| `index.html`         | getcrewboss.com marketing page (GitHub Pages, unrelated to server) |

## Endpoints

- `GET /health` — liveness + which integrations are configured
- `POST /webhook/retell` — Retell agent webhook (`call_started`, `call_ended`,
  `call_analyzed`). On `call_analyzed` the call summary is appended to the
  Google Sheet. Signatures (`X-Retell-Signature`) are verified once
  `RETELL_API_KEY` is set; until then verification is skipped with a warning.
- `POST /functions/check_availability` — returns open slots from Google
  Calendar within `business_hours`
- `POST /functions/book_appointment` — books a slot (`args`: `start` ISO
  datetime, `name`, `phone`, `address`, `issue`)
- `POST /functions/log_lead` — appends a lead/message row to the sheet

All `/functions/*` endpoints return `{"result": "..."}` — the string the
Retell LLM reads back into the conversation. When Google isn't connected
yet, they return fallback instructions (take a message) instead of erroring.

## Setup

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env        # then fill in real values
uvicorn server.main:app --port 8000
curl localhost:8000/health  # → {"status":"ok", ...}
```

Keys needed in `.env`: `RETELL_API_KEY`, `RETELL_AGENT_ID`,
`GOOGLE_CALENDAR_ID`, `GOOGLE_SHEET_ID` (and `GOOGLE_SERVICE_ACCOUNT_FILE`
if the key file isn't at `./service_account.json`).

## Exposing the server to Retell (ngrok)

Retell must reach the server over public HTTPS. For local development:

```bash
ngrok http 8000
```

Take the forwarding URL ngrok prints (e.g. `https://abc123.ngrok-free.app`)
and paste into the Retell dashboard:

- **Agent → Webhook URL**: `https://<your-ngrok-domain>/webhook/retell`
- **Custom function URLs**:
  - `https://<your-ngrok-domain>/functions/check_availability`
  - `https://<your-ngrok-domain>/functions/book_appointment`
  - `https://<your-ngrok-domain>/functions/log_lead`

Free ngrok URLs change on every restart — re-paste them each session, or
claim ngrok's one free **static domain** (dashboard → Domains) and run
`ngrok http --domain=your-name.ngrok-free.app 8000` so the URLs never
change. Alternative: `cloudflared tunnel --url http://localhost:8000`
(no account needed, random URL) works the same way.

## Google service account setup

1. Go to [console.cloud.google.com](https://console.cloud.google.com), create
   (or pick) a project, e.g. `crewboss-pl-mechanical`.
2. **APIs & Services → Library**: enable **Google Calendar API** and
   **Google Sheets API**.
3. **IAM & Admin → Service Accounts → Create service account**. Name it
   (e.g. `crewboss-server`); no project roles needed.
4. Open the account → **Keys → Add key → Create new key → JSON**. Save the
   downloaded file as `service_account.json` in the repo root (gitignored).
5. Copy the service account's email (`...@...iam.gserviceaccount.com`) and
   share resources with it:
   - the booking **calendar** → Settings → *Share with specific people* →
     add the email with **Make changes to events**
   - the call-log **spreadsheet** → Share → add the email as **Editor**
6. Put the calendar ID (Calendar settings → *Integrate calendar*) and the
   spreadsheet ID (from the sheet URL) into `.env`.

`GET /health` reports `"google_configured": true` once this works.

## Rules

- Never commit `.env` or `service_account.json` (both gitignored).
- The live agent prompt is managed in the Retell dashboard; keep
  `agent/prompt.md` as the reference copy.
