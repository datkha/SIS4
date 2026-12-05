"""Restore a real pg_dump into a disposable database and verify a known fixture."""

import time
from uuid import uuid4

from scripts.highload.runtime import NS, ROOT, kubectl, record, request, reset_base, save_report


def main():
    report = {
        "result": "running",
        "scope": "logical backup restore, not database failover or a measured RPO",
    }
    restore_database = "restore_check_" + uuid4().hex[:12]
    created_database = False
    try:
        reset_base()
        target = "https://example.com/backup-" + uuid4().hex
        status, data = request(
            "/api/v1/links", method="POST", body={"url": target}, idempotency_key=uuid4().hex
        )
        assert status == 201, (status, data)
        dump = kubectl(
            "-n",
            NS,
            "exec",
            "postgres-0",
            "--",
            "pg_dump",
            "-U",
            "shortener",
            "-d",
            "shortener",
            "--format=custom",
            "--no-owner",
            stdin=b"",
        )
        path = ROOT / ".local/backup.dump"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(dump)
        started = time.monotonic()
        kubectl(
            "-n", NS, "exec", "postgres-0", "--", "createdb", "-U", "shortener", restore_database
        )
        created_database = True
        kubectl(
            "-n",
            NS,
            "exec",
            "-i",
            "postgres-0",
            "--",
            "pg_restore",
            "-U",
            "shortener",
            "-d",
            restore_database,
            "--no-owner",
            "--exit-on-error",
            stdin=dump,
        )
        # Generated fixture codes are checked before constructing this diagnostic SQL.
        code = data["code"]
        assert len(code) == 8 and code.isascii() and code.isalnum(), code
        sql = f"SELECT target_url FROM links WHERE code='{code}';"
        restored = kubectl(
            "-n",
            NS,
            "exec",
            "postgres-0",
            "--",
            "psql",
            "-U",
            "shortener",
            "-d",
            restore_database,
            "-Atc",
            sql,
        )
        assert restored == target, restored
        record(
            report,
            "backup_restored_into_separate_database",
            {
                "dump_bytes": len(dump),
                "fixture_code": code,
                "restore_check_elapsed_s": time.monotonic() - started,
                "source_database_overwritten": False,
            },
        )
        report["result"] = "pass"
    except Exception as exc:
        report.update(result="fail", error=str(exc))
        raise
    finally:
        save_report("database-backup", report)
        if created_database:
            kubectl(
                "-n", NS, "exec", "postgres-0", "--", "dropdb", "-U", "shortener", restore_database
            )


if __name__ == "__main__":
    main()
