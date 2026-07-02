"""CrewBoss webhook server for P&L Mechanical.

Endpoints Retell talks to:
  GET  /health                        — liveness check
  POST /webhook/retell                — agent-level webhook (call lifecycle events)
  POST /functions/check_availability  — custom function: open appointment slots
  POST /functions/book_appointment    — custom function: create calendar event
  POST /functions/log_lead            — custom function: append to call-log sheet
"""

import datetime as dt
import json
import logging

from fastapi import APIRouter, FastAPI, Request
from fastapi.responses import JSONResponse

from . import google_io
from .config import client_config, env

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
logger = logging.getLogger("crewboss")

app = FastAPI(title="CrewBoss — P&L Mechanical")
functions = APIRouter(prefix="/functions")


@app.get("/health")
def health() -> dict:
    return {
        "status": "ok",
        "business": client_config()["business"]["name"],
        "retell_key_configured": bool(env("RETELL_API_KEY")),
        "google_configured": google_io.google_ready(),
    }


def _verify_retell_signature(raw_body: bytes, signature: str) -> bool:
    api_key = env("RETELL_API_KEY")
    if not api_key:
        logger.warning("RETELL_API_KEY not set — skipping webhook signature verification")
        return True
    from retell.lib.webhook_auth import verify

    payload = json.dumps(json.loads(raw_body), separators=(",", ":"), ensure_ascii=False)
    return verify(payload, api_key, signature)


@app.post("/webhook/retell")
async def retell_webhook(request: Request):
    raw = await request.body()
    if not _verify_retell_signature(raw, request.headers.get("X-Retell-Signature", "")):
        logger.warning("rejected webhook with bad signature")
        return JSONResponse({"detail": "invalid signature"}, status_code=401)

    payload = json.loads(raw)
    event = payload.get("event")
    call = payload.get("call", {})

    agent_id = env("RETELL_AGENT_ID")
    if agent_id and call.get("agent_id") and call["agent_id"] != agent_id:
        return {"ok": True, "ignored": "other agent"}

    logger.info("webhook event=%s call_id=%s", event, call.get("call_id"))

    if event == "call_analyzed":
        analysis = call.get("call_analysis", {})
        custom = analysis.get("custom_analysis_data", {})
        logged = google_io.append_call_log({
            "timestamp": dt.datetime.now().isoformat(timespec="seconds"),
            "caller_number": call.get("from_number", ""),
            "caller_name": custom.get("caller_name", ""),
            "reason": custom.get("reason", ""),
            "urgency": custom.get("urgency", ""),
            "outcome": custom.get("outcome", ""),
            "summary": analysis.get("call_summary", ""),
        })
        if not logged:
            logger.warning("Google Sheets not configured — call %s not logged to sheet", call.get("call_id"))

    return {"ok": True}


def _function_args(payload: dict) -> dict:
    # Retell custom functions POST {"call": {...}, "name": ..., "args": {...}}.
    return payload.get("args") or {}


@functions.post("/check_availability")
async def check_availability(request: Request):
    _ = _function_args(await request.json())
    slots = google_io.list_open_slots()
    if slots is None:
        return {"result": "The scheduling calendar is not connected yet. "
                          "Offer to take a message and have the office call back to confirm a time."}
    if not slots:
        return {"result": "No open slots in the next week. Offer to take a message "
                          "and have the office call back."}
    return {"result": "Open slots: " + "; ".join(s["spoken"] for s in slots),
            "slots": slots}


@functions.post("/book_appointment")
async def book_appointment(request: Request):
    args = _function_args(await request.json())
    missing = [k for k in ("start", "name", "phone", "address", "issue") if not args.get(k)]
    if missing:
        return {"result": f"Cannot book yet — still need: {', '.join(missing)}."}

    cfg = client_config()["business"]
    event = google_io.book_slot(
        start_iso=args["start"],
        summary=f"{cfg['trade']} service — {args['name']}",
        description=(f"Booked by CrewBoss\nCaller: {args['name']}\nPhone: {args['phone']}\n"
                     f"Address: {args['address']}\nIssue: {args['issue']}"),
    )
    if event is None:
        return {"result": "The scheduling calendar is not connected yet. Tell the caller "
                          "the office will call back shortly to confirm the appointment, "
                          "then use log_lead to record their details."}
    return {"result": f"Booked. Confirm with the caller: {args['start']} at {args['address']}."}


@functions.post("/log_lead")
async def log_lead(request: Request):
    args = _function_args(await request.json())
    row = {
        "timestamp": dt.datetime.now().isoformat(timespec="seconds"),
        "caller_number": args.get("phone", ""),
        "caller_name": args.get("name", ""),
        "reason": args.get("reason", ""),
        "urgency": args.get("urgency", ""),
        "outcome": args.get("outcome", "message taken"),
        "summary": args.get("summary", ""),
    }
    if google_io.append_call_log(row):
        return {"result": "Lead logged."}
    logger.info("lead (sheet not configured): %s", row)
    return {"result": "Lead recorded locally; the sheet is not connected yet."}


app.include_router(functions)
