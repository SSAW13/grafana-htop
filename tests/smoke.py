"""Install twice under a temporary user profile and start the real monitoring stack."""

import argparse
import json
import os
from pathlib import Path
import platform
import shlex
import subprocess
import tempfile
import time
import urllib.parse
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
WIN = os.name == "nt"
HTTP = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def get(url):
    with HTTP.open(url, timeout=5) as response:
        return json.load(response)


def wait_ready(port):
    for _ in range(120):
        try:
            base = f"http://localhost:{port}"
            dash = get(base + "/api/dashboards/uid/fedora-htop")["dashboard"]
            for uid in ("local-host", "local-pids"):
                if get(base + "/api/datasources/uid/" + uid + "/health")["status"] != "OK":
                    raise ValueError(uid)
            return dash
        except (OSError, ValueError, KeyError) as e:
            error = e
            time.sleep(1)
    raise RuntimeError(f"Grafana failed its readiness check: {error}")


def check(offset):
    dash = wait_ready(3000 + offset)
    assert dash["refresh"] == "1s" and len(dash["panels"]) >= 18
    time.sleep(7)
    for panel in dash["panels"]:
        for target in panel["targets"]:
            live = target["datasource"]["uid"] == "local-pids"
            port = (9256 if live else 9090) + offset
            query = target["expr"].replace("$__rate_interval", "5s")
            response = get(
                f"http://127.0.0.1:{port}/api/v1/query?" + urllib.parse.urlencode({"query": query})
            )
            assert response["status"] == "success", panel["title"]
            rows = response["data"]["result"]
            if panel["id"] in (1, 2, 4, 5, 7, 13):
                assert rows, panel["title"]
            if live:
                assert "pid" in rows[0]["metric"] and "command" in rows[0]["metric"]
                assert "cmdline" not in rows[0]["metric"]
    up = get(f"http://127.0.0.1:{9090 + offset}/api/v1/query?query=up")["data"]["result"]
    assert len(up) == (1 if WIN else 2) and all(t["value"][1] == "1" for t in up)
    return len(dash["panels"])


def smoke(home, seed, offset, installer):
    env = dict(
        os.environ,
        HOME=str(home),
        LOCALAPPDATA=str(home),
        APPDATA=str(home / "roaming"),
        CI="true",
        NO_PROXY="127.0.0.1,localhost",
        no_proxy="127.0.0.1,localhost",
    )
    app = home / ("htop-grafana" if WIN else ".local/share/htop-grafana")
    cfg = app / "config" if WIN else home / ".config/htop-grafana"
    if seed:
        (app / "bin").mkdir(parents=True)
        for rel in ("grafana", "bin/prometheus", "bin/promtool", "bin/node_exporter"):
            (app / rel).symlink_to((seed / rel).resolve())
    if installer:
        # Keep loopback working, but fail any package download in either bootstrap.
        for key in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"):
            env[key] = env[key.lower()] = "http://127.0.0.1:1"
        cmd = [str(installer.resolve()), "--no-start"]
    elif WIN:
        cmd = ["cmd.exe", "/d", "/c", "install.cmd", "--no-start"]
    else:
        cmd = ["bash", "./install.sh", "--no-start"]
    subprocess.run(cmd, env=env, cwd=ROOT, check=True)
    keys = [cfg / "admin-password", cfg / "secret"]
    originals = [p.read_bytes() for p in keys]
    assert all(len(s) == 48 for s in originals) and originals[0] != originals[1]
    if not WIN:
        assert all(p.stat().st_mode & 0o077 == 0 for p in keys)
        if installer:
            python = app / "python/bin/python3"
            assert os.access(python, os.X_OK)
            unit = home / ".config/systemd/user/htop-processes.service"
            assert f"ExecStart={python} -I " in unit.read_text()
    elif installer:
        assert (app / "python-3.14.6/python.exe").is_file()
    subprocess.run(cmd, env=env, cwd=ROOT, check=True)
    assert originals == [p.read_bytes() for p in keys]
    if WIN:
        # Use the packaged psutil and the installed supervisor for the tree test.
        subprocess.run(
            [
                str(app / "python-3.14.6/python.exe"),
                "-B",
                "-X",
                "utf8",
                str(ROOT / "tests/test_shutdown.py"),
                "-v",
            ],
            cwd=app,
            env=env,
            check=True,
            timeout=60,
        )
    units = home / ".config/systemd/user"
    if offset:
        assert not WIN
        files = [
            cfg / "grafana.ini",
            cfg / "prometheus.yml",
            cfg / "provisioning/datasources/local.yaml",
            app / "bin/live.py",
            *units.glob("*.service"),
        ]
        for f in files:
            text = f.read_text()
            for port in (3000, 9090, 9100, 9256):
                text = text.replace(str(port), str(port + offset))
            f.write_text(text)
    processes = []
    with (home / "test.log").open("wb") as out:
        try:
            if WIN:
                commands = [
                    [
                        str(app / "python-3.14.6/python.exe"),
                        "-X",
                        "utf8",
                        str(app / "bin/windows_monitor.py"),
                    ]
                ]
            else:
                commands = [
                    shlex.split(line.split("=", 1)[1])
                    for unit in units.glob("*.service")
                    for line in unit.read_text().splitlines()
                    if line.startswith("ExecStart=")
                ]
                assert len(commands) == 4
            for command in commands:
                processes.append(
                    subprocess.Popen(command, env=env, cwd=app, stdout=out, stderr=out)
                )
            count = check(offset)
            print(f"Verified {count} panels, both sources and all targets", flush=True)
        finally:
            if WIN and processes:
                (app / "state/stop").touch()
                supervisor = processes[0]
                try:
                    code = supervisor.wait(timeout=35)
                except subprocess.TimeoutExpired:
                    supervisor.kill()
                    supervisor.wait(timeout=10)
                    raise
                if code:
                    raise RuntimeError(f"Windows supervisor exited with status {code}")
            else:
                for proc in reversed(processes):
                    if proc.poll() is None:
                        proc.terminate()
                        proc.wait(timeout=30)


def cleanup_profile(profile):
    # Windows may release an executable a little after its process has exited.
    # Retry only temporary access/sharing errors. Never turn a leak into success.
    for attempt in range(7):
        try:
            profile.cleanup()
            return
        except OSError as exc:
            if not WIN or getattr(exc, "winerror", None) not in (5, 32, 33) or attempt == 6:
                raise
            print(f"Waiting for Windows to release {exc.filename} ({attempt + 1}/6)", flush=True)
            time.sleep(0.2 * 2**attempt)


def run_test(seed, offset, installer):
    profile = tempfile.TemporaryDirectory(prefix="htop-ci-")
    home = Path(profile.name)
    try:
        smoke(home, seed, offset, installer)
    except Exception:
        for log in (home / "test.log", home / "htop-grafana/state/monitor.log"):
            if log.exists():
                print(log.read_text(encoding="utf-8", errors="replace")[-3500:])
        raise
    finally:
        cleanup_profile(profile)
    if home.exists():
        raise RuntimeError(f"Temporary profile still exists: {home}")
    print("OK:", platform.platform(), "monitor stopped, temporary profile removed")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--seed", type=Path, help="Reuse verified Linux binaries instead of downloading"
    )
    parser.add_argument("--offset", type=int, default=0, help="Shift test ports on Linux")
    parser.add_argument("--installer", type=Path, help="Test the compiled release installer")
    args = parser.parse_args()
    run_test(args.seed, args.offset, args.installer)
