"""`fetch-pi` downloads the pinned Pi release and checks it; `stage` copies an extensions build."""

import hashlib
import io
import platform
import shutil
import tarfile
import urllib.request
from pathlib import Path

PI_TAG = "v0.13.9"
DOWNLOAD = f"https://github.com/yannelli/pi-rust/releases/download/{PI_TAG}"
# SHA-256 of the published archives, from the release API digests and SHA256SUMS on 2026-12-24.
PINNED = {
    "aarch64": ("aarch64-unknown-linux-musl", "c28f7fb2dffa6fb84e2e3c2f96127c1ccfe4f14c807d49cc5d02ada87421b4ba"),
    "x86_64": ("x86_64-unknown-linux-musl", "db3a0e20f8be679af0f7724a97125868160261367b982ca9f461a5051a521cc0"),
}
LIMIT = 128 << 20


def fetch(url: str) -> bytes:
    with urllib.request.urlopen(url, timeout=120) as response:
        if not response.geturl().startswith("https://"):
            raise RuntimeError(f"{url} redirected off HTTPS")
        data = response.read(LIMIT + 1)
    if len(data) > LIMIT:
        raise RuntimeError(f"{url} is larger than {LIMIT} bytes")
    return data


def fetch_pi(args) -> int:
    if platform.system() != "Linux" or platform.machine() not in PINNED:
        raise RuntimeError(f"no pinned Pi build for {platform.system()} {platform.machine()}")
    target, digest = PINNED[platform.machine()]
    name = f"pi-{PI_TAG}-{target}.tar.gz"
    data = fetch(f"{DOWNLOAD}/{name}")
    actual = hashlib.sha256(data).hexdigest()
    if actual != digest:
        raise RuntimeError(f"{name} has sha256 {actual}, expected {digest}")
    sums = fetch(f"{DOWNLOAD}/SHA256SUMS").decode()
    if f"{digest}  {name}" not in sums.splitlines():
        raise RuntimeError(f"SHA256SUMS of {PI_TAG} does not list {digest} for {name}")
    member = f"pi-{PI_TAG}-{target}/pi"
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as archive:
        entry = archive.getmember(member)
        if not entry.isreg():
            raise RuntimeError(f"{member} is not a regular file")
        binary = archive.extractfile(entry).read()
    args.dest.mkdir(parents=True, exist_ok=True)
    out = args.dest / "pi"
    out.write_bytes(binary)
    out.chmod(0o755)
    print(out)
    return 0


def stage(args) -> int:
    """Copies the dispatchers and the catalog they were built with, so `run` can map extensions."""
    built = args.checkout / "target" / args.target / args.profile if args.target else args.checkout / "target" / args.profile
    binaries = [built / "pi-rust-ext", built / "pi-rust-ext-extra"]
    if not binaries[0].is_file():
        raise RuntimeError(f"{binaries[0]} does not exist; build pi-rust-ext first")
    args.dest.mkdir(parents=True, exist_ok=True)
    for path in [*filter(Path.is_file, binaries), args.checkout / "marketplace.json"]:
        shutil.copy2(path, args.dest / path.name)
    print(args.dest)
    return 0


def add_parsers(sub) -> None:
    pi = sub.add_parser("fetch-pi", help=f"download and verify Pi {PI_TAG} for this Linux machine")
    pi.add_argument("dest", type=Path, help="directory for the pi binary")
    pi.set_defaults(func=fetch_pi)
    build = sub.add_parser("stage", help="copy a pi-rust-extensions build into a build directory")
    build.add_argument("checkout", type=Path, help="pi-rust-extensions checkout after `cargo build -p pi-rust-ext --bins`")
    build.add_argument("dest", type=Path, help="build directory; its name labels the build in reports")
    build.add_argument("--profile", default="release", help="target subdirectory: release (default) or debug")
    build.add_argument("--target", help="target triple for cross builds, such as aarch64-unknown-linux-musl")
    build.set_defaults(func=stage)
