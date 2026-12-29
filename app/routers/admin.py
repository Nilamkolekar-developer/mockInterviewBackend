from collections import Counter
from datetime import datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.database import get_db, now
from app.core.rules import ANSWER_HOURS, LEVELS
from app.core.security import admin_user
from app.models import Booking, Earning, InterviewerProfile, InterviewRequest, Payment, Report, Subscription, User
from app.schemas import AbsentDecisionIn, AdminCancelIn, AssignIn, PayoutIn
from app.services import absent
from app.services.matching import LOCAL, matches
from app.services.notify import admin_cancelled, booking_asked, notify
from app.services.plans import close_old_questions, give_back
from app.services.views import interviewer_view, payment_view, report_view, request_view

router = APIRouter(prefix="/admin", tags=["Admin"], dependencies=[Depends(admin_user)])


@router.get("/requests")
def waiting_requests(db: Session = Depends(get_db)):
    close_old_questions(db)
    return [request_view(r) for r in db.query(InterviewRequest).filter_by(status="requested").order_by(InterviewRequest.id)]


def waiting_request(db: Session, request_id: int) -> InterviewRequest:
    request = db.query(InterviewRequest).filter_by(id=request_id).with_for_update().first()
    if request is None or request.status != "requested":
        raise HTTPException(404, "This request is not waiting now")
    return request


@router.get("/requests/{request_id}/matches")
def free_people(request_id: int, db: Session = Depends(get_db)):
    request = waiting_request(db, request_id)
    return [{"interviewer": interviewer_view(db, p), "times": t, "booked": n, "daily_limit": p.daily_limit} for p, t, n in matches(db, request)]


@router.post("/requests/{request_id}/assign")
def assign(request_id: int, data: AssignIn, db: Session = Depends(get_db)):
    request = waiting_request(db, request_id)
    # Lock both people, so two admins cannot book the same time together.
    db.query(User).filter_by(id=request.candidate_id).with_for_update().first()
    db.query(InterviewerProfile).filter_by(id=data.interviewer_id).with_for_update().first()
    if not any(p.id == data.interviewer_id and data.start_at in t for p, t, _ in matches(db, request)):
        raise HTTPException(409, "This interviewer is not free now. Please choose again")
    level = LEVELS[request.level]
    booking = Booking(
        request=request, interviewer=db.get(InterviewerProfile, data.interviewer_id), start_at=data.start_at,
        end_at=data.start_at + timedelta(minutes=level["minutes"]), pay=level["pay"],
        answer_by=min(now() + timedelta(hours=ANSWER_HOURS), data.start_at),
    )
    db.add(booking)
    request.status = "asked"
    try:
        booking_asked(db, booking)
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "This time was just booked. Please choose again")
    return {"ok": True}


@router.post("/requests/{request_id}/close")
def close(request_id: int, db: Session = Depends(get_db)):
    """No interviewer found: the candidate gets the interview back."""
    request = waiting_request(db, request_id)
    request.status = "cancelled"
    give_back(db, request)
    notify(db, request.candidate, "No interviewer is free", f"We could not find a free interviewer for your {request.role.name} interview. It is back in your plan. Please choose other times.", "/home")
    db.commit()
    return {"ok": True}


def contact(user: User) -> str:
    return f"{user.email}, {user.phone or 'no phone number'}"


def month_start(month: str) -> datetime:
    year, number = map(int, month.split("-"))
    return datetime(year, number, 1, tzinfo=LOCAL)


Month = Annotated[str | None, Query(pattern=r"^20\d\d-(0[1-9]|1[0-2])$")]


def month_of(value: datetime) -> str:
    return value.astimezone(LOCAL).strftime("%Y-%m")


@router.get("/interviews")
def interviews_of_month(month: Month = None, db: Session = Depends(get_db)):
    """Who is assigned to whom in one month, and how many are in each month (India time)."""
    close_old_questions(db)
    this_month = month_of(now())
    month = month or this_month
    start = month_start(month)
    end = (start + timedelta(days=32)).replace(day=1)

    counts = Counter({this_month: 0})
    for (start_at,) in db.query(Booking.start_at).filter(Booking.start_at > now() - timedelta(days=365)):
        counts[month_of(start_at)] += 1

    items = []
    for b in db.query(Booking).filter(Booking.start_at >= start, Booking.start_at < end).order_by(Booking.start_at, Booking.id):
        no_feedback = b.status == "confirmed" and b.end_at < now()
        absent_text = f"Reported: the {b.absent} did not come. {b.absent_note}" if b.absent else ""
        items.append({
            "id": b.id, "candidate": b.request.candidate.name, "interviewer": b.interviewer.user.name,
            "role": b.request.role.name, "level": LEVELS[b.request.level]["name"],
            "start_at": b.start_at, "status": "feedback_needed" if no_feedback else b.status,
            "candidate_contact": contact(b.request.candidate), "interviewer_contact": contact(b.interviewer.user),
            "note": b.cancel_note or absent_text, "absent": b.absent,
            "candidate_joined_at": b.candidate_joined_at, "interviewer_joined_at": b.interviewer_joined_at, "can_decide": b.status == "checking" or no_feedback, "can_cancel": b.status in ("asked", "confirmed") and b.start_at > now(),
        })
    return {"month": month, "months": [{"month": m, "total": counts[m]} for m in sorted(counts, reverse=True)], "items": items}


@router.post("/interviews/{booking_id}/cancel")
def cancel_interview(booking_id: int, data: AdminCancelIn, db: Session = Depends(get_db)):
    """find_another: back to the Assign page. Otherwise it ends and goes back to the candidate's plan."""
    booking = db.query(Booking).filter_by(id=booking_id).with_for_update().first()
    if booking is None or booking.status not in ("asked", "confirmed") or booking.start_at <= now():
        raise HTTPException(400, "This interview cannot be cancelled now")
    request = booking.request
    booking.status, booking.cancel_note = "cancelled", f"Cancelled by admin: {data.reason}"
    request.status = "requested" if data.find_another else "cancelled"
    if not data.find_another:
        give_back(db, request)
    admin_cancelled(db, booking, data.reason, data.find_another)
    db.commit()
    return {"ok": True}


@router.post("/interviews/{booking_id}/absent")
def decide_absent(booking_id: int, data: AbsentDecisionIn, db: Session = Depends(get_db)):
    booking = db.query(Booking).filter_by(id=booking_id).with_for_update().first()
    if booking is None:
        raise HTTPException(404, "Interview was not found")
    absent.decide(db, booking, data.who)
    db.commit()
    return {"ok": True}


@router.get("/interviewers")
def interviewers(status: str = "pending", db: Session = Depends(get_db)):
    rows = db.query(InterviewerProfile).filter_by(status=status).order_by(InterviewerProfile.id)
    return [interviewer_view(db, p) | {"email": contact(p.user), "linkedin": p.linkedin} for p in rows]


@router.post("/interviewers/{interviewer_id}/{answer}")
def approve(interviewer_id: int, answer: str, db: Session = Depends(get_db)):
    profile = db.get(InterviewerProfile, interviewer_id)
    if profile is None or answer not in ("approve", "reject"):
        raise HTTPException(404, "Interviewer was not found")
    profile.status = "approved" if answer == "approve" else "rejected"
    if answer == "approve":
        notify(db, profile.user, "You are approved", "You can now take mock interviews. Please keep your free times correct in the app.", "/interviewer")
    else:
        notify(db, profile.user, "Your profile is not approved", "Please check your work details and send them again.", "/become-interviewer")
    db.commit()
    return {"ok": True}


def money_view(db: Session) -> dict:
    """All months together, in rupees: what came, what went, and what is really ours."""
    paid = db.query(Payment).filter(Payment.status == "paid").all()
    received = sum(p.amount for p in paid)
    fees = -(-sum(p.fee for p in paid) // 100)  # paise to rupees, rounded up
    earned = db.query(Earning).all()
    paid_out = sum(e.amount for e in earned if e.status == "paid")
    to_pay = sum(e.amount for e in earned if e.status == "to_be_paid")
    # Interviews that candidates have paid for, but are not done yet. We must pay for them later.
    keep = sum((s.total - s.used) * LEVELS[s.plan.level]["pay"] for s in db.query(Subscription).filter(Subscription.end_at > now()))
    keep += sum(LEVELS[r.level]["pay"] for r in db.query(InterviewRequest).filter(InterviewRequest.status.in_(("requested", "asked", "confirmed", "checking"))))
    with_you = received - fees - paid_out
    return {
        "received": received, "fees": fees, "paid_out": paid_out, "with_you": with_you,
        "to_pay": to_pay, "keep": keep, "profit": with_you - to_pay - keep, "has_test": any(p.is_test for p in paid),
    }


@router.get("/payments")
def payments_of_month(month: Month = None, db: Session = Depends(get_db)):
    """Money from candidates in one month, and everything we must still pay to interviewers."""
    this_month = month_of(now())
    month = month or this_month
    counts, items, received = Counter({this_month: 0}), [], 0
    for p in db.query(Payment).filter(Payment.status != "created").order_by(Payment.id.desc()):
        when = month_of(p.paid_at or p.created_at)
        counts[when] += 1
        if when == month:
            items.append(payment_view(p) | {"candidate": p.user.name, "contact": contact(p.user)})
            received += p.amount if p.status == "paid" else 0

    paid_out, owed = 0, {}
    for e in db.query(Earning).order_by(Earning.id):
        if e.status == "to_be_paid":
            person = e.booking.interviewer
            row = owed.setdefault(person.id, {"interviewer_id": person.id, "name": person.user.name, "contact": contact(person.user), "upi_id": person.upi_id, "amount": 0, "interviews": 0})
            row["amount"] += e.amount
            row["interviews"] += 1
        elif e.paid_at and month_of(e.paid_at) == month:
            paid_out += e.amount
    return {
        "month": month, "months": [{"month": m, "total": counts[m]} for m in sorted(counts, reverse=True)],
        "received": received, "paid_out": paid_out, "to_pay": sum(r["amount"] for r in owed.values()),
        "items": items, "owed": list(owed.values()), "money": money_view(db),
    }


@router.post("/payouts/{interviewer_id}")
def mark_paid(interviewer_id: int, data: PayoutIn, db: Session = Depends(get_db)):
    """Admin sends the money outside the app, then marks it here. It never sends money."""
    person = db.query(InterviewerProfile).filter_by(id=interviewer_id).with_for_update().first()
    if person is None:
        raise HTTPException(404, "Interviewer was not found")
    rows = db.query(Earning).filter_by(interviewer_id=interviewer_id, status="to_be_paid").all()
    total = sum(r.amount for r in rows)
    if total != data.amount:  # new feedback came, or it is already marked
        raise HTTPException(409, "The amount has changed. Please check it again")
    for row in rows:
        row.status, row.paid_at = "paid", now()
    count = f"{len(rows)} interview{'' if len(rows) == 1 else 's'}"
    notify(db, person.user, "You are paid", f"We sent you ₹{total} for {count}. Please check your bank account or UPI.", "/earnings")
    db.commit()
    return {"ok": True}


@router.get("/reports")
def reports_of_month(month: Month = None, db: Session = Depends(get_db)):
    """The report card of every candidate, for interviews in one month. New ones come first."""
    this_month = month_of(now())
    month = month or this_month
    counts, items, last = Counter({this_month: 0}), [], {}
    for report in db.query(Report).join(Booking).order_by(Booking.start_at, Booking.id):
        request = report.booking.request
        when, same = month_of(report.booking.start_at), (request.candidate_id, request.role_id)
        counts[when] += 1
        if when == month:
            items.append(report_view(report, last.get(same)) | {"candidate": request.candidate.name, "contact": contact(request.candidate)})
        last[same] = report.total
    return {"month": month, "months": [{"month": m, "total": counts[m]} for m in sorted(counts, reverse=True)], "items": items[::-1]}