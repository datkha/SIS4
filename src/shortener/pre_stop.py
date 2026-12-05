"""Withdraw readiness before SIGTERM without an exposed administrative route."""

import time

from shortener.config import Settings
from shortener.lifecycle import DrainState


def main() -> None:
    settings = Settings.from_env()
    DrainState(settings.drain_file).begin()
    print("Readiness drain started; waiting for endpoint propagation", flush=True)
    time.sleep(settings.drain_seconds)


if __name__ == "__main__":
    main()
