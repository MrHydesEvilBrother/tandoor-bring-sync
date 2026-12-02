import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit


class BridgeError(Exception):
    """An internal error (never include secrets or response bodies)."""


@dataclass
class Config:
    tandoor_url: str = "https://tandoor.example.invalid"
    tandoor_token: str = field(default="", repr=False)
    tandoor_auth_scheme: str = "Bearer"
    bring_email: str = field(default="", repr=False)
    bring_password: str = field(default="", repr=False)
    bring_list_uuid: str = ""
    poll_seconds: int = 60
    request_timeout: int = 30
    source_user_ids: list[int] = field(default_factory=list)
    source_shopping_list_ids: list[int] = field(default_factory=list)
    allow_http: bool = False
    owner_only: bool = False
    bring_list_name: str = ""
    bring_account_uuid: str | None = None

    @classmethod
    def from_env(cls):
        """Legacy single-user configuration; the web service uses encrypted profiles."""
        try:
            config = cls(
                tandoor_url=os.environ.get("TANDOOR_URL", "https://tandoor.example.invalid"),
                tandoor_token=os.environ.get("TANDOOR_TOKEN", ""),
                bring_email=os.environ.get("BRING_EMAIL", ""),
                bring_password=os.environ.get("BRING_PASSWORD", ""),
                bring_list_name=os.environ.get("BRING_LIST_NAME", ""),
                bring_list_uuid=os.environ.get("BRING_LIST_UUID", ""),
                owner_only=True,
            )
            config.validate()
            if not (config.bring_list_name or config.bring_list_uuid):
                raise BridgeError("BRING_LIST_NAME or BRING_LIST_UUID is missing.")
            return config
        except (TypeError, ValueError):
            raise BridgeError("Environment variables are invalid.") from None

    @classmethod
    def load(cls, path: Path, require_list: bool = True):
        try:
            raw = json.loads(path.read_text())
            config = cls(**raw)
        except (OSError, ValueError, TypeError):
            raise BridgeError("Configuration is missing or invalid.") from None
        config.validate(require_list)
        return config

    def validate(self, require_list=True):
        for name in ("tandoor_url", "tandoor_token", "bring_email", "bring_password", "tandoor_auth_scheme"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise BridgeError(f"Configuration: {name} is missing.")
        if not isinstance(self.bring_list_name, str):
            raise BridgeError("Invalid Bring list name.")
        if not isinstance(self.bring_list_uuid, str) or (require_list and not (self.bring_list_uuid.strip() or self.bring_list_name.strip())):
            raise BridgeError("Configuration: a Bring list name or UUID is required.")
        if not isinstance(self.bring_list_name, str) or type(self.owner_only) is not bool:
            raise BridgeError("Invalid Bring list or user binding.")
        if type(self.allow_http) is not bool:
            raise BridgeError("allow_http must be true or false.")
        url = urlsplit(self.tandoor_url)
        if (url.scheme not in ("https", "http") or not url.netloc or url.username or url.password
                or url.query or url.fragment):
            raise BridgeError("tandoor_url must be a base URL without credentials or query parameters.")
        if url.scheme == "http" and not self.allow_http:
            raise BridgeError("HTTP requires explicit allow_http=true; HTTPS is the default.")
        if self.tandoor_auth_scheme not in ("Bearer", "Token"):
            raise BridgeError("tandoor_auth_scheme must be Bearer or Token.")
        if any(c in self.tandoor_token for c in "\r\n"):
            raise BridgeError("Invalid Tandoor token.")
        if type(self.poll_seconds) is not int or not 30 <= self.poll_seconds <= 3600:
            raise BridgeError("poll_seconds must be between 30 and 3600.")
        if type(self.request_timeout) is not int or not 5 <= self.request_timeout <= 120:
            raise BridgeError("request_timeout must be between 5 and 120.")
        for values in (self.source_user_ids, self.source_shopping_list_ids):
            if not isinstance(values, list) or any(type(x) is not int or x < 1 for x in values):
                raise BridgeError("Source filters must be lists of positive numeric IDs.")
        self.tandoor_url = self.tandoor_url.rstrip("/")

    def scope(self):
        return {
            "tandoor_url": self.tandoor_url,
            "bring_email": self.bring_email.casefold().strip(),
            "bring_list_uuid": self.bring_list_uuid,
            "bring_list_name": self.bring_list_name,
            "owner_only": self.owner_only,
            "source_user_ids": sorted(self.source_user_ids),
            "source_shopping_list_ids": sorted(self.source_shopping_list_ids),
        }
