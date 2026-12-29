"""Run with: python -m pytest"""
import os
import sys
from datetime import timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ["DATABASE_URL"] = os.environ.get("TEST_DATABASE_URL", "sqlite:///./test_only.db")
os.environ["TEST_PAYMENT"] = "true"
os.environ["ENV"] = "dev"

from fastapi.testclient import TestClient  # noqa: E402

import seed  # noqa: E402
from app.core.database import Base, SessionLocal, engine, now  # noqa: E402
from app.models import Booking, Subscription  # noqa: E402
from main import app  # noqa: E402

api = TestClient(app)


def call(who, method, url, expect=200, **kw):
    answer = api.request(method, url, headers={"Authorization": f"Bearer {TOKENS[who]}"} if who else {}, **kw)
    assert answer.status_code == expect, answer.text
    return answer.json()


@pytest.fixture(autouse=True)
def fresh():
    global TOKENS
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    with SessionLocal() as db:
        seed.seed_lists(db)
        seed.seed_demo(db)
    TOKENS = {n: api.post("/auth/login", json={"email": f"{n}@example.com", "password": seed.DEMO_PASSWORD}).json()["token"] for n in ("admin", "riya", "amit", "sneha", "imran")}
    yield


def role(name="Flutter developer"):
    return next(r["id"] for c in call(None, "GET", "/categories") for r in c["roles"] if r["name"] == name)


def slots(who="riya"):
    return call(who, "GET", "/slots", params={"role_id": role(), "level": "fresher", "language": "English"})


def pay(who="riya"):
    plan = next(p for p in call(who, "GET", "/plans")["plans"] if p["is_active"])
    return call(who, "POST", f"/plans/{plan['id']}/test-pay")


def ask(who="riya", times=None, expect=201, level="fresher"):
    return call(who, "POST", "/requests", expect, json={"role_id": role(), "level": level, "language": "English", "times": times or slots(who)[:3]})


def assign(request_id, pick=0, expect=200):
    match = call("admin", "GET", f"/admin/requests/{request_id}/matches")[pick]
    call("admin", "POST", f"/admin/requests/{request_id}/assign", expect, json={"interviewer_id": match["interviewer"]["id"], "start_at": match["times"][0]})
    return match["interviewer"]["name"].split()[0].lower()


def move(booking_id, **values):
    with SessionLocal() as db:
        row = db.get(Booking, booking_id)
        for name, value in values.items():
            setattr(row, name, value)
        db.commit()


def test_full_flow():
    ask(times=slots()[:1], expect=402)
    assert pay()["left"] == 2
    request = ask()
    assert call("riya", "GET", "/home")["plan"]["left"] == 1
    person = assign(request["id"])
    assert call("riya", "GET", "/home")["booking"] is None
    new = call(person, "GET", "/interviewer/home")["new"][0]
    call("riya", "GET", f"/bookings/{new['id']}", 404)
    call(person, "POST", f"/interviewer/bookings/{new['id']}/accept")
    seen = call("riya", "GET", "/home")["booking"]
    assert seen["interviewer"]["years"] >= 2 and seen["meet_link"] == "" and "email" not in seen["interviewer"]
    good = {"scores": [3, 4, 4, 3, 4], "good": ["Clear project"], "improve": ["Learn state"], "message": "Well done"}
    call(person, "POST", f"/interviewer/bookings/{new['id']}/feedback", 400, json=good)
    move(new["id"], start_at=now() - timedelta(minutes=5), end_at=now() + timedelta(minutes=25))
    assert call("riya", "GET", f"/bookings/{new['id']}")["meet_link"]
    call(person, "POST", f"/interviewer/bookings/{new['id']}/feedback", 201, json=good)
    call(person, "POST", f"/interviewer/bookings/{new['id']}/feedback", 400, json=good)
    report = call("riya", "GET", "/reports")[0]
    assert report["total"] == 18 and report["result"] == "Almost ready"
    assert call(person, "GET", "/interviewer/earnings")["next_amount"] == 150


def test_limits_and_plan_end():
    pay()
    ask(), ask(times=slots()[3:4])
    ask(times=slots()[:1], expect=402)
    pay()
    with SessionLocal() as db:
        for sub in db.query(Subscription):
            sub.end_at = now() - timedelta(minutes=1)
        db.commit()
    ask(times=slots()[:1], expect=402)


def test_level_needs_right_plan():
    pay()
    ask(times=slots()[:1], level="senior", expect=400)


def test_no_double_booking():
    for n in ("one", "two", "three"):
        TOKENS[n] = api.post("/auth/register", json={"name": n.title(), "email": f"{n}@example.com", "password": "Strong@123"}).json()["token"]
        pay(n)
    time = slots("one")[:1]
    ids = [ask(n, time)["id"] for n in ("one", "two", "three")]
    assert assign(ids[0]) != assign(ids[1])
    assert call("admin", "GET", f"/admin/requests/{ids[2]}/matches") == []
    assert time[0] not in slots("three")
    call("admin", "POST", f"/admin/requests/{ids[2]}/close")
    assert call("three", "GET", "/home")["plan"]["left"] == 2


def test_reject_late_answer_and_change():
    pay()
    request = ask()
    first = assign(request["id"])
    call(first, "POST", f"/interviewer/bookings/{call(first, 'GET', '/interviewer/home')['new'][0]['id']}/reject")
    second = assign(request["id"])
    assert second != first
    booking = call(second, "GET", "/interviewer/home")["new"][0]["id"]
    move(booking, answer_by=now() - timedelta(minutes=1))
    call(second, "POST", f"/interviewer/bookings/{booking}/accept", 400)
    assert [r["id"] for r in call("admin", "GET", "/admin/requests")] == [request["id"]]
    call("riya", "POST", f"/requests/{request['id']}/cancel")
    other = ask()
    person = assign(other["id"])
    booking = call(person, "GET", "/interviewer/home")["new"][0]["id"]
    call(person, "POST", f"/interviewer/bookings/{booking}/accept")
    call("riya", "POST", f"/requests/{other['id']}/change-interviewer")
    again = assign(other["id"])
    assert again != person
    booking = call(again, "GET", "/interviewer/home")["new"][0]["id"]
    call(again, "POST", f"/interviewer/bookings/{booking}/accept")
    call("riya", "POST", f"/requests/{other['id']}/change-interviewer", 400)
    move(booking, start_at=now() + timedelta(hours=2), end_at=now() + timedelta(hours=2.5))
    assert call("riya", "POST", f"/requests/{other['id']}/cancel") == {"returned": False}


def test_only_right_people():
    for who, url in (("riya", "/admin/requests"), ("amit", "/admin/interviewers")):
        call(who, "GET", url, 403)
    call(None, "GET", "/home", 401)
    call("riya", "GET", "/interviewer/home", 404)
    pay()
    request = ask()
    TOKENS["other"] = api.post("/auth/register", json={"name": "Other", "email": "other@example.com", "password": "Strong@123"}).json()["token"]
    call("other", "POST", f"/requests/{request['id']}/cancel", 404)
    person = assign(request["id"])
    wrong = "sneha" if person == "amit" else "amit"
    call(wrong, "POST", f"/interviewer/bookings/{call(person, 'GET', '/interviewer/home')['new'][0]['id']}/accept", 404)


def test_become_interviewer_and_times():
    data = {"job_title": "Tester", "years": 5, "languages": ["English"], "linkedin": "https://linkedin.com/in/x", "meet_link": "https://meet.google.com/abc", "role_ids": [role("Software tester")]}
    call("riya", "POST", "/interviewer/profile", 422, json=data | {"linkedin": "linkedin.com/x"})
    assert call("riya", "POST", "/interviewer/profile", 201, json=data)["interviewer_status"] == "pending"
    call("riya", "POST", "/interviewer/profile", 409, json=data)
    waiting = call("admin", "GET", "/admin/interviewers")
    call("admin", "POST", f"/admin/interviewers/{waiting[-1]['id']}/approve")
    body = {"rules": [{"weekday": 6, "start": "10:00", "end": "13:00"}], "days_off": ["2030-01-26"], "daily_limit": 3}
    for _ in range(2):
        saved = call("riya", "PUT", "/interviewer/availability", json=body)
    assert saved["rules"][0]["end"] == "13:00" and saved["daily_limit"] == 3
    call("riya", "PUT", "/interviewer/availability", 422, json=body | {"rules": [{"weekday": 6, "start": "14:00", "end": "13:00"}]})


def test_same_email_and_wrong_password():
    assert api.post("/auth/register", json={"name": "Riya", "email": "RIYA@example.com", "password": "Strong@123"}).status_code == 409
    assert api.post("/auth/login", json={"email": "riya@example.com", "password": "wrong"}).status_code == 400
