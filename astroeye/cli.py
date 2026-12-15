"""Command line entry point.

  python -m astroeye scan FILE [FILE ...]           find odd objects in local images
  python -m astroeye diff NEW REF                   transients between two epochs (same grid)
  python -m astroeye mast --target "M 42"           search MAST and scan results, streaming
  python -m astroeye plan FILE                      show how it would split FILE on this machine
  python -m astroeye auto results                   autonomous: every public Roman image, forever
  python -m astroeye review results                 label candidates in a browser, re-rank
  python -m astroeye export results                 pictures + list of what you marked Interesting
  python -m astroeye backup-setup URL                one-time: back up finds to a private GitHub repo
  python -m astroeye stats results                  speed/CPU/RAM/temperature report (pi-stats.md)
  python -m astroeye status                         Pi temperature / RAM check
"""
import argparse
import os
import sys

from . import guard


def _common(p):
    p.add_argument("-o", "--out", default="results", help="output folder (small files only)")
    p.add_argument("--max-ram", type=float, default=90,
                   help="never let total system RAM use go above this %% (default 90)")
    p.add_argument("--max-cpu", type=float, default=90,
                   help="CPU share to use, sets the worker count (default 90%% -> 3 of 4 cores)")
    p.add_argument("--sector", type=int, help="sector side in px (default: as big as RAM allows)")
    p.add_argument("--tile", type=int, help="tile side in px (default: auto)")
    p.add_argument("--overlap", type=int, default=64)
    p.add_argument("-j", "--workers", type=int, help="parallel workers (default: auto)")
    p.add_argument("--pretend-ram-mb", type=float,
                   help="plan as if the machine had this much RAM (e.g. 8000 to rehearse a Pi)")
    p.add_argument("--no-resume", action="store_true", help="redo sectors already done")
    p.add_argument("--nsigma", type=float, default=5.0)
    p.add_argument("--min-area", type=int, default=5)
    p.add_argument("--top", type=int, default=30, help="how many candidates get cutout PNGs")
    p.add_argument("--hot", type=float, default=75.0, help="pause above this CPU temp (C)")


def _kw(a):
    return dict(tile=a.tile, sector=a.sector, overlap=a.overlap, workers=a.workers,
                nsigma=a.nsigma, min_area=a.min_area, top=a.top, hot_c=a.hot,
                max_ram=a.max_ram / 100, max_cpu=a.max_cpu / 100, total_mb=a.pretend_ram_mb,
                resume=not a.no_resume)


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
    m.add_argument("--suffix", default="_coadd.asdf,_cal.asdf",
                   help="which files: _coadd.asdf = L3 skycell, _cal.asdf = L2 detector")
    m.add_argument("--download", action="store_true", help="copy to RAM disk first instead of remote reads")
    sub.add_parser("status")
    au = sub.add_parser("auto", help="run forever: analyse every public Roman image, re-check every few days")
    au.add_argument("results", nargs="?", default="results")
    au.add_argument("--programs", default="1000-1300",
                    help="Roman program ids to watch (commissioning ones are 1006-1093)")
    au.add_argument("--check-days", type=float, default=1.0, help="how often to ask MAST for new data")
    au.add_argument("--full-days", type=float, default=7.0,
                    help="how often to re-list everything (finds withdrawn data); daily checks only ask for changes")
    au.add_argument("--levels", default="3,2",
                    help="which products: 3 = L3 skycell visit coadds, 2 = L2 single-detector images")
    au.add_argument("--hours", help="only work in this daily window, Pi local time, e.g. 8-19 or 8:30-19 "
                    "(paused outside it, resumes where it stopped)")
    au.add_argument("--work-min", type=float, default=0, help="inside the window, work this many minutes...")
    au.add_argument("--rest-min", type=float, default=0, help="...then rest this many minutes (e.g. 50 and 10)")
    au.add_argument("--once", action="store_true", help="do one MAST check, print the status and exit")
    au.add_argument("--show", action="store_true", help="print the queue status and exit")
    for k in ("--max-ram", "--max-cpu"):
        au.add_argument(k, type=float, default=90)
    au.add_argument("--hot", type=float, default=75.0)
    rv = sub.add_parser("review", help="web page to label candidates; re-ranks from your labels")
    rv.add_argument("results", nargs="?", default="results")
    rv.add_argument("--port", type=int, default=8765)
    rv.add_argument("--host", default="0.0.0.0", help="0.0.0.0 = reachable from your home network")
    ex = sub.add_parser("export", help="pictures, sky positions and a shareable folder of your Interesting finds")
    ex.add_argument("results", nargs="?", default="results")
    ex.add_argument("-o", "--out", help="output folder (default: <results>/finds)")
    ex.add_argument("--size", type=int, default=256, help="picture side in image pixels (default 256)")
    ex.add_argument("--push", action="store_true",
                    help="then back the finds up to your private GitHub repo (set up once with backup-setup)")
    ex.add_argument("--no-colour", action="store_true",
                    help="skip colour pictures (they read the other filters from MAST, the slow part)")
    bs = sub.add_parser("backup-setup", help="one-time: back up results/finds to a private GitHub repo")
    bs.add_argument("repo", help="e.g. https://github.com/you/astro-eye-finds.git (keep it private)")
    bs.add_argument("results", nargs="?", default="results")
    stp = sub.add_parser("stats", help="speed, CPU, RAM and temperature of past scans, as a shareable report")
    stp.add_argument("results", nargs="?", default="results")
    stp.add_argument("-o", "--out", help="where to write the report (default: <results>/pi-stats.md); "
                     "e.g. docs/pi-stats.md inside your astro-eye clone, to commit it")
    stp.add_argument("--last", type=int, default=15, help="how many recent images to list one by one")
    pl = sub.add_parser("plan", help="show the sector/tile plan for a file without running")
    pl.add_argument("file"); _common(pl)
    a = ap.parse_args(argv)

    from .io import open_any as open_image, open_remote_roman
    from .pipeline import run
    guard.be_nice()

    if a.cmd == "status":
        t = guard.cpu_temp_c()
        print(f"CPU temp: {f'{t:.1f} C' if t is not None else 'not available on this system'}   "
              f"RAM available: {guard.mem_available_mb():.0f} MB   mode: {__import__('astroeye.pipeline').pipeline.mp_mode()}")
        free, total, level = guard.disk(".")
        if free is not None:
            print(f"SD card: {free:.1f} GB free of {total:.0f} GB ({level})")
        msg = guard.disk_message(".")
        if msg:
            print("WARNING: " + msg)
        return 0
    if a.cmd == "auto":
        from .auto import Auto, MastArchive, parse_programs
        kw = dict(max_ram=a.max_ram / 100, max_cpu=a.max_cpu / 100, hot_c=a.hot)
        progs = parse_programs(a.programs)
        levels = [{"3": 0, "2": 1}[x.strip()] for x in a.levels.split(",") if x.strip()]
        opts = dict(full_days=a.full_days, levels=levels)
        if a.show:
            print(Auto(a.results, None, progs, a.check_days, **opts).status())
            return 0
        auto = Auto(a.results, MastArchive(), progs, a.check_days, scan_kwargs=kw, **opts)
        if a.once:
            auto.discover()
            print(auto.status())
            return 0
        from .auto import Schedule
        sched = Schedule(a.hours, a.work_min, a.rest_min)
        print(f"[auto] {sched.describe()}")
        auto.run_forever(sched)
        return 0
    if a.cmd == "review":
        from .review import serve
        serve(a.results, a.host, a.port)
        return 0
    if a.cmd == "export":
        from .export import export
        export(a.results, a.out, a.size, colour=not a.no_colour)
        if a.push:
            if a.out and os.path.abspath(a.out) != os.path.abspath(os.path.join(a.results, "finds")):
                raise SystemExit("--push backs up <results>/finds; leave out -o")
            from .backup import push
            push(a.results)
        return 0
    if a.cmd == "stats":
        from .stats import write
        md, js, summary = write(a.results, a.out, a.last)
        for mach, kinds in summary.items():
            print(mach)
            for kind, st in kinds.items():
                med = st["seconds_median"]
                print(f"  {kind}: {st['files']} files, median "
                      f"{'n/a' if med is None else f'{med:.0f} s'} per file")
        print(f"wrote {md}\n      {js}")
        return 0
    if a.cmd == "backup-setup":
        from .backup import setup
        setup(a.results, a.repo)
        return 0
    if a.cmd == "plan":
        import numpy as np
        from . import budget
        from .io import read_window
        with open_image(a.file) as img:
            cy, cx = img.shape[0] // 2, img.shape[1] // 2
            h = min(512, cy, cx)
            bpp = budget.calibrate_bytes_per_px(np.nan_to_num(read_window(img, cy - h, cy + h, cx - h, cx + h)))
            p = budget.make_plan(img.shape, bpp, a.max_ram / 100, a.max_cpu / 100, a.workers,
                                 a.tile, a.sector, a.overlap, total_mb=a.pretend_ram_mb)
            print(p.describe(img.shape), f"(measured {bpp:.0f} bytes/pixel)")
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
