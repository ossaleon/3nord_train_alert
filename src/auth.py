import json
import logging
from pathlib import Path
from typing import Optional

from . import config

logger = logging.getLogger(__name__)


class UserAuthorization:
    """Manages authorized users for the bot."""

    def __init__(self, users_file: Path = None):
        self.users_file = users_file or config.AUTHORIZED_USERS_FILE
        self._authorized_users: set[int] = set()
        self._load()

    def _load(self) -> None:
        """Load authorized users from file."""
        if self.users_file.exists():
            try:
                with open(self.users_file, "r") as f:
                    data = json.load(f)
                    self._authorized_users = set(data.get("users", []))
                logger.info(f"Loaded {len(self._authorized_users)} authorized users")
            except (json.JSONDecodeError, IOError) as e:
                logger.error(f"Error loading authorized users: {e}")
                self._authorized_users = set()
        else:
            logger.info("No authorized users file found, starting fresh")

    def _save(self) -> None:
        """Save authorized users to file."""
        try:
            # Ensure directory exists
            self.users_file.parent.mkdir(parents=True, exist_ok=True)

            with open(self.users_file, "w") as f:
                json.dump({"users": list(self._authorized_users)}, f, indent=2)
            logger.debug(f"Saved {len(self._authorized_users)} authorized users")
        except IOError as e:
            logger.error(f"Error saving authorized users: {e}")

    def is_authorized(self, user_id: int) -> bool:
        """Check if a user is authorized."""
        return user_id in self._authorized_users

    def authorize(self, user_id: int) -> bool:
        """Authorize a user. Returns True if newly authorized."""
        if user_id in self._authorized_users:
            return False
        self._authorized_users.add(user_id)
        self._save()
        logger.info(f"Authorized user {user_id}")
        return True

    def deauthorize(self, user_id: int) -> bool:
        """Deauthorize a user. Returns True if was authorized."""
        if user_id not in self._authorized_users:
            return False
        self._authorized_users.remove(user_id)
        self._save()
        logger.info(f"Deauthorized user {user_id}")
        return True

    def get_authorized_users(self) -> list[int]:
        """Get list of authorized user IDs."""
        return list(self._authorized_users)

    def verify_passcode(self, passcode: str) -> bool:
        """Verify if the provided passcode is correct."""
        if not config.BOT_PASSCODE:
            # No passcode configured = anyone can use
            return True
        return passcode == config.BOT_PASSCODE


# Global instance
_auth: Optional[UserAuthorization] = None


def get_auth() -> UserAuthorization:
    """Get the global authorization instance."""
    global _auth
    if _auth is None:
        _auth = UserAuthorization()
    return _auth
