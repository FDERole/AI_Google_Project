"""Detect RAM/VRAM and suggest a model. Standard library only: setup imports this."""
import ctypes
import glob
import platform
import subprocess

MODELS = [  # (minimum GB, tag), largest first
    (24, "qwen3.8:27b"),
    (16, "qwen3.5:9b"),
    (8, "qwen3.5:4b"),
]
# A "16 GB" machine reports about 15 GB usable, so allow some slack.
SLACK = 0.88
GB = 1024 ** 3


def _run(*cmd):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=10).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def ram_gb():
    system = platform.system()
    try:
        if system == "Linux":
            with open("/proc/meminfo") as f:
                return int(f.readline().split()[1]) * 1024 / GB
        if system == "Darwin":
            return int(_run("sysctl", "-n", "hw.memsize")) / GB
        if system == "Windows":
            class Status(ctypes.Structure):
                _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong)] + [
                    (n, ctypes.c_ulonglong) for n in
                    ("total", "avail", "ptotal", "pavail", "vtotal", "vavail", "xavail")]
            status = Status()
            status.length = ctypes.sizeof(Status)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status))
            return status.total / GB
    except (OSError, ValueError, IndexError):
        pass
    return 0.0


def vram_gb():
    """Largest single GPU's memory. Apple Silicon shares RAM, so it reports 0 here."""
    sizes = []
    out = _run("nvidia-smi", "--query-gpu=memory.total", "--format=csv,noheader,nounits")
    sizes += [int(x) / 1024 for x in out.split() if x.isdigit()]
    for path in glob.glob("/sys/class/drm/card*/device/mem_info_vram_total"):
        try:
            with open(path) as f:
                sizes.append(int(f.read()) / GB)
        except (OSError, ValueError):
            pass
    return max(sizes, default=0.0)


def suggest(ram, vram):
    memory = max(ram, vram)
    for minimum, tag in MODELS:
        if memory >= minimum * SLACK:
            return tag
    return MODELS[-1][1]


def detect():
    ram, vram = ram_gb(), vram_gb()
    return {
        "os": f"{platform.system()} {platform.release()}",
        "arch": platform.machine(),
        "python": platform.python_version(),
        "ram_gb": round(ram, 1),
        "vram_gb": round(vram, 1),
        "apple_silicon": platform.system() == "Darwin" and platform.machine() == "arm64",
        "suggested_model": suggest(ram, vram),
    }
