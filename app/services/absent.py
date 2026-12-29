"""Somebody did not come to the interview.

A person only reports it. Admin decides, so nobody can cheat for money or a free interview:
candidate did not come    the interviewer is paid, the candidate loses this interview
interviewer did not come  no payment, the candidate gets the interview back
nobody                    both came, and the interviewer can send the feedback
"""
from datetime import timedelta

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.core.database import now
from app.core.rules import ABSENT_AFTER_MINUTES, ABSENT_REPORT_HOURS
from app.models import Booking, Earning
from app.services.notify import notify, notify_admins, what
from app.services.plans import give_back

BACK_DAYS = 7  # an interview that comes back can be used for at least this long


def can_report(booking: Booking) -> bool:
    first = booking.start_at + timedelta(minutes=ABSENT_AFTER_MINUTES)
    return booking.status == "confirmed" and first <= now() <= booking.end_at + timedelta(hours=ABSENT_REPORT_HOURS)


def report(db: Session, booking: Booking, who: str, note: str) -> None:
    """who is the person that did not come. The caller must commit."""
    if not can_report(booking):
        raise HTTPException(400, f"You can report this from {ABSENT_AFTER_MINUTES} minutes after the start, for {ABSENT_REPORT_HOURS} hours")
    booking.status = booking.request.status = "checking"
    booking.absent, booking.absent_note = who, note
    candidate, interviewer = booking.request.candidate, booking.interviewer.user
    other, link = (candidate, "/my-interviews") if who == "candidate" else (interviewer, "/interviewer")
    notify(db, other, "Did you miss the interview?", f"We were told that you did not come to the {what(booking)}. Our team is checking. If this is not true, please contact us.", link)
    notify_admins(db, "Somebody did not come", f"{candidate.name} with {interviewer.name}, {what(booking)}. Reported: the {who} did not come. Please check and decide.", "/interviews")


def decide(db: Session, booking: Booking, who: str) -> None:
    """The decision of admin. The caller must commit."""
    started = booking.status == "confirmed" and booking.start_at < now()
    if booking.status != "checking" and not started:
        raise HTTPException(400, "This interview cannot be changed now")
    candidate, interviewer = booking.request.candidate, booking.interviewer.user
    if who == "nobody":
        booking.status = booking.request.status = "confirmed"
        booking.absent = booking.absent_note = ""
        notify(db, interviewer, "Please send the feedback", f"We checked the {what(booking)}. You can send the feedback now.", "/interviewer")
        return
    booking.status = booking.request.status = "missed"
    booking.absent = who
    if who == "candidate":
        db.add(Earning(booking_id=booking.id, interviewer_id=booking.interviewer_id, amount=booking.pay))
        notify(db, interviewer, "You will be paid", f"The candidate did not come to the {what(booking)}. You waited, so you earn ₹{booking.pay}.", "/earnings")
        notify(db, candidate, "You missed your interview", f"You did not come to the {what(booking)}, so this interview is used.", "/my-interviews")
    else:
        give_back(db, booking.request)
        plan = booking.request.subscription
        plan.end_at = max(plan.end_at, now() + timedelta(days=BACK_DAYS))
        notify(db, candidate, "Your interview is back in your plan", f"We are sorry. The interviewer did not come to the {what(booking)}. You can request a new interview now.", "/request")
        notify(db, interviewer, "You missed an interview", f"You did not come to the {what(booking)}. There is no payment for it.", "/interviewer")