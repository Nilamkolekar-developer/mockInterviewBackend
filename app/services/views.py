"""Turns database rows into the JSON the app needs."""
from datetime import timedelta

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import now
from app.core.rules import FREE_CANCEL_HOURS, JOIN_BEFORE_MINUTES, LEVELS, result_text
from app.models import Booking, InterviewerProfile, InterviewRequest, Payment, Report, Subscription, User
from app.services.absent import can_report


def user_view(user: User) -> dict:
    return {
        "id": user.id, "name": user.name, "email": user.email, "phone": user.phone, "role": "admin" if user.is_admin else user.role,
        "meet_link": user.profile.meet_link if user.profile else "",
        "interviewer_status": user.profile.status if user.profile else None,
    }


def plan_view(sub: Subscription | None) -> dict | None:
    if sub is None:
        return None
    return {"name": sub.plan.name, "total": sub.total, "left": sub.total - sub.used, "end_at": sub.end_at, "level": sub.plan.level}


def payment_view(payment: Payment) -> dict:
    sub = payment.subscription
    return {
        "id": payment.id, "receipt": f"MI-{payment.id:06d}", "plan_id": payment.plan_id, "plan": payment.plan.name,
        "amount": payment.amount, "status": payment.status, "is_test": payment.is_test,
        "date": payment.paid_at or payment.created_at, "interviews": payment.plan.interviews,
        "method": payment.method, "pay_url": payment.pay_url if payment.status == "created" else "",
        "is_own_test": payment.is_test and not payment.gateway_id,  # we decide the result, not Razorpay
        "transaction_id": payment.transaction_id, "bank_ref": payment.bank_ref, "paid_with": payment.paid_with,
        "payer": payment.user.name, "payer_email": payment.user.email,
        "plan_ends": sub.end_at if sub else None, "support": settings.support_contact,
    }


def interviewer_view(db: Session, person: InterviewerProfile) -> dict:
    """Only what a candidate can see. No email, LinkedIn or meeting link."""
    done = db.query(func.count(Booking.id)).filter(Booking.interviewer_id == person.id, Booking.status == "completed").scalar()
    return {
        "id": person.id, "name": person.user.name, "job_title": person.job_title, "years": person.years,
        "about": person.about, "languages": person.languages, "roles": [r.name for r in person.roles],
        "interviews_done": done, "verified": person.status == "approved",
    }


def request_view(request: InterviewRequest) -> dict:
    return {
        "id": request.id, "candidate": request.candidate.name, "role": request.role.name,
        "category": request.role.category.name, "level": LEVELS[request.level]["name"], "language": request.language,
        "minutes": LEVELS[request.level]["minutes"], "status": request.status,
        "times": [t.start_at for t in request.times], "created_at": request.created_at,
    }


def booking_view(db: Session, booking: Booking, for_interviewer: bool = False) -> dict:
    """The candidate gets the link only when it is time to join. The interviewer always sees it."""
    request = booking.request
    join_from = booking.start_at - timedelta(minutes=JOIN_BEFORE_MINUTES)
    can_join = booking.status == "confirmed" and join_from <= now() <= booking.end_at + timedelta(minutes=30)
    before = booking.start_at - now()
    return {
        "id": booking.id, "request_id": request.id, "status": booking.status,
        "start_at": booking.start_at, "minutes": LEVELS[request.level]["minutes"],
        "role": request.role.name, "level": LEVELS[request.level]["name"], "language": request.language,
        "candidate": request.candidate.name, "interviewer": interviewer_view(db, booking.interviewer),
        "can_join": can_join, "meet_link": booking.meet_link if can_join or for_interviewer else "",
        "can_change": booking.status == "confirmed" and not request.changed_once and before > timedelta(hours=FREE_CANCEL_HOURS),
        "can_cancel": booking.status == "confirmed" and before > timedelta(0),
        "cancel_returns": before > timedelta(hours=FREE_CANCEL_HOURS),
        "answer_by": booking.answer_by, "pay": booking.pay,
        "points": request.role.category.points,
        "support": settings.support_contact,
        "can_report": can_report(booking), "absent": booking.absent,
        "feedback_needed": booking.status == "confirmed" and booking.start_at < now(),
    }


def report_view(report: Report, last_total: int | None) -> dict:
    booking = report.booking
    return {
        "id": report.id, "role": booking.request.role.name, "date": booking.start_at,
        "interviewer": booking.interviewer.user.name, "points": report.points, "total": report.total,
        "last_total": last_total, "result": result_text(report.total),
        "good": report.good, "improve": report.improve, "message": report.message,
    }