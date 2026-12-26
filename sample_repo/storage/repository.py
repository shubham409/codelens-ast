"""In-memory repositories for users and invoices."""
from auth.tokens import User


class UserRepository:
    """Stores and retrieves user accounts."""

    def __init__(self):
        self._users: dict[int, User] = {}
        self._next_id = 1

    def create_user(self, email: str, password_hash: str, tier: str = "free") -> User:
        """Persist a new user entity with an auto-incremented id."""
        user = User(id=self._next_id, email=email, password_hash=password_hash, tier=tier)
        self._users[user.id] = user
        self._next_id += 1
        return user

    def get_by_id(self, user_id: int) -> User | None:
        """Look up a user by numeric primary key."""
        return self._users.get(user_id)

    def find_by_email(self, email: str) -> User | None:
        """Find a user record matching an exact email address."""
        for user in self._users.values():
            if user.email == email:
                return user
        return None


class InvoiceRepository:
    """Stores finalized checkout invoices."""

    def __init__(self):
        self._invoices: list[dict] = []

    def save_invoice(self, user_id: int, amount: float, tax: float, charge_id: str) -> dict:
        """Record a paid invoice and return its persisted representation."""
        invoice = {
            "id": len(self._invoices) + 1,
            "user_id": user_id,
            "amount": amount,
            "tax": tax,
            "charge_id": charge_id,
        }
        self._invoices.append(invoice)
        return invoice

    def list_for_user(self, user_id: int) -> list[dict]:
        """Return all invoices belonging to a given user."""
        return [inv for inv in self._invoices if inv["user_id"] == user_id]
