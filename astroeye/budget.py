"""Decide how big a sector and a tile can be on *this* machine.

Vocabulary
- tile:   the piece one CPU worker analyses at a time (plus a small overlap).
- sector: the piece of the full image held in RAM at once. All tiles of a
          sector are analysed in parallel, the sector is scored and saved,
          then freed before the next one is read.

The plan keeps the whole system under a RAM cap (default 90% of total RAM,
counting what other programs already use) and leaves CPU headroom.
"""
from dataclasses import dataclass
import math
import os
import tracemalloc

import numpy as np

TILE_CHOICES = (4096, 3072, 2048, 1536, 1024, 768, 512)


def system_ram_mb():
    """(total, available) in MB."""
    try:
        import psutil
        vm = psutil.virtual_memory()
        return vm.total / 2**20, vm.available / 2**20
    except ImportError:
        info = {}
        with open("/proc/meminfo") as f:
            for line in f:
                k, v = line.split(":")
                info[k] = int(v.split()[0]) / 1024
        return info["MemTotal"], info["MemAvailable"]


def calibrate_bytes_per_px(sample, nsigma=5.0):
    """Measure the real peak memory of analysing one tile, per pixel.

    numpy reports its allocations to tracemalloc, so this captures every
    temporary array scipy/numpy create inside the detector.
    """
    from .detect import find_objects
    t = np.ascontiguousarray(sample, dtype=np.float32)
    h, w = t.shape
    tracemalloc.start()
    tracemalloc.reset_peak()
    find_objects(t.copy(), 0, 0, (0, h, 0, w), nsigma=nsigma)
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    return max(40.0, peak / t.size) * 1.25   # 25% safety margin


@dataclass
class Plan:
    workers: int
    tile: int
    overlap: int
    sector: int            # side length in pixels (square sectors)
    ram_cap_mb: float      # the system-wide line we will not cross
    bytes_per_px_tile: float
    bytes_per_px_sector: float
    est_peak_mb: float

    def describe(self, shape):
        ny, nx = shape
        ns = math.ceil(ny / self.sector) * math.ceil(nx / self.sector)
        return (f"plan: {self.workers} workers, tile {self.tile}px, sector {self.sector}px "
                f"({ns} sectors for {ny}x{nx}), RAM cap {self.ram_cap_mb:.0f} MB, "
                f"estimated peak use by us {self.est_peak_mb:.0f} MB")


def make_plan(shape, bytes_per_px_tile, max_ram_frac=0.90, max_cpu_frac=0.90,
              workers=None, tile=None, sector=None, overlap=64,
              bytes_per_px_sector=8.0, total_mb=None, available_mb=None):
    """bytes_per_px_sector: RAM per pixel to hold the sector itself
    (float32 data + uint32 dq = 8). For memory-mapped local files the sector
    is not copied, but we still budget for it so remote reads and memmaps
    behave the same."""
    tot, avail = system_ram_mb()
    tot = total_mb or tot
    avail = min(avail, available_mb or avail, tot)
    used_by_others = tot - avail
    ram_cap = max_ram_frac * tot
    budget = ram_cap - used_by_others - 150        # 150 MB for Python itself
    if budget < 300:
        raise MemoryError(f"only {budget:.0f} MB usable under the {max_ram_frac:.0%} cap; close other programs")

    cores = os.cpu_count() or 1
    if workers is None:
        # e.g. 4 cores at 90% -> 3 workers (75%), the parent mostly sleeps
        workers = max(1, min(cores, math.floor(cores * max_cpu_frac)))
        if workers == cores and cores > 1:
            workers -= 1

    ny, nx = shape
    if tile is None:
        tile = TILE_CHOICES[-1]
        for t in TILE_CHOICES:   # biggest tile whose workers use <= 40% of budget
            if workers * (t + 2 * overlap) ** 2 * bytes_per_px_tile / 2**20 <= 0.4 * budget:
                tile = t
                break
    tile = min(tile, max(ny, nx))
    tiles_mb = workers * (tile + 2 * overlap) ** 2 * bytes_per_px_tile / 2**20

    if sector is None:
        left = (budget - tiles_mb) * 0.85
        side = int(math.sqrt(max(left, 1) * 2**20 / bytes_per_px_sector))
        side = max(tile, (side // tile) * tile)
        # balance: e.g. 20000 px with a 18000 px limit -> two 10000 px sectors,
        # not one 18000 and a thin 2000 sliver
        n_per_axis = math.ceil(max(ny, nx) / side)
        sector = math.ceil(max(ny, nx) / n_per_axis)
    sector_mb = (sector + 2 * overlap) ** 2 * bytes_per_px_sector / 2**20
    return Plan(workers, tile, overlap, sector, ram_cap, bytes_per_px_tile,
                bytes_per_px_sector, tiles_mb + sector_mb + 150)
