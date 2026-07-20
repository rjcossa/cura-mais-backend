"""Time-zone conversion helpers (spec section 7). All persisted
timestamps are UTC; availability rules/exceptions are entered in the
provider's local time and converted here — DST transitions, ambiguous
times, and nonexistent times are all handled explicitly rather than left
to whatever Python's default `fold=0` behaviour happens to produce.

Uses the stdlib `zoneinfo` (no new dependency), consistent with this
codebase's existing minimalism (e.g. `providers/infrastructure/slug.py`
uses `unicodedata` instead of a slug library).
"""

from __future__ import annotations

import datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.modules.appointments.domain.exceptions import AppointmentError


def resolve_timezone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise AppointmentError.for_code(
            "AVAILABILITY_TIMEZONE_INVALID", f"'{name}' is not a recognised IANA time zone."
        ) from exc


def local_to_utc(local_dt: datetime.datetime, tz_name: str) -> datetime.datetime:
    """`local_dt` must be naive (no tzinfo) — it's interpreted purely as a
    wall-clock reading in `tz_name`. Raises `AVAILABILITY_TIMEZONE_INVALID`
    for a local time that's ambiguous (occurs twice, e.g. the "fall back"
    hour) or nonexistent (skipped, e.g. the "spring forward" hour), since
    the API gives callers no field to disambiguate which occurrence they
    mean (spec: "must be rejected or explicitly resolved" — this
    codebase's request schemas expose no explicit-resolution field, so
    rejection is the only spec-compliant option available).
    """
    if local_dt.tzinfo is not None:
        raise ValueError("local_to_utc expects a naive datetime")

    zone = resolve_timezone(tz_name)

    aware_fold0 = local_dt.replace(tzinfo=zone, fold=0)
    aware_fold1 = local_dt.replace(tzinfo=zone, fold=1)

    if aware_fold0.utcoffset() != aware_fold1.utcoffset():
        raise AppointmentError.for_code(
            "AVAILABILITY_TIMEZONE_INVALID",
            f"{local_dt.isoformat()} is ambiguous in {tz_name} (it occurs twice due to a "
            "daylight-saving transition).",
        )

    utc_dt = aware_fold0.astimezone(datetime.UTC)

    # Round-trip check for a nonexistent local time (the "spring forward"
    # gap): converting back from UTC should reproduce the same wall-clock
    # reading. zoneinfo silently normalises a nonexistent time by shifting
    # it rather than raising, so this is the only reliable way to detect it.
    round_tripped = utc_dt.astimezone(zone).replace(tzinfo=None)
    if round_tripped != local_dt:
        raise AppointmentError.for_code(
            "AVAILABILITY_TIMEZONE_INVALID",
            f"{local_dt.isoformat()} does not exist in {tz_name} (skipped by a daylight-saving transition).",
        )

    return utc_dt


def utc_to_local(utc_dt: datetime.datetime, tz_name: str) -> datetime.datetime:
    zone = resolve_timezone(tz_name)
    if utc_dt.tzinfo is None:
        utc_dt = utc_dt.replace(tzinfo=datetime.UTC)
    return utc_dt.astimezone(zone)
