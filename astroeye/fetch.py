"""Find Roman products at MAST and stream them through the pipeline one at a time.

Nothing big is written to the SD card: by default files are opened remotely
(HTTP range reads). With --download, each file goes to /dev/shm (RAM disk)
and is deleted as soon as it has been processed.
"""
import os
import shutil


def search(target=None, ra=None, dec=None, radius_arcmin=10, level="2", limit=20,
           commissioning=True):
    """Return an astropy Table of Roman WFI datasets near a target.

    Checked with astroquery 0.4.12 against real MAST data (Dec 2026).
    """
    from astroquery.mast import MastMissions
    import astropy.units as u
    mm = MastMissions(mission="roman_wfi")
    kw = dict(radius=radius_arcmin * u.arcmin, limit=limit)
    if target:
        return mm, mm.query_object(target, **kw)
    from astropy.coordinates import SkyCoord
    return mm, mm.query_region(SkyCoord(ra, dec, unit="deg"), **kw)


def products(mm, datasets, suffix="_coadd.asdf,_cal.asdf"):
    """Image products for the datasets: L3 skycell coadds and L2 detector images.

    Checked on real MAST data (Dec 2026): a skycell dataset holds
    <dataset>_coadd.asdf, a detector dataset holds <dataset>_cal.asdf; the rest
    are catalogues, previews, guide windows and calibration reference files.
    Never falls back to 'everything' (that used to hand a .json to the scanner).
    """
    prods = mm.get_product_list(datasets)
    want = tuple(x.strip() for x in suffix.split(",") if x.strip())
    names = [str(n) for n in prods["filename"]]
    keep = [i for i, n in enumerate(names) if n.endswith(want) and not n.startswith("roman_wfi_")]
    return prods[keep]


def download_to_ram(mm, uri, ramdir=None):
    """/dev/shm is a RAM disk on Linux; elsewhere fall back to the system temp folder."""
    if ramdir is None:
        import tempfile
        ramdir = "/dev/shm/astroeye" if os.path.isdir("/dev/shm") else os.path.join(tempfile.gettempdir(), "astroeye")
    os.makedirs(ramdir, exist_ok=True)
    need = 1.2e9
    free = shutil.disk_usage(ramdir).free
    if free < need:
        raise OSError(f"RAM disk has only {free/1e9:.1f} GB free")
    local = os.path.join(ramdir, os.path.basename(uri))
    mm.download_file(uri, local_path=local, cache=False)
    return local
