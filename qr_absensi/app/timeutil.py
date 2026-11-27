"""Semua waktu disimpan sebagai UTC (naive). Tampilan & input form memakai waktu lokal (WIB)."""
from datetime import datetime, timedelta, timezone

from flask import current_app

MONTHS = ["Jan", "Feb", "Mar", "Apr", "Mei", "Jun", "Jul", "Agu", "Sep", "Okt", "Nov", "Des"]


def now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _offset() -> timedelta:
    return timedelta(hours=current_app.config["TZ_OFFSET_HOURS"])


def to_local(dt):
    return dt + _offset() if dt else None


def from_local(dt):
    return dt - _offset() if dt else None


def fmt_datetime(dt) -> str:
    if not dt:
        return "-"
    d = to_local(dt)
    return f"{d.day:02d} {MONTHS[d.month - 1]} {d.year}, {d:%H:%M}"


def fmt_date(dt) -> str:
    if not dt:
        return "-"
    d = to_local(dt)
    return f"{d.day:02d} {MONTHS[d.month - 1]} {d.year}"


def fmt_time(dt) -> str:
    return f"{to_local(dt):%H:%M:%S}" if dt else "-"


def parse_local_input(value: str):
    """Parse nilai <input type=datetime-local> (waktu lokal) -> UTC naive."""
    if not value:
        return None
    try:
        return from_local(datetime.strptime(value, "%Y-%m-%dT%H:%M"))
    except ValueError:
        return None


def to_input_value(dt) -> str:
    return to_local(dt).strftime("%Y-%m-%dT%H:%M") if dt else ""


def humanize_delta(dt) -> str:
    """'3 jam lagi' / '2 hari lalu'."""
    if not dt:
        return "-"
    diff = (dt - now()).total_seconds()
    future = diff >= 0
    s = abs(int(diff))
    if s < 60:
        txt = f"{s} detik"
    elif s < 3600:
        txt = f"{s // 60} menit"
    elif s < 86400:
        txt = f"{s // 3600} jam"
    else:
        txt = f"{s // 86400} hari"
    return f"{txt} lagi" if future else f"{txt} lalu"
