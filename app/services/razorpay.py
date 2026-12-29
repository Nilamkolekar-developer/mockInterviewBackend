"""Talks to Razorpay. We use Payment Links: Razorpay shows its own safe page, so card and
UPI details never come to our server. We believe only what Razorpay's server tells us."""
import base64
import json
import logging
import re
import secrets
from datetime import timedelta
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import now
from app.models import Payment
from app.services.plans import finish_payment

log = logging.getLogger("uvicorn.error")
API = "https://api.razorpay.com/v1"
LINK_LIFE = timedelta(minutes=20)  # Razorpay needs 15 or more
METHODS = ("upi", "card", "netbanking", "wallet")


class RazorpayError(Exception):
    def __init__(self, text: str, code: int = 0):
        super().__init__(text)
        self.code = code


def call(method: str, path: str, data: dict | None = None) -> dict:
    key = base64.b64encode(f"{settings.razorpay_key_id}:{settings.razorpay_key_secret}".encode()).decode()
    request = Request(API + path, method=method, data=None if data is None else json.dumps(data).encode(),
                      headers={"Authorization": f"Basic {key}", "Content-Type": "application/json"})
    try:
        with urlopen(request, timeout=15) as answer:
            return json.loads(answer.read())
    except HTTPError as error:
        try:
            text = json.loads(error.read())["error"]["description"]
        except (ValueError, KeyError, TypeError):
            text = "no details"
        raise RazorpayError(f"{error.code}: {text}", error.code) from error
    except (URLError, TimeoutError, ValueError) as error:
        raise RazorpayError(f"No answer: {error}") from error


def create_link(db: Session, payment: Payment) -> None:
    """Makes the Razorpay page for this payment, with only the chosen method."""
    user = payment.user
    customer = {"name": user.name, "email": user.email}
    if re.fullmatch(r"(\+?91)?[6-9]\d{9}", user.phone):
        customer["contact"] = "+91" + user.phone[-10:]
    data = {
        "amount": payment.amount * 100, "currency": "INR", "accept_partial": False,
        "description": payment.plan.name, "reference_id": f"MI-{payment.id}-{secrets.token_hex(4)}",
        "customer": customer, "notify": {"sms": False, "email": False}, "reminder_enable": False,
        "expire_by": int((now() + LINK_LIFE).timestamp()),
        "options": {"checkout": {"method": {m: "1" if m == payment.method else "0" for m in METHODS}}},
    }
    if settings.app_url:
        data |= {"callback_url": f"{settings.app_url}/#/payment/{payment.id}", "callback_method": "get"}
    try:
        link = call("POST", "/payment_links", data)
    except RazorpayError as error:
        if error.code != 400:
            raise
        # Show all methods if Razorpay does not accept only one for this account.
        log.warning("Razorpay: %s. Trying again with all methods", error)
        del data["options"]
        link = call("POST", "/payment_links", data)
    payment.gateway_id, payment.pay_url = link["id"], link["short_url"]
    db.commit()


def paid_with(details: dict) -> str:
    """UPI, Visa card ending 1111 or Net banking, HDFC"""
    method = details.get("method") or ""
    card = details.get("card") or {}
    if method == "card" and card.get("last4"):
        return f"{card.get('network') or ''} card ending {card['last4']}".strip()
    if method == "netbanking":
        return f"Net banking, {details.get('bank') or ''}".strip(", ")
    if method == "wallet":
        return f"Wallet, {details.get('wallet') or ''}".strip(", ")
    return {"upi": "UPI", "card": "Card"}.get(method, method)


def check(db: Session, payment: Payment) -> None:
    """Asks Razorpay what happened. Safe to call many times."""
    if payment.status != "created" or not payment.gateway_id:
        return
    link = call("GET", f"/payment_links/{payment.gateway_id}")
    if link["status"] == "paid":
        if link.get("amount_paid") != payment.amount * 100 or link.get("currency") != "INR":
            log.error("Razorpay amount is not correct for payment %s", payment.id)
            return
        done = next((p for p in link.get("payments") or [] if p.get("status") == "captured"), {})
        details = done
        if done.get("payment_id"):
            try:
                details = call("GET", f"/payments/{done['payment_id']}")
            except RazorpayError as error:  # the money is received, so the plan must start
                log.warning("Razorpay details: %s", error)
        bank = details.get("acquirer_data") or {}
        finish_payment(db, payment, True, transaction_id=done.get("payment_id") or "", paid_with=paid_with(details),
                       bank_ref=bank.get("rrn") or bank.get("bank_transaction_id") or "", fee=details.get("fee") or 0)
    elif link["status"] in ("expired", "cancelled"):
        finish_payment(db, payment, False)


def cancel(db: Session, payment: Payment) -> None:
    """Closes the Razorpay page. If the person has just paid, Razorpay refuses and the payment becomes paid."""
    try:
        call("POST", f"/payment_links/{payment.gateway_id}/cancel", {})
    except RazorpayError as error:
        if error.code != 400:
            raise
    check(db, payment)


def check_waiting(db: Session) -> None:
    """For a person who paid and closed the app. The worker calls this."""
    if settings.payment_mode != "razorpay":
        return
    for payment in db.query(Payment).filter(Payment.status == "created", Payment.gateway_id != "", Payment.created_at > now() - timedelta(days=1)):
        try:
            check(db, payment)
        except RazorpayError as error:
            log.warning("Razorpay check: %s", error)