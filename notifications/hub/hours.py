"""School hours (voice calls only inside) and the default message window (07:00-21:00)."""
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from datetime import timezone as dt_tz

from django.utils import timezone

from ..models_hub import SchoolHours


def get_hours(organization):
    """The school's row, or an unsaved default."""
    row = SchoolHours.all_objects.filter(organization=organization).first()
    return row or SchoolHours(organization=organization)


def _tz(hours):
    try:
        return ZoneInfo(hours.timezone or 'Asia/Kolkata')
    except Exception:
        return ZoneInfo('Asia/Kolkata')


def local(hours, when):
    return timezone.localtime(when, _tz(hours))


def _is_working_day(hours, d):
    return d.weekday() in (hours.working_weekdays or []) and d.isoformat() not in (hours.closed_dates or [])


def is_open(hours, when):
    loc = local(hours, when)
    return _is_working_day(hours, loc.date()) and hours.open_time <= loc.time() < hours.close_time


def next_open(hours, when):
    """First moment >= when that is inside school hours (None if the school never opens)."""
    if is_open(hours, when):
        return when
    loc = local(hours, when)
    tz = _tz(hours)
    for offset in range(0, 15):
        d = loc.date() + timedelta(days=offset)
        if not _is_working_day(hours, d):
            continue
        start = datetime.combine(d, hours.open_time, tzinfo=tz)
        if start > loc:
            return start.astimezone(dt_tz.utc)
    return None


def in_message_window(hours, when):
    t = local(hours, when).time()
    return hours.message_window_start <= t < hours.message_window_end


def next_window_start(hours, when):
    """Next time the message window opens (today if before it, else tomorrow)."""
    if in_message_window(hours, when):
        return when
    loc = local(hours, when)
    tz = _tz(hours)
    d = loc.date()
    if loc.time() >= hours.message_window_end:
        d = d + timedelta(days=1)
    return datetime.combine(d, hours.message_window_start, tzinfo=tz).astimezone(dt_tz.utc)


def start_of_local_day(hours, when):
    loc = local(hours, when)
    return datetime.combine(loc.date(), time(0, 0), tzinfo=_tz(hours)).astimezone(dt_tz.utc)


def start_of_next_local_day(hours, when):
    return start_of_local_day(hours, when) + timedelta(days=1)  # day length drift is irrelevant in IST


def start_of_local_month(hours, when):
    loc = local(hours, when)
    return datetime(loc.year, loc.month, 1, tzinfo=_tz(hours)).astimezone(dt_tz.utc)


def start_of_next_local_month(hours, when):
    loc = local(hours, when)
    y, m = (loc.year + 1, 1) if loc.month == 12 else (loc.year, loc.month + 1)
    return datetime(y, m, 1, tzinfo=_tz(hours)).astimezone(dt_tz.utc)
