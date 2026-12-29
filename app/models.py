from datetime import date, datetime, time

from sqlalchemy import (
    DDL, JSON, CheckConstraint, Column, ForeignKey, String, Table, Text, UniqueConstraint, event, false,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base, UtcTime, now


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(80))
    email: Mapped[str] = mapped_column(String(200), unique=True)
    password_hash: Mapped[str] = mapped_column(String(100))
    role: Mapped[str] = mapped_column(String(20), default="candidate", server_default="candidate")  # candidate, interviewer
    phone: Mapped[str] = mapped_column(String(20), default="", server_default="")  # only admin sees it
    is_admin: Mapped[bool] = mapped_column(default=False)
    wrong_logins: Mapped[int] = mapped_column(default=0, server_default="0")
    locked_until: Mapped[datetime | None] = mapped_column(UtcTime)
    token_version: Mapped[int] = mapped_column(default=0, server_default="0")  # goes up when the password changes
    created_at: Mapped[datetime] = mapped_column(UtcTime, default=now)
    profile: Mapped["InterviewerProfile | None"] = relationship(back_populates="user")


class PasswordReset(Base):
    """The last code sent for "Forgot password?". Only a hash of the code is saved."""

    __tablename__ = "password_resets"
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), primary_key=True)
    code_hash: Mapped[str] = mapped_column(String(64))
    tries: Mapped[int] = mapped_column(default=0)
    sent_at: Mapped[datetime] = mapped_column(UtcTime, default=now)


class Category(Base):
    __tablename__ = "categories"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(60), unique=True)
    hint: Mapped[str] = mapped_column(String(80), default="")
    icon: Mapped[str] = mapped_column(String(20), default="job")
    points: Mapped[list] = mapped_column(JSON)  # the 5 things the interviewer scores
    is_active: Mapped[bool] = mapped_column(default=True)
    roles: Mapped[list["Role"]] = relationship(back_populates="category", order_by="Role.id")


class Role(Base):
    __tablename__ = "roles"
    id: Mapped[int] = mapped_column(primary_key=True)
    category_id: Mapped[int] = mapped_column(ForeignKey("categories.id"))
    name: Mapped[str] = mapped_column(String(60))
    category: Mapped[Category] = relationship(back_populates="roles")


interviewer_roles = Table(
    "interviewer_roles", Base.metadata,
    Column("interviewer_id", ForeignKey("interviewer_profiles.id"), primary_key=True),
    Column("role_id", ForeignKey("roles.id"), primary_key=True),
)


class InterviewerProfile(Base):
    __tablename__ = "interviewer_profiles"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), unique=True)
    job_title: Mapped[str] = mapped_column(String(80))
    years: Mapped[int]
    about: Mapped[str] = mapped_column(Text, default="")
    languages: Mapped[list] = mapped_column(JSON)
    linkedin: Mapped[str] = mapped_column(String(300))
    meet_link: Mapped[str] = mapped_column(String(300))
    status: Mapped[str] = mapped_column(String(20), default="pending")  # pending, approved, rejected
    daily_limit: Mapped[int] = mapped_column(default=2)
    upi_id: Mapped[str] = mapped_column(String(100), default="", server_default="")  # only admin and this person see it
    user: Mapped[User] = relationship(back_populates="profile")
    roles: Mapped[list[Role]] = relationship(secondary=interviewer_roles)
    rules: Mapped[list["AvailabilityRule"]] = relationship(cascade="all, delete-orphan")
    days_off: Mapped[list["DayOff"]] = relationship(cascade="all, delete-orphan")


class AvailabilityRule(Base):
    """Free time that repeats every week. weekday 0 is Monday. Times are India time."""

    __tablename__ = "availability_rules"
    __table_args__ = (UniqueConstraint("interviewer_id", "weekday"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    interviewer_id: Mapped[int] = mapped_column(ForeignKey("interviewer_profiles.id"))
    weekday: Mapped[int]
    start: Mapped[time]
    end: Mapped[time]


class DayOff(Base):
    __tablename__ = "days_off"
    __table_args__ = (UniqueConstraint("interviewer_id", "day"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    interviewer_id: Mapped[int] = mapped_column(ForeignKey("interviewer_profiles.id"))
    day: Mapped[date]


class Plan(Base):
    __tablename__ = "plans"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(30), unique=True)
    name: Mapped[str] = mapped_column(String(60))
    note: Mapped[str] = mapped_column(String(80))
    price: Mapped[int]  # rupees
    unit: Mapped[str] = mapped_column(String(40))
    interviews: Mapped[int]
    days: Mapped[int]
    level: Mapped[str] = mapped_column(String(20))  # the price is correct only for this level
    points: Mapped[list] = mapped_column(JSON)
    is_active: Mapped[bool] = mapped_column(default=True)


class Subscription(Base):
    __tablename__ = "subscriptions"
    __table_args__ = (CheckConstraint("used >= 0 AND used <= total", name="used_in_limit"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    plan_id: Mapped[int] = mapped_column(ForeignKey("plans.id"))
    start_at: Mapped[datetime] = mapped_column(UtcTime, default=now)
    end_at: Mapped[datetime] = mapped_column(UtcTime)
    total: Mapped[int]
    used: Mapped[int] = mapped_column(default=0)
    plan: Mapped[Plan] = relationship()


class Payment(Base):
    """One try to pay. status: created, paid or failed. The price is saved, because it can change later."""

    __tablename__ = "payments"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    plan_id: Mapped[int] = mapped_column(ForeignKey("plans.id"))
    amount: Mapped[int]  # rupees
    status: Mapped[str] = mapped_column(String(20), default="created", index=True)
    is_test: Mapped[bool] = mapped_column(default=False)
    method: Mapped[str] = mapped_column(String(20), default="", server_default="")  # what the candidate chose
    gateway_id: Mapped[str] = mapped_column(String(60), default="", server_default="")  # Razorpay payment link, empty for our own test
    pay_url: Mapped[str] = mapped_column(String(300), default="", server_default="")
    transaction_id: Mapped[str] = mapped_column(String(60), default="", server_default="")  # from Razorpay: pay_...
    bank_ref: Mapped[str] = mapped_column(String(60), default="", server_default="")  # RRN of the bank or UPI
    fee: Mapped[int] = mapped_column(default=0, server_default="0")  # paise that Razorpay keeps, with GST
    paid_with: Mapped[str] = mapped_column(String(80), default="", server_default="")  # UPI, Visa card ending 1111
    subscription_id: Mapped[int | None] = mapped_column(ForeignKey("subscriptions.id"))  # the plan it started
    created_at: Mapped[datetime] = mapped_column(UtcTime, default=now)
    paid_at: Mapped[datetime | None] = mapped_column(UtcTime)
    user: Mapped[User] = relationship()
    plan: Mapped[Plan] = relationship()
    subscription: Mapped[Subscription | None] = relationship()


class InterviewRequest(Base):
    __tablename__ = "interview_requests"
    id: Mapped[int] = mapped_column(primary_key=True)
    candidate_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    role_id: Mapped[int] = mapped_column(ForeignKey("roles.id"))
    subscription_id: Mapped[int] = mapped_column(ForeignKey("subscriptions.id"))
    level: Mapped[str] = mapped_column(String(20))
    language: Mapped[str] = mapped_column(String(20))
    # requested, asked, confirmed, completed, cancelled, checking, missed
    status: Mapped[str] = mapped_column(String(20), default="requested", index=True)
    changed_once: Mapped[bool] = mapped_column(default=False)
    created_at: Mapped[datetime] = mapped_column(UtcTime, default=now)
    candidate: Mapped[User] = relationship()
    role: Mapped[Role] = relationship()
    subscription: Mapped[Subscription] = relationship()
    times: Mapped[list["RequestTime"]] = relationship(order_by="RequestTime.start_at")
    bookings: Mapped[list["Booking"]] = relationship(back_populates="request", order_by="Booking.id")


class RequestTime(Base):
    __tablename__ = "request_times"
    id: Mapped[int] = mapped_column(primary_key=True)
    request_id: Mapped[int] = mapped_column(ForeignKey("interview_requests.id"))
    start_at: Mapped[datetime] = mapped_column(UtcTime)


class Booking(Base):
    __tablename__ = "bookings"
    id: Mapped[int] = mapped_column(primary_key=True)
    request_id: Mapped[int] = mapped_column(ForeignKey("interview_requests.id"), index=True)
    interviewer_id: Mapped[int] = mapped_column(ForeignKey("interviewer_profiles.id"), index=True)
    start_at: Mapped[datetime] = mapped_column(UtcTime)
    end_at: Mapped[datetime] = mapped_column(UtcTime)
    # asked, confirmed, completed, rejected, expired, cancelled, checking (somebody did not come), missed
    status: Mapped[str] = mapped_column(String(20), default="asked", index=True)
    answer_by: Mapped[datetime] = mapped_column(UtcTime)
    meet_link: Mapped[str] = mapped_column(String(300), default="")
    pay: Mapped[int]
    candidate_joined_at: Mapped[datetime | None] = mapped_column(UtcTime)  # first press on Join: proof for admin
    interviewer_joined_at: Mapped[datetime | None] = mapped_column(UtcTime)
    absent: Mapped[str] = mapped_column(String(20), default="", server_default="")  # who did not come: candidate, interviewer
    absent_note: Mapped[str] = mapped_column(String(400), default="", server_default="")
    cancel_note: Mapped[str] = mapped_column(String(400), default="", server_default="")  # who cancelled and why
    request: Mapped[InterviewRequest] = relationship(back_populates="bookings")
    interviewer: Mapped[InterviewerProfile] = relationship()
    report: Mapped["Report | None"] = relationship(back_populates="booking")


# Postgres itself refuses two bookings of one interviewer at the same time.
event.listen(Booking.__table__, "before_create", DDL("CREATE EXTENSION IF NOT EXISTS btree_gist").execute_if(dialect="postgresql"))
event.listen(Booking.__table__, "after_create", DDL(
    "ALTER TABLE bookings ADD CONSTRAINT no_double_booking EXCLUDE USING gist "
    "(interviewer_id WITH =, tstzrange(start_at, end_at) WITH &&) "
    "WHERE (status IN ('asked', 'confirmed'))"
).execute_if(dialect="postgresql"))


class Report(Base):
    __tablename__ = "reports"
    id: Mapped[int] = mapped_column(primary_key=True)
    booking_id: Mapped[int] = mapped_column(ForeignKey("bookings.id"), unique=True)
    points: Mapped[list] = mapped_column(JSON)  # [{"name": "...", "score": 4}]
    total: Mapped[int]
    good: Mapped[list] = mapped_column(JSON)
    improve: Mapped[list] = mapped_column(JSON)
    message: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(UtcTime, default=now)
    booking: Mapped[Booking] = relationship(back_populates="report")


class Earning(Base):
    __tablename__ = "earnings"
    id: Mapped[int] = mapped_column(primary_key=True)
    booking_id: Mapped[int] = mapped_column(ForeignKey("bookings.id"), unique=True)
    interviewer_id: Mapped[int] = mapped_column(ForeignKey("interviewer_profiles.id"), index=True)
    amount: Mapped[int]
    status: Mapped[str] = mapped_column(String(20), default="to_be_paid")  # to_be_paid, paid
    paid_at: Mapped[datetime | None] = mapped_column(UtcTime)
    booking: Mapped[Booking] = relationship()


class Notification(Base):
    """Shown under the bell in the app."""

    __tablename__ = "notifications"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    title: Mapped[str] = mapped_column(String(100))
    text: Mapped[str] = mapped_column(Text)
    link: Mapped[str] = mapped_column(String(100))
    is_read: Mapped[bool] = mapped_column(default=False)
    created_at: Mapped[datetime] = mapped_column(UtcTime, default=now)


class EmailJob(Base):
    """An email waiting to be sent. status: waiting, sent, skipped or failed."""

    __tablename__ = "email_jobs"
    id: Mapped[int] = mapped_column(primary_key=True)
    to: Mapped[str] = mapped_column(String(200))
    subject: Mapped[str] = mapped_column(String(100))
    body: Mapped[str] = mapped_column(Text)
    is_secret: Mapped[bool] = mapped_column(default=False, server_default=false())  # has a code: the text is deleted after sending
    status: Mapped[str] = mapped_column(String(20), default="waiting", index=True)
    tries: Mapped[int] = mapped_column(default=0)
    next_try: Mapped[datetime] = mapped_column(UtcTime, default=now)


class Reminder(Base):
    """Remembers which reminders are already sent."""

    __tablename__ = "reminders"
    key: Mapped[str] = mapped_column(String(60), primary_key=True)