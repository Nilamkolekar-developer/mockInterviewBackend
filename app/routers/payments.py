import logging
import secrets
from datetime import timedelta
from html import escape

import jwt
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import get_db, now
from app.core.security import candidate_user
from app.models import Payment, Plan, User
from app.schemas import PaymentIn, TestPaymentIn
from app.services import razorpay
from app.services.matching import LOCAL
from app.services.plans import finish_payment, new_payment
from app.services.views import payment_view

router = APIRouter(prefix="/payments", tags=["Payments"])
log = logging.getLogger("uvicorn.error")

TEST_NAMES = {"upi": "UPI", "card": "Card", "netbanking": "Net banking", "wallet": "Wallet"}


def my_payment(payment_id: int, user: User = Depends(candidate_user), db: Session = Depends(get_db)) -> Payment:
    payment = db.get(Payment, payment_id)
    if payment is None or payment.user_id != user.id:
        raise HTTPException(404, "Payment was not found")
    return payment


def no_answer(error: razorpay.RazorpayError) -> HTTPException:
    log.error("Razorpay: %s", error)
    return HTTPException(502, "The payment service has a problem. Please try again")


@router.get("")
def my_payments(user: User = Depends(candidate_user), db: Session = Depends(get_db)):
    """Newest first. A payment that was only opened and never tried is not shown."""
    rows = db.query(Payment).filter(Payment.user_id == user.id, Payment.status != "created").order_by(Payment.id.desc())
    return [payment_view(p) for p in rows]


@router.post("", status_code=201)
def start_payment(data: PaymentIn, user: User = Depends(candidate_user), db: Session = Depends(get_db)):
    """The price always comes from the database, never from the app."""
    mode = settings.payment_mode
    if mode == "off":
        raise HTTPException(403, "Online payment is not ready yet")
    plan = db.get(Plan, data.plan_id)
    if plan is None or not plan.is_active:
        raise HTTPException(404, "This plan is coming soon")
    try:
        # Close an older open payment first, so nobody pays two times.
        for old in db.query(Payment).filter(Payment.user_id == user.id, Payment.status == "created").all():
            if old.gateway_id and mode == "razorpay":
                razorpay.cancel(db, old)
                if old.status == "paid":
                    return payment_view(old)
            else:
                finish_payment(db, old, False)
        is_test = mode == "test" or settings.razorpay_key_id.startswith("rzp_test_")
        payment = new_payment(db, user.id, plan, data.method, is_test)
        if mode == "razorpay":
            try:
                razorpay.create_link(db, payment)
            except razorpay.RazorpayError:
                finish_payment(db, payment, False)
                raise
    except razorpay.RazorpayError as error:
        raise no_answer(error)
    return payment_view(payment)


@router.get("/{payment_id}")
def one_payment(payment: Payment = Depends(my_payment), db: Session = Depends(get_db)):
    """The app calls this again and again while the person is paying."""
    try:
        razorpay.check(db, payment)
    except razorpay.RazorpayError as error:
        log.warning("Razorpay check: %s", error)  # still waiting, the next call tries again
    return payment_view(payment)


@router.post("/{payment_id}/cancel")
def cancel_payment(payment: Payment = Depends(my_payment), db: Session = Depends(get_db)):
    if payment.status == "created":
        try:
            if payment.gateway_id:
                razorpay.cancel(db, payment)
            else:
                finish_payment(db, payment, False)
        except razorpay.RazorpayError as error:
            raise no_answer(error)
    return payment_view(payment)


@router.post("/{payment_id}/test")
def test_payment(data: TestPaymentIn, payment: Payment = Depends(my_payment), db: Session = Depends(get_db)):
    """Only for our own test without Razorpay: we decide if the payment works or fails."""
    if settings.payment_mode != "test" or not payment.is_test or payment.gateway_id:
        raise HTTPException(403, "Test payment is off")
    if data.is_paid:
        finish_payment(db, payment, True, transaction_id=f"TEST-{secrets.token_hex(6).upper()}", paid_with=TEST_NAMES[payment.method or "upi"])
    else:
        finish_payment(db, payment, False)
    return payment_view(payment)


# ---------- receipt to print or save as PDF ----------

@router.get("/{payment_id}/receipt-link")
def receipt_link(payment: Payment = Depends(my_payment)):
    """A new browser tab cannot send the login, so it gets a link that works for 10 minutes."""
    if payment.status != "paid":
        raise HTTPException(400, "The receipt comes after the payment")
    token = jwt.encode({"receipt": payment.id, "exp": now() + timedelta(minutes=10)}, settings.secret_key, algorithm="HS256")
    return {"path": f"/payments/receipt/{token}"}


@router.get("/receipt/{token}", response_class=HTMLResponse)
def receipt(token: str, db: Session = Depends(get_db)):
    try:
        payment = db.get(Payment, jwt.decode(token, settings.secret_key, algorithms=["HS256"])["receipt"])
    except (jwt.PyJWTError, KeyError):
        payment = None
    if payment is None or payment.status != "paid":
        return HTMLResponse("<h2>This link is too old. Please open the receipt again from the app.</h2>", 404)
    view, paid, ends = payment_view(payment), payment.paid_at.astimezone(LOCAL), payment.subscription.end_at.astimezone(LOCAL)
    rows = [
        ("Receipt number", view["receipt"]), ("Transaction ID", view["transaction_id"]), ("Bank reference (RRN)", view["bank_ref"]),
        ("Paid with", view["paid_with"]), ("Date", f"{paid:%d %B %Y, %I:%M %p} (India time)"), ("Paid by", f"{view['payer']}, {view['payer_email']}"),
        ("Plan", view["plan"]), ("Interviews", str(view["interviews"])), ("Use before", f"{ends:%d %B %Y}"),
    ]
    lines = "".join(f"<tr><td>{escape(name)}</td><td>{escape(value)}</td></tr>" for name, value in rows if value)
    test = '<p class="test">TEST PAYMENT. No real money was taken.</p>' if payment.is_test else ""
    return HTMLResponse(RECEIPT.replace("{number}", view["receipt"]).replace("{test}", test).replace("{amount}", str(payment.amount)).replace("{lines}", lines))


RECEIPT = """<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<meta name="robots" content="noindex"><title>Receipt {number}</title><style>
body{font-family:Arial,sans-serif;color:#12263F;background:#F6FAF9;margin:0;padding:24px}
main{max-width:620px;margin:auto;background:#fff;border:1px solid #D5E0DE;border-radius:16px;padding:32px}
h1{margin:0;font-size:24px}.paid{color:#0F766E;font-weight:bold}.amount{font-size:40px;font-weight:bold;margin:14px 0}
table{width:100%;border-collapse:collapse}td{padding:11px 0;border-top:1px solid #D5E0DE;vertical-align:top;overflow-wrap:anywhere}
td:first-child{color:#55657A;width:42%}td:last-child{text-align:right;font-weight:bold}
.test{background:#FDEBCB;border-radius:10px;padding:12px;text-align:center;font-weight:bold}.small{color:#55657A;font-size:13px}
button{background:#0F766E;color:#fff;border:0;border-radius:12px;padding:15px;font-size:16px;font-weight:bold;width:100%;margin-top:22px;cursor:pointer}
@media print{body{background:#fff;padding:0}main{border:0}button{display:none}}
</style></head><body><main><h1>Mock Interview</h1><p class="paid">Payment receipt</p>{test}<div class="amount">&#8377;{amount}</div>
<table>{lines}</table><p class="small">Mock interview for practice. This is not a job offer.</p>
<button onclick="window.print()">Print or save as PDF</button></main></body></html>"""