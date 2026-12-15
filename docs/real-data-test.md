# First run on real Roman data (14 Dec 2026)

Run in a cloud machine with `--pretend-ram-mb 8000` (Pi 4B limits), reading straight
from MAST (`mast.stsci.edu`, no other host needed).

Since 15 Dec 2026 the pipeline has also been run many times on a real Raspberry Pi 4B 8 GB
(see "First run on a real Pi" below). The speed and memory table here is still from the cloud run.

## The archive, as it really is

| | count (14 Dec 2026) | file | size |
|---|---|---|---|
| L3 skycell visit coadds (`dataset_category=skycell`) | 470,815 | `<ds>/<ds>_coadd.asdf`, 5000x5000 | ~110 MB |
| L2 sky images (`detector`, `exposure_type=WFI_IMAGE`) | 246,780 | `<ds>/<ds>_cal.asdf`, 4088x4088 | ~210 MB |
| L2 darks / flats (`WFI_IM_DARK`, `WFI_FLAT`) | ~218,000 | skipped | |

- Program 1006 alone has 75,344 datasets, 1059 has 5,152, 1093 has 17,376.
- Every dataset also lists ~15 calibration reference files (`roman_wfi_flat_1125.asdf`,
  700 MB linearity tables...), guide-window files, catalogues and previews. Skipped.
- All skycells so far are per-visit coadds (`product_type=p_visit_coadd`). Many cover only
  part of their 5000x5000 grid (the F062 one below: 21%); the rest is NaN.
- A coadd has no `dq` array; empty area is NaN, and `weight` is 0 there.
- All data are `calibration_software_version` 1.2.0. `filedate` changes when MAST reprocesses.
- Listing products per dataset costs ~28 s per 200 datasets, so autonomous mode no longer
  does it; it builds file names from dataset names instead.
- Listing all datasets: ~5,000 rows per 30-40 s, about 2 h for everything.
  `filedate>...` searches make daily checks quick.

## Speed and memory (Pi limits, 3 workers)

| file | objects | time | peak system RAM |
|---|---|---|---|
| L2 `r0105901001001008002_0004_wfi10_f146_cal` (local) | 27,157 | 15 s | 0.9 GB |
| L3 `..._160m57x48y35_f062_coadd` (local) | 1,134 | 10 s | 1.0 GB |
| L3 `..._160m57x54y24_f213_coadd`, streamed by autonomous mode | 16,425 | 25 s incl. download | 1.1 GB |

## What it found

- **L2 F146 detector image** (`l2-wfi10-f146-overview.jpg`): a dense star field near the
  Galactic plane (RA 160, Dec -58). Top candidate is a long **faint straight trail**
  crossing the detector (`l2-faint-trail-cutouts.png`): satellite, asteroid or a
  scattered-light glint. The trail is also found as many small pieces (ranks 1-8),
  the known "streak broken into fragments" weakness.
- **L3 F213 skycell** (`l3-skycell-f213-spikes-overview.jpg`): the top 9 are very long
  straight lines that all point to a very bright star just outside the image:
  **diffraction spikes**. Real optics, not new physics: label them "boring" on the review page.
- **L3 F062 skycell**: top items are thin 1-pixel lines beside masked bad pixels.
  Artefacts; label them "boring".

## Bugs found and fixed (v0.6)

- Mostly empty skycells: noise was measured with the empty area counted as 0, so it came
  out as 0 and whole tiles were silently skipped (200 instead of 1,134 objects).
- Autonomous mode would have analysed darks and flats; it now asks only for `WFI_IMAGE`.
- `astroeye mast` handed a `.json` to the scanner when an area only had skycells; it now
  picks `_coadd.asdf` and `_cal.asdf`.
- Version fingerprint is now `filedate` + `calibration_software_version` (fields that exist
  and change on reprocessing).

## First run on a real Pi (15 Dec 2026, v0.7)

Cookie ran `r01028_p_v08009001001001_083m06x40y57_f146_coadd` (Orion Nebula, F146, a 400 MB
skycell) on a Pi 4B 8 GB and opened the review page. Two bugs showed up, both reproduced in
the cloud on the same file and fixed:

- **Every thumbnail was a broken image.** The scan streamed the file from MAST, so the database
  holds the MAST product name, not a local file. The review page could only open local files.
  Now (1) the scan keeps the pixels around its top 50 candidates per sector in the database
  (`stamps` table, float16 + zlib, ~16 KB each), so those cards draw instantly and offline;
  (2) for other candidates, or the "wide" zoom, the page reads the image from MAST again
  (about 8 s once per image, then fast); (3) if that fails it shows the scan's own PNG,
  or a "not available" tile, never a broken image.
- **The top of the list was all `arc_or_ring`.** Bright stars saturate and a Roman coadd stores
  their cores as NaN. With an empty hole in the middle, a star looks exactly like a ring.
  Before detection, holes enclosed by real pixels are now filled: with the brightest rim
  pixel when the rim is far brighter than the sky just outside (a saturated core, tagged
  `saturated` and ranked down like a blend), with the rim median otherwise (bad pixels,
  masked columns). On this file `arc_or_ring` went from 53 to 4 objects and 172 bright stars are
  now tagged `saturated`. On the L2 F146 detector image the faint trail is still the top streak.

What is left at the top of the Orion file is nebula: filaments and bright ridges. That is real
structure, not a bug; label it on the review page and the ranking learns.
