"""Windows counters exposed under the metric names used by the dashboard."""

import os

import psutil


def system_metrics():
    vm = psutil.virtual_memory()
    swap = psutil.swap_memory()
    disk = psutil.disk_usage(os.environ.get("SystemDrive", "C:") + "\\")
    net = psutil.net_io_counters()
    try:
        io = psutil.disk_io_counters()
    except (OSError, RuntimeError):
        io = None
    metrics = {
        "node_boot_time_seconds": psutil.boot_time(),
        "node_memory_MemTotal_bytes": vm.total,
        "node_memory_MemAvailable_bytes": vm.available,
        "node_memory_SwapTotal_bytes": swap.total,
        "node_memory_SwapFree_bytes": swap.free,
        "node_filesystem_size_bytes": disk.total,
        "node_filesystem_avail_bytes": disk.free,
        "node_logical_processors": psutil.cpu_count(),
    }
    if net:
        metrics["node_network_receive_bytes_total"] = net.bytes_recv
        metrics["node_network_transmit_bytes_total"] = net.bytes_sent
    if io:
        metrics["node_disk_read_bytes_total"] = io.read_bytes
        metrics["node_disk_written_bytes_total"] = io.write_bytes
    for i, cpu in enumerate(psutil.cpu_times(percpu=True)):
        metrics[f'node_cpu_seconds_total{{cpu="{i}",mode="idle"}}'] = cpu.idle
    try:
        battery = psutil.sensors_battery()
    except OSError:
        battery = None
    if battery:
        metrics["node_power_supply_capacity"] = battery.percent
    return "".join(f"{key} {value}\n" for key, value in metrics.items()).encode()


def sample(prev, elapsed):
    fresh, rows = {}, []
    threads = running = 0
    attrs = [
        "pid",
        "ppid",
        "name",
        "username",
        "status",
        "num_threads",
        "memory_info",
        "cpu_times",
        "create_time",
        "nice",
    ]
    for process in psutil.process_iter(attrs, ad_value=None):
        info = process.info
        if not info["pid"]:
            continue
        times = info["cpu_times"]
        seconds = times.user + times.system if times else 0
        key = (info["pid"], info["create_time"])
        fresh[key] = seconds
        cpu = max(0, 100 * (seconds - prev.get(key, seconds)) / elapsed)
        rss = info["memory_info"].rss if info["memory_info"] else 0
        count = info["num_threads"] or 0
        threads += count
        running += cpu > 0
        state = "R" if cpu else "S"
        labels = dict(
            pid=str(info["pid"]),
            parent=str(info["ppid"] or 0),
            owner=info["username"] or "?",
            command=info["name"] or "?",
            status=state,
            nice=str(int(info["nice"] or 0)),
            threads=str(count),
            rss=str(rss),
            mem=f"{100 * rss / RAM:.2f}",
            cputime=f"{seconds:.1f}",
        )
        rows.append((cpu, labels))
    rows.sort(key=lambda x: (x[0], int(x[1]["rss"])), reverse=True)
    stats = f"htop_processes {len(rows)}\nhtop_threads {threads}\nhtop_running {running}\n"
    return fresh, (rows, stats.encode() + system_metrics())


RAM = psutil.virtual_memory().total
