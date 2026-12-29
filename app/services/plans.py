from datetime import timedelta

from fastapi import HTTPException
from sqlalchemy import update
from sqlalchemy.orm import Session

from app.core.database import now
from app.models import Booking, InterviewRequest, Payment, Plan, Subscription
from app.services.notify import notify, notify_admins, what


def active_plan(db: Session, user_id: int) -> Subscription | None:
    """The plan that has not ended. One with interviews left comes first."""
    rows = db.query(Subscription).filter(Subscription.user_id == user_id, Subscription.end_at > now()).order_by(Subscription.end_at).all()
    return next((s for s in rows if s.used < s.total), rows[-1] if rows else None)


def new_payment(db: Session, user_id: int, plan: Plan, method: str, is_test: bool) -> Payment:
    current = active_plan(db, user_id)
    if current and current.used < current.total:
        raise HTTPException(400, "You still have interviews left in your plan")
    payment = Payment(user_id=user_id, plan_id=plan.id, amount=plan.price, method=method, is_test=is_test)
    db.add(payment)
    db.commit()
    return payment


def finish_payment(db: Session, payment: Payment, is_paid: bool, **details: str | int) -> None:
    """Safe to call two times: only the first call changes the payment, so one payment starts one plan."""
    first = db.execute(update(Payment).where(Payment.id == payment.id, Payment.status == "created")
                       .values(status="paid" if is_paid else "failed", paid_at=now() if is_paid else None, **details))
    if first.rowcount and is_paid:
        plan = payment.plan
        sub = Subscription(user_id=payment.user_id, plan_id=plan.id, total=plan.interviews, end_at=now() + timedelta(days=plan.days))
        db.add(sub)
        db.flush()
        db.execute(update(Payment).where(Payment.id == payment.id).values(subscription_id=sub.id))
        test = " This was a test. No real money was taken." if payment.is_test else ""
        notify(db, payment.user, "Payment received", f"We received ₹{payment.amount} for {plan.name}. Your plan has started. Transaction ID: {details.get('transaction_id', '')}.{test}", f"/payment/{payment.id}")
    db.commit()
    db.refresh(payment)


def use_one(db: Session, sub: Subscription) -> None:
    """One database step, so two fast taps can never use more than the plan has."""
    done = db.execute(update(Subscription).where(Subscription.id == sub.id, Subscription.used < Subscription.total).values(used=Subscription.used + 1))
    if done.rowcount == 0:
        raise HTTPException(402, "No interviews left. Please pay to schedule again")


def give_back(db: Session, request: InterviewRequest) -> None:
    db.execute(update(Subscription).where(Subscription.id == request.subscription_id, Subscription.used > 0).values(used=Subscription.used - 1))


def close_old_questions(db: Session) -> None:
    """If an interviewer did not answer in time, the request goes back to admin."""
    old = db.query(Booking).filter(Booking.status == "asked", Booking.answer_by < now()).all()
    for booking in old:
        booking.status = "expired"
        booking.request.status = "requested"
        notify_admins(db, "No answer in time", f"{booking.interviewer.user.name} did not answer for the {what(booking)}. Please assign again.")
    if old:
        db.commit()