"""Cross-build self-contained offline installers from a fixed list of tracked inputs."""

import argparse
import json
from hashlib import sha256
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
COMMON = (
    "install.py", "assets/live.py", "config/grafana.ini", "config/htop.json",
    "config/provisioning/dashboards/local.yaml", "config/provisioning/datasources/local.yaml",
)
INPUTS = {
    "linux": (
        "install.sh", "versions.json", "config/prometheus.yml", "assets/linux_metrics.py",
        "assets/open-monitor", "assets/monitor.svg", "assets/htop-grafana.desktop",
        "systemd/htop-monitor.target", "systemd/htop-node.service",
        "systemd/htop-processes.service", "systemd/htop-prometheus.service",
        "systemd/htop-grafana.service",
    ),
    "windows": (
        "install.cmd", "windows.json", "config/prometheus-windows.yml",
        "assets/windows_metrics.py", "assets/windows_monitor.py",
        "assets/open.cmd", "assets/start.cmd", "assets/stop.cmd",
    ),
}


def digest(path):
    h = sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def source(name, tag):
    if tag:
        return subprocess.check_output(["git", "show", f"refs/tags/{tag}:{name}"], cwd=ROOT)
    return (ROOT / name).read_bytes()


def fetch(spec, dest, cache):
    cached = cache / dest.name if cache else None
    if cached and cached.is_file():
        shutil.copyfile(cached, dest)
    else:
        print("Fetching", dest.name, flush=True)
        subprocess.run(
            ["curl", "-fsSL", "--proto", "=https", "--retry", "4", "--connect-timeout", "30",
             "--output", str(dest), spec["url"]], check=True,
        )
    if digest(dest) != spec["sha256"]:
        raise ValueError(f"SHA-256 mismatch: {dest.name}")
    if cached and not cached.exists():
        cached.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(dest, cached)


def bundle(target, payload, tag, cache):
    packages = payload / "packages"
    packages.mkdir()
    manifest = "windows.json" if target == "windows" else "versions.json"
    runtime = json.loads(source("packaging/runtimes.json", tag))[target]
    if target == "windows" and runtime["sha256"] not in (payload / "install.cmd").read_text():
        raise ValueError("Python checksum differs from install.cmd")
    fetch(runtime, packages / runtime["filename"], cache)
    if target == "linux":
        (packages / "python.sha256").write_bytes(
            (runtime["sha256"] + "  packages/python.tar.gz\n").encode("ascii")
        )
    for spec in json.loads((payload / manifest).read_bytes()).values():
        filename = spec["url"].rsplit("/", 1)[1]
        fetch(spec, packages / filename, cache)


def build(target, dest, tag, cache):
    with tempfile.TemporaryDirectory(prefix="ght-build-") as directory:
        stage = Path(directory)
        shutil.copyfile(ROOT / "packaging/launcher.go", stage / "main.go")
        for name in COMMON + INPUTS[target]:
            data = source(name, tag).replace(b"\r\n", b"\n")
            if name.endswith(".cmd"):
                data = data.replace(b"\n", b"\r\n")
            path = stage / "payload" / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        bundle(target, stage / "payload", tag, cache)
        env = dict(os.environ, GOOS=target, GOARCH="amd64", CGO_ENABLED="0", GOWORK="off")
        subprocess.run(
            ["go", "build", "-trimpath", "-buildvcs=false",
             "-ldflags", f"-s -w -X main.version={tag or 'dev'}",
             "-o", str(dest), "main.go"], check=True, cwd=stage, env=env,
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tag", help="Package the installer sources from an existing vX.Y.Z tag")
    parser.add_argument("--output", type=Path, default=ROOT / "dist")
    parser.add_argument("--target", choices=("linux", "windows"), help="Build one platform only")
    parser.add_argument("--cache", type=Path, help="Reuse packages after checking their SHA-256")
    args = parser.parse_args()
    if args.tag and not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+(?:-[A-Za-z0-9.-]+)?", args.tag):
        parser.error("Expected a release tag, e.g. v1.0.1")
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=True)
    hashes = []
    for target, ext in (("linux", "run"), ("windows", "exe")):
        if args.target and args.target != target:
            continue
        dest = out / f"grafana-htop-{target}-amd64.{ext}"
        build(target, dest, args.tag, args.cache)
        hashes.append(f"{digest(dest)}  {dest.name}\n")
        print("Built", dest, dest.stat().st_size, "bytes", flush=True)
    (out / "SHA256SUMS").write_bytes("".join(hashes).encode("ascii"))


if __name__ == "__main__":
    main()
