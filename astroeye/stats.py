"""`astroeye stats`: turn the timings every scan already records into a short,
shareable report of how fast this machine really is.

Each finished image adds a row to the `runs` table of results/astroeye.sqlite
(wall time, RAM, CPU temperature and, since v0.9.2, CPU use, time spent reading
the file, temperature pauses, Pi throttling and what the machine is). This
module only reads that table and writes two files:

  pi-stats.md    a Markdown page, ready to commit to the repo or paste anywhere
  pi-stats.json  the same numbers for scripts

Nothing personal goes in: no hostname, user name, IP address or local paths.
Image names are the public MAST product names.
"""
import json
import os
import sqlite3
import statistics
import time

THROTTLE_BITS = {0: "under-voltage now", 1: "frequency capped now", 2: "throttled now",
                 3: "soft temperature limit now", 16: "under-voltage happened",
                 17: "frequency capping happened", 18: "throttling happened",
                 19: "soft temperature limit happened"}


def _j(s):
    try:
        return json.loads(s) if s else {}
    except ValueError:
        return {}


def load_runs(db_path):
    db = sqlite3.connect(db_path)
    db.row_factory = sqlite3.Row
    cols = {r[1] for r in db.execute("PRAGMA table_info(runs)")}
    rows = db.execute("SELECT * FROM runs ORDER BY finished").fetchall()
    db.close()
    out = []
    for r in rows:
        st = _j(r["stats"]) if "stats" in cols else {}
        shape = _j(r["shape"]) or [0, 0]
        plan = _j(r["plan"])
        px = st.get("pixels") or (shape[0] * shape[1] if len(shape) == 2 else 0)
        out.append(dict(
            finished=r["finished"], image=os.path.basename(str(r["image"] or "")),
            diff=bool(r["ref_image"]), shape=shape, mpx=px / 1e6, seconds=r["seconds"],
            peak_rss_mb=r["peak_rss_mb"], system_peak_mb=r["system_peak_mb"],
            max_temp_c=r["max_temp_c"], workers=plan.get("workers"), tile=plan.get("tile"),
            sector=plan.get("sector"), **{k: v for k, v in st.items() if k not in ("pixels",)}))
    return out


def _kind(r):
    name = r["image"]
    if name.endswith("_coadd.asdf"):
        return "L3 skycell coadd"
    if name.endswith("_cal.asdf"):
        return "L2 detector image"
    return "other images"


def _machine_label(r):
    m = r.get("machine")
    if not m:
        return "machine not recorded (scanned before v0.9.2)"
    lab = f"{m.get('model', 'unknown')}, {m.get('cores')} cores, {round((m.get('ram_mb') or 0) / 1024)} GB RAM"
    if r.get("pretend_ram_mb"):
        lab += f" (rehearsing {r['pretend_ram_mb'] / 1024:.0f} GB)"
    return lab


def _q(vals, p):
    v = sorted(x for x in vals if x is not None)
    if not v:
        return None
    k = (len(v) - 1) * p
    lo = int(k)
    hi = min(lo + 1, len(v) - 1)
    return v[lo] + (v[hi] - v[lo]) * (k - lo)


def summarise(runs):
    """Group by machine, then by kind of file. Resumed runs are left out of the
    speed numbers (they only timed the sectors left over)."""
    groups = {}
    for r in runs:
        groups.setdefault(_machine_label(r), {}).setdefault(_kind(r), []).append(r)
    res = {}
    for mach, kinds in groups.items():
        res[mach] = {}
        for kind, rs in kinds.items():
            full = [r for r in rs if not r.get("resumed")]
            sec = [r["seconds"] for r in full]
            spm = [r["seconds"] / r["mpx"] for r in full if r["mpx"]]
            read = [r.get("read_s") for r in full]
            ana = [r["seconds"] - r["read_s"] for r in full if r.get("read_s") is not None]
            ram_pct = [100 * r["system_peak_mb"] / r["ram_total_mb"] for r in rs
                       if r.get("ram_total_mb") and r["system_peak_mb"]]
            if not ram_pct:
                ram_pct = [None]
            res[mach][kind] = dict(
                files=len(rs), timed=len(full),
                mpx=_q([r["mpx"] for r in rs], 0.5),
                seconds_median=_q(sec, 0.5), seconds_p90=_q(sec, 0.9),
                seconds_min=_q(sec, 0), seconds_max=_q(sec, 1),
                s_per_mpx_median=_q(spm, 0.5),
                read_s_median=_q(read, 0.5), analysis_s_median=_q(ana, 0.5),
                cpu_busy_median=_q([r.get("cpu_busy_pct") for r in full], 0.5),
                system_ram_peak_mb_max=_q([r["system_peak_mb"] for r in rs], 1),
                system_ram_peak_pct_max=_q(ram_pct, 1),
                peak_rss_mb_max=_q([r["peak_rss_mb"] for r in rs], 1),
                max_temp_c=_q([r["max_temp_c"] for r in rs], 1),
                temp_pause_s_total=sum(r.get("temp_pause_s") or 0 for r in rs),
                workers=sorted({r["workers"] for r in rs if r["workers"]}),
                sources=sorted({r.get("source") for r in rs if r.get("source")}),
            )
    return res


def _f(v, fmt="{:.0f}", unit=""):
    return "n/a" if v is None else fmt.format(v) + unit


def _dur(s):
    if s is None:
        return "n/a"
    return f"{s:.0f} s" if s < 120 else f"{s / 60:.1f} min"


def throttle_text(v):
    if v is None:
        return "not available"
    if v == 0:
        return "never throttled or under-volted since boot"
    return ", ".join(t for b, t in THROTTLE_BITS.items() if v >> b & 1) + f" (0x{v:x})"


def markdown(runs, summary, last=15):
    now = time.strftime("%Y-%m-%d %H:%M", time.localtime())
    span = ""
    if runs:
        a, b = (time.strftime("%Y-%m-%d", time.localtime(runs[i]["finished"])) for i in (0, -1))
        span = f", scanned {a} to {b}"
    L = [f"# Astro eye speed on a real machine",
         "",
         f"Made by `astroeye stats` on {now} from {len(runs)} finished images{span}.",
         "Speed numbers leave out runs that resumed after a stop (they only timed part of the image).",
         ""]
    for mach, kinds in summary.items():
        L += [f"## {mach}", ""]
        rs = [r for r in runs if _machine_label(r) == mach]
        m = next((r["machine"] for r in rs if r.get("machine")), None)
        if m:
            L.append(f"{m.get('os')}, Python {m.get('python')}, astroeye {m.get('astroeye')}, {m.get('arch')}.")
        thr = [r.get("throttled") for r in rs if r.get("throttled") is not None]
        if thr:
            L.append(f"Pi throttling at the last scan: {throttle_text(thr[-1])}.")
        if L[-1] != "":
            L.append("")
        L += ["| | " + " | ".join(kinds) + " |",
              "|---|" + "---|" * len(kinds)]
        rows = [
            ("files scanned (timed)", lambda s: f"{s['files']} ({s['timed']})"),
            ("image size", lambda s: _f(s["mpx"], "{:.1f}", " Mpx")),
            ("time per file, median", lambda s: _dur(s["seconds_median"])),
            ("time per file, 90% under", lambda s: _dur(s["seconds_p90"])),
            ("fastest / slowest", lambda s: f"{_dur(s['seconds_min'])} / {_dur(s['seconds_max'])}"),
            ("seconds per megapixel, median", lambda s: _f(s["s_per_mpx_median"], "{:.2f}")),
            ("of which reading the file (download + decompress)", lambda s: _dur(s["read_s_median"])),
            ("of which analysis", lambda s: _dur(s["analysis_s_median"])),
            ("whole-machine CPU busy, median", lambda s: _f(s["cpu_busy_median"], unit="%")),
            ("workers", lambda s: ", ".join(map(str, s["workers"])) or "n/a"),
            ("system RAM peak, highest", lambda s: _f(s["system_ram_peak_mb_max"], unit=" MB")
             + ("" if s["system_ram_peak_pct_max"] is None else f" ({s['system_ram_peak_pct_max']:.0f}%)")),
            ("biggest process RSS", lambda s: _f(s["peak_rss_mb_max"], unit=" MB")),
            ("CPU temperature, highest", lambda s: _f(s["max_temp_c"], unit=" C")),
            ("time paused to cool down, total", lambda s: _dur(s["temp_pause_s_total"])),
            ("read from", lambda s: ", ".join(s["sources"]) or "n/a"),
        ]
        for name, fn in rows:
            L.append(f"| {name} | " + " | ".join(fn(s) for s in kinds.values()) + " |")
        L.append("")
    if runs:
        L += [f"## Last {min(last, len(runs))} images", "",
              "| finished | image | Mpx | time | read | CPU busy | RAM peak | max temp |",
              "|---|---|---|---|---|---|---|---|"]
        for r in runs[-last:][::-1]:
            L.append(f"| {time.strftime('%m-%d %H:%M', time.localtime(r['finished']))} | `{r['image']}`"
                     f"{' (resumed)' if r.get('resumed') else ''} | {r['mpx']:.1f} | {_dur(r['seconds'])} | "
                     f"{_dur(r.get('read_s'))} | {_f(r.get('cpu_busy_pct'), unit='%')} | "
                     f"{_f(r['system_peak_mb'], unit=' MB')} | {_f(r['max_temp_c'], unit=' C')} |")
        L.append("")
    L += ["Times are wall-clock for one image, from opening it to saving the results.",
          "CPU busy counts every program on the machine (100% = all cores busy).", ""]
    return "\n".join(L)


def write(results="results", out=None, last=15):
    db_path = os.path.join(results, "astroeye.sqlite")
    if not os.path.exists(db_path):
        raise SystemExit(f"no {db_path} yet: scan something first")
    runs = load_runs(db_path)
    if not runs:
        raise SystemExit("no finished images in the database yet")
    summary = summarise(runs)
    md_path = out or os.path.join(results, "pi-stats.md")
    if os.path.isdir(md_path):
        md_path = os.path.join(md_path, "pi-stats.md")
    os.makedirs(os.path.dirname(os.path.abspath(md_path)), exist_ok=True)
    with open(md_path, "w") as f:
        f.write(markdown(runs, summary, last))
    js_path = os.path.splitext(md_path)[0] + ".json"
    with open(js_path, "w") as f:
        json.dump(dict(made=time.time(), summary=summary,
                       runs=[{k: v for k, v in r.items()} for r in runs]), f, indent=1, default=str)
    return md_path, js_path, summary
