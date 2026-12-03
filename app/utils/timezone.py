from datetime import datetime, timezone
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")

def now_utc():
    return datetime.now(timezone.utc)

def to_ist(value):
    if value is None:
        return None

    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)

    return value.astimezone(IST)

def format_ist(value):
    converted = to_ist(value)

    if converted is None:
        return ""

    return converted.strftime("%d %b %Y, %I:%M %p IST")