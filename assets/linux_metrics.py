import functools
import os
import pwd

HZ = os.sysconf("SC_CLK_TCK")
PAGE = os.sysconf("SC_PAGE_SIZE")
RAM = os.sysconf("SC_PHYS_PAGES") * PAGE


@functools.lru_cache(maxsize=256)
def username(uid):
    try:
        return pwd.getpwuid(uid).pw_name
    except KeyError:
        return str(uid)


def sample(prev, elapsed):
    fresh = {}
    rows = []
    threads = 0
    run = 0
    with os.scandir("/proc") as entries:
        for entry in entries:
            if not entry.name.isdecimal():
                continue
            try:
                with open(entry.path + "/stat", "rb") as f:
                    raw = f.read()
                head, tail = raw.rsplit(b") ", 1)
                name = (
                    "".join(
                        c if c.isprintable() else " "
                        for c in head.split(b"(", 1)[1].decode("utf-8", "replace")
                    )
                    or "?"
                )
                fields = tail.split()
                pid = entry.name
                key = (pid, fields[19])
                ticks = int(fields[11]) + int(fields[12])
                fresh[key] = ticks
                cpu = max(0, (ticks - prev.get(key, ticks)) * 100 / HZ / elapsed)
                state = fields[0].decode()
                uid = entry.stat().st_uid
                rss = int(fields[21]) * PAGE
                num = int(fields[17])
                threads += num
                run += state == "R"
                labels = dict(
                    pid=pid,
                    owner=username(uid),
                    command=name,
                    status=state,
                    nice=fields[16].decode(),
                    rss=str(rss),
                    mem=f"{rss * 100 / RAM:.2f}",
                    threads=str(num),
                    cputime=f"{ticks / HZ:.1f}",
                    parent=fields[1].decode(),
                )
                rows.append((cpu, labels))
            except (OSError, ValueError, IndexError):
                continue
    rows.sort(key=lambda t: (t[0], int(t[1]["rss"])), reverse=True)
    stats = f"htop_processes {len(rows)}\nhtop_threads {threads}\nhtop_running {run}\n"
    return fresh, (rows, stats.encode())
