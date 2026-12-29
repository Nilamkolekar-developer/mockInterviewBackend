from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import get_db, now
from app.core.rules import FREE_CANCEL_HOURS, LANGUAGES, LEVELS
from app.core.security import candidate_user, current_user
from app.models import Booking, Category, InterviewRequest, Plan, Report, RequestTime, Role, User
from app.schemas import AbsentIn, Language, Level, RequestIn
from app.services import absent
from app.services.matching import free_slots
from app.services.notify import booking_cancelled, notify_admins
from app.services.plans import active_plan, close_old_questions, give_back, use_one
from app.services.views import booking_view, plan_view, report_view, request_view

router = APIRouter(tags=["Candidate"])


@router.get("/categories")
def categories(db: Session = Depends(get_db)):
    rows = db.query(Category).filter_by(is_active=True).order_by(Category.id)
    return [{"id": c.id, "name": c.name, "hint": c.hint, "icon": c.icon, "roles": [{"id": r.id, "name": r.name} for r in c.roles]} for c in rows]


@router.get("/options")
def options(user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Levels and languages for the request form. A level is open only if a plan is sold for it."""
    open_levels = {p.level for p in db.query(Plan).filter_by(is_active=True)}
    return {"languages": LANGUAGES, "levels": [{"code": k, "name": v["name"], "minutes": v["minutes"], "open": k in open_levels} for k, v in LEVELS.items()]}


@router.get("/home")
def home(user: User = Depends(candidate_user), db: Session = Depends(get_db)):
    close_old_questions(db)
    coming = db.query(Booking).join(InterviewRequest).filter(
        InterviewRequest.candidate_id == user.id, Booking.status == "confirmed", Booking.end_at > now(),
    ).order_by(Booking.start_at).all()
    waiting = db.query(InterviewRequest).filter(InterviewRequest.candidate_id == user.id, InterviewRequest.status.in_(("requested", "asked"))).order_by(InterviewRequest.id).all()
    return {
        "booking": booking_view(db, coming[0]) if coming else None,
        "more": [booking_view(db, b) for b in coming[1:]],
        "confirmed": len(coming),
        "waiting": [request_view(r) for r in waiting],
        "plan": plan_view(active_plan(db, user.id)),
    }


@router.get("/my-interviews")
def my_interviews(user: User = Depends(candidate_user), db: Session = Depends(get_db)):
    """Every interview of the candidate. The newest request comes first."""
    close_old_questions(db)
    items = []
    for r in db.query(InterviewRequest).filter_by(candidate_id=user.id).order_by(InterviewRequest.id.desc()):
        last = r.bookings[-1] if r.bookings else None
        is_known = r.status in ("confirmed", "completed", "checking", "missed")  # the interviewer has accepted
        is_over = r.status == "confirmed" and last.end_at < now()
        items.append(request_view(r) | {
            "status": "report_waiting" if is_over else r.status,
            "booking_id": last.id if is_known else None,
            "start_at": last.start_at if is_known else None,
            "interviewer": last.interviewer.user.name if is_known else "",
            "years": last.interviewer.years if is_known else 0,
            "absent": last.absent if is_known else "",
        })
    return items


@router.get("/plans")
def plans(user: User = Depends(candidate_user), db: Session = Depends(get_db)):
    rows = db.query(Plan).order_by(Plan.price)
    return {
        "current": plan_view(active_plan(db, user.id)), "payment_mode": settings.payment_mode,
        "plans": [{"id": p.id, "name": p.name, "note": p.note, "price": p.price, "unit": p.unit, "points": p.points, "is_active": p.is_active} for p in rows],
    }


@router.get("/slots")
def slots(role_id: int, level: Level, language: Language, user: User = Depends(candidate_user), db: Session = Depends(get_db)):
    sub = active_plan(db, user.id)
    until = sub.end_at if sub else now() + timedelta(days=30)
    return free_slots(db, role_id, level, language, user.id, until)


@router.post("/requests", status_code=201)
def new_request(data: RequestIn, user: User = Depends(candidate_user), db: Session = Depends(get_db)):
    if db.get(Role, data.role_id) is None:
        raise HTTPException(404, "This role was not found")
    sub = active_plan(db, user.id)
    if sub is None or sub.used >= sub.total:
        raise HTTPException(402, "Please pay for a plan to schedule an interview")
    if data.level != sub.plan.level:
        raise HTTPException(400, f"Your plan is for {LEVELS[sub.plan.level]['name']} interviews")
    times = sorted(set(data.times))
    free = set(free_slots(db, data.role_id, data.level, data.language, user.id, sub.end_at))
    if not set(times) <= free:
        raise HTTPException(409, "One of these times is not free, or you already have an interview then. Please choose again")
    use_one(db, sub)
    request = InterviewRequest(
        candidate_id=user.id, role_id=data.role_id, subscription_id=sub.id, level=data.level,
        language=data.language, times=[RequestTime(start_at=t) for t in times],
    )
    db.add(request)
    notify_admins(db, "New interview request", f"{user.name} needs a {db.get(Role, data.role_id).name} interview.")
    db.commit()
    return request_view(request)


def my_request(db: Session, request_id: int, user: User) -> InterviewRequest:
    request = db.query(InterviewRequest).filter_by(id=request_id).with_for_update().first()
    if request is None or request.candidate_id != user.id:
        raise HTTPException(404, "Request was not found")
    return request


@router.post("/requests/{request_id}/cancel")
def cancel(request_id: int, user: User = Depends(candidate_user), db: Session = Depends(get_db)):
    request = my_request(db, request_id, user)
    if request.status not in ("requested", "asked", "confirmed"):
        raise HTTPException(400, "This interview cannot be cancelled")
    returned = True
    for booking in request.bookings:
        if booking.status in ("asked", "confirmed"):
            if booking.status == "confirmed":
                if booking.start_at <= now():
                    raise HTTPException(400, "This interview has started")
                returned = booking.start_at - now() > timedelta(hours=FREE_CANCEL_HOURS)
            booking.status, booking.cancel_note = "cancelled", "Cancelled by candidate"
            booking_cancelled(db, booking)
    request.status = "cancelled"
    if returned:
        give_back(db, request)
    db.commit()
    return {"returned": returned}


@router.post("/requests/{request_id}/change-interviewer")
def change_interviewer(request_id: int, user: User = Depends(candidate_user), db: Session = Depends(get_db)):
    request = my_request(db, request_id, user)
    booking = next((b for b in request.bookings if b.status == "confirmed"), None)
    if booking is None or not booking_view(db, booking)["can_change"]:
        raise HTTPException(400, "You cannot change the interviewer now")
    booking.status, booking.cancel_note = "cancelled", "Candidate asked for another interviewer"
    booking_cancelled(db, booking)
    notify_admins(db, "Change of interviewer", f"{user.name} asked for another interviewer. Please assign again.")
    request.status = "requested"
    request.changed_once = True
    db.commit()
    return request_view(request)


@router.get("/bookings/{booking_id}")
def one_booking(booking_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    booking = db.get(Booking, booking_id)
    # The candidate sees the interviewer only after that person has accepted.
    is_candidate = booking and booking.request.candidate_id == user.id and booking.status in ("confirmed", "completed", "checking", "missed")
    is_interviewer = booking and booking.interviewer.user_id == user.id
    if not (is_candidate or is_interviewer):
        raise HTTPException(404, "Interview was not found")
    return booking_view(db, booking)


@router.post("/bookings/{booking_id}/joined")
def joined(booking_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Candidate or interviewer pressed Join. Saves the first time, and gives the link when it is time."""
    booking = db.query(Booking).filter_by(id=booking_id).with_for_update().first()
    is_candidate = booking and booking.request.candidate_id == user.id
    is_interviewer = booking and booking.interviewer.user_id == user.id
    if not (is_candidate or is_interviewer) or booking.status != "confirmed":
        raise HTTPException(404, "Interview was not found")
    view = booking_view(db, booking)
    if view["can_join"]:
        if is_candidate:
            booking.candidate_joined_at = booking.candidate_joined_at or now()
        else:
            booking.interviewer_joined_at = booking.interviewer_joined_at or now()
        db.commit()
    return view


@router.post("/bookings/{booking_id}/absent")
def interviewer_absent(booking_id: int, data: AbsentIn, user: User = Depends(candidate_user), db: Session = Depends(get_db)):
    booking = db.query(Booking).filter_by(id=booking_id).with_for_update().first()
    if booking is None or booking.request.candidate_id != user.id:
        raise HTTPException(404, "Interview was not found")
    absent.report(db, booking, "interviewer", data.note)
    db.commit()
    return booking_view(db, booking)


@router.get("/reports")
def reports(user: User = Depends(candidate_user), db: Session = Depends(get_db)):
    """New reports first. Free to read even after the plan ends."""
    rows = db.query(Report).join(Booking).join(InterviewRequest).filter(InterviewRequest.candidate_id == user.id).order_by(Booking.start_at).all()
    result, last = [], {}
    for report in rows:
        role = report.booking.request.role_id
        result.append(report_view(report, last.get(role)))
        last[role] = report.total
    return result[::-1]