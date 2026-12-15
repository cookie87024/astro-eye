"""Keep the Pi healthy: watch CPU temperature and free RAM, and pause when needed."""
import gc
import os
import time

THERMAL = "/sys/class/thermal/thermal_zone0/temp"


def cpu_temp_c():
    """CPU temperature in Celsius, or None when there is no readable sensor.
    Works on the Pi and most Linux machines. Windows does not expose CPU
    temperature to normal programs, so there the temperature pause is off
    (laptops and desktops throttle themselves safely)."""
    try:
        with open(THERMAL) as f:
            return int(f.read().strip()) / 1000.0
    except (OSError, ValueError):
        return None


def mem_available_mb():
    try:
        import psutil
        return psutil.virtual_memory().available / 2**20
    except ImportError:
        pass
    try:
        with open("/proc/meminfo") as f:
            for line in f:
                if line.startswith("MemAvailable:"):
                    return int(line.split()[1]) / 1024.0
    except OSError:
        pass
    return None


WARN_GB, STOP_GB = 5.0, 1.0   # SD card: warn below 5 GB free, stop writing below 1 GB


def disk(path="."):
    """(free GB, total GB, level) for the drive holding path.
    level: 'ok', 'low' (< 5 GB or < 10 % free) or 'full' (< 1 GB: stop adding results)."""
    import shutil
    try:
        u = shutil.disk_usage(path if os.path.exists(path) else ".")
    except OSError:
        return None, None, "ok"
    free, total = u.free / 1e9, u.total / 1e9
    if free < STOP_GB:
        return free, total, "full"
    if free < WARN_GB or free < 0.10 * total:
        return free, total, "low"
    return free, total, "ok"


def disk_message(path="."):
    """One line for a person, or '' when there is plenty of space."""
    free, total, level = disk(path)
    if level == "ok":
        return ""
    used = os.path.abspath(path)
    if level == "full":
        return (f"SD card full: {free:.1f} GB free of {total:.0f} GB. Autonomous mode is paused. "
                f"Free space (e.g. move old results or review_cutouts out of {used}).")
    return (f"SD card getting full: {free:.1f} GB free of {total:.0f} GB. "
            f"Consider moving old results out of {used} or using a USB SSD.")


def rss_mb():
    """Resident memory of this process in MB."""
    if not os.path.exists("/proc/self/status"):   # Windows / macOS
        try:
            import psutil
            return psutil.Process().memory_info().rss / 2**20
        except ImportError:
            return None
    try:
        with open("/proc/self/status") as f:
            for line in f:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1]) / 1024.0
    except OSError:
        pass
    return None


class ResourceGuard:
    """Call .check() between tiles. It sleeps while the Pi is too hot or low on RAM.

    Pi 4B starts throttling itself at 80 C, so we back off earlier (default 75 C)
    and resume once it has cooled to 65 C.
    """

    def __init__(self, hot_c=75.0, cool_c=65.0, min_free_mb=600.0, log=print):
        self.hot_c, self.cool_c, self.min_free_mb = hot_c, cool_c, min_free_mb
        self.log = log
        self.paused_s = 0.0
        self.max_temp = None

    def check(self):
        t = cpu_temp_c()
        if t is not None:
            self.max_temp = t if self.max_temp is None else max(self.max_temp, t)
            if t >= self.hot_c:
                self.log(f"[guard] CPU {t:.1f} C, cooling down to {self.cool_c} C ...")
                start = time.time()
                while (t := cpu_temp_c()) is not None and t > self.cool_c:
                    time.sleep(2)
                self.paused_s += time.time() - start
        free = mem_available_mb()
        if free is not None and free < self.min_free_mb:
            gc.collect()
            start = time.time()
            while (free := mem_available_mb()) is not None and free < self.min_free_mb:
                if time.time() - start > 120:
                    raise MemoryError(f"only {free:.0f} MB RAM free for 2 minutes, stopping")
                time.sleep(1)
            self.paused_s += time.time() - start


def be_nice():
    """Lower our CPU and IO priority so the computer stays responsive."""
    try:
        import psutil
        p = psutil.Process()
        if os.name == "nt":
            p.nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
            p.ionice(psutil.IOPRIO_LOW)
            return
        p.ionice(psutil.IOPRIO_CLASS_BE, 7)
    except Exception:
        pass
    try:
        os.nice(10)
    except (OSError, AttributeError):
        pass


def cpu_snapshot():
    """(busy, total) CPU seconds summed over all cores, for a busy % between two
    snapshots. Counts every program on the machine, not just ours."""
    try:
        import psutil
        t = psutil.cpu_times()
        idle = t.idle + getattr(t, "iowait", 0.0)
        total = sum(t)
        return total - idle, total
    except Exception:
        pass
    try:
        with open("/proc/stat") as f:
            v = [float(x) for x in f.readline().split()[1:]]
        idle = v[3] + (v[4] if len(v) > 4 else 0)
        return sum(v) - idle, sum(v)
    except (OSError, ValueError, IndexError):
        return None


def cpu_busy_pct(a, b):
    """Whole-machine CPU busy % between two cpu_snapshot()s (100 = every core busy)."""
    if not a or not b or b[1] <= a[1]:
        return None
    return 100.0 * (b[0] - a[0]) / (b[1] - a[1])


def throttled():
    """Raspberry Pi firmware throttle flags as an int (0 = never throttled or
    under-volted since boot), or None when not a Pi / not readable.
    Bits: 0 under-voltage now, 2 throttled now, 16 under-voltage has occurred,
    17 frequency capped has occurred, 18 throttling has occurred, 19 soft temp limit has occurred."""
    for p in ("/sys/devices/platform/soc/soc:firmware/get_throttled",
              "/sys/devices/platform/soc/soc:firmware/raspberrypi-hwmon/get_throttled"):
        try:
            with open(p) as f:
                return int(f.read().strip(), 16)
        except (OSError, ValueError):
            pass
    try:
        import subprocess
        out = subprocess.run(["vcgencmd", "get_throttled"], capture_output=True, text=True, timeout=3).stdout
        return int(out.strip().split("=")[1], 16)
    except Exception:
        return None


def machine_info():
    """What this computer is, without anything that identifies the person
    (no hostname, user name, IP or paths): model, cores, RAM, OS, Python."""
    import platform
    model = None
    for p in ("/proc/device-tree/model", "/sys/firmware/devicetree/base/model"):
        try:
            with open(p, "rb") as f:
                model = f.read().rstrip(b"\x00").decode(errors="replace").strip()
                break
        except OSError:
            pass
    if not model:
        model = platform.processor() or platform.machine() or "unknown"
    try:
        from .budget import system_ram_mb
        ram = round(system_ram_mb()[0])
    except Exception:
        ram = None
    from . import __version__
    return dict(model=model, arch=platform.machine(), cores=os.cpu_count(), ram_mb=ram,
                os=f"{platform.system()} {platform.release()}", python=platform.python_version(),
                astroeye=__version__)
