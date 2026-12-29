"""Finds which interviewers are free. Candidate slots and admin matches both use this."""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import or_
from sqlalchemy.orm import Session, selectinload

from app.core.config import settings
from app.core.database import now
from app.core.rules import GAP_MINUTES, LEVELS, SLOT_DAYS, SLOT_NOTICE_HOURS
from app.models import Booking, InterviewerProfile, InterviewRequest, RequestTime

LOCAL = ZoneInfo(settings.timezone)
BUSY = ("asked", "confirmed", "completed", "checking", "missed")


def right_interviewers(db: Session, role_id: int, level: str, language: str, not_user: int):
    """Approved people from the same field with enough experience."""
    people = (
        db.query(InterviewerProfile)
        .options(selectinload(InterviewerProfile.rules), selectinload(InterviewerProfile.days_off))
        .filter(
            InterviewerProfile.status == "approved",
            InterviewerProfile.years >= LEVELS[level]["min_years"],
            InterviewerProfile.user_id != not_user,
            InterviewerProfile.roles.any(id=role_id),
        )
    )
    return [p for p in people if language in p.languages]


def bookings_of(db: Session, ids: list[int], start: datetime, end: datetime):
    result = {i: [] for i in ids}
    rows = db.query(Booking).filter(
        Booking.interviewer_id.in_(ids), Booking.status.in_(BUSY),
        Booking.end_at > start - timedelta(days=1), Booking.start_at < end + timedelta(days=1),
    )
    for row in rows:
        result[row.interviewer_id].append(row)
    return result


def booked_that_day(taken: list[Booking], start: datetime) -> int:
    day = start.astimezone(LOCAL).date()
    return sum(b.start_at.astimezone(LOCAL).date() == day for b in taken)


def is_free(person: InterviewerProfile, taken: list[Booking], start: datetime, minutes: int) -> bool:
    end = start + timedelta(minutes=minutes)
    local_start, local_end = start.astimezone(LOCAL), end.astimezone(LOCAL)
    if any(d.day == local_start.date() for d in person.days_off):
        return False
    in_free_time = local_start.date() == local_end.date() and any(
        r.weekday == local_start.weekday() and r.start <= local_start.time() and local_end.time() <= r.end
        for r in person.rules
    )
    if not in_free_time or booked_that_day(taken, start) >= person.daily_limit:
        return False
    gap = timedelta(minutes=GAP_MINUTES)
    return all(end + gap <= b.start_at or b.end_at + gap <= start for b in taken)


def booked_times(db: Session, user_id: int) -> list[tuple[datetime, datetime]]:
    """Times when this person already has an interview, as candidate or as interviewer."""
    rows = db.query(Booking).join(Booking.request).join(Booking.interviewer).filter(
        Booking.status.in_(("asked", "confirmed")), Booking.end_at > now(),
        or_(InterviewRequest.candidate_id == user_id, InterviewerProfile.user_id == user_id),
    )
    return [(b.start_at, b.end_at) for b in rows]


def requested_times(db: Session, user_id: int) -> list[tuple[datetime, datetime]]:
    """Times the candidate chose in other requests that are still waiting."""
    rows = db.query(RequestTime, InterviewRequest.level).join(InterviewRequest).filter(
        InterviewRequest.candidate_id == user_id, InterviewRequest.status == "requested",
    )
    return [(t.start_at, t.start_at + timedelta(minutes=LEVELS[level]["minutes"])) for t, level in rows]


def touches(start: datetime, minutes: int, busy: list[tuple[datetime, datetime]]) -> bool:
    end = start + timedelta(minutes=minutes)
    return any(start < busy_end and busy_start < end for busy_start, busy_end in busy)


def free_slots(db: Session, role_id: int, level: str, language: str, user_id: int, until: datetime):
    """Start times in the coming days when at least one right interviewer is free."""
    minutes = LEVELS[level]["minutes"]
    first = now() + timedelta(hours=SLOT_NOTICE_HOURS)
    last = min(now() + timedelta(days=SLOT_DAYS), until)
    people = right_interviewers(db, role_id, level, language, user_id)
    taken = bookings_of(db, [p.id for p in people], first, last)
    mine = booked_times(db, user_id) + requested_times(db, user_id)
    slots = set()
    for person in people:
        for add in range(SLOT_DAYS + 1):
            day = first.astimezone(LOCAL).date() + timedelta(days=add)
            for rule in person.rules:
                if rule.weekday != day.weekday():
                    continue
                start = datetime.combine(day, rule.start, LOCAL)
                stop = datetime.combine(day, rule.end, LOCAL)
                while start + timedelta(minutes=minutes) <= stop:
                    if first <= start and start + timedelta(minutes=minutes) <= last and not touches(start, minutes, mine) and is_free(person, taken[person.id], start, minutes):
                        slots.add(start)
                    start += timedelta(minutes=minutes + GAP_MINUTES)
    return sorted(slots)


def matches(db: Session, request: InterviewRequest):
    """Interviewers free at one of the candidate's times. The best one comes first."""
    minutes = LEVELS[request.level]["minutes"]
    # A person who said no, or was changed by the candidate, is not offered again.
    asked = {b.interviewer_id for b in request.bookings if b.status in ("rejected", "expired", "cancelled")}
    people = [p for p in right_interviewers(db, request.role_id, request.level, request.language, request.candidate_id) if p.id not in asked]
    mine = booked_times(db, request.candidate_id)
    times = [t.start_at for t in request.times if t.start_at > now() and not touches(t.start_at, minutes, mine)]
    if not people or not times:
        return []
    taken = bookings_of(db, [p.id for p in people], times[0], times[-1])
    found = []
    for person in people:
        free = [t for t in times if is_free(person, taken[person.id], t, minutes)]
        if free:
            found.append((person, free, booked_that_day(taken[person.id], free[0])))
    # Fewest interviews that day first, then the soonest time, then more experience.
    return sorted(found, key=lambda m: (m[2], m[1][0], -m[0].years))