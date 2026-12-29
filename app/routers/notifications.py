from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.security import current_user
from app.models import Booking, Notification, User

router = APIRouter(prefix="/notifications", tags=["Notifications"])


def note_view(db: Session, note: Notification) -> dict:
    """A candidate cannot open an interview that was cancelled later, so it opens the list."""
    link, is_old = note.link, False
    if link.startswith("/booking/"):
        booking = db.get(Booking, int(link.split("/")[-1]))
        is_old = booking is None or booking.status not in ("confirmed", "completed", "checking", "missed")
    return {
        "id": note.id, "title": note.title, "text": note.text, "link": "/my-interviews" if is_old else link,
        "is_old": is_old, "is_read": note.is_read, "created_at": note.created_at,
    }


@router.get("")
def my_notifications(user: User = Depends(current_user), db: Session = Depends(get_db)):
    rows = db.query(Notification).filter_by(user_id=user.id).order_by(Notification.id.desc()).limit(50)
    return [note_view(db, n) for n in rows]


@router.get("/new")
def new_ones(user: User = Depends(current_user), db: Session = Depends(get_db)):
    """The app asks this every 30 seconds."""
    unread = db.query(Notification).filter_by(user_id=user.id, is_read=False)
    last = unread.order_by(Notification.id.desc()).first()
    return {"unread": unread.count(), "last_id": last.id if last else 0, "title": last.title if last else "", "link": last.link if last else ""}


@router.post("/read")
def read_all(user: User = Depends(current_user), db: Session = Depends(get_db)):
    db.query(Notification).filter_by(user_id=user.id, is_read=False).update({"is_read": True})
    db.commit()
    return {"ok": True}