"""Tax and discount calculation rules for invoice generation."""
from dataclasses import dataclass


DEFAULT_TAX_RATES = {
    "US": 0.08,
    "EU": 0.20,
    "IN": 0.18,
    "UK": 0.20,
}


@dataclass
class LineItem:
    """Represents a billable item on an order."""

    sku: str
    description: str
    unit_price: float
    quantity: int


def compute_subtotal(items: list[LineItem]) -> float:
    """Sum unit price multiplied by quantity across all line items."""
    if not items:
        return 0.0
    return round(sum(item.unit_price * item.quantity for item in items), 2)


def apply_tier_discount(subtotal: float, tier: str) -> float:
    """Apply subscription tier discounts before tax calculation."""
    discounts = {"free": 0.0, "pro": 0.10, "enterprise": 0.20}
    rate = discounts.get(tier.lower(), 0.0)
    return round(subtotal * (1.0 - rate), 2)


def calculate_tax(amount: float, country_code: str = "US") -> float:
    """Calculate regional sales tax or VAT for a discounted order amount."""
    if amount < 0:
        raise ValueError("Taxable amount cannot be negative")
    rate = DEFAULT_TAX_RATES.get(country_code.upper(), 0.05)
    return round(amount * rate, 2)


def calculate_invoice_total(items: list[LineItem], tier: str, country_code: str) -> dict:
    """Compute subtotal, tier discount, tax, and grand total for checkout."""
    subtotal = compute_subtotal(items)
    discounted = apply_tier_discount(subtotal, tier)
    tax = calculate_tax(discounted, country_code)
    total = round(discounted + tax, 2)
    return {
        "subtotal": subtotal,
        "discounted_subtotal": discounted,
        "tax": tax,
        "total": total,
        "country": country_code.upper(),
    }
