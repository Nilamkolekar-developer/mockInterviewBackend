import re
from datetime import date, datetime, time
from typing import Annotated, Literal

from pydantic import AfterValidator, AwareDatetime, BaseModel, EmailStr, Field, StringConstraints, field_validator, model_validator

Level = Literal["fresher", "junior", "mid", "senior"]
Language = Literal["English", "Hindi", "Marathi"]
Line = Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=200)]


def short_enough(value: str) -> str:
    if len(value.encode()) > 72:
        raise ValueError("Password is too long")
    return value


NewPassword = Annotated[str, Field(min_length=8, max_length=64), AfterValidator(short_enough)]


class ContactIn(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=80)]
    phone: str = Field(max_length=25)

    @field_validator("phone")
    @classmethod
    def real_phone(cls, value: str) -> str:
        value = re.sub(r"[\s-]", "", value)
        if not re.fullmatch(r"\+?\d{10,15}", value):
            raise ValueError("Write a correct phone number")
        return value


class RegisterIn(ContactIn):
    email: EmailStr
    password: NewPassword
    role: Literal["candidate", "interviewer"]


class LoginIn(BaseModel):
    email: EmailStr
    password: str = Field(max_length=200)


class ForgotIn(BaseModel):
    email: EmailStr


class ResetIn(BaseModel):
    email: EmailStr
    code: str = Field(max_length=20)
    password: NewPassword


class ChangePasswordIn(BaseModel):
    old_password: str = Field(max_length=200)
    password: NewPassword


class PaymentIn(BaseModel):
    plan_id: int
    method: Literal["upi", "card", "netbanking", "wallet"] = "upi"


class TestPaymentIn(BaseModel):
    is_paid: bool


class UpiIn(BaseModel):
    upi_id: Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)]

    @field_validator("upi_id")
    @classmethod
    def real_upi(cls, value: str) -> str:
        if not re.fullmatch(r"[A-Za-z0-9._-]{2,}@[A-Za-z][A-Za-z0-9]+", value):
            raise ValueError("Write a correct UPI ID, like name@okaxis")
        return value


class AbsentIn(BaseModel):
    note: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=300)]


class AbsentDecisionIn(BaseModel):
    who: Literal["candidate", "interviewer", "nobody"]


class PayoutIn(BaseModel):
    amount: int = Field(gt=0)  # what admin saw on the page


class RequestIn(BaseModel):
    role_id: int
    level: Level
    language: Language
    times: list[AwareDatetime] = Field(min_length=1, max_length=3)


def is_meet_link(value: str) -> bool:
    """Google makes the room code itself (abc-defg-hij). A name you write yourself does not open."""
    if re.match(r"https://meet\.google\.com(/|$)", value):
        return bool(re.fullmatch(r"https://meet\.google\.com/([a-z]{3}-[a-z]{4}-[a-z]{3}|lookup/[\w-]+)(\?\S*)?", value))
    return bool(re.fullmatch(r"https://[^\s/]+/\S+", value))


def real_link(value: str) -> str:
    value = value.strip()
    if not is_meet_link(value):
        raise ValueError("This meeting link is not correct. Copy the full link from Google Meet, Zoom or Teams")
    return value


class LinkIn(BaseModel):
    meet_link: Annotated[str, AfterValidator(real_link)] = Field(max_length=300)


class ProfileIn(BaseModel):
    job_title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=80)]
    years: int = Field(ge=2, le=50)
    about: str = Field(default="", max_length=600)
    languages: list[Language] = Field(min_length=1)
    linkedin: str = Field(max_length=300)
    meet_link: str = Field(max_length=300)
    role_ids: list[int] = Field(min_length=1, max_length=20)

    @field_validator("meet_link")
    @classmethod
    def right_meet_link(cls, value: str) -> str:
        return real_link(value)

    @field_validator("linkedin")
    @classmethod
    def full_link(cls, value: str) -> str:
        if not value.strip().startswith("https://"):
            raise ValueError("Link must start with https://")
        return value.strip()


class RuleIn(BaseModel):
    weekday: int = Field(ge=0, le=6)
    start: time
    end: time

    @model_validator(mode="after")
    def right_order(self):
        if self.end <= self.start:
            raise ValueError("End time must be after start time")
        return self


class AvailabilityIn(BaseModel):
    rules: list[RuleIn] = Field(max_length=7)
    days_off: list[date] = Field(default=[], max_length=60)
    daily_limit: int = Field(ge=1, le=8)

    @model_validator(mode="after")
    def one_rule_a_day(self):
        if len({r.weekday for r in self.rules}) != len(self.rules):
            raise ValueError("Add each day only once")
        return self


class AssignIn(BaseModel):
    interviewer_id: int
    start_at: AwareDatetime


Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=300)]


class CancelIn(BaseModel):
    reason: Reason


class AdminCancelIn(CancelIn):
    find_another: bool


class FeedbackIn(BaseModel):
    scores: list[Annotated[int, Field(ge=1, le=5)]] = Field(min_length=5, max_length=5)
    good: list[Line] = Field(min_length=1, max_length=5)
    improve: list[Line] = Field(min_length=1, max_length=5)
    message: str = Field(default="", max_length=600)