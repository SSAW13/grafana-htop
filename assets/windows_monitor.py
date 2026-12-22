"""Per-user Windows supervisor. The stop file requests shutdown."""

import os
from pathlib import Path
import subprocess
import sys
import time
import traceback

# Embedded Python does not add the script directory to sys.path.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import psutil

ROOT = Path(__file__).resolve().parents[1]
STATE = ROOT / "state"
STOP = STATE / "stop"
SERVICES = [
    [sys.executable, "-X", "utf8", ROOT / "bin/live.py"],
    [
        ROOT / "bin/prometheus.exe",
        "--config.file=config/prometheus.yml",
        "--storage.tsdb.path=state/prometheus",
        "--web.listen-address=127.0.0.1:9090",
        "--query.max-concurrency=6",
        "--log.level=warn",
    ],
    [
        ROOT / "grafana/bin/grafana.exe",
        "server",
        "--homepath=" + str(ROOT / "grafana"),
        "--config=" + str(ROOT / "config/grafana.ini"),
    ],
]


def stop_services(services):
    """Stop only this supervisor's services and their plugin processes."""
    roots = [proc for proc in services if proc.poll() is None]
    # Once Grafana exits its plugins cannot be discovered by parent PID.
    plugins = set()
    for proc in roots:
        try:
            plugins.update(proc.children(recursive=True))
        except psutil.NoSuchProcess:
            pass

    for proc in roots:
        try:
            proc.terminate()
        except psutil.NoSuchProcess:
            pass

    # Let plugins exit when their connection to Grafana closes. A plugin that
    # stays alive holds its .exe open on Windows and blocks upgrades and cleanup.
    _, alive = psutil.wait_procs([*roots, *plugins], timeout=3)
    for proc in alive:
        try:
            proc.kill()
        except psutil.NoSuchProcess:
            pass
    _, alive = psutil.wait_procs(alive, timeout=10)
    if alive:
        raise RuntimeError(f"Monitor processes still running: {[p.pid for p in alive]}")


def run(log):
    os.environ["NO_PROXY"] = "127.0.0.1,localhost"
    children = {}
    try:
        while not STOP.exists():
            for i, args in enumerate(SERVICES):
                if i not in children or children[i].poll() is not None:
                    children[i] = psutil.Popen(
                        args,
                        cwd=ROOT,
                        stdin=subprocess.DEVNULL,
                        stdout=log,
                        stderr=log,
                        creationflags=subprocess.CREATE_NO_WINDOW,
                    )
            time.sleep(2)
    finally:
        stop_services(reversed(children.values()))


if __name__ == "__main__":
    import msvcrt

    with (STATE / "supervisor.lock").open("a+b") as lock:
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            sys.exit(0)
        STOP.unlink(missing_ok=True)
        path = STATE / "monitor.log"
        if path.exists() and path.stat().st_size > 5 * 1024**2:
            path.replace(STATE / "monitor.old.log")
        with path.open("a", encoding="utf-8") as log:
            try:
                run(log)
            except Exception:
                traceback.print_exc(file=log)
                raise
