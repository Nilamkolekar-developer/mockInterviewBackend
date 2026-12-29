import hashlib
import hmac
from datetime import timedelta

import bcrypt
import jwt
from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import get_db, now
from app.models import InterviewerProfile, User

bearer = HTTPBearer(auto_error=False)


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()


def check_password(password: str, hashed: str) -> bool:
    return bcrypt.checkpw(password.encode(), hashed.encode())


def hash_code(user_id: int, code: str) -> str:
    """For the short code in the "Forgot password?" email."""
    return hmac.new(settings.secret_key.encode(), f"{user_id}:{code}".encode(), hashlib.sha256).hexdigest()


def make_token(user: User) -> str:
    data = {"sub": str(user.id), "v": user.token_version, "exp": now() + timedelta(days=settings.token_days)}
    return jwt.encode(data, settings.secret_key, algorithm="HS256")


def current_user(
    auth: HTTPAuthorizationCredentials | None = Depends(bearer),
    db: Session = Depends(get_db),
) -> User:
    try:
        data = jwt.decode(auth.credentials, settings.secret_key, algorithms=["HS256"])
        user = db.get(User, int(data["sub"]))
        # After a password change, old logins on every device stop.
        if user and data.get("v", 0) != user.token_version:
            user = None
    except (AttributeError, jwt.PyJWTError, KeyError, ValueError):
        user = None
    if user is None:
        raise HTTPException(401, "Please log in again")
    return user


def admin_user(user: User = Depends(current_user)) -> User:
    if not user.is_admin:
        raise HTTPException(403, "Only admin can do this")
    return user


def candidate_user(user: User = Depends(current_user)) -> User:
    if user.is_admin or user.role != "candidate":
        raise HTTPException(403, "Only a candidate can do this")
    return user


def interviewer_user(user: User = Depends(current_user)) -> User:
    if user.is_admin or user.role != "interviewer":
        raise HTTPException(403, "Only an interviewer can do this")
    return user


def my_profile(
    user: User = Depends(interviewer_user), db: Session = Depends(get_db)
) -> InterviewerProfile:
    profile = db.query(InterviewerProfile).filter_by(user_id=user.id).first()
    if profile is None:
        raise HTTPException(404, "Please fill in your work details first")
    return profile