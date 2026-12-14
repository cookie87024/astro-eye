"""Command line entry point.

  python -m astroeye scan FILE [FILE ...]           find odd objects in local images
  python -m astroeye diff NEW REF                   transients between two epochs (same grid)
  python -m astroeye mast --target "M 42"           search MAST and scan results, streaming
  python -m astroeye status                         Pi temperature / RAM check
"""
import argparse
import os
import sys

from . import guard


def _common(p):
    p.add_argument("-o", "--out", default="results", help="output folder (small files only)")
    p.add_argument("--tile", type=int, default=1024)
    p.add_argument("--overlap", type=int, default=64)
    p.add_argument("-j", "--workers", type=int, default=2,
                   help="parallel tile workers; 2-3 is the sweet spot on a Pi 4B")
    p.add_argument("--nsigma", type=float, default=5.0)
    p.add_argument("--min-area", type=int, default=5)
    p.add_argument("--top", type=int, default=30, help="how many candidates get cutout PNGs")
    p.add_argument("--hot", type=float, default=75.0, help="pause above this CPU temp (C)")


def _kw(a):
    return dict(tile=a.tile, overlap=a.overlap, workers=a.workers, nsigma=a.nsigma,
                min_area=a.min_area, top=a.top, hot_c=a.hot)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="astroeye")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("scan"); s.add_argument("files", nargs="+"); _common(s)
    d = sub.add_parser("diff"); d.add_argument("new"); d.add_argument("ref"); _common(d)
    m = sub.add_parser("mast"); _common(m)
    m.add_argument("--target"); m.add_argument("--ra", type=float); m.add_argument("--dec", type=float)
    m.add_argument("--radius", type=float, default=10, help="arcmin")
    m.add_argument("--limit", type=int, default=5, help="max datasets")
    m.add_argument("--max-files", type=int, default=3)
    m.add_argument("--suffix", default="_cal.asdf")
    m.add_argument("--download", action="store_true", help="copy to RAM disk first instead of remote reads")
    sub.add_parser("status")
    a = ap.parse_args(argv)

    from .io import open_image, open_remote_roman
    from .pipeline import run
    guard.be_nice()

    if a.cmd == "status":
        print(f"CPU temp: {guard.cpu_temp_c()} C   RAM available: {guard.mem_available_mb():.0f} MB")
        return 0
    if a.cmd == "scan":
        for f in a.files:
            print(f"== {f}")
            out = os.path.join(a.out, os.path.basename(f).split(".")[0])
            with open_image(f) as img:
                run(img, out, db_path=os.path.join(a.out, "astroeye.sqlite"), **_kw(a))
        return 0
    if a.cmd == "diff":
        out = os.path.join(a.out, "diff_" + os.path.basename(a.new).split(".")[0])
        with open_image(a.new) as img, open_image(a.ref) as ref:
            run(img, out, ref=ref, db_path=os.path.join(a.out, "astroeye.sqlite"), **_kw(a))
        return 0
    if a.cmd == "mast":
        from .fetch import search, products, download_to_ram
        mm, ds = search(a.target, a.ra, a.dec, a.radius, limit=a.limit)
        print(f"{len(ds)} datasets found")
        if len(ds) == 0:
            return 1
        prods = products(mm, ds, a.suffix)
        print(f"{len(prods)} products, scanning up to {a.max_files}")
        for row in prods[: a.max_files]:
            uri = str(row["uri"] if "uri" in prods.colnames else row["filename"])
            print(f"== {uri}")
            out = os.path.join(a.out, os.path.basename(uri).split(".")[0])
            if a.download:
                local = download_to_ram(mm, uri)
                try:
                    with open_image(local) as img:
                        run(img, out, db_path=os.path.join(a.out, "astroeye.sqlite"), **_kw(a))
                finally:
                    os.remove(local)
            else:
                with open_remote_roman(uri) as img:
                    run(img, out, db_path=os.path.join(a.out, "astroeye.sqlite"), **_kw(a))
        return 0


if __name__ == "__main__":
    sys.exit(main())
