"""Temporarily stop this project's local containers and verify fallback behavior.

Run only against the local Compose demonstration. Every stopped service is restarted in finally.
"""

import json
import os
import subprocess
import time
from datetime import datetime
from pathlib import Path
from uuid import uuid4
from zoneinfo import ZoneInfo

import httpx


def compose(*arguments: str) -> None:
    subprocess.run(["docker", "compose", *arguments], check=True, capture_output=True, text=True)


def main():
    checks = []
    with httpx.Client(base_url="http://127.0.0.1:8000", timeout=2) as http:
        response = http.post(
            "/api/v1/links",
            json={"url": "https://example.com/failure-demo"},
            headers={
                "Authorization": f"Bearer {os.getenv('API_KEY', 'local-demo-key')}",
                "Idempotency-Key": str(uuid4()),
            },
        )
        response.raise_for_status()
        code = response.json()["code"]
        path = f"/api/v1/links/{code}"
        (http.get(path)).raise_for_status()

        try:
            compose("stop", "redis")
            result = http.get(path)
            assert result.status_code == 200
            checks.append(
                {"fault": "Redis container stopped", "result": "DB fallback returned 200"}
            )
        finally:
            compose("up", "-d", "--wait", "redis")

        (http.get(path)).raise_for_status()  # Rebuild the actual Redis cache after restart.
        try:
            compose("stop", "postgres")
            cached = http.get(path)
            missing = http.get("/api/v1/links/zzzzzzzz")
            assert cached.status_code == 200
            assert missing.status_code == 503
            checks.append({"fault": "PostgreSQL container stopped", "cached": 200, "uncached": 503})
        finally:
            compose("up", "-d", "--wait", "postgres")

        deadline = time.monotonic() + 15
        while http.get("/health/ready").status_code != 200:
            if time.monotonic() >= deadline:
                raise RuntimeError("Database pool did not recover after restart")
            time.sleep(0.2)
        checks.append({"fault": "Recovered dependencies", "readiness": 200})

    output = Path("benchmarks/results/failure-smoke.json")
    output.write_text(
        json.dumps(
            {"measured_at": datetime.now(ZoneInfo("Asia/Almaty")).isoformat(), "checks": checks},
            indent=2,
        )
    )
    print(json.dumps(checks, indent=2))


if __name__ == "__main__":
    main()
