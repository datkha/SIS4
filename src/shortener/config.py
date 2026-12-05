import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    database_url: str = "postgresql://shortener:shortener@127.0.0.1:55432/shortener"
    redis_url: str = "redis://127.0.0.1:56379/0"
    short_base_url: str = "http://127.0.0.1:8000"
    api_key: str = "local-demo-key"
    owner_id: int = 42
    http_host: str = "127.0.0.1"
    http_port: int = 8000
    grpc_host: str = "127.0.0.1"
    grpc_port: int = 50051
    request_timeout_ms: int = 1000
    db_statement_timeout_ms: int = 500
    cache_timeout_ms: int = 30
    counter_flush_seconds: float = 1.0
    drain_file: str = "/tmp/shortener-draining"
    drain_seconds: float = 5.0
    shutdown_timeout_seconds: int = 8
    enable_lab_endpoints: bool = False
    lab_iterations: int = 50000

    @classmethod
    def from_env(cls) -> "Settings":
        defaults = cls()
        values = {}
        for name in cls.__dataclass_fields__:
            default = getattr(defaults, name)
            raw = os.getenv(name.upper())
            if raw is None:
                values[name] = default
            elif isinstance(default, bool):
                if raw.lower() not in {"true", "false", "1", "0"}:
                    raise ValueError(f"{name.upper()} must be true, false, 1 or 0")
                values[name] = raw.lower() in {"true", "1"}
            else:
                values[name] = type(default)(raw)
        settings = cls(**values)
        if not 1 <= settings.lab_iterations <= 200000:
            raise ValueError("LAB_ITERATIONS must be between 1 and 200000")
        if not 0 <= settings.drain_seconds <= 10:
            raise ValueError("DRAIN_SECONDS must be between 0 and 10")
        return settings
