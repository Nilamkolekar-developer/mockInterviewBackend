"""App notifications and emails.

notify() only saves them, together with the booking change. The worker sends the
emails after that, so a slow or wrong email setting never stops a booking.
"""
import logging
import smtplib
import ssl
import threading
from datetime import datetime, timedelta
from email.message import EmailMessage
from html import escape
from zoneinfo import ZoneInfo

from sqlalchemy import update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import SessionLocal, now
from app.models import Booking, EmailJob, Notification, Reminder, Subscription, User

log = logging.getLogger("uvicorn.error")
MAX_TRIES = 5


def time_text(value: datetime) -> str:
    """Saturday 2 January, 7:00 PM (India time)"""
    d = value.astimezone(ZoneInfo(settings.timezone))
    return f"{d:%A} {d.day} {d:%B}, {d.hour % 12 or 12}:{d:%M} {'AM' if d.hour < 12 else 'PM'}"


def notify(db: Session, user: User, title: str, text: str, link: str, email: bool = True) -> None:
    """The caller must commit. link is the page the app opens."""
    db.add(Notification(user_id=user.id, title=title, text=text, link=link))
    if email:
        db.add(EmailJob(to=user.email, subject=title, body=f"Hello {user.name},\n\n{text}"))


def notify_admins(db: Session, title: str, text: str, link: str = "/assign") -> None:
    for admin in db.query(User).filter_by(is_admin=True):
        notify(db, admin, title, text, link, email=False)


def what(booking: Booking) -> str:
    return f"{booking.request.role.name} mock interview on {time_text(booking.start_at)}"


def booking_asked(db: Session, b: Booking) -> None:
    notify(db, b.interviewer.user, "New interview request",
           f"You are chosen for a {what(b)}. You earn ₹{b.pay}. Please accept before {time_text(b.answer_by)}.", "/interviewer")
    notify(db, b.request.candidate, "We found an interviewer",
           f"We are waiting for the interviewer to confirm your {what(b)}.", "/home", email=False)


def booking_confirmed(db: Session, b: Booking) -> None:
    person = b.interviewer
    notify(db, b.request.candidate, "Your mock interview is confirmed",
           f"Your {what(b)} is confirmed.\n\nInterviewer: {person.user.name}\n{person.job_title}, {person.years} years of experience\n\n"
           "Open the app to see the full profile. You can join the video call 10 minutes before.", f"/booking/{b.id}")
    notify(db, person.user, "You have an interview",
           f"You accepted a {what(b)}.\n\nCandidate: {b.request.candidate.name}\nLanguage: {b.request.language}\n\n"
           "Open the app to join the video call 10 minutes before.", "/interviewer")


def booking_cancelled(db: Session, b: Booking) -> None:
    """The candidate cancelled or asked for another person."""
    notify(db, b.interviewer.user, "Interview cancelled", f"The {what(b)} is cancelled. This time is free again.", "/interviewer")


def interviewer_cancelled(db: Session, b: Booking, reason: str) -> None:
    notify(db, b.request.candidate, "Your interviewer cannot come",
           f"The interviewer cannot take your {what(b)}. We are finding another interviewer. Your plan is safe.", "/my-interviews")
    notify_admins(db, "Interviewer cancelled", f"{b.interviewer.user.name} cancelled the {what(b)}. Reason: {reason}. Please assign again.")


def admin_cancelled(db: Session, b: Booking, reason: str, find_another: bool) -> None:
    next_step = "We are finding another interviewer." if find_another else "The interview is back in your plan."
    notify(db, b.request.candidate, "Interview cancelled", f"Your {what(b)} is cancelled. Reason: {reason}. {next_step}", "/my-interviews")
    notify(db, b.interviewer.user, "Interview cancelled", f"The {what(b)} is cancelled. Reason: {reason}. This time is free again.", "/interviewer")


# ---------- reminders and email sending ----------

def once(db: Session, key: str) -> bool:
    """True only the first time, so a reminder is never sent two times."""
    try:
        with db.begin_nested():
            db.add(Reminder(key=key))
        return True
    except IntegrityError:
        return False


def add_reminders(db: Session) -> None:
    time = now()
    day = timedelta(days=1)
    coming = db.query(Booking).filter(Booking.status == "confirmed", Booking.start_at > time, Booking.start_at <= time + day)
    for b in coming.all():
        left = b.start_at - time
        if left > timedelta(hours=23):
            kind, title = "day", "Your interview is tomorrow"
        elif left <= timedelta(minutes=15):
            kind, title = "soon", "Your interview starts in 15 minutes"
        else:
            continue
        if once(db, f"booking-{b.id}-{kind}"):
            text = f"Reminder: {what(b)}. Open the app to join the video call."
            notify(db, b.request.candidate, title, text, f"/booking/{b.id}")
            notify(db, b.interviewer.user, title, text, "/interviewer")

    plans = db.query(Subscription).filter(Subscription.end_at > time - day, Subscription.end_at <= time + 5 * day).all()
    for sub in plans:
        user, left = db.get(User, sub.user_id), sub.total - sub.used
        if sub.end_at > time:
            if left and once(db, f"plan-{sub.id}-5days"):
                notify(db, user, "Your plan ends soon", f"You have {left} interviews left. Your plan ends on {time_text(sub.end_at)}.", "/request")
        elif once(db, f"plan-{sub.id}-end"):
            notify(db, user, "Your plan has ended", "Pay for a new plan to schedule your next mock interview. Your old reports stay free to read.", "/plan")
    db.commit()


def send_email(job: EmailJob) -> None:
    mail = EmailMessage()
    mail["Subject"], mail["From"], mail["To"] = job.subject, settings.mail_from or settings.smtp_user, job.to
    footer = "Mock interview for practice. This is not a job offer."
    mail.set_content(f"{job.body}\n\n{footer}")
    mail.add_alternative(
        '<div style="background:#F6FAF9;padding:24px;font-family:Arial,sans-serif;color:#12263F">'
        '<div style="max-width:520px;margin:auto;background:#fff;border:1px solid #D5E0DE;border-radius:14px;padding:24px">'
        f'<h2 style="margin:0 0 14px;color:#0F766E">{escape(job.subject)}</h2>'
        f'<p style="font-size:16px;line-height:1.5;margin:0">{escape(job.body).replace(chr(10), "<br>")}</p>'
        f'<p style="font-size:13px;color:#55657A;margin:22px 0 0">{footer}</p></div></div>', subtype="html")
    safe = ssl.create_default_context()
    if settings.smtp_port == 465:
        server = smtplib.SMTP_SSL(settings.smtp_host, 465, timeout=20, context=safe)
    else:
        server = smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=20)
    with server:
        if settings.smtp_port != 465:
            server.starttls(context=safe)
        server.login(settings.smtp_user, settings.smtp_password)
        server.send_message(mail)


def send_waiting_emails(db: Session) -> None:
    jobs = db.query(EmailJob).filter(EmailJob.status == "waiting", EmailJob.next_try <= now()).order_by(EmailJob.id).limit(20).all()
    for job in jobs:
        # Take this email first, so two servers never send the same one.
        mine = db.execute(update(EmailJob).where(EmailJob.id == job.id, EmailJob.tries == job.tries)
                          .values(tries=EmailJob.tries + 1, next_try=now() + timedelta(minutes=5)))
        db.commit()
        if mine.rowcount == 0:
            continue
        db.refresh(job)
        if not settings.smtp_host or job.to.endswith("@example.com"):
            job.status = "skipped"
            reason = "test account" if settings.smtp_host else "add SMTP settings in .env"
            log.info("Email not sent (%s): %s -> %s", reason, job.subject, job.to)
        else:
            try:
                send_email(job)
                job.status = "sent"
                log.info("Email sent: %s -> %s", job.subject, job.to)
            except (OSError, smtplib.SMTPException, ValueError) as error:
                if job.tries >= MAX_TRIES:
                    job.status = "failed"
                log.warning("Email problem: %s: %s", type(error).__name__, error)
        if job.is_secret and job.status != "waiting":
            job.body = ""
        db.commit()


def send_emails_now() -> None:
    """For an email that a person is waiting for, like the password code."""
    try:
        with SessionLocal() as db:
            send_waiting_emails(db)
    except Exception:
        log.exception("Email problem. The worker will try again.")


def work_once() -> None:
    from app.services.razorpay import check_waiting  # here, because that file also needs this one

    with SessionLocal() as db:
        check_waiting(db)
        add_reminders(db)
        send_waiting_emails(db)


def start_worker() -> threading.Event:
    """Runs every 20 seconds while the server is on."""
    stop = threading.Event()

    def run():
        while not stop.wait(20):
            try:
                work_once()
            except Exception:
                log.exception("Notification worker had a problem. It will try again.")

    threading.Thread(target=run, daemon=True, name="notify").start()
    return stop