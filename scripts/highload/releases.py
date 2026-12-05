"""Exercise release routing and record observed build IDs and request errors."""

from scripts.highload.runtime import (
    apply_profile,
    build_distribution,
    get,
    record,
    reset_base,
    rollout,
    save_report,
    wait_for,
)


def wait_build(build):
    return wait_for(
        lambda: build_distribution(10) == {build: 10}, f"only {build} traffic", seconds=60
    )


def wait_ingress_settled():
    def settled():
        pods = get("pods", selector="app=traefik")["items"]
        return len(pods) == 1 and not pods[0]["metadata"].get("deletionTimestamp")

    # Deployment readiness can precede removal of the old controller Pod.
    # Measure the canary distribution after that transition, not during it.
    wait_for(settled, "old ingress controller Pod to finish", seconds=90)
    wait_for(lambda: sum(build_distribution(10).values()) == 10, "ingress routing", seconds=60)


def main():
    report = {
        "result": "running",
        "scope": "image build marker changes; same functional application code",
    }
    try:
        reset_base()
        wait_build("v1")
        apply_profile("rolling-v2")
        rollout()
        wait_build("v2")
        sets = get("rs", selector="app=shortener,track=stable")["items"]
        assert len(sets) >= 2
        record(report, "rolling", {"builds": build_distribution(), "replica_sets": len(sets)})

        reset_base()
        apply_profile("blue-green")
        rollout("shortener", 3)
        rollout("shortener-green", 3)
        wait_build("v1")
        record(report, "blue_green_prepared", {"blue_ready": 3, "green_ready": 3, "active": "blue"})
        apply_profile("blue-green-green")
        wait_build("v2")
        record(
            report,
            "blue_green_switch",
            {"selector": get("service", "shortener")["spec"]["selector"]},
        )
        apply_profile("blue-green")
        wait_build("v1")
        record(report, "blue_green_rollback", {"active": "blue"})

        reset_base()
        apply_profile("canary-10")
        rollout("shortener-canary", 1)
        rollout("traefik", 1)
        wait_ingress_settled()
        distribution = build_distribution(200)
        assert set(distribution) == {"v1", "v2"}, distribution
        fraction = distribution["v2"] / sum(distribution.values())
        assert 0.02 <= fraction <= 0.25, distribution
        record(report, "canary_90_10", {"observed": distribution, "observed_v2_fraction": fraction})
        apply_profile("canary-100")
        rollout("traefik", 1)
        wait_ingress_settled()
        wait_build("v2")
        record(report, "canary_promotion", {"builds": build_distribution()})
        reset_base()
        wait_build("v1")
        record(report, "canary_rollback", {"builds": build_distribution()})
        report["result"] = "pass"
    except Exception as exc:
        report.update(result="fail", error=str(exc))
        raise
    finally:
        save_report("releases", report)
        reset_base()


if __name__ == "__main__":
    main()
