import hmac
import logging
import secrets
from datetime import timedelta

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from sqlalchemy import update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import get_db, now
from app.core.rules import LOGIN_WAIT_MINUTES, WRONG_LOGINS
from app.core.security import check_password, current_user, hash_code, hash_password, make_token
from app.models import EmailJob, PasswordReset, User
from app.schemas import ChangePasswordIn, ContactIn, ForgotIn, LoginIn, RegisterIn, ResetIn
from app.services.notify import send_emails_now
from app.services.views import user_view

router = APIRouter(prefix="/auth", tags=["Login"])
log = logging.getLogger("uvicorn.error")

CODE_LIFE = timedelta(minutes=15)
CODE_WAIT = timedelta(minutes=1)  # before a new code can be sent
CODE_TRIES = 5


@router.post("/register", status_code=201)
def register(data: RegisterIn, db: Session = Depends(get_db)):
    user = User(name=data.name, email=data.email.lower(), password_hash=hash_password(data.password), role=data.role, phone=data.phone)
    db.add(user)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "This email already has an account. Please log in")
    return {"token": make_token(user), "user": user_view(user)}


@router.post("/login")
def login(data: LoginIn, db: Session = Depends(get_db)):
    user = db.query(User).filter_by(email=data.email.lower()).first()
    if user and user.locked_until and user.locked_until > now():
        raise HTTPException(429, f"Too many wrong tries. Wait {LOGIN_WAIT_MINUTES} minutes, or use Forgot password")
    if user is None or len(data.password.encode()) > 72 or not check_password(data.password, user.password_hash):
        if user:
            db.execute(update(User).where(User.id == user.id).values(wrong_logins=User.wrong_logins + 1))
            db.refresh(user)
            if user.wrong_logins >= WRONG_LOGINS:
                user.wrong_logins, user.locked_until = 0, now() + timedelta(minutes=LOGIN_WAIT_MINUTES)
            db.commit()
        raise HTTPException(400, "Email or password is wrong")
    if user.wrong_logins:
        user.wrong_logins = 0
        db.commit()
    return {"token": make_token(user), "user": user_view(user)}


@router.post("/forgot")
def forgot(data: ForgotIn, work: BackgroundTasks, db: Session = Depends(get_db)):
    """Emails a code. The answer is the same when the email has no account."""
    answer = {"message": "If this email has an account, we sent a code to it"}
    user = db.query(User).filter_by(email=data.email.lower()).first()
    if user is None:
        return answer
    reset = db.get(PasswordReset, user.id)
    if reset and reset.sent_at > now() - CODE_WAIT:
        return answer
    code = f"{secrets.randbelow(10**8):08d}"
    if reset is None:
        reset = PasswordReset(user_id=user.id)
        db.add(reset)
    reset.code_hash, reset.tries, reset.sent_at = hash_code(user.id, code), 0, now()
    db.add(EmailJob(to=user.email, subject="Your password code", is_secret=True, body=(
        f"Hello {user.name},\n\nYour code is {code}\n\nWrite it in the app to make a new password. "
        "It works for 15 minutes.\n\nIf you did not ask for this, do nothing. Your password stays the same.")))
    try:
        db.commit()
    except IntegrityError:  # two taps at the same time: the first one already sent a code
        db.rollback()
        return answer
    if settings.env == "dev" and (not settings.smtp_host or user.email.endswith("@example.com")):
        log.info("Password code for %s: %s", user.email, code)
    work.add_task(send_emails_now)
    return answer


@router.post("/reset")
def reset_password(data: ResetIn, db: Session = Depends(get_db)):
    wrong = HTTPException(400, "The code is wrong or too old. Check it, or ask for a new code")
    user = db.query(User).filter_by(email=data.email.lower()).first()
    if user is None:
        raise wrong
    # Count this try first, so many tries at the same time cannot pass the limit.
    counted = db.execute(update(PasswordReset).where(
        PasswordReset.user_id == user.id, PasswordReset.tries < CODE_TRIES, PasswordReset.sent_at > now() - CODE_LIFE,
    ).values(tries=PasswordReset.tries + 1))
    db.commit()
    if counted.rowcount == 0:
        raise wrong
    reset = db.get(PasswordReset, user.id)
    code = "".join(letter for letter in data.code if letter.isdigit())
    if reset is None or not hmac.compare_digest(reset.code_hash, hash_code(user.id, code)):
        raise wrong
    user.password_hash = hash_password(data.password)
    user.token_version += 1
    reset.tries = CODE_TRIES  # a code works only one time
    user.wrong_logins, user.locked_until = 0, None
    db.commit()
    return {"token": make_token(user), "user": user_view(user)}


@router.get("/me")
def me(user: User = Depends(current_user)):
    return user_view(user)


@router.put("/me")
def save_me(data: ContactIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    user.name, user.phone = data.name, data.phone
    db.commit()
    return user_view(user)


@router.post("/change-password")
def change_password(data: ChangePasswordIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """This device gets a new token. Every other device must log in again."""
    if len(data.old_password.encode()) > 72 or not check_password(data.old_password, user.password_hash):
        raise HTTPException(400, "Your old password is wrong")
    if data.old_password == data.password:
        raise HTTPException(400, "The new password is the same as the old one")
    user.password_hash = hash_password(data.password)
    user.token_version += 1
    db.commit()
    return {"token": make_token(user), "user": user_view(user)}