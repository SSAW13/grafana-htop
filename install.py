"""Install the local dashboard as the current user. Standard library only."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile

SRC = Path(__file__).resolve().parent
WIN = os.name == "nt"
OFFLINE = os.environ.get("GHT_OFFLINE") == "1"
HOME = Path.home()
APP = (
    Path(os.environ["LOCALAPPDATA"]) / "htop-grafana" if WIN else HOME / ".local/share/htop-grafana"
)
CFG = APP / "config" if WIN else HOME / ".config/htop-grafana"
STATE = APP / "state" if WIN else HOME / ".local/state/htop-grafana"
UNITS = HOME / ".config/systemd/user"
TARGET = "htop-monitor.target"
BACKUP = STATE / "backups" / time.strftime("%Y%m%d-%H%M%S")
URL = "http://localhost:3000/d/fedora-htop/monitor?orgId=1&kiosk"
EXE = ".exe" if WIN else ""
SYSTEMCTL = ["systemctl", "--user"]


def read(path):
    return path.read_text(encoding="utf-8")


def sha(path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def write(path, content, executable=False):
    """Replace only changed files and keep a copy of the previous revision."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.suffix == ".cmd":
        content = content.replace("\r\n", "\n").replace("\n", "\r\n")
    data = content.encode("utf-8")
    if path.is_file() and path.read_bytes() == data:
        if executable and not WIN:
            path.chmod(0o700)
        return False
    if path.exists():
        save = BACKUP / path.parent.name / path.name
        save.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, save)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as out:
        out.write(data)
        tmp = Path(out.name)
    if executable and not WIN:
        tmp.chmod(0o700)
    tmp.replace(path)
    return True


def download(spec, destination):
    print("Downloading", spec["url"].rsplit("/", 1)[1], flush=True)
    subprocess.run(
        [
            "curl" + EXE,
            "-fL",
            "--proto",
            "=https",
            "--retry",
            "4",
            "--connect-timeout",
            "30",
            "--speed-limit",
            "1024",
            "--speed-time",
            "90",
            "-o",
            str(destination),
            spec["url"],
        ],
        check=True,
    )
    if sha(destination) != spec["sha256"]:
        raise ValueError("SHA-256 mismatch: " + spec["url"])


def package_archive(spec, tmp):
    filename = spec["url"].rsplit("/", 1)[1]
    if OFFLINE:
        archive = SRC / "packages" / filename
        if not archive.is_file() or sha(archive) != spec["sha256"]:
            raise ValueError(f"Missing or corrupt embedded package: {filename}")
        print("Verified offline:", filename, flush=True)
        return archive
    archive = tmp / filename
    download(spec, archive)
    return archive


def installed(base, name, spec):
    if name == "grafana" and not all(
        (base / "grafana" / p).exists() for p in ("public/build", "conf/defaults.ini")
    ):
        return False
    if "binaries" in spec:
        return all(
            (base / p).is_file() and os.access(base / p, os.X_OK) and sha(base / p) == digest
            for p, digest in spec["binaries"].items()
        )
    stamp = base / ("." + name + ".sha256")
    return (
        stamp.exists()
        and read(stamp) == spec["sha256"]
        and all((base / p).is_file() for p in spec["files"])
    )


def prepare(tmp):
    """Stage verified packages before touching a running installation."""
    manifest = json.loads(read(SRC / ("windows.json" if WIN else "versions.json")))
    changes = []
    (tmp / "bin").mkdir()
    for name, spec in manifest.items():
        if installed(APP, name, spec):
            print(name, "OK")
            continue
        archive = package_archive(spec, tmp)
        if name == "grafana":
            (tmp / name).mkdir()
            subprocess.run(
                [
                    "tar" + EXE,
                    "-xzf",
                    str(archive),
                    "-C",
                    str(tmp / name),
                    "--strip-components",
                    "1",
                ],
                check=True,
            )
            changes.append("grafana")
        elif name == "psutil":
            with zipfile.ZipFile(archive) as wheel:
                for member in wheel.namelist():
                    if member.startswith("psutil/"):
                        wheel.extract(member, tmp / "bin")
            changes.append("bin/psutil")
        elif WIN:
            with zipfile.ZipFile(archive) as bundle:
                for dest in spec["files"]:
                    (match,) = [m for m in bundle.namelist() if m.endswith("/" + Path(dest).name)]
                    with bundle.open(match) as source, (tmp / dest).open("wb") as target:
                        shutil.copyfileobj(source, target)
                    changes.append(dest)
        else:
            prefix = archive.name.removesuffix(".tar.gz")
            files = [prefix + "/" + Path(p).name for p in spec["binaries"]]
            subprocess.run(
                [
                    "tar",
                    "-xzf",
                    str(archive),
                    "-C",
                    str(tmp / "bin"),
                    "--strip-components=1",
                    *files,
                ],
                check=True,
            )
            changes.extend(spec["binaries"])
        if WIN:
            stamp = "." + name + ".sha256"
            (tmp / stamp).write_text(spec["sha256"], encoding="ascii")
            changes.append(stamp)
        if not installed(tmp, name, spec):
            raise ValueError("Unexpected archive layout: " + name)
    if OFFLINE and not WIN:
        # Keep the collector independent of the system Python after setup exits.
        stamp = ".python.sha256"
        digest = read(SRC / "packages/python.sha256").split()[0]
        if not (
            (APP / stamp).is_file()
            and read(APP / stamp) == digest
            and os.access(APP / "python/bin/python3", os.X_OK)
        ):
            shutil.copytree(SRC / "python", tmp / "python", symlinks=True)
            (tmp / stamp).write_text(digest, encoding="ascii")
            changes.extend(["python", stamp])
    tool = "bin/promtool" + EXE
    subprocess.run(
        [
            str((tmp if tool in changes else APP) / tool),
            "check",
            "config",
            str(SRC / "config" / ("prometheus-windows.yml" if WIN else "prometheus.yml")),
        ],
        check=True,
    )
    return changes


def dashboard(ncpu, windows, distro):
    d = json.loads(read(SRC / "config/htop.json"))
    d["title"] = "htop  ·  " + distro
    d["description"] = d["description"].replace("Fedora", distro)
    panels = {p["id"]: p for p in d["panels"]}
    for index, title in [(1, "CPU"), (2, "RAM"), (3, "Swap")]:
        panels[index]["title"] = title
    panels[2]["description"] = "Занятая память, общий объём минус доступная память."
    panels[5]["description"] = "Время с момента загрузки системы."
    if not windows:
        mem = dict(re.findall(r"^(MemTotal|SwapTotal):\s+(\d+)", read(Path("/proc/meminfo")), re.M))
        for i, key in [(2, "MemTotal"), (3, "SwapTotal")]:
            panels[i]["title"] += ("  ·  %g ГиБ" % round(int(mem[key]) / 1048576, 1)).replace(
                ".", ","
            )
        model = re.search(r"^model name\s*:\s*(.+)", read(Path("/proc/cpuinfo")), re.M)
        if model:
            label = model[1].split(" w/")[0].removeprefix("AMD ")
            if len(label) <= 23:
                panels[1]["title"] += "  ·  " + label
    half = (ncpu + 1) // 2
    for i, lo, hi in [(7, 0, half), (8, half, ncpu)]:
        p = panels[i]
        if hi == lo:
            d["panels"].remove(p)
            panels[7]["gridPos"]["w"] = 12
            continue
        p["title"] = "CPU  " + (f"{lo}–{hi - 1}" if hi - lo > 1 else str(lo))
        base = p["targets"][0]
        p["targets"] = []
        # Split by digit count so that 10 follows 9 in Grafana.
        for digits in range(len(str(lo)), len(str(hi - 1)) + 1):
            ids = "|".join(str(j) for j in range(lo, hi) if len(str(j)) == digits)
            expr = re.sub(r'cpu=~"[^"]+"', f'cpu=~"{ids}"', base["expr"])
            p["targets"].append(dict(base, expr=expr, refId=chr(65 + len(p["targets"]))))
    panels[16]["title"] = "Диски  ·  чтение и запись"
    for t in panels[16]["targets"]:
        t["expr"] = t["expr"].replace(
            "nvme[0-9]+n[0-9]+", "nvme[0-9]+n[0-9]+|sd[a-z]+|vd[a-z]+|xvd[a-z]+|mmcblk[0-9]+"
        )
    for t in panels[15]["targets"]:
        t["expr"] = t["expr"].replace("en.*|wl.*", "en.*|wl.*|eth[0-9]+")
    for i in (6, 17):
        for t in panels[i]["targets"]:
            t["expr"] = t["expr"].replace(
                'chip_name="k10temp"', 'chip_name=~"k10temp|coretemp|zenpower"'
            )
    if windows:
        for i in (15, 16):
            for t in panels[i]["targets"]:
                t["expr"] = re.sub(r'\{device=~"[^"]+"\}', "", t["expr"])
        for i, title, expr, unit in [
            (6, "Логические CPU", "node_logical_processors", "none"),
            (11, "Доступно RAM", "node_memory_MemAvailable_bytes", "bytes"),
            (17, "Число процессов", "htop_processes", "none"),
        ]:
            p = panels[i]
            p["title"] = title
            p.pop("description", None)
            p["targets"] = [dict(p["targets"][0], expr=expr, legendFormat=title)]
            p["fieldConfig"]["defaults"].update(unit=unit, decimals=1 if i == 11 else 0)
            p["fieldConfig"]["overrides"] = []
            if i == 11:
                p["options"]["textMode"] = "value"
        panels[18]["title"] = "Системный диск"
        panels[13]["description"] += (
            " NI — класс приоритета Windows. R означает активность CPU за последний интервал."
        )
    return json.dumps(d, ensure_ascii=False, indent=2)


def render():
    distro = "Windows" if WIN else platform.freedesktop_os_release().get("NAME", "Linux").split()[0]

    def template(src):
        return (
            read(SRC / src)
            .replace("@HOME@/.local/state/htop-grafana", STATE.as_posix())
            .replace("@HOME@/.config/htop-grafana", CFG.as_posix())
            .replace("@HOME@", HOME.as_posix())
        )

    files = {
        CFG / "grafana.ini": template("config/grafana.ini"),
        CFG / "prometheus.yml": template(
            "config/prometheus-windows.yml" if WIN else "config/prometheus.yml"
        ),
        CFG / "dashboards/htop.json": dashboard(os.cpu_count() or 1, WIN, distro),
        APP / "bin/live.py": template("assets/live.py"),
    }
    for kind in ("dashboards", "datasources"):
        path = f"provisioning/{kind}/local.yaml"
        files[CFG / path] = template("config/" + path).replace("name: Fedora", "name: " + distro)
    if WIN:
        for name in ("windows_metrics.py", "windows_monitor.py"):
            files[APP / "bin" / name] = template("assets/" + name)
        for name in ("start.cmd", "open.cmd", "stop.cmd"):
            files[APP / name] = template("assets/" + name)
    else:
        for name in ("linux_metrics.py", "open-monitor"):
            files[APP / "bin" / name] = template("assets/" + name)
        files[APP / "monitor.svg"] = template("assets/monitor.svg")
        files[HOME / ".local/share/applications/htop-grafana.desktop"] = template(
            "assets/htop-grafana.desktop"
        )
        for unit in (SRC / "systemd").glob("htop-*"):
            files[UNITS / unit.name] = template(unit)
        if OFFLINE:
            unit = UNITS / "htop-processes.service"
            files[unit] = files[unit].replace("/usr/bin/python3", str(APP / "python/bin/python3"))
    return files


def active(name):
    return subprocess.run(SYSTEMCTL + ["is-active", "--quiet", name]).returncode == 0


def in_use(port):
    with socket.socket() as sock:
        try:
            sock.bind(("127.0.0.1", port))
        except OSError:
            return True
    return False


def windows_running():
    import msvcrt

    with (STATE / "supervisor.lock").open("a+b") as lock:
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            return True
    return False


def preflight():
    ports = {3000: "grafana", 9090: "prometheus", 9256: "processes"}
    if WIN:
        if windows_running():
            return
    else:
        subprocess.run(SYSTEMCTL + ["show-environment"], stdout=subprocess.DEVNULL, check=True)
        ports[9100] = "node"
    for port, service in ports.items():
        if in_use(port) and (WIN or not active(f"htop-{service}.service")):
            raise RuntimeError(f"Port {port} is already in use. No services were stopped.")


def start(changed):
    if WIN:
        programs = Path(os.environ["APPDATA"]) / "Microsoft/Windows/Start Menu/Programs"
        for dest, action in [("Startup/htop-grafana.cmd", "start"), ("htop - Grafana.cmd", "open")]:
            write(
                programs / dest, f'@echo off\ncall "%LOCALAPPDATA%\\htop-grafana\\{action}.cmd"\n'
            )
        subprocess.Popen(
            [
                str(Path(sys.executable).with_name("pythonw.exe")),
                "-X",
                "utf8",
                str(APP / "bin/windows_monitor.py"),
            ],
            cwd=APP,
            creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    else:
        subprocess.run(SYSTEMCTL + ["daemon-reload"], check=True)
        subprocess.run(SYSTEMCTL + ["enable", TARGET], check=True)
        subprocess.run(SYSTEMCTL + ["restart" if changed else "start", TARGET], check=True)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    for _ in range(90):
        try:
            for endpoint in (
                "dashboards/uid/fedora-htop",
                "datasources/uid/local-host/health",
                "datasources/uid/local-pids/health",
            ):
                with opener.open("http://localhost:3000/api/" + endpoint, timeout=3) as r:
                    result = json.load(r)
                    if result.get("status", "OK") != "OK":
                        raise ValueError(str(result))
            print("Ready:", URL)
            return
        except (OSError, ValueError):
            time.sleep(1)
    raise RuntimeError("Not ready. Check state/monitor.log or journalctl --user -u htop-grafana")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--no-start",
        action="store_true",
        help="Install only. Do not register startup or start services.",
    )
    args = parser.parse_args()
    if platform.machine().lower() not in ("x86_64", "amd64") or platform.system() not in (
        "Linux",
        "Windows",
    ):
        raise RuntimeError("Supported systems: Linux x86_64 and Windows x64")
    if sys.version_info < (3, 10):
        raise RuntimeError("Python 3.10 or later is required.")
    if not WIN and os.geteuid() == 0:
        raise RuntimeError("Run as a normal user, without sudo.")
    if not WIN and not re.fullmatch(r"/[\w./-]+", str(HOME)):
        raise RuntimeError("Use a standard Linux home path without spaces or shell metacharacters.")
    tools = ["tar"] if WIN else ["tar", "gzip"]
    if not OFFLINE:
        tools.append("curl")
    for tool in tools:
        if not shutil.which(tool):
            raise RuntimeError("Missing dependency: " + tool)
    os.umask(0o077)
    for folder in [
        APP / "bin",
        CFG,
        STATE,
        *(STATE / x for x in ("prometheus", "grafana", "logs", "plugins")),
        *(CFG / "provisioning" / x for x in ("alerting", "access-control", "plugins")),
    ]:
        folder.mkdir(parents=True, exist_ok=True)
    if not args.no_start:
        preflight()
    files = render()
    with tempfile.TemporaryDirectory(dir=APP, prefix=".stage-") as directory:
        tmp = Path(directory)
        changes = prepare(tmp)
        if not args.no_start:
            preflight()
            if WIN and windows_running():
                (STATE / "stop").touch()
                for _ in range(40):
                    if not windows_running():
                        break
                    time.sleep(0.5)
                else:
                    raise RuntimeError("Windows supervisor did not stop.")
            elif not WIN and changes and active(TARGET):
                subprocess.run(SYSTEMCTL + ["stop", TARGET], check=True)
        for path in changes:
            dest = APP / path
            if dest.exists():
                old = tmp / "previous" / path
                old.parent.mkdir(parents=True, exist_ok=True)
                dest.replace(old)
            (tmp / path).replace(dest)
    for key in ("admin-password", "secret"):
        if not (CFG / key).exists():
            with (CFG / key).open("x", encoding="ascii") as f:
                f.write(secrets.token_hex(24))
    changed = bool(changes)
    for path, content in files.items():
        changed |= write(path, content, path.name == "open-monitor")
    if BACKUP.exists():
        print("Previous configuration:", BACKUP)
    print("Installed:", APP)
    if not args.no_start:
        start(changed)


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, subprocess.CalledProcessError, ValueError) as error:
        sys.exit(f"Installation failed: {error}")
