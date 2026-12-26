"""Auth route handlers coordinating signup, login, and session validation."""
from auth.tokens import User, hash_password, verify_password, issue_jwt_token, verify_jwt_token
from notifications.mailer import send_welcome_email, send_security_alert
from storage.repository import UserRepository


class AuthService:
    """Coordinates user registration, authentication, and token refresh."""

    def __init__(self, repo: UserRepository):
        self.repo = repo

    def signup(self, email: str, password: str, tier: str = "free") -> dict:
        """Register a new user, persist credentials, and send a welcome email."""
        normalized_email = email.strip().lower()
        if self.repo.find_by_email(normalized_email):
            raise ValueError("Email already registered")
        if len(password) < 8:
            raise ValueError("Password must be at least 8 characters")

        pw_hash = hash_password(password)
        user = self.repo.create_user(email=normalized_email, password_hash=pw_hash, tier=tier)
        token = issue_jwt_token(user)
        send_welcome_email(user.email, user.tier)
        return {"user_id": user.id, "token": token, "tier": user.tier}

    def login(self, email: str, password: str) -> dict:
        """Authenticate an existing user and issue a fresh bearer token."""
        user = self.repo.find_by_email(email.strip().lower())
        if not user or not user.is_active:
            raise PermissionError("Account not found or inactive")
        if not verify_password(password, user.password_hash):
            send_security_alert(user.email, "Failed login attempt detected")
            raise PermissionError("Invalid credentials")
        token = issue_jwt_token(user)
        return {"user_id": user.id, "token": token, "tier": user.tier}

    def require_user(self, bearer_token: str) -> User:
        """Validate a bearer token and fetch the corresponding active user."""
        payload = verify_jwt_token(bearer_token)
        user = self.repo.get_by_id(int(payload["sub"]))
        if not user or not user.is_active:
            raise PermissionError("User account is disabled")
        return user
