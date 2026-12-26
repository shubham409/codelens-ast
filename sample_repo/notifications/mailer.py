"""Outbound email notification helpers for auth and billing events."""
from dataclasses import dataclass
from datetime import datetime, timezone


@dataclass
class EmailMessage:
    """Represents a queued outbound email notification."""

    recipient: str
    subject: str
    body: str
    sent_at: str


OUTBOX: list[EmailMessage] = []


def _enqueue_email(recipient: str, subject: str, body: str) -> EmailMessage:
    """Append a formatted message to the in-memory outbox."""
    msg = EmailMessage(
        recipient=recipient,
        subject=subject,
        body=body,
        sent_at=datetime.now(timezone.utc).isoformat(),
    )
    OUTBOX.append(msg)
    return msg


def send_welcome_email(recipient: str, tier: str) -> EmailMessage:
    """Send onboarding instructions after a successful user signup."""
    return _enqueue_email(
        recipient=recipient,
        subject="Welcome to CodeLens Billing",
        body=f"Your account is active on the {tier} plan.",
    )


def send_invoice_email(recipient: str, invoice_id: int, total: float) -> EmailMessage:
    """Send a payment receipt with the finalized invoice identifier and total."""
    return _enqueue_email(
        recipient=recipient,
        subject=f"Invoice #{invoice_id} Receipt",
        body=f"Thank you for your payment of ${total:.2f}.",
    )


def send_security_alert(recipient: str, reason: str) -> EmailMessage:
    """Alert a user about suspicious activity or repeated failed logins."""
    return _enqueue_email(
        recipient=recipient,
        subject="Security Alert",
        body=f"We detected unusual activity: {reason}",
    )
