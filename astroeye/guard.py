"""Keep the Pi healthy: watch CPU temperature and free RAM, and pause when needed."""
import gc
import os
import time

THERMAL = "/sys/class/thermal/thermal_zone0/temp"


def cpu_temp_c():
    """CPU temperature in Celsius, or None when not on a Pi/Linux box with a sensor."""
    try:
        with open(THERMAL) as f:
            return int(f.read().strip()) / 1000.0
    except (OSError, ValueError):
        return None


def mem_available_mb():
    try:
        with open("/proc/meminfo") as f:
            for line in f:
                if line.startswith("MemAvailable:"):
                    return int(line.split()[1]) / 1024.0
    except OSError:
        pass
    return None


def rss_mb():
    """Resident memory of this process in MB."""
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
    """Lower our CPU and IO priority so the Pi stays responsive."""
    try:
        os.nice(10)
    except OSError:
        pass
    try:  # IO priority class 'idle-ish' (best effort, lowest) on Linux
        import psutil
        psutil.Process().ionice(psutil.IOPRIO_CLASS_BE, 7)
    except Exception:
        pass
