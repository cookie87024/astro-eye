"""A small review web page, served by the Pi itself.

  python -m astroeye review results/            then open http://<pi-address>:8765

Shows the candidates as cards. Press I (interesting) or B (boring), or click.
Every few labels the ranking is re-learned (see learn.py), so the next cards
are more like what you marked interesting. "Unsure" mode shows the objects the
model is least sure about: labelling those teaches it fastest.
Only the Python standard library is used for the server.
"""
import csv
import io
import json
import os
import sqlite3
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import numpy as np

from . import learn, viz

PAGE = r"""<!doctype html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Astro eye review</title>
<style>
:root{--bg:#0b0d12;--card:#151923;--ink:#e6e9ef;--mut:#8a93a6;--good:#3fb37f;--bad:#c45b5b;--acc:#e3b341}
body{margin:0;background:var(--bg);color:var(--ink);font:14px/1.4 system-ui,sans-serif}
header{position:sticky;top:0;background:#0b0d12ee;padding:10px 16px;display:flex;gap:12px;
 align-items:center;flex-wrap:wrap;border-bottom:1px solid #222}
h1{font-size:16px;margin:0 12px 0 0}
button,select{background:#222838;color:var(--ink);border:1px solid #333b50;border-radius:6px;
 padding:6px 10px;font:inherit;cursor:pointer}
#stats{color:var(--mut)}
main{display:grid;grid-template-columns:repeat(auto-fill,minmax(300px,1fr));gap:12px;padding:16px}
.card{background:var(--card);border-radius:10px;padding:8px;border:2px solid transparent}
.card.sel{border-color:var(--acc)}.card.l1{border-color:var(--good)}.card.l0{border-color:var(--bad);opacity:.55}
.card img{width:100%;image-rendering:pixelated;border-radius:6px;background:#000;min-height:120px}
.meta{color:var(--mut);font-size:12px;margin:6px 2px}.tags{color:var(--acc)}
.row{display:flex;gap:6px}.row button{flex:1}
.yes{border-color:var(--good)}.no{border-color:var(--bad)}
</style></head><body>
<header><h1>Astro eye review</h1>
<select id="mode"><option value="top">Most interesting first</option>
<option value="unsure">Model is unsure (teaches it fastest)</option>
<option value="interesting">My interesting list</option></select>
<label>Curve <select id="st"><option>asinh</option><option>linear</option><option>log</option><option>sqrt</option></select></label>
<label>Black level <select id="lo"><option value="1">1%</option><option value="5" selected>5%</option><option value="20">20%</option><option value="50">50%</option></select></label>
<label>White level <select id="hi"><option value="99">99% (faint pops)</option><option value="99.7" selected>99.7%</option><option value="99.9">99.9%</option><option value="100">100% (bright detail)</option></select></label>
<label>Zoom <select id="zm"><option value="96">wide</option><option value="48" selected>normal</option><option value="24">close</option><option value="12">very close</option></select></label>
<button id="more">Next page</button><span id="stats"></span>
<span id="help" style="color:var(--mut)">Keys: arrows move, I interesting, B boring, U clear label</span></header>
<div id="warn" style="display:none;background:#5a1d1d;color:#ffd7d7;padding:8px 16px;font-weight:600"></div>
<main id="grid"></main>
<script>
let items=[],sel=0,offset=0;
const $=s=>document.querySelector(s);
const V=['st','lo','hi','zm'];
V.forEach(k=>{const v=localStorage.getItem('ae_'+k);if(v)$('#'+k).value=v;
  $('#'+k).onchange=()=>{localStorage.setItem('ae_'+k,$('#'+k).value);render()}});
function view(){return V.map(k=>k+'='+encodeURIComponent($('#'+k).value)).join('&')}
async function load(reset){ if(reset){offset=0}
  const r=await fetch(`api/list?mode=${$('#mode').value}&offset=${offset}&n=24`);const d=await r.json();
  items=d.items;sel=0;$('#stats').textContent=d.stats;
  $('#warn').textContent=d.warn||'';$('#warn').style.display=d.warn?'block':'none';render();}
function render(){const g=$('#grid');g.innerHTML='';
  items.forEach((it,i)=>{const c=document.createElement('div');
   c.className='card'+(i==sel?' sel':'')+(it.label===1?' l1':it.label===0?' l0':'');
   c.innerHTML=`<img loading="lazy" src="cutout?run=${it.run_key}&y=${it.y}&x=${it.x}&${view()}">
   <div class="meta">#${offset+i+1} score ${it.rank_score.toFixed(2)}${it.p!=null?' · P(interesting) '+it.p.toFixed(2):''}
   <br><span class="tags">${it.tags||'no tag'}</span> · y ${it.y.toFixed(0)} x ${it.x.toFixed(0)} · ${it.image}</div>
   <div class="row"><button class="yes">Interesting</button><button class="no">Boring</button></div>`;
   c.querySelector('.yes').onclick=()=>label(i,1);c.querySelector('.no').onclick=()=>label(i,0);
   c.onclick=e=>{if(e.target.tagName!='BUTTON'){sel=i;render()}};g.appendChild(c);});}
async function label(i,l){const it=items[i];it.label=(it.label===l)?null:l;
  await fetch('api/label',{method:'POST',headers:{'Content-Type':'application/json','X-Astroeye':'1'},body:JSON.stringify({run_key:it.run_key,y:it.y,x:it.x,label:it.label})});
  sel=Math.min(i+1,items.length-1);render();}
$('#mode').onchange=()=>load(true);$('#more').onclick=()=>{offset+=24;load(false)};
document.onkeydown=e=>{if(e.key=='ArrowRight')sel=Math.min(sel+1,items.length-1);
 else if(e.key=='ArrowLeft')sel=Math.max(sel-1,0);else if(e.key=='i')return label(sel,1);
 else if(e.key=='b')return label(sel,0);else if(e.key=='u'&&items[sel].label!=null)return label(sel,items[sel].label)
 else return;render();};
load(true);
</script></body></html>"""


class Review:
    def __init__(self, db_path, outdir):
        self.db_path, self.outdir = db_path, outdir
        self.lock = threading.Lock()
        self.images = {}
        self.img_lock = threading.Lock()
        self.failed, self.open_errors = {}, {}
        self.cache_dir = os.path.join(outdir, "review_cutouts")
        os.makedirs(self.cache_dir, exist_ok=True)
        self.dirty, self.last_train = True, 0.0
        from . import store
        store.connect(db_path).close()    # creates tables added by newer versions
        self.reload()

    def db(self):
        d = sqlite3.connect(self.db_path, timeout=30)
        d.row_factory = sqlite3.Row
        return d

    def reload(self):
        with self.db() as d:
            self.rows = [dict(r) for r in d.execute(
                "SELECT * FROM objects WHERE run_key NOT IN (SELECT run_key FROM superseded)")]
            self.runs = {r["run_key"]: dict(r) for r in d.execute("SELECT * FROM runs")}
            self.labels = {(r["run_key"], round(r["y"], 1), round(r["x"], 1)): r["label"]
                           for r in d.execute("SELECT * FROM labels")}
        self.retrain()

    def retrain(self):
        if not self.rows:
            self.rank, self.p, self.method = np.array([]), None, "no objects yet"
            return
        self.rank, self.p, self.method = learn.rerank(self.rows, self.labels)
        self.dirty, self.last_train = False, time.time()

    def set_label(self, run_key, y, x, label):
        k = (run_key, round(y, 1), round(x, 1))
        with self.lock, self.db() as d:
            if label is None:
                d.execute("DELETE FROM labels WHERE run_key=? AND y=? AND x=?", k)
                self.labels.pop(k, None)
            else:
                d.execute("INSERT OR REPLACE INTO labels VALUES(?,?,?,?,?)", (*k, int(label), time.time()))
                self.labels[k] = int(label)
            self.dirty = True

    def listing(self, mode, offset, n):
        try:   # autonomous mode keeps adding results: pick them up
            mt = os.path.getmtime(self.db_path)
            if mt > getattr(self, "_mtime", 0) + 1 and time.time() - self.last_train > 60:
                self._mtime = mt
                with self.lock:
                    self.reload()
        except OSError:
            pass
        with self.lock:
            if self.dirty:
                self.retrain()   # < 1 s for tens of thousands of candidates
            if mode == "unsure" and self.p is not None:
                order = np.argsort(np.abs(self.p - 0.5))
                order = [i for i in order if self._key(i) not in self.labels]
            elif mode == "interesting":
                order = [i for i in np.argsort(-self.rank) if self.labels.get(self._key(i)) == 1]
            else:
                order = list(np.argsort(-self.rank))
            sel = order[offset: offset + n]
            items = []
            for i in sel:
                r = self.rows[i]
                items.append(dict(run_key=r["run_key"], y=r["y"], x=r["x"], tags=r["tags"],
                                  rank_score=float(self.rank[i]),
                                  p=None if self.p is None else float(self.p[i]),
                                  label=self.labels.get(self._key(i)),
                                  image=os.path.basename(str(self.runs.get(r["run_key"], {}).get("image", "")))))
            npos = sum(1 for v in self.labels.values() if v == 1)
            stats = (f"{len(self.rows)} candidates · {npos} interesting · "
                     f"{len(self.labels) - npos} boring · ranking: {self.method}")
            from .guard import disk_message
            return dict(items=items, stats=stats, warn=disk_message(self.outdir))

    def _key(self, i):
        r = self.rows[i]
        return (r["run_key"], round(r["y"], 1), round(r["x"], 1))

    def cutout(self, run_key, y, x, mode="asinh", lo=5.0, hi=99.7, half=48):
        """PNG bytes for one card. Tries, in order: the cache; the pixels kept
        at scan time (stamps); the image itself (local file, or MAST again if
        it was streamed); the PNG made at scan time; a 'not available' tile.
        Never returns nothing, so the page never shows a broken image."""
        mode = mode if mode in viz.STRETCHES else "asinh"
        lo, hi, half = min(max(lo, 0), 99), min(max(hi, lo + 0.1), 100), int(min(max(half, 6), 256))
        name = f"{run_key}_{int(y)}_{int(x)}_{mode}_{lo:g}_{hi:g}_{half}.png"
        path = os.path.join(self.cache_dir, name)
        if os.path.exists(path):
            with open(path, "rb") as f:
                return f.read()
        run = self.runs.get(run_key)
        if not run:
            return viz.message_png("unknown run")
        kw = dict(half=half, mode=mode, lo_pct=lo, hi_pct=hi)
        try:
            if not run.get("ref_image") and half <= self.STAMP_HALF:
                from .store import load_stamp
                with self.db() as d:
                    st = load_stamp(d, run_key, y, x)
                if st is not None:
                    a, y0, x0 = st
                    viz.cutout_png(a, y - y0, x - x0, path, **kw)
                    return self._read(path)
            img, ref = self._open(run)
            if img is not None:
                with self.img_lock:
                    viz.cutout_png(img.data, y, x, path, ref=None if ref is None else ref.data, **kw)
                return self._read(path)
        except Exception as e:
            print(f"[review] cutout {run_key} y={y:.0f} x={x:.0f}: {type(e).__name__}: {e}")
        png = self._scan_png(run, y, x)
        if png is not None:
            return png
        return viz.message_png("image not available", self.open_errors.get(run["image"], "")[:60])

    STAMP_HALF = 48
    RETRY_S = 600

    @staticmethod
    def _read(path):
        with open(path, "rb") as f:
            return f.read()

    def _open(self, run):
        """Open (and keep open: at most 2) the run's image, or (None, None).
        A failed open is not retried for 10 minutes, so a missing file or an
        offline Pi does not stall every card."""
        from .io import open_any
        key = run["image"]
        with self.img_lock:
            if key in self.images:
                return self.images[key], self.images.get(key + "|ref")
            if time.time() - self.failed.get(key, 0) < self.RETRY_S:
                return None, None
            try:
                print(f"[review] opening {key} (a streamed Roman image is read from MAST again, "
                      f"this can take a minute)")
                img = open_any(key)
                ref = open_any(run["ref_image"]) if run.get("ref_image") else None
            except Exception as e:
                self.failed[key] = time.time()
                self.open_errors[key] = f"{type(e).__name__}: {e}"
                print(f"[review] cannot open {key}: {self.open_errors[key]}")
                return None, None
            while len(self.images) >= 4:        # 2 images (+ refs)
                self.images.pop(next(iter(self.images))).close()
            self.images[key] = img
            if ref is not None:
                self.images[key + "|ref"] = ref
            return img, ref

    def _scan_png(self, run, y, x):
        """The fixed-stretch PNG the scan saved for its top candidates."""
        with self.db() as d:
            r = d.execute("SELECT cutout FROM objects WHERE run_key=? AND abs(y-?)<0.05 AND abs(x-?)<0.05",
                          (run["run_key"], y, x)).fetchone()
        if not r or not r[0]:
            return None
        base = os.path.basename(str(run["image"])).split(".")[0]
        import glob
        for folder in (base, "diff_" + base, os.path.join("*", base)):   # scan/mast, diff, auto (p<program>/)
            for p in glob.glob(os.path.join(glob.escape(self.outdir), folder, "cutouts", glob.escape(r[0]))):
                return self._read(p)
        return None


def label_request_allowed(headers):
    """Only the review page itself may change labels, not some other website open in a browser
    on the same network (cross-site request forgery).

    - The page sends a custom X-Astroeye header with a JSON body. A browser will not let another
      site add a custom header or a JSON content type without first asking this server (a CORS
      preflight), and this server never says yes, so such requests are never sent.
    - If the browser says where the request came from (Origin), it must be this same server.
      This also stops a page that tricks DNS into pointing its own name at the Pi.
    Command-line tools (curl, scripts) send no Origin and only need the header.
    """
    if headers.get("X-Astroeye") != "1":
        return False
    if (headers.get("Content-Type") or "").split(";")[0].strip().lower() != "application/json":
        return False
    origin = headers.get("Origin")
    if origin is not None:
        if origin == "null" or urlparse(origin).netloc.lower() != (headers.get("Host") or "").lower():
            return False
    return True


def serve(results_dir, host="0.0.0.0", port=8765, db_name="astroeye.sqlite"):
    db_path = os.path.join(results_dir, db_name)
    if not os.path.exists(db_path):
        raise SystemExit(f"no {db_path}; run a scan first")
    rv = Review(db_path, results_dir)

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, code, body, ctype):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            u = urlparse(self.path)
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            if u.path in ("/", "/index.html"):
                return self._send(200, PAGE.encode(), "text/html; charset=utf-8")
            if u.path == "/api/list":
                d = rv.listing(q.get("mode", "top"), int(q.get("offset", 0)), int(q.get("n", 24)))
                return self._send(200, json.dumps(d).encode(), "application/json")
            if u.path == "/cutout":
                png = rv.cutout(q.get("run", ""), float(q.get("y", 0)), float(q.get("x", 0)),
                                q.get("st", "asinh"), float(q.get("lo", 5)), float(q.get("hi", 99.7)),
                                int(q.get("zm", 48)))
                return self._send(200, png, "image/png")
            if u.path == "/api/export":
                buf = io.StringIO()
                w = csv.writer(buf)
                w.writerow(["image", "y", "x", "tags", "label"])
                for r in rv.rows:
                    lab = rv.labels.get((r["run_key"], round(r["y"], 1), round(r["x"], 1)))
                    if lab is not None:
                        img = rv.runs.get(r["run_key"], {}).get("image", "")
                        w.writerow([img, f"{r['y']:.1f}", f"{r['x']:.1f}", r["tags"],
                                    "interesting" if lab == 1 else "boring"])
                return self._send(200, buf.getvalue().encode(), "text/csv")
            self._send(404, b"not found", "text/plain")

        def do_POST(self):
            if urlparse(self.path).path != "/api/label":
                return self._send(404, b"not found", "text/plain")
            if not label_request_allowed(self.headers):
                return self._send(403, b"labels can only be changed from the review page", "text/plain")
            n = int(self.headers.get("Content-Length", 0))
            d = json.loads(self.rfile.read(n) or b"{}")
            rv.set_label(d["run_key"], float(d["y"]), float(d["x"]), d.get("label"))
            self._send(200, b"{}", "application/json")

    srv = ThreadingHTTPServer((host, port), H)
    print(f"review page: http://{'<this-pi-address>' if host == '0.0.0.0' else host}:{port}  "
          f"({len(rv.rows)} candidates). Ctrl+C to stop.")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
