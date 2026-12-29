from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.core.database import get_db, now
from app.core.security import interviewer_user, my_profile
from app.models import AvailabilityRule, Booking, DayOff, Earning, InterviewerProfile, Report, Role, User
from app.schemas import AbsentIn, AvailabilityIn, CancelIn, FeedbackIn, LinkIn, ProfileIn, UpiIn, is_meet_link
from app.services import absent
from app.services.matching import LOCAL
from app.services.notify import booking_confirmed, interviewer_cancelled, notify, notify_admins, what
from app.services.plans import close_old_questions
from app.services.views import booking_view, user_view

router = APIRouter(prefix="/interviewer", tags=["Interviewer"])


@router.post("/profile", status_code=201)
def become_interviewer(data: ProfileIn, user: User = Depends(interviewer_user), db: Session = Depends(get_db)):
    """Work details of a new interviewer. Admin must approve before the first interview."""
    if user.profile and user.profile.status != "rejected":
        raise HTTPException(409, "You have already applied")
    roles = db.query(Role).filter(Role.id.in_(data.role_ids)).all()
    if len(roles) != len(set(data.role_ids)):
        raise HTTPException(400, "Please choose the roles again")
    profile = user.profile or InterviewerProfile(user_id=user.id)
    for name, value in data.model_dump(exclude={"role_ids"}).items():
        setattr(profile, name, value)
    profile.roles, profile.status = roles, "pending"
    db.add(profile)
    db.commit()
    db.refresh(user)
    return user_view(user)


@router.put("/meet-link")
def save_meet_link(data: LinkIn, me: InterviewerProfile = Depends(my_profile), db: Session = Depends(get_db)):
    """The usual link. Coming interviews change too, except those with their own link."""
    coming = db.query(Booking).filter(Booking.interviewer_id == me.id, Booking.status == "confirmed", Booking.end_at > now())
    for booking in coming:
        if booking.meet_link == me.meet_link or not is_meet_link(booking.meet_link):
            booking.meet_link = data.meet_link
    me.meet_link = data.meet_link
    db.commit()
    return user_view(me.user)


def availability_view(me: InterviewerProfile) -> dict:
    today = now().astimezone(LOCAL).date()
    return {
        "daily_limit": me.daily_limit,
        "rules": [{"weekday": r.weekday, "start": r.start.strftime("%H:%M"), "end": r.end.strftime("%H:%M")} for r in sorted(me.rules, key=lambda r: r.weekday)],
        "days_off": sorted(d.day for d in me.days_off if d.day >= today),
    }


@router.get("/availability")
def get_availability(me: InterviewerProfile = Depends(my_profile)):
    return availability_view(me)


@router.put("/availability")
def save_availability(data: AvailabilityIn, me: InterviewerProfile = Depends(my_profile), db: Session = Depends(get_db)):
    """Old bookings stay. New free times are used only for new bookings."""
    me.rules.clear()
    me.days_off.clear()
    db.flush()
    me.rules = [AvailabilityRule(**r.model_dump()) for r in data.rules]
    me.days_off = [DayOff(day=d) for d in sorted(set(data.days_off))]
    me.daily_limit = data.daily_limit
    db.commit()
    return availability_view(me)


@router.get("/home")
def home(me: InterviewerProfile = Depends(my_profile), db: Session = Depends(get_db)):
    close_old_questions(db)
    mine = db.query(Booking).filter(Booking.interviewer_id == me.id).order_by(Booking.start_at)
    confirmed = [booking_view(db, b, for_interviewer=True) for b in mine.filter(Booking.status == "confirmed")]
    return {
        "status": me.status, "has_free_times": bool(me.rules),
        "new": [booking_view(db, b) for b in mine.filter(Booking.status == "asked")],
        "upcoming": [b for b in confirmed if not b["feedback_needed"]],
        "feedback": [b for b in confirmed if b["feedback_needed"]],
        "checking": [booking_view(db, b) for b in mine.filter(Booking.status == "checking")],
    }


def my_booking(db: Session, booking_id: int, me: InterviewerProfile, status: str) -> Booking:
    booking = db.query(Booking).filter_by(id=booking_id).with_for_update().first()
    if booking is None or booking.interviewer_id != me.id:
        raise HTTPException(404, "Interview was not found")
    if booking.status != status:
        raise HTTPException(400, "This interview has already changed. Please refresh")
    return booking


@router.post("/bookings/{booking_id}/accept")
def accept(booking_id: int, me: InterviewerProfile = Depends(my_profile), db: Session = Depends(get_db)):
    close_old_questions(db)
    booking = my_booking(db, booking_id, me, "asked")
    booking.status, booking.meet_link = "confirmed", me.meet_link
    booking.request.status = "confirmed"
    booking_confirmed(db, booking)
    db.commit()
    return booking_view(db, booking)


@router.put("/bookings/{booking_id}/meet-link")
def save_booking_link(booking_id: int, data: LinkIn, me: InterviewerProfile = Depends(my_profile), db: Session = Depends(get_db)):
    """A link for this interview only."""
    booking = my_booking(db, booking_id, me, "confirmed")
    booking.meet_link = data.meet_link
    db.commit()
    return booking_view(db, booking, for_interviewer=True)


@router.post("/bookings/{booking_id}/reject")
def reject(booking_id: int, me: InterviewerProfile = Depends(my_profile), db: Session = Depends(get_db)):
    booking = my_booking(db, booking_id, me, "asked")
    booking.status, booking.request.status = "rejected", "requested"
    notify_admins(db, "Interviewer rejected", f"{me.user.name} rejected the {what(booking)}. Please assign again.")
    db.commit()
    return {"ok": True}


@router.post("/bookings/{booking_id}/cancel")
def cancel(booking_id: int, data: CancelIn, me: InterviewerProfile = Depends(my_profile), db: Session = Depends(get_db)):
    """A confirmed interview goes back to admin, who finds another person."""
    booking = my_booking(db, booking_id, me, "confirmed")
    if booking.start_at <= now():
        raise HTTPException(400, "This interview has started")
    booking.status, booking.cancel_note = "cancelled", f"Cancelled by interviewer: {data.reason}"
    booking.request.status = "requested"
    interviewer_cancelled(db, booking, data.reason)
    db.commit()
    return {"ok": True}


@router.post("/bookings/{booking_id}/absent")
def candidate_absent(booking_id: int, data: AbsentIn, me: InterviewerProfile = Depends(my_profile), db: Session = Depends(get_db)):
    absent.report(db, my_booking(db, booking_id, me, "confirmed"), "candidate", data.note)
    db.commit()
    return {"ok": True}


@router.post("/bookings/{booking_id}/feedback", status_code=201)
def feedback(booking_id: int, data: FeedbackIn, me: InterviewerProfile = Depends(my_profile), db: Session = Depends(get_db)):
    """The report and the payment are saved together: no feedback, no payment."""
    booking = my_booking(db, booking_id, me, "confirmed")
    if booking.start_at > now():
        raise HTTPException(400, "Give feedback after the interview")
    names = booking.request.role.category.points
    db.add(Report(
        booking_id=booking.id, points=[{"name": n, "score": s} for n, s in zip(names, data.scores)],
        total=sum(data.scores), good=data.good, improve=data.improve, message=data.message.strip(),
    ))
    db.add(Earning(booking_id=booking.id, interviewer_id=me.id, amount=booking.pay))
    booking.status, booking.request.status = "completed", "completed"
    notify(db, booking.request.candidate, "Your practice report is ready", f"{me.user.name} sent your report for the {what(booking)}.", "/report")
    db.commit()
    return {"earned": booking.pay}


@router.put("/upi")
def save_upi(data: UpiIn, me: InterviewerProfile = Depends(my_profile), db: Session = Depends(get_db)):
    """The email helps the person notice when somebody else changed it."""
    if me.upi_id != data.upi_id:
        me.upi_id = data.upi_id
        notify(db, me.user, "Your UPI ID is saved", f"We will send your money to {data.upi_id}. If you did not change this, please change your password and contact us.", "/earnings")
        db.commit()
    return {"upi_id": me.upi_id}


def earning_view(booking: Booking, amount: int, status: str, paid_at: datetime | None = None) -> dict:
    return {
        "name": booking.request.candidate.name, "role": booking.request.role.name, "date": booking.start_at,
        "amount": amount, "status": status, "paid_at": paid_at,
    }


@router.get("/earnings")
def earnings(me: InterviewerProfile = Depends(my_profile), db: Session = Depends(get_db)):
    rows = [earning_view(e.booking, e.amount, e.status, e.paid_at) for e in db.query(Earning).filter_by(interviewer_id=me.id)]
    waiting = db.query(Booking).filter(Booking.interviewer_id == me.id, Booking.status == "confirmed", Booking.start_at < now())
    rows += [earning_view(b, b.pay, "feedback_needed") for b in waiting]
    today = now().astimezone(LOCAL).date()

    def total(status: str) -> int:
        return sum(r["amount"] for r in rows if r["status"] == status)

    return {
        "next_amount": total("to_be_paid"), "received": total("paid"), "need_feedback": total("feedback_needed"),
        "next_date": today + timedelta(days=(4 - today.weekday()) % 7),  # every Friday
        "upi_id": me.upi_id, "items": sorted(rows, key=lambda r: r["date"], reverse=True),
    }