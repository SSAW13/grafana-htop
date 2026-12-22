"""Per-user Windows supervisor. The stop file requests shutdown."""

import msvcrt
import os
from pathlib import Path
import subprocess
import sys
import time
import traceback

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


def run(log):
    os.environ["NO_PROXY"] = "127.0.0.1,localhost"
    children = {}
    try:
        while not STOP.exists():
            for i, args in enumerate(SERVICES):
                if i not in children or children[i].poll() is not None:
                    children[i] = subprocess.Popen(
                        args,
                        cwd=ROOT,
                        stdin=subprocess.DEVNULL,
                        stdout=log,
                        stderr=log,
                        creationflags=subprocess.CREATE_NO_WINDOW,
                    )
            time.sleep(2)
    finally:
        for proc in reversed(list(children.values())):
            if proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=15)


if __name__ == "__main__":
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
