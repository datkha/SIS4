from datetime import UTC, datetime, timedelta, timezone

import pytest

from shortener.domain import CreateCommand, ServiceError, new_code


@pytest.mark.parametrize(
    "url",
    [
        "javascript:alert(1)",
        "ftp://example.com",
        "https://user:pass@example.com",
        "https://example.com/\r\nInjected: x",
        "http://127.0.0.1:8000/another",
        "https://example.com:invalid",
        "https://[invalid",
        "https://example.com/" + "a" * 2048,
    ],
)
def test_rejects_unsafe_or_invalid_urls(url):
    with pytest.raises(ServiceError):
        CreateCommand(url).validate("http://127.0.0.1:8000")


def test_preserves_query_and_path_case():
    command = CreateCommand("https://example.com/Article?b=2&a=1")
    command.validate("http://short.example")
    assert command.url == "https://example.com/Article?b=2&a=1"


def test_equivalent_timezone_has_same_fingerprint():
    expiry = datetime.now(UTC) + timedelta(days=1)
    first = CreateCommand("https://example.com", expiry)
    second = CreateCommand("https://example.com", expiry.astimezone(timezone(timedelta(hours=5))))
    assert first.fingerprint() == second.fingerprint()


def test_code_uses_eight_base62_characters():
    code = new_code()
    assert len(code) == 8 and code.isascii() and code.isalnum()


def test_expiry_requires_timezone():
    with pytest.raises(ServiceError, match="timezone"):
        CreateCommand("https://example.com", datetime(2030, 1, 1)).validate("http://short.example")
