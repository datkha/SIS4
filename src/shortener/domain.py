import hashlib
import json
import re
import secrets
import string
from dataclasses import dataclass
from datetime import UTC, datetime
from urllib.parse import urlsplit


class ServiceError(Exception):
    def __init__(self, code: str, message: str, status: int):
        super().__init__(message)
        self.code, self.message, self.status = code, message, status


def iso_time(value: datetime) -> str:
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def validate_code(code: str) -> None:
    if not re.fullmatch(r"[A-Za-z0-9]{8}", code):
        raise ServiceError("NOT_FOUND", "Unknown short code", 404)


def new_code() -> str:
    return "".join(secrets.choice(string.ascii_letters + string.digits) for _ in range(8))


@dataclass(frozen=True)
class CreateCommand:
    url: str
    expires_at: datetime | None = None

    def validate(self, short_base_url: str, *, require_future: bool = True) -> None:
        try:
            parsed = urlsplit(self.url)
            # Force hostname and port validation, including malformed bracketed IPv6.
            hostname = parsed.hostname
            _ = parsed.port
            own_host = urlsplit(short_base_url).hostname
        except ValueError as exc:
            raise ServiceError("INVALID_URL", "Malformed URL", 400) from exc
        if (
            parsed.scheme not in {"http", "https"}
            or not hostname
            or parsed.username is not None
            or parsed.password is not None
            or hostname.lower() == own_host
            or any(char.isspace() or ord(char) < 32 or ord(char) == 127 for char in self.url)
            or len(self.url.encode()) > 2048
        ):
            raise ServiceError("INVALID_URL", "An external absolute HTTP(S) URL is required", 400)
        if self.expires_at is not None:
            if self.expires_at.tzinfo is None:
                raise ServiceError("INVALID_EXPIRY", "Expiration requires a timezone", 400)
            if require_future and self.expires_at <= datetime.now(UTC):
                raise ServiceError("INVALID_EXPIRY", "Expiration must be in the future", 400)

    def fingerprint(self) -> str:
        body = {
            "url": self.url,
            "expires_at": iso_time(self.expires_at) if self.expires_at else None,
        }
        return hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()


@dataclass(frozen=True)
class Link:
    code: str
    target_url: str
    owner_id: int
    created_at: datetime
    expires_at: datetime | None

    def public(self, base_url: str) -> dict:
        return {
            "code": self.code,
            "short_url": f"{base_url.rstrip('/')}/{self.code}",
            "url": self.target_url,
            "created_at": iso_time(self.created_at),
            "expires_at": iso_time(self.expires_at) if self.expires_at else None,
        }
