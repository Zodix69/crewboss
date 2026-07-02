"""Google Calendar + Sheets access via a service account.

Every entry point degrades gracefully when service_account.json is missing
so the server runs (and Retell functions return a polite fallback) before
the Google setup is finished.
"""

import datetime as dt
import logging
from pathlib import Path
from zoneinfo import ZoneInfo

from .config import ROOT, client_config, env

logger = logging.getLogger("crewboss.google")

SCOPES = [
    "https://www.googleapis.com/auth/calendar",
    "https://www.googleapis.com/auth/spreadsheets",
]

WEEKDAYS = [
    "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday",
]


def _credentials():
    path = Path(env("GOOGLE_SERVICE_ACCOUNT_FILE", "service_account.json"))
    if not path.is_absolute():
        path = ROOT / path
    if not path.exists():
        logger.warning("service account key not found at %s — Google features disabled", path)
        return None
    from google.oauth2 import service_account

    return service_account.Credentials.from_service_account_file(str(path), scopes=SCOPES)


def _service(api: str, version: str):
    creds = _credentials()
    if creds is None:
        return None
    from googleapiclient.discovery import build

    return build(api, version, credentials=creds, cache_discovery=False)


def google_ready() -> bool:
    return _credentials() is not None and bool(env("GOOGLE_CALENDAR_ID"))


def list_open_slots() -> list[dict] | None:
    """Return open appointment slots within business hours, or None if
    Google isn't configured yet."""
    service = _service("calendar", "v3")
    calendar_id = env("GOOGLE_CALENDAR_ID")
    if service is None or not calendar_id:
        return None

    cfg = client_config()
    tz = ZoneInfo(cfg["business"]["timezone"])
    sched = cfg["scheduling"]
    slot = dt.timedelta(minutes=sched["slot_minutes"])

    now = dt.datetime.now(tz)
    window_end = now + dt.timedelta(days=sched["days_ahead"])
    busy_resp = service.freebusy().query(body={
        "timeMin": now.isoformat(),
        "timeMax": window_end.isoformat(),
        "items": [{"id": calendar_id}],
    }).execute()
    busy = [
        (dt.datetime.fromisoformat(b["start"]), dt.datetime.fromisoformat(b["end"]))
        for b in busy_resp["calendars"][calendar_id].get("busy", [])
    ]

    slots: list[dict] = []
    for day_offset in range(sched["days_ahead"] + 1):
        day = (now + dt.timedelta(days=day_offset)).date()
        hours = cfg["business_hours"].get(WEEKDAYS[day.weekday()])
        if not hours:
            continue
        open_t = dt.datetime.combine(day, dt.time.fromisoformat(hours[0]), tz)
        close_t = dt.datetime.combine(day, dt.time.fromisoformat(hours[1]), tz)
        start = max(open_t, now)
        # Align to the next half hour.
        if start.minute % 30 or start.second or start.microsecond:
            start += dt.timedelta(minutes=30 - start.minute % 30)
            start = start.replace(second=0, microsecond=0)
        while start + slot <= close_t:
            end = start + slot
            if not any(b_start < end and start < b_end for b_start, b_end in busy):
                slots.append({
                    "start": start.isoformat(),
                    "end": end.isoformat(),
                    "spoken": start.strftime("%A %B %-d between %-I:%M %p and ")
                    + end.strftime("%-I:%M %p"),
                })
                if len(slots) >= sched["max_slots_offered"]:
                    return slots
            start += slot
    return slots


def book_slot(start_iso: str, summary: str, description: str) -> dict | None:
    """Create a calendar event; returns the created event or None if
    Google isn't configured yet."""
    service = _service("calendar", "v3")
    calendar_id = env("GOOGLE_CALENDAR_ID")
    if service is None or not calendar_id:
        return None

    cfg = client_config()
    tz = ZoneInfo(cfg["business"]["timezone"])
    start = dt.datetime.fromisoformat(start_iso)
    if start.tzinfo is None:
        start = start.replace(tzinfo=tz)
    end = start + dt.timedelta(minutes=cfg["scheduling"]["slot_minutes"])

    event = service.events().insert(calendarId=calendar_id, body={
        "summary": summary,
        "description": description,
        "start": {"dateTime": start.isoformat()},
        "end": {"dateTime": end.isoformat()},
    }).execute()
    logger.info("booked calendar event %s at %s", event.get("id"), start_iso)
    return event


def append_call_log(row: dict) -> bool:
    """Append one row to the call-log sheet. Returns False if Sheets isn't
    configured yet (callers should log locally instead)."""
    service = _service("sheets", "v4")
    sheet_id = env("GOOGLE_SHEET_ID")
    if service is None or not sheet_id:
        return False

    columns = client_config()["call_log_columns"]
    values = [[str(row.get(col, "")) for col in columns]]
    service.spreadsheets().values().append(
        spreadsheetId=sheet_id,
        range="A1",
        valueInputOption="USER_ENTERED",
        body={"values": values},
    ).execute()
    return True
