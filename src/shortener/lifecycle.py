"""Readiness drain marker shared with Kubernetes' preStop process."""

from pathlib import Path


class DrainState:
    def __init__(self, marker: str):
        self.marker = Path(marker)

    @property
    def draining(self) -> bool:
        return self.marker.exists()

    def reset(self) -> None:
        # An emptyDir survives a container restart inside the same Pod.
        self.marker.unlink(missing_ok=True)

    def begin(self) -> None:
        self.marker.parent.mkdir(parents=True, exist_ok=True)
        self.marker.touch()
