"""Small read-only host signals for warp-drive admission."""

import ctypes
from datetime import datetime, timezone
import os
import pathlib
import re
import subprocess
import sys
import time


def _mac_cpu_sample():
    class CpuLoad(ctypes.Structure):
        _fields_ = [("ticks", ctypes.c_uint * 4)]

    lib = ctypes.CDLL("/usr/lib/libSystem.B.dylib")
    host = lib.mach_host_self()
    load = CpuLoad()
    count = ctypes.c_uint(4)
    if lib.host_statistics(host, 3, ctypes.byref(load), ctypes.byref(count)) != 0:
        return None
    current = tuple(load.ticks)
    prior = getattr(_mac_cpu_sample, "prior", None)
    _mac_cpu_sample.prior = current
    if prior is None:
        return None
    deltas = [max(0, new - old) for new, old in zip(current, prior)]
    total = sum(deltas)
    return (1 - (deltas[2] / total)) if total else None


def _linux_cpu_sample():
    first = pathlib.Path("/proc/stat").read_text().splitlines()[0].split()[1:]
    values = tuple(map(int, first))
    idle = values[3] + (values[4] if len(values) > 4 else 0)
    total = sum(values)
    prior = getattr(_linux_cpu_sample, "prior", None)
    _linux_cpu_sample.prior = (total, idle)
    if prior is None or total <= prior[0]:
        return None
    return max(0.0, min(1.0, 1 - (idle - prior[1]) / (total - prior[0])))


def cpu_busy_sample():
    """Return total busy fraction when the platform exposes a cheap counter."""
    try:
        if sys.platform == "darwin":
            return _mac_cpu_sample()
        if pathlib.Path("/proc/stat").exists():
            return _linux_cpu_sample()
    except (OSError, AttributeError, ValueError):
        return None
    return None


def _macos_memory_pressure_severity(flag):
    if isinstance(flag, bool) or not isinstance(flag, int):
        return "unknown"
    return {1: "normal", 2: "warning", 4: "critical"}.get(flag, "unknown")


def memory_pressure():
    """Return a supported macOS memory severity, or unknown when unavailable."""
    if sys.platform != "darwin":
        return "unknown"
    try:
        lib = ctypes.CDLL("/usr/lib/libSystem.B.dylib")
        value = ctypes.c_int()
        size = ctypes.c_size_t(ctypes.sizeof(value))
        result = lib.sysctlbyname(b"kern.memorystatus_vm_pressure_level",
                                  ctypes.byref(value), ctypes.byref(size), None, 0)
        if result != 0 or size.value != ctypes.sizeof(value):
            return "unknown"
        return _macos_memory_pressure_severity(value.value)
    except Exception:
        return "unknown"


def swap_usage():
    """Read macOS swap usage without retaining command output or secrets."""
    if sys.platform != "darwin":
        return None
    try:
        import subprocess
        output = subprocess.check_output(["/usr/sbin/sysctl", "vm.swapusage"],
                                         text=True, timeout=1.0)
        match = re.search(r"used\s*=\s*([0-9.]+)M", output)
        return float(match[1]) if match else None
    except Exception:
        return None


def snapshot():
    busy = cpu_busy_sample()
    pressure = memory_pressure()
    swap = swap_usage()
    return {
        "at": time.time(),
        "logical_cpus": os.cpu_count() or 1,
        "cpu_busy": busy,
        "memory_pressure": pressure,
        "swap_used_mb": swap,
        "thermal_state": None,
        "availability": {
            "cpu": busy is not None,
            "memory_pressure": pressure != "unknown",
            "swap": swap is not None,
            "thermal": False,
        },
    }


def process_cpu_seconds(value):
    days, separator, clock = value.partition("-")
    if not separator:
        days, clock = "0", days
    seconds = 0.0
    for field in clock.split(":"):
        seconds = seconds * 60 + float(field)
    return int(days) * 86400 + seconds


def process_snapshot(pid=None):
    """Read process identity and cumulative CPU without collecting arguments."""
    selection = ["-p", str(pid)] if pid is not None else ["-ax"]
    try:
        scan = subprocess.run(
            ["ps", *selection, "-ww", "-o", "pid=,ppid=,lstart=,time=,ucomm="],
            env={**os.environ, "LC_ALL": "C", "TZ": "UTC"},
            capture_output=True, text=True, timeout=1,
        )
    except (OSError, UnicodeError, subprocess.TimeoutExpired):
        return None
    if scan.returncode:
        return None
    processes = {}
    for line in scan.stdout.splitlines():
        try:
            process_id, parent, day, month, date, clock, year, cpu, command = line.split(maxsplit=8)
            started = datetime.strptime(
                f"{day} {month} {date} {clock} {year}", "%a %b %d %H:%M:%S %Y",
            ).replace(tzinfo=timezone.utc).timestamp()
            processes[int(process_id)] = {
                "parent": int(parent), "started": started,
                "cpu_seconds": process_cpu_seconds(cpu),
                "command": os.path.basename(command.strip()),
            }
        except ValueError:
            # An incomplete scan cannot establish that a process exited.
            return None
    return processes or None


def managed_processes(processes, roots):
    """Resolve each process tree against root identities from successful launches."""
    descendants = {}
    for pid, process in processes.items():
        descendants.setdefault(process["parent"], []).append(pid)
    pending = [
        pid for pid, started in roots
        if pid in processes and processes[pid]["started"] == started
    ]
    managed = set()
    while pending:
        pid = pending.pop()
        if pid not in managed:
            managed.add(pid)
            pending.extend(descendants.get(pid, []))
    return managed
