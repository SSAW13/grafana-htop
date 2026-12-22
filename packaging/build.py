"""Cross-build two online installers from a fixed list of tracked inputs."""

import argparse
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


def build(target, dest, tag):
    with tempfile.TemporaryDirectory(prefix="ght-build-") as directory:
        stage = Path(directory)
        shutil.copyfile(ROOT / "packaging/launcher.go", stage / "main.go")
        for name in COMMON + INPUTS[target]:
            # For an existing release use its original files, never a later main.
            if tag:
                data = subprocess.check_output(
                    ["git", "show", f"refs/tags/{tag}:{name}"], cwd=ROOT
                )
            else:
                data = (ROOT / name).read_bytes()
            data = data.replace(b"\r\n", b"\n")
            if name.endswith(".cmd"):
                data = data.replace(b"\n", b"\r\n")
            path = stage / "payload" / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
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
    args = parser.parse_args()
    if args.tag and not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+(?:-[A-Za-z0-9.-]+)?", args.tag):
        parser.error("Expected a release tag, e.g. v1.0.1")
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=True)
    hashes = []
    for target, ext in (("linux", "run"), ("windows", "exe")):
        dest = out / f"grafana-htop-{target}-amd64.{ext}"
        build(target, dest, args.tag)
        hashes.append(f"{sha256(dest.read_bytes()).hexdigest()}  {dest.name}\n")
        print("Built", dest, flush=True)
    (out / "SHA256SUMS").write_bytes("".join(hashes).encode("ascii"))


if __name__ == "__main__":
    main()
