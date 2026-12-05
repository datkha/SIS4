"""Observe admitted Pod QoS classes without forcing memory pressure."""

from scripts.highload.runtime import (
    apply_profile,
    get,
    ready_pods,
    record,
    reset_base,
    rollout,
    save_report,
)


def main():
    report = {"result": "running"}
    try:
        reset_base()
        for profile, expected in [
            ("base", "Burstable"),
            ("qos-guaranteed", "Guaranteed"),
            ("qos-best-effort", "BestEffort"),
        ]:
            apply_profile(profile)
            rollout()
            observed = [p["status"].get("qosClass") for p in ready_pods()]
            assert len(observed) == 3 and set(observed) == {expected}, observed
            deployment = get("deployment", "shortener")
            record(
                report,
                profile,
                {
                    "qos": observed,
                    "resources": deployment["spec"]["template"]["spec"]["containers"][0].get(
                        "resources", {}
                    ),
                },
            )
        report["result"] = "pass"
    except Exception as exc:
        report.update(result="fail", error=str(exc))
        raise
    finally:
        save_report("qos", report)
        reset_base()


if __name__ == "__main__":
    main()
