"""When is a photo due? Time windows and slots. Pure logic: no hardware, no files."""

from __future__ import annotations

from datetime import datetime, time, timedelta

def window_containing(now: datetime, start: time, end: time) -> tuple[datetime, datetime] | None:
    """The daily start-end window that `now` falls in, or None. Handles windows
    that cross midnight (e.g. 22:00-06:00)."""
    today = now.date()
    start_today = datetime.combine(today, start)
    if start < end:
        end_today = datetime.combine(today, end)
        return (start_today, end_today) if start_today <= now < end_today else None
    # crosses midnight
    if now >= start_today:
        return start_today, datetime.combine(today + timedelta(days=1), end)
    end_today = datetime.combine(today, end)
    if now < end_today:
        return start_today - timedelta(days=1), end_today
    return None


def latest_slot(now: datetime, start: time, end: time, every: timedelta) -> datetime | None:
    """Most recent slot (start, start+every, start+2*every, ...) inside the window
    that contains `now`. None when `now` is outside the window.

    Missed slots are never caught up: only the latest one counts.
    """
    window = window_containing(now, start, end)
    if window is None:
        return None
    steps = (now - window[0]) // every
    return window[0] + steps * every


def latest_time_of_day(now: datetime, times: tuple[time, ...],
                       max_lateness: timedelta) -> datetime | None:
    """Most recent of `times` at or before `now`, if it's at most `max_lateness` ago."""
    candidates = [datetime.combine(now.date() - timedelta(days=d), t)
                  for d in (0, 1) for t in times]
    recent = [c for c in candidates if c <= now and now - c <= max_lateness]
    return max(recent, default=None)


def next_slot(now: datetime, start: time, end: time, every: timedelta) -> datetime:
    """The first slot after `now` (start, start+every, ... inside the daily window)."""
    window = window_containing(now, start, end)
    if window:
        slot = latest_slot(now, start, end, every) + every
        if slot < window[1]:
            return slot
    candidate = datetime.combine(now.date(), start)
    while candidate <= now:
        candidate += timedelta(days=1)
    return candidate


def next_time_of_day(now: datetime, times: tuple[time, ...]) -> datetime:
    """The first of `times` after `now` (today or tomorrow)."""
    today = [datetime.combine(now.date(), t) for t in sorted(times)]
    later = [t for t in today if t > now]
    return later[0] if later else today[0] + timedelta(days=1)
