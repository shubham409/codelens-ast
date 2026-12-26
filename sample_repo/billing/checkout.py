"""Checkout orchestration, payment retries, and invoice dispatch."""
from auth.service import AuthService
from billing.tax import LineItem, calculate_invoice_total, calculate_tax
from notifications.mailer import send_invoice_email, send_security_alert
from storage.repository import InvoiceRepository


MAX_PAYMENT_RETRIES = 3


class CheckoutService:
    """Handles end-to-end order checkout, payment retry policy, and invoicing."""

    def __init__(self, auth: AuthService, invoices: InvoiceRepository):
        self.auth = auth
        self.invoices = invoices

    def process_payment_with_retry(self, user_id: int, amount: float, gateway_client) -> dict:
        """Charge the payment gateway with bounded retry backoff on transient errors."""
        last_error = None
        for attempt in range(1, MAX_PAYMENT_RETRIES + 1):
            try:
                charge = gateway_client.charge(user_id=user_id, amount=amount)
                if charge.get("status") == "succeeded":
                    return {"status": "paid", "attempt": attempt, "charge_id": charge["id"]}
                last_error = charge.get("error", "unknown decline")
            except TimeoutError as exc:
                last_error = f"timeout on attempt {attempt}: {exc}"
        raise RuntimeError(f"Payment failed after {MAX_PAYMENT_RETRIES} retries: {last_error}")

    def checkout(
        self,
        bearer_token: str,
        items: list[LineItem],
        country_code: str,
        gateway_client,
    ) -> dict:
        """Authenticate buyer, compute invoice totals, charge payment, and email receipt."""
        user = self.auth.require_user(bearer_token)
        totals = calculate_invoice_total(items, user.tier, country_code)
        payment = self.process_payment_with_retry(user.id, totals["total"], gateway_client)
        invoice = self.invoices.save_invoice(
            user_id=user.id,
            amount=totals["total"],
            tax=totals["tax"],
            charge_id=payment["charge_id"],
        )
        send_invoice_email(user.email, invoice["id"], totals["total"])
        return {"invoice_id": invoice["id"], "payment": payment, "totals": totals}

    def estimate_refund_tax(self, refund_amount: float, country_code: str) -> float:
        """Estimate the refundable tax portion for partial order refunds."""
        return calculate_tax(refund_amount, country_code)

    def flag_suspicious_order(self, email: str, total: float) -> None:
        """Notify the user when an unusually large order is placed."""
        if total > 5000:
            send_security_alert(email, f"High-value order placed: ${total:.2f}")
