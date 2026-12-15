# Astro eye: hunting odd things in Nancy Grace Roman Space Telescope images on a Raspberry Pi 4B

Version 0.9.2: `astroeye stats` writes a speed / CPU / RAM / temperature report of your real scans (`pi-stats.md`), ready to commit. Version 0.8: `astroeye export` makes full-resolution and colour pictures of your Interesting finds, ready to share. Version 0.7: first run on a real Raspberry Pi fixed two bugs (bright saturated stars were all called "arcs", and the review page showed broken pictures for images streamed from MAST). Version 0.6: checked on real Roman data. Autonomous mode (every public Roman image, re-checked daily). Review page that learns what you find interesting. Proper deblending (Source Extractor method). Full-resolution, sector-by-sector processing sized to your Pi. Tested on synthetic Roman-style images
and, since v0.6, **on real Roman data from MAST**. Since v0.7 it has been run many times on a **real Raspberry Pi 4B** (8 GB, SD card only): scan, review page, export and autonomous mode with `--hours`.

## What has been tested on real Roman data (14 Dec 2026)

Real files from MAST, run on a cloud machine held to Raspberry Pi 4B limits (8 GB RAM,
3 workers). The numbers below come from that cloud run; the pipeline has since been run many times on a
real Pi 4B too (see [First run on a real Pi](docs/real-data-test.md#first-run-on-a-real-pi-15-dec-2026-v07)). Full write-up: [docs/real-data-test.md](docs/real-data-test.md).

| file (program 1059, Carina, RA 160 Dec -58) | what it is | objects | time | peak RAM |
|---|---|---|---|---|
| `r0105901001001008002_0004_wfi10_f146_cal.asdf` | L2, one detector, F146 filter, 4088x4088 | 27,157 | 15 s | 0.9 GB |
| `r01059_p_v01001001001001_160m57x48y35_f062_coadd.asdf` | L3 skycell, F062, 21% covered | 1,134 | 10 s | 1.0 GB |
| `r01059_p_v01001001007003_160m57x54y24_f213_coadd.asdf` | L3 skycell, F213, streamed by autonomous mode | 16,425 | 25 s incl. download | 1.1 GB |

Also tested: the MAST search (all ~935,000 Roman WFI datasets), one daily check of program 1059
(5,152 files queued), and the review page on these results.

**A faint straight trail** crossing the F146 detector, found as the #1 candidate
(satellite, asteroid or a scattered-light glint):

![faint trail cutouts](docs/real-data/l2-faint-trail-cutouts.png)

**Diffraction spikes** from a very bright star just outside the F213 skycell: the top 9
candidates. Real optics, not new physics, so this is what "Boring" on the review page is for:

![diffraction spikes in a Roman skycell](docs/real-data/l3-skycell-f213-spikes-overview.jpg)

## Sharing what you find

After marking candidates Interesting on the review page:

```bash
python -m astroeye export results          # -> results/finds/ (add --no-colour to skip the slow colour step)
```

For each Interesting pick it makes a full-resolution picture, a **colour picture** when MAST has the
same skycell in other filters (blue/green/red = shortest/middle/longest wavelength; the Orion skycell
has F062, F106, F146, F158 and F213), its sky position (RA/Dec) and links to the data at MAST.
It also writes `finds.csv` and a `README.md` gallery, so the `finds/` folder can be pushed to a
GitHub repository as it is. Below: four Orion Nebula picks, F146 on top, colour (F062/F146/F213) below.

![export example](docs/real-data/orion-export-example.jpg)

Each image with finds also gets a whole-image overview with the finds circled in red and numbered
as in the gallery:

![finds marked on the whole image](docs/real-data/orion-finds-overview.jpg)

### Backing up your finds to a private GitHub repository

1. Make a **private** repository on GitHub, e.g. `astro-eye-finds`.
2. Make a fine-grained token: GitHub > Settings > Developer settings > Personal access tokens >
   Fine-grained tokens > Generate new token. Repository access: **Only select repositories**, pick
   `astro-eye-finds`. Permissions: **Contents: Read and write** (nothing else). Copy it.
3. On the Pi, once: `python -m astroeye backup-setup https://github.com/<you>/astro-eye-finds.git`
   and paste the token when asked. It is stored in `~/.config/astroeye/github-token`, readable by
   your user only, and never written into the repository.
4. From then on: `python -m astroeye export results --push`. Only new picks are processed again.
   For an automatic daily backup at 19:30, install `deploy/astroeye-backup.timer` (instructions inside).

## The data (as of Dec 2026)

- Roman launched on 30 Aug 2026; first images came out on 7 Dec 2026.
- Since 8 Dec 2026, commissioning data are public at **MAST** (Roman WFI search,
  or `astroquery.mast.MastMissions(mission="roman_wfi")`, astroquery >= 0.4.12).
- Files are **ASDF**, not FITS. One file per detector (18 detectors per exposure).
  - L2 `_cal` image: 4088x4088 float32 (67 MB of pixels) plus dq/error arrays.
  - L3 mosaic "skycell": 5000x5000 float32 on a fixed sky grid.
  - Arrays inside are lz4-compressed.
- STScI says the total volume is huge (the LMC first image alone is 2.5 TB of raw
  data) and recommends cloud work. So the Pi should **stream**, never mirror.
- Simulated Roman images (OpenUniverse 2024) are free on AWS:
  `aws s3 ls --no-sign-request s3://nasa-irsa-simulations/openuniverse2024/roman/`

## Full resolution, one sector at a time

Nothing is ever downsampled for the search (only the overview picture is).
Big images are cut into **sectors**; each sector is read at full resolution,
its **tiles** are analysed in parallel by all workers, the sector is scored,
its best candidates and cutouts are saved, and it is freed before the next one.
At the end all sectors' candidates are ranked together.

**How big is a sector?** The program works it out on the machine it runs on:

1. It analyses one 1024x1024 sample and measures the real memory cost
   (about 77 bytes per pixel, all temporary arrays included).
2. It takes the RAM cap (default **90% of total RAM**), subtracts what other
   programs already use, and picks the biggest tile size that keeps all
   workers under 40% of what is left.
3. The rest goes to the sector, balanced so there are no thin slivers.
4. Workers = 90% of CPU cores (3 of 4 on a Pi 4B, so the Pi stays responsive).

`python -m astroeye plan FILE` shows the plan without running. Examples for a
20000x20000 image (measured here):

| Machine RAM | Workers | Tile | Sector | Sectors |
|---|---|---|---|---|
| 8 GB (Pi 4B) | 3 | 3072 px | 10000 px | 4 |
| 4 GB | 3 | 2048 px | 10000 px | 4 |
| 2 GB | 3 | 1536 px | 6667 px | 9 |

**While it runs**, before every tile starts it checks system RAM and CPU temperature:
above the RAM cap it waits for running tiles to finish; above 75 C it pauses until 65 C.

**Crash-safe:** every finished sector is saved. Re-run the same command after
a crash or power cut and it continues where it stopped.

Knobs: `--max-ram 90` (percent), `--max-cpu 90`, `--sector`, `--tile`, `-j`,
`--pretend-ram-mb 8000` (rehearse a smaller machine), `--no-resume`.

**Why not the GPU?** The Pi 4's VideoCore VI has no usable compute path from Python
(no CUDA/OpenCL for it), so numpy/scipy on the 4 ARM cores is the fastest option.
**Bigger sectors are not faster**: the CPU is the bottleneck, so extra RAM goes to
larger tiles (fewer edge effects) rather than to idle buffers.

## How it stays kind to the Pi

| Problem | What the code does |
|---|---|
| Huge data volume | Roman files are read **remotely** (HTTP range reads through astroquery); remote FITS by sections. Only `data` + `dq` are fetched. Nothing big touches the SD card. |
| SD card wear | Only results are written: one SQLite file, cutout PNGs, a small overview. |
| Compressed files | Roman ASDF arrays are lz4-compressed and must be decompressed whole (67 MB for an L2 detector, 100 MB for an L3 skycell). Uncompressed FITS/ASDF are memory-mapped and read per sector. |
| Heat | Pauses above 75 C, resumes at 65 C; runs at low CPU and IO priority. |

## What it looks for

1. **Single-image weirdness** (`scan`, `mast`): finds every object (background-subtracted,
   5 sigma, touching objects split with Source Extractor-style deblending via `sep`,
   the same method Roman's own pipeline uses), measures shape (elongation, rotational asymmetry, size-for-its-brightness,
   peak offset), and scores how far each object is from the image's *typical* object
   (robust z-scores + Isolation Forest). Brightness alone does not count as weird.
   Tags: `streak` (satellite/asteroid trails), `arc_or_ring` (lens candidates),
   `lopsided` (tails, mergers, jets), `huge`, `spike`, `blend` (touching sources, damped).
2. **Changes between two epochs** (`diff`): subtracts two images on the same pixel grid
   (L3 skycells are) and reports `brightened` / `faded` / `mover_pair` (asteroids).

## Autonomous mode: leave it running

```bash
python -m astroeye auto results            # runs forever
python -m astroeye auto results --show     # what's queued / done / failed
```

- **Every day** (`--check-days 1`) it asks MAST only for datasets whose file date changed since
  the last check (seconds). **Once a week** (`--full-days 7`) it re-lists everything, which also
  finds withdrawn data. The very first run is a full listing: on 14 Dec 2026 that was about
  470,000 L3 skycells + 247,000 L2 sky images, roughly **2 hours** just to list.
  Watched programs: `--programs`, default 1000-1300 (all public data so far).
- What gets analysed (`--levels 3,2`):
  **L3** = per-visit skycell coadds (`<dataset>_coadd.asdf`, 5000x5000, ~110 MB, mostly
  partly empty), analysed first, longest exposures first; then
  **L2** = single-detector sky images (`<dataset>_cal.asdf`, 4088x4088, ~210 MB).
  Darks, flats, raw L1 ramps, catalogues, guide-star files and reference files are skipped.
  L3 visit coadds are the same sky as that visit's L2 images, resampled and cleaned, so
  `--levels 3` alone halves the work.
- Each image is streamed from MAST and analysed at full resolution, sector by sector.
- **New versions:** MAST reprocesses data (commissioning was re-run with romancal 1.2.0).
  When a product's listing changes, it is analysed again; the old version's candidates
  are hidden in the review page and your labels move to the matching new objects.
- Products that disappear from MAST are marked withdrawn. Failed downloads are retried.
- All state is in `results/astroeye.sqlite`: reboots and power cuts just resume.
- Only during the day, with breaks: `python -m astroeye auto results --hours 8-19 --work-min 50 --rest-min 10`
  works 08:00-19:00 by the Pi's clock, in cycles of 50 min on and 10 min off, and pauses
  overnight. It picks up where it stopped; the image being analysed is always finished first.
- SD card space: `python -m astroeye status` shows how much is free. Below 5 GB (or 10 %) free, the
  review page shows a red warning and autonomous mode logs one; below 1 GB it pauses until space is freed.
- To run it at boot as a background service, plus the review page always on:
  see [deploy/](deploy/) (`sudo systemctl enable --now astroeye-auto astroeye-review`).

`python -m astroeye auto results --once` does one MAST check, prints the queue and exits.

**How long "everything" takes.** Measured on real files: ~10-15 s of analysis per image on a fast
cloud machine; expect ~1 minute per file on a Pi 4B including the download. That is ~1,400
files a day, so the ~720,000 public files (~100 TB) would take over a year, and new data
arrives faster than that. Pick what matters: one program (`--programs 1059`), or L3 only.

## Review page: teach it what is interesting

Copied from how ESA/NASA's AnomalyMatch found ~1,300 oddities in 100 million
Hubble cutouts (start from a handful of examples, a human labels the top of the
ranking, retrain, repeat), sized for a Pi:

```bash
python -m astroeye review results      # then open http://<your-pi-address>:8765 on any device at home
```

- Cards show each candidate's cutout; click **Interesting** / **Boring** or press `I` / `B`.
- After every label the ranking is re-learned in under a second:
  1 example = "more like this"; 3+ of each = a linear model; 50+ = gradient-boosted trees.
- Display controls like Hubble's AnomalyMatch has: **curve** (asinh/linear/log/sqrt), **black level**,
  **white level** (lower = faint structure pops) and **zoom**. Your choice is remembered in the browser.
- **Model is unsure** mode shows the objects it can't decide on: labelling those teaches it fastest.
- **My interesting list** + `/api/export` (CSV) for your finds. Labels live in the same SQLite file.

![review page](docs/review-page.png)

Above: the review page on the real F146 detector image (the #1 card is the faint trail).
In an earlier test on synthetic images, marking one planted arc as interesting moved the
other planted arc from #9 to the first unlabelled spot.

## Install on the Pi (Raspberry Pi OS 64-bit)

```bash
sudo apt update && sudo apt install -y git python3-venv python3-dev
# private repo: sign in when asked (GitHub username + a personal access token as the password),
# or install the GitHub CLI and run `gh auth login` first
git clone https://github.com/cookie87024/astro-eye ~/astro-eye
cd ~/astro-eye
python3 -m venv ~/astroeye-venv && source ~/astroeye-venv/bin/activate
pip install -r requirements.txt     # numpy/scipy/astropy/sep have ARM64 wheels
python -m pytest -q tests           # makes synthetic images in /tmp and checks recovery (a few minutes)
python -m astroeye status           # CPU temperature + free RAM
```

The services in `deploy/` assume the user `pi` and the paths above. If your Pi user has another
name, replace `pi` / `/home/pi` in both `.service` files before installing them.

## Use

```bash
python -m astroeye status                                   # temperature + free RAM
python -m astroeye plan big_image.fits                      # how it would split it here
python -m astroeye review results                           # label + re-rank in a browser
python -m astroeye mast --target "Orion Nebula" --max-files 2 -o results
python -m astroeye scan some_cal.asdf other.fits -o results
python -m astroeye diff skycell_new.asdf skycell_old.asdf -o results
python -m astroeye stats results                            # speed report of past scans
```

Each image gets `results/<name>/summary.txt` (top candidates), `overview.png`
(whole image with numbered circles), and `cutouts/` (zoomed PNGs; in diff mode
new | old | difference side by side). Everything is also in `results/astroeye.sqlite`.

Useful knobs: `-j` workers, `--tile`, `--nsigma` (lower = fainter, more junk),
`--top`, `--hot` (temperature limit).

## Measuring speed on your Pi: `astroeye stats`

Every finished image already records its time, RAM peak and highest CPU temperature in
`results/astroeye.sqlite`. Since v0.9.2 it also records whole-machine CPU use, how long
reading the file took (download + decompress) versus analysing it, time paused to cool
down, Pi throttling / under-voltage flags, and what the machine is (model, cores, RAM,
OS; never the hostname, user name, IP or paths).

```bash
python -m astroeye stats results              # writes results/pi-stats.md and pi-stats.json
```

The report groups by machine and by file type (L2 detector image, L3 skycell coadd) and
gives median and 90% times per file, seconds per megapixel, read vs analysis time, CPU,
RAM, temperature and the last 15 images. Runs that resumed after a stop are listed but
left out of the speed numbers. Scans made before v0.9.2 still count, with "machine not
recorded" and n/a for the new fields.

To put your real numbers in this repo, run it from your clone of astro-eye and commit it:

```bash
cd /root/astro-eye
python -m astroeye stats results -o docs/pi-stats.md
git add docs/pi-stats.md docs/pi-stats.json && git commit -m "Pi speed report" && git push
```

`git push` here needs a GitHub login that can write to astro-eye (the backup token from
`backup-setup` only reaches your private finds repo). Without one, open `pi-stats.md`
and paste it into a GitHub issue or a chat, and it can be committed from there.

## Hardware advice

- **A USB 3 SSD is not needed** for this design. Get one only if you want to keep
  local copies of many files.
- **A heatsink + fan is strongly recommended.** Long runs on a bare Pi 4B will sit at
  the temperature limit and spend time paused.
- Wired Ethernet helps: streaming one L2 detector file is roughly 70-150 MB.

## Test results (synthetic data, 4-core cloud machine rehearsing an 8 GB Pi)

- **20000x20000 image (1.6 GB, ~600,000 objects), `--pretend-ram-mb 8000`:** 4 sectors,
  147 s, system RAM peak 3.0 GB of 8 (cap 7.2 GB). The 3 planted satellite streaks ranked
  #1-#3; the 2 planted lensing arcs ranked #5 and #9. Since v0.3 deblending, false
  "arc" alarms from chains of touching stars went from 81 to 0.
- Same image with only 2 GB pretended: 9 sectors, peak 76% of RAM. Killed half-way and
  re-run: it skipped the 3 finished sectors and completed.
- 4088x4088 Roman-style L2 file: streak #1, arc in the top 10.
- 6000x6000 two-epoch difference: new source, faded star and mover all found, no false alarms.
- A Pi 4B is roughly 3-5x slower per core than this machine, so expect roughly
  6-10 minutes for a 20000x20000 image (estimate, not measured).
- Known weak spots: long streaks get cut into pieces where stars cross them (pieces
  still rank at the top), and "lopsided" (star next to a galaxy) is noisy.

See [docs/how-the-pros-do-it.md](docs/how-the-pros-do-it.md) for how NASA, ESA and
Rubin search their images and what we borrow from them.

## What is still a guess

- MAST search, file naming, remote reading and version tracking were checked on real
  MAST data (Dec 2026). The pipeline has been run many times on a real Pi 4B 8 GB (scan,
  review page, export, autonomous mode), but Pi speed and download times have not been
  published yet, so the per-file figures above are still estimates. `astroeye stats`
  (v0.9.2) turns your own scans into a report that replaces them.
- Score thresholds were tuned on fake images; real Roman images (crowded fields,
  diffraction spikes, detector artifacts) will need retuning.
- Pi speed numbers are estimates until someone times a run on the Pi.

## Optional: try it on Windows (no Raspberry Pi needed)

Astro eye is built for the **Raspberry Pi 4B**, and that remains the main target. If you are
curious and don't have a Pi, this optional version runs the same code on a Windows 10/11 PC
(it is tested automatically on Windows by GitHub Actions on every push, but day-to-day
development happens on the Pi). Install [Python 3.11 or newer](https://www.python.org/downloads/)
(tick "Add python.exe to PATH") and [Git for Windows](https://git-scm.com/download/win), then in PowerShell:

```powershell
git clone https://github.com/cookie87024/astro-eye $HOME\astro-eye
cd $HOME\astro-eye
powershell -ExecutionPolicy Bypass -File deploy\windows\install.ps1
# optional: run autonomous mode + review page in the background, starting at log-on
powershell -ExecutionPolicy Bypass -File deploy\windows\register-tasks.ps1
```

Then use the same commands as below with `$HOME\astroeye-venv\Scripts\python.exe -m astroeye ...`
(or activate the venv with `$HOME\astroeye-venv\Scripts\Activate.ps1` and use `python -m astroeye ...`).

Differences from the Pi:
- **Workers share memory differently.** Windows cannot fork processes, so each sector is placed
  in shared memory for the workers (`python -m astroeye status` shows `mode: spawn`). Results are
  identical; the sector plan budgets a little extra RAM for it.
- **No temperature pause.** Windows does not let normal programs read the CPU temperature;
  PCs and laptops throttle themselves safely. The 90% RAM cap still applies.
- Runs at "below normal" priority, so the PC stays usable while it works.
- The review page is set to `localhost` only by the Windows task; use `--host 0.0.0.0` to reach it
  from your phone (Windows Firewall will ask).

## Credits and acknowledgements

**Astro eye** is created and maintained by **Cookie** ([@cookie87024](https://github.com/cookie87024)),
with code written together with Claude (Anthropic).

**Data.** This project analyses data from the **NASA Nancy Grace Roman Space Telescope**,
obtained from the Mikulski Archive for Space Telescopes (**MAST**) at the Space Telescope
Science Institute (STScI), which is operated by the Association of Universities for Research
in Astronomy, Inc., under NASA contract. Roman is managed by NASA Goddard Space Flight Center
with JPL, Caltech/IPAC and STScI. If you publish results found with Astro eye, please follow
the [MAST data-use acknowledgement guidance](https://archive.stsci.edu/publishing/mission-acknowledgements)
and cite the Roman datasets you used. Simulated test images in the docs are synthetic and made
by `tests/make_synthetic.py`.

**Software this project stands on** (thank you to all their developers):
- [NumPy](https://numpy.org), [SciPy](https://scipy.org), [scikit-learn](https://scikit-learn.org),
  [Pillow](https://python-pillow.org), [psutil](https://github.com/giampaolo/psutil)
- [Astropy](https://www.astropy.org) (Astropy Collaboration 2013, 2018, 2022),
  [astroquery](https://github.com/astropy/astroquery) (Ginsburg et al. 2019)
- [ASDF](https://github.com/asdf-format/asdf), [roman_datamodels](https://github.com/spacetelescope/roman_datamodels)
  and [romancal](https://github.com/spacetelescope/romancal) by STScI
- [SEP](https://github.com/kbarbary/sep) (Barbary 2016), the library version of
  **Source Extractor** (Bertin & Arnouts 1996), used for detection and deblending

**Ideas and methods we learned from** (details in [docs/how-the-pros-do-it.md](docs/how-the-pros-do-it.md)):
- **AnomalyMatch** (ESA/NASA; arXiv:2505.03508): active-learning anomaly search in 100 million
  Hubble cutouts, the model for our review page
- **Euclid Q1 strong-lens discovery engine** (Euclid Collaboration; arXiv:2503.15328) and the
  **Space Warps / Zooniverse** volunteers: machines rank, people confirm
- **Rubin Observatory / LSST** pipelines: difference imaging for things that change
- **Astronomaly** (Lochner & Bassett 2021): an open-source framework for active anomaly detection
- The Roman science teams and the **Roman Galaxy Zoo** project

## License

Astro eye is **free software**: you can redistribute it and/or modify it under the terms of
the **GNU General Public License** as published by the Free Software Foundation, either
**version 3** of the License, or (at your option) any later version.

This program is distributed in the hope that it will be useful, but **WITHOUT ANY WARRANTY**;
without even the implied warranty of MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.
See the GNU General Public License for more details.

You should have received a copy of the GNU General Public License along with this program
(the [LICENSE](LICENSE) file). If not, see <https://www.gnu.org/licenses/>.

SPDX-License-Identifier: GPL-3.0-or-later

Roman data themselves are public NASA data and are not covered by this license.

