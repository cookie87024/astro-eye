# Astro eye: hunting odd things in Roman Space Telescope images on a Raspberry Pi 4B

Version 0.1, a first working version. Tested on synthetic Roman-style images,
**not yet on real Roman data or on a real Pi** (see "What is a guess").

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

## How it stays kind to the Pi

| Problem | What the code does |
|---|---|
| Huge data volume | Opens Roman files **remotely** (HTTP range reads through astroquery). Only header + `data` + `dq` arrays are fetched; error/variance arrays are skipped. Nothing big touches the SD card. |
| SD card wear | Only results are written: one small SQLite file + ~30 PNG cutouts per image. `--download` mode uses `/dev/shm` (RAM disk) and deletes each file right after. |
| RAM | Image is decompressed once (~70-100 MB), then processed in 1024 px tiles (~5 MB each). Workers are forked so they **share** the image. Measured peak: ~280 MB for an L2 file, ~360 MB for a two-image difference. |
| Heat | Checks the CPU temperature between tiles; pauses above 75 C until it is back to 65 C (Pi 4B throttles itself at 80 C). Runs at low CPU and IO priority. |
| CPU | 2 workers by default (`-j`), leaving cores free for the OS and network. |

## What it looks for

1. **Single-image weirdness** (`scan`, `mast`): finds every object (background-subtracted,
   5 sigma), measures shape (elongation, rotational asymmetry, size-for-its-brightness,
   peak offset), and scores how far each object is from the image's *typical* object
   (robust z-scores + Isolation Forest). Brightness alone does not count as weird.
   Tags: `streak` (satellite/asteroid trails), `arc_or_ring` (lens candidates),
   `lopsided` (tails, mergers, jets), `huge`, `spike`, `blend` (touching sources, damped).
2. **Changes between two epochs** (`diff`): subtracts two images on the same pixel grid
   (L3 skycells are) and reports `brightened` / `faded` / `mover_pair` (asteroids).

## Install on the Pi (Raspberry Pi OS 64-bit)

```bash
sudo apt install python3-venv python3-dev
python3 -m venv ~/astroeye-venv && source ~/astroeye-venv/bin/activate
pip install -r requirements.txt     # numpy/scipy/astropy have ARM64 wheels
python -m pytest -q tests           # makes synthetic images in /tmp and checks recovery
```

## Use

```bash
python -m astroeye status                                   # temperature + free RAM
python -m astroeye mast --target "Orion Nebula" --max-files 2 -o results
python -m astroeye scan some_cal.asdf other.fits -o results
python -m astroeye diff skycell_new.asdf skycell_old.asdf -o results
```

Each image gets `results/<name>/summary.txt` (top candidates), `overview.png`
(whole image with numbered circles), and `cutouts/` (zoomed PNGs; in diff mode
new | old | difference side by side). Everything is also in `results/astroeye.sqlite`.

Useful knobs: `-j` workers, `--tile`, `--nsigma` (lower = fainter, more junk),
`--top`, `--hot` (temperature limit).

## Hardware advice

- **A USB 3 SSD is not needed** for this design. Get one only if you want to keep
  local copies of many files.
- **A heatsink + fan is strongly recommended.** Long runs on a bare Pi 4B will sit at
  the temperature limit and spend time paused.
- Wired Ethernet helps: streaming one L2 detector file is roughly 70-150 MB.

## Test results (synthetic data, x86 cloud machine, 2 workers)

- 4088x4088 Roman-style L2 file, 24,000 objects: planted satellite streak ranked #1,
  planted lensing arc ranked #4; 5 s, 280 MB peak RAM. Estimate for a Pi 4B: 30-60 s
  per detector file (not measured).
- 6000x6000 two-epoch difference: found the new source, the faded star and the moving
  object (4 detections, no false alarms).
- Known weak spot: a planted one-sided tidal tail was **not** flagged, and many
  "arc_or_ring" hits are just pairs of touching stars. A proper deblender would fix both.

## What is a guess (please check on the Pi)

- Remote reading and the MAST search (`astroeye/fetch.py`) follow astroquery 0.4.12's
  code but could not be tried here: this cloud machine is not allowed to reach MAST.
  Product filtering assumes L2 files end in `_cal.asdf`.
- Score thresholds were tuned on fake images; real Roman images (crowded fields,
  diffraction spikes, detector artifacts) will need retuning.
- Pi speed numbers are estimates.
