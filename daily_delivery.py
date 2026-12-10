"""Skip scheduled sends after a successful delivery on the same local calendar day."""

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import re
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

DEFAULT_TIMEZONE = "Asia/Shanghai"

_FALLBACK_OFFSETS = {
    "UTC": 0,
    "ETC/UTC": 0,
    "GMT": 0,
    "ASIA/SHANGHAI": 8 * 60,
    "ASIA/HONG_KONG": 8 * 60,
    "ASIA/SINGAPORE": 8 * 60,
    "ASIA/TAIPEI": 8 * 60,
    "ASIA/TOKYO": 9 * 60,
    "ASIA/SEOUL": 9 * 60,
}


def resolve_timezone(timezone_name: str | None = None):
    """Resolve an IANA timezone name or UTC offset with safe fallback."""
    name = (timezone_name or DEFAULT_TIMEZONE).strip() or DEFAULT_TIMEZONE
    try:
        return ZoneInfo(name)
    except ZoneInfoNotFoundError:
        upper = name.upper()
        if upper in _FALLBACK_OFFSETS:
            return timezone(timedelta(minutes=_FALLBACK_OFFSETS[upper]), name)
        match = re.fullmatch(r"UTC([+-])(\d{1,2})(?::?(\d{2}))?", upper)
        if match:
            sign = 1 if match.group(1) == "+" else -1
            hours = int(match.group(2))
            minutes = int(match.group(3) or 0)
            return timezone(timedelta(minutes=sign * (hours * 60 + minutes)), name)
        return timezone.utc


def _local_day(timestamp: str, tz):
    parsed = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(tz).date()


def should_skip_scheduled(
    event: str,
    dry_run: bool,
    ledger_path: str,
    history_path: str,
    now: datetime | None = None,
    timezone_name: str = DEFAULT_TIMEZONE,
) -> bool:
    if event != "schedule" or dry_run:
        return False
    tz = resolve_timezone(timezone_name)
    now = now or datetime.now(timezone.utc)
    today = now.astimezone(tz).date()

    ledger = Path(ledger_path)
    if ledger.exists():
        try:
            payload = json.loads(ledger.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            payload = {}
        sent_at = payload.get("sent_at")
        if sent_at and _local_day(sent_at, tz) == today:
            return True

    history = Path(history_path)
    if history.exists():
        try:
            records = json.loads(history.read_text(encoding="utf-8")).get("papers", {})
        except (OSError, json.JSONDecodeError):
            records = {}
        for record in records.values():
            if not isinstance(record, dict):
                continue
            sent_at = record.get("sent_at")
            if sent_at and _local_day(sent_at, tz) == today:
                return True
    return False


def record_delivery(
    path: str,
    event: str,
    now: datetime | None = None,
    timezone_name: str = DEFAULT_TIMEZONE,
) -> None:
    tz = resolve_timezone(timezone_name)
    now = now or datetime.now(timezone.utc)
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "sent_at": now.isoformat(),
        "local_date": now.astimezone(tz).date().isoformat(),
        "timezone": timezone_name or DEFAULT_TIMEZONE,
        "event": event,
    }
    temporary = destination.with_suffix(destination.suffix + ".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(destination)
