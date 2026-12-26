from datetime import datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))


def resolve_reattempt_date(day_offset: int, base_dt: datetime | None = None) -> str:
    """
    Resolve a day offset (0=today, 1=tomorrow, 2=day after tomorrow, 3=+3 days) in IST.
    If the target date falls on a Sunday (weekday == 6), shift to Monday.
    Clamp strictly to [today, today + 3 days] unless Sunday forces next valid day.
    """
    now_ist = (base_dt or datetime.now(IST)).astimezone(IST)
    offset = max(0, min(3, int(day_offset)))
    target = now_ist.date() + timedelta(days=offset)
    if target.weekday() == 6:  # Sunday
        target += timedelta(days=1)
    return target.strftime("%Y-%m-%d")