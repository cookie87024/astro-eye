"""Open FITS or Roman ASDF images lazily, local or straight from MAST.

What "lazy" means here:
- FITS (uncompressed): memory-mapped. Reading a tile only touches those pages.
- ASDF, uncompressed blocks: memory-mapped too.
- ASDF, compressed blocks (Roman products use lz4): the whole array is
  decompressed into RAM on first access. A Roman L2 detector image is
  4088x4088 float32 = 67 MB, an L3 skycell 5000x5000 = 100 MB, so this is fine
  on an 8 GB Pi. We only ever touch `data` and `dq`, never the error/variance
  arrays, which saves RAM and, for remote files, download volume.
"""
from dataclasses import dataclass, field
import numpy as np


@dataclass
class Image:
    data: object                 # 2-D array-like (ndarray or memmap), sliceable
    dq: object = None            # data-quality flags (0 = good), same shape, or None
    meta: dict = field(default_factory=dict)
    name: str = ""
    _closer: object = None

    @property
    def shape(self):
        return tuple(self.data.shape[-2:])

    def close(self):
        if self._closer is not None:
            try:
                self._closer.close()
            except Exception:
                pass
            self._closer = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def _plain(a):
    """Strip astropy Quantity wrappers (older Roman files) without copying."""
    return getattr(a, "value", a) if a is not None and hasattr(a, "unit") else a


def _roman_meta(tree):
    meta = {}
    try:
        m = tree["roman"]["meta"]
        for path in [("exposure", "start_time"), ("instrument", "optical_element"),
                     ("instrument", "detector"), ("observation", "observation_id"),
                     ("observation", "program"), ("pointing", "target_ra"),
                     ("pointing", "target_dec"), ("filename",), ("model_type",)]:
            node = m
            for p in path:
                node = node[p]
            meta[".".join(path)] = str(node)
    except Exception:
        pass
    return meta


def open_asdf_obj(af, name=""):
    root = af.tree.get("roman", af.tree)
    data = _plain(root["data"])
    dq = _plain(root.get("dq")) if hasattr(root, "get") else None
    return Image(data=data, dq=dq, meta=_roman_meta(af.tree), name=name, _closer=af)


def open_image(path):
    """Open a local .fits / .asdf file lazily."""
    p = str(path)
    if p.endswith(".asdf"):
        import asdf
        af = asdf.open(p, lazy_load=True, memmap=True)
        return open_asdf_obj(af, name=p)
    if p.endswith((".fits", ".fit", ".fits.fz")):
        from astropy.io import fits
        hdul = fits.open(p, memmap=True, lazy_load_hdus=True)
        hdu = next(h for h in hdul if getattr(h, "data", None) is not None and h.data.ndim >= 2)
        dq = None
        for extname in ("DQ", "MASK"):
            if extname in hdul:
                dq = hdul[extname].data
        meta = {k: str(hdu.header[k]) for k in ("OBJECT", "DATE-OBS", "FILTER") if k in hdu.header}
        data = hdu.data if hdu.data.ndim == 2 else hdu.data[0]
        return Image(data=data, dq=dq, meta=meta, name=p, _closer=hdul)
    raise ValueError(f"unsupported file type: {p}")


def open_remote_roman(uri, mission="roman_wfi"):
    """Open a Roman product straight from MAST cloud storage, no download to SD.

    astroquery reads the file in 1 MB HTTP range requests, so only the parts we
    touch (header + data + dq) cross the network.
    """
    from astroquery.mast import MastMissions
    mm = MastMissions(mission=mission)
    af = mm.get_product(uri, lazy_load=True)
    return open_asdf_obj(af, name=uri)


def tile_view(img, y0, y1, x0, x1):
    """Read one tile as float32 with bad pixels set to NaN."""
    t = np.array(img.data[y0:y1, x0:x1], dtype=np.float32, copy=True)
    if img.dq is not None:
        bad = np.asarray(img.dq[y0:y1, x0:x1]) != 0
        t[bad] = np.nan
    return t
