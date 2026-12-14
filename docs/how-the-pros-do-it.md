# How space agencies search huge sky images for odd things

Research notes (Dec 2026) and what each idea means for Astro eye on a Pi 4B.

## 1. Finding and separating objects (every survey does this first)

- **Roman's own pipeline (romancal, STScI)** builds its source catalogue with
  photutils: sigma-clipped box background, smoothing with a Gaussian kernel,
  a threshold of N x background RMS with a minimum number of connected pixels,
  then **deblending by multi-thresholding + watershed**: two sources are split
  only if there is a saddle point (a dip) between them.
  [romancal source catalog docs](https://roman-pipeline.readthedocs.io/en/1.1.0/roman/source_catalog/main.html)
- This is the Source Extractor method (Bertin & Arnouts 1996) used by Hubble,
  Euclid and most surveys. Rubin/LSST also deblends, with a newer model-based
  deblender, and benchmarks deblenders carefully.
  [LSST pipelines overview](https://ar5iv.labs.arxiv.org/html/1812.03248),
  [DB-Bench](https://arxiv.org/pdf/2607.28475)

**In Astro eye (v0.3):** detection now uses `sep` (Source Extractor as a C library,
with Raspberry Pi wheels), 32 deblending levels, contrast 0.005 (SExtractor default).
That is what removed the "touching stars look like an arc" false alarms.

## 2. Hunting anomalies in 100 million cutouts (Hubble, ESA, 2025)

- **AnomalyMatch** scanned **99.6 million** 150x150-pixel cutouts from the Hubble
  Legacy Archive. It is a semi-supervised EfficientNet classifier (FixMatch style)
  plus **active learning**: it started from only **3 example anomalies**, experts
  labelled the top-ranked images in a small UI, the model was retrained, repeat.
  Final training set: about 1,400 labelled images.
- Training took under 4 hours on one GPU; scoring 100 million cutouts took about
  2.5 days. **Reading the images, not the AI, was the bottleneck.**
- Result: about 1,300 unique odd objects from the top 5,000 (mergers, lenses,
  jellyfish galaxies, ring galaxies, arcs, jets...), about 65% never reported before.
  [paper](https://arxiv.org/abs/2505.03508),
  [ESA story](https://www.esa.int/Science_Exploration/Space_Science/1400_quirky_objects_found_in_Hubble_s_archive),
  [NASA story](https://science.nasa.gov/missions/hubble/ai-unlocks-hundreds-of-cosmic-anomalies-in-hubble-archive)

**For the Pi:** training a network belongs on a PC/GPU or the free Roman Research
Nexus, but *running* a small trained model only on Astro eye's top candidates is
realistic on a Pi. The active-learning loop (you mark "interesting / boring",
the ranking improves) is the most valuable idea to copy.

## 3. Strong-lens search in Euclid's first data (ESA, 2025)

- **Eight neural networks from five teams** scored about **one million** galaxy images.
- Citizen scientists (Space Warps / Zooniverse) inspected about **100,000** images:
  mostly the top machine picks plus some random ones (to measure what the machines miss).
- Experts graded the best candidates A/B/C. Combining machines + volunteers gave
  ~52% purity at 50% completeness for good lenses, vs ~0.05% by chance.
  [Euclid Q1 lens discovery engine](https://arxiv.org/abs/2503.15328)

**Lesson:** no single algorithm is trusted. Rank with machines, confirm with eyes.
Astro eye's cutout PNGs + ranked list are built for exactly that last step.

## 4. Things that change: transients and movers (Rubin/LSST)

- Every ~30 s exposure is compared with a template by **difference imaging**;
  whatever is left is measured and an alert goes out **within 60 seconds**.
  Moving objects are linked within 24 h and sent to the Minor Planet Center.
  [Rubin data processing](https://rubinobservatory.org/for-scientists/data-products/data-proc)

**In Astro eye:** the `diff` command is the same idea on two Roman images of the
same sky grid (L3 skycells). Roman's Galactic Bulge Time Domain Survey revisits the
same fields every ~15 minutes, so this will be the most productive mode once those
data are public.

## Roadmap ideas from this research

1. Review UI + active learning: you label candidates, a light model (e.g. gradient
   boosting on the shape features, later a tiny CNN) re-ranks. Cheap on the Pi.
2. Run a pre-trained small network only on the top few thousand candidates.
3. Difference imaging on Roman time-domain fields.
