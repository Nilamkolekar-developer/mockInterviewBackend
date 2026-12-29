"""Fills the database.

python seed.py                      categories, roles and plans
python seed.py --demo               also test accounts (never for the live app)
python seed.py --report             two sample reports for the test candidate Riya
python seed.py --feedback-now       test: Riya's next interview is just finished, so feedback opens
python seed.py --join-now           test: Riya's next interview starts in 5 minutes, so Join opens
python seed.py --absent-test        test: creates an interview that started 15 minutes ago, to test "did not come"
python seed.py --admin a@b.com      makes an existing account admin
"""
import sys
from datetime import time, timedelta

import main  # noqa: F401  (creates the tables)
from app.core.config import settings
from app.core.database import SessionLocal, now
from app.core.rules import DEFAULT_POINTS
from app.core.security import hash_password
from app.models import AvailabilityRule, Booking, Category, InterviewerProfile, InterviewRequest, Plan, Report, Role, Subscription, User

IT = ["Technical knowledge", "Problem solving", "Communication", "Confidence", "Explaining your project"]
TEACH = ["Subject knowledge", "Explaining to students", "Communication", "Confidence", "Class handling"]
CARE = ["Subject knowledge", "Patient care", "Communication", "Confidence", "Handling an emergency"]
SERVICE = ["Grooming and manners", "Handling customers", "Communication", "Confidence", "Reason for this job"]

CATEGORIES = [
    ("IT and software", "Developer, tester", "code", IT, ["Flutter developer", "Android developer", "Java developer", "Python developer", "React developer", "Software tester", "Data analyst"]),
    ("Engineering", "Mechanical, auto", "gear", DEFAULT_POINTS, ["Mechanical engineer", "Electrical engineer", "Automotive engineer", "Civil engineer"]),
    ("Banking", "Bank PO, accounts", "bank", DEFAULT_POINTS, ["Bank PO", "Bank clerk", "Accountant", "Loan officer"]),
    ("Government", "UPSC, MPSC, SSB", "flag", DEFAULT_POINTS, ["UPSC", "MPSC", "SSB", "Railway"]),
    ("Medical", "Nurse, pharmacist", "medical", CARE, ["Nurse", "Pharmacist", "Lab technician"]),
    ("Teaching", "School, college", "book", TEACH, ["School teacher", "College professor"]),
    ("Sales and HR", "Sales, HR, support", "chat", DEFAULT_POINTS, ["Sales executive", "HR executive", "Customer support"]),
    ("Hotel, airline", "Cabin crew, staff", "plane", SERVICE, ["Cabin crew", "Ground staff", "Hotel staff"]),
    ("College and visa", "MBA, student visa", "cap", DEFAULT_POINTS, ["MBA admission", "Student visa"]),
    ("First job", "HR round, intro", "job", DEFAULT_POINTS, ["HR round", "Self introduction"]),
]
PLANS = [
    dict(code="group", name="Group interview", note="Try it first", price=50, unit="for one session", interviews=1, days=30, level="fresher", is_active=False,
         points=["6 people in one 60-minute call", "About 10 minutes for you", "Short feedback from the interviewer"]),
    dict(code="one_to_one", name="One-to-one plan", note="Best for a real practice", price=349, unit="for 30 days", interviews=2, days=30, level="fresher", is_active=True,
         points=["2 private interviews, 30 minutes each", "An interviewer from your own field", "Full practice report after each one"]),
]
DEMO_PASSWORD = "Demo@1234"


def seed_lists(db):
    if db.query(Category).count() == 0:
        for name, hint, icon, points, roles in CATEGORIES:
            db.add(Category(name=name, hint=hint, icon=icon, points=points, roles=[Role(name=r) for r in roles]))
    if db.query(Plan).count() == 0:
        db.add_all(Plan(**p) for p in PLANS)
    db.commit()


def seed_demo(db):
    if settings.env == "prod":
        sys.exit("Demo accounts are not allowed when ENV=prod")
    if db.query(User).filter_by(email="admin@example.com").first():
        return
    password = hash_password(DEMO_PASSWORD)
    roles = {r.name: r for r in db.query(Role)}
    db.add(User(name="Admin", email="admin@example.com", password_hash=password, is_admin=True))
    db.add(User(name="Riya Patil", email="riya@example.com", password_hash=password, phone="+910000000000"))
    people = [
        ("Amit Deshmukh", "amit", "Senior Flutter developer", 6, "I build shopping and banking apps. I help freshers explain their projects and stay calm in the first technical round.", ["English", "Hindi", "Marathi"], ["Flutter developer", "Android developer", "HR round"], "approved"),
        ("Sneha Kulkarni", "sneha", "Mobile app developer", 4, "I like simple questions and clear answers.", ["English", "Marathi"], ["Flutter developer", "React developer"], "approved"),
        ("Imran Shaikh", "imran", "Bank manager", 8, "I have worked in two bank branches.", ["English", "Hindi"], ["Bank PO", "Bank clerk"], "pending"),
    ]
    for name, key, title, years, about, languages, fields, status in people:
        user = User(name=name, email=f"{key}@example.com", password_hash=password, role="interviewer", phone="+910000000000")
        user.profile = InterviewerProfile(
            job_title=title, years=years, about=about, languages=languages, status=status,
            linkedin="https://www.linkedin.com/in/example", meet_link="https://meet.google.com/",
            roles=[roles[f] for f in fields],
            rules=[AvailabilityRule(weekday=d, start=time(19), end=time(21)) for d in range(5)] + [AvailabilityRule(weekday=5, start=time(16), end=time(20))],
        )
        db.add(user)
    db.commit()
    print("Demo password for all accounts:", DEMO_PASSWORD)


def seed_reports(db):
    """Two old interviews with reports, only to see the report page. The present plan does not change."""
    if settings.env == "prod":
        sys.exit("Sample reports are not allowed when ENV=prod")
    riya = db.query(User).filter_by(email="riya@example.com").first()
    sneha = db.query(InterviewerProfile).join(User).filter(User.email == "sneha@example.com").first()
    if riya is None or sneha is None:
        sys.exit("First run: python seed.py --demo")
    if db.query(Report).join(Booking).join(InterviewRequest).filter(InterviewRequest.candidate_id == riya.id).first():
        print("Riya already has a report")
        return
    role = db.query(Role).filter_by(name="Flutter developer").one()
    plan = db.query(Plan).filter_by(code="one_to_one").one()
    old_plan = Subscription(user_id=riya.id, plan_id=plan.id, total=2, used=2, start_at=now() - timedelta(days=40), end_at=now() - timedelta(days=10))
    db.add(old_plan)
    db.flush()
    samples = [
        (30, [3, 2, 3, 2, 3], ["Clear and polite speaking"], ["Learn how setState and GetX are different", "Practise your self introduction", "Speak a little slower"], "Good start, Riya. Please do not worry about the marks."),
        (15, [4, 3, 4, 2, 4], ["You explained your project very clearly", "Good answers about widgets and layouts"], ["Say your answer with more confidence", "Practise 2 problem solving questions every day"], "Much better than last time. Work on confidence and you will do well."),
    ]
    for days, scores, good, improve, message in samples:
        start = (now() - timedelta(days=days)).replace(hour=13, minute=30, second=0, microsecond=0)
        request = InterviewRequest(candidate_id=riya.id, role_id=role.id, subscription_id=old_plan.id, level="fresher", language="English", status="completed", created_at=start - timedelta(days=2))
        booking = Booking(request=request, interviewer_id=sneha.id, start_at=start, end_at=start + timedelta(minutes=30), status="completed", answer_by=start - timedelta(days=1), pay=150)
        points = [{"name": n, "score": s} for n, s in zip(role.category.points, scores)]
        db.add_all([request, booking, Report(booking=booking, points=points, total=sum(scores), good=good, improve=improve, message=message)])
    db.commit()
    print("Two sample reports added. Log in as riya@example.com and open Report")


def move_interview(db, minutes):
    """Changes the time of Riya's next confirmed interview, only for testing. Minus means in the past."""
    if settings.env == "prod":
        sys.exit("This is not allowed when ENV=prod")
    booking = db.query(Booking).join(InterviewRequest).join(User, User.id == InterviewRequest.candidate_id).filter(
        User.email == "riya@example.com", Booking.status == "confirmed").order_by(Booking.start_at).first()
    if booking is None:
        sys.exit("Riya has no confirmed interview. Request one, assign it and accept it first")
    length = booking.end_at - booking.start_at
    booking.start_at = (now() + timedelta(minutes=minutes)).replace(second=0, microsecond=0)
    booking.end_at = booking.start_at + length
    db.commit()
    person = booking.interviewer.user
    print(f"Interview time is changed. Interviewer: {person.name}. Log in as {person.email}")


def add_started_interview(db):
    """Riya with Sneha, started 15 minutes ago. It has its own small plan, so Riya's real plan does not change."""
    if settings.env == "prod":
        sys.exit("This is not allowed when ENV=prod")
    riya = db.query(User).filter_by(email="riya@example.com").first()
    sneha = db.query(InterviewerProfile).join(User).filter(User.email == "sneha@example.com").first()
    if riya is None or sneha is None:
        sys.exit("First run: python seed.py --demo")
    plan = db.query(Plan).filter_by(code="one_to_one").one()
    small_plan = Subscription(user_id=riya.id, plan_id=plan.id, total=1, used=1, end_at=now() + timedelta(hours=1))
    db.add(small_plan)
    db.flush()
    start = (now() - timedelta(minutes=15)).replace(second=0, microsecond=0)
    request = InterviewRequest(candidate_id=riya.id, role_id=db.query(Role).filter_by(name="Flutter developer").one().id,
                               subscription_id=small_plan.id, level="fresher", language="English", status="confirmed")
    db.add_all([request, Booking(request=request, interviewer_id=sneha.id, start_at=start, end_at=start + timedelta(minutes=30),
                                 status="confirmed", answer_by=start, meet_link=sneha.meet_link, pay=150, interviewer_joined_at=start - timedelta(minutes=2))])
    db.commit()
    print("Test interview is created: Riya with Sneha, started 15 minutes ago. Sneha has joined, Riya has not")


if __name__ == "__main__":
    with SessionLocal() as session:
        seed_lists(session)
        if "--demo" in sys.argv:
            seed_demo(session)
        if "--report" in sys.argv:
            seed_reports(session)
        if "--feedback-now" in sys.argv:
            move_interview(session, -40)
        if "--join-now" in sys.argv:
            move_interview(session, 5)
        if "--absent-test" in sys.argv:
            add_started_interview(session)
        if "--admin" in sys.argv:
            person = session.query(User).filter_by(email=sys.argv[sys.argv.index("--admin") + 1].lower()).first()
            if person is None:
                sys.exit("Create this account in the app first")
            person.is_admin = True
            session.commit()
        print("Done")