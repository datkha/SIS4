"""Install a checksummed kind binary in this project's ignored .local folder."""

import hashlib
import platform
import urllib.request
from pathlib import Path

root = Path(__file__).resolve().parents[2]
system = {"Darwin": "darwin", "Linux": "linux"}.get(platform.system())
architecture = {"arm64": "arm64", "aarch64": "arm64", "x86_64": "amd64"}.get(platform.machine())
if not system or not architecture:
    raise SystemExit("Install kind v0.31.0 for your platform and set KIND_BIN to its path")
url = (
    "https://github.com/kubernetes-sigs/kind/releases/download/v0.31.0/"
    f"kind-{system}-{architecture}"
)
with urllib.request.urlopen(url, timeout=60) as response:
    binary = response.read()
with urllib.request.urlopen(url + ".sha256sum", timeout=30) as response:
    expected = response.read().decode().split()[0]
if hashlib.sha256(binary).hexdigest() != expected:
    raise SystemExit("kind download failed SHA-256 verification")
destination = root / ".local/bin/kind"
destination.parent.mkdir(parents=True, exist_ok=True)
destination.write_bytes(binary)
destination.chmod(0o755)
print(f"Installed verified kind v0.31.0: {destination}")
