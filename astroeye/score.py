"""Turn a catalogue of objects into 'how weird is this' scores and labels.

Two ideas combined:
1. Rule tags for shapes worth a human look (streaks, arcs/rings, huge blobs...).
2. A statistical outlier score: each feature is compared to the image's own
   typical object using median/MAD (robust z-scores), plus an Isolation Forest
   when scikit-learn is installed. Odd = far from what this image usually shows.
"""
import numpy as np
from .detect import feature_matrix, FEATURES


def tags_for(cat):
    n = len(cat["area"])
    tags = [[] for _ in range(n)]
    sat = cat.get("saturated", np.zeros(n, bool)).astype(bool)
    rules = {
        # long and thin: a >= 20 px rms means ~70+ px long. Blended star pairs are shorter.
        "streak": (cat["elong"] >= 6) & (cat["a"] >= 20),
        # Centre falls off the object AND light spreads around most directions
        # from it (touching star pairs only cover a few directions).
        "arc_or_ring": (~cat["centre_on"]) & ~sat & (cat["area"] >= 30) & (cat["elong"] < 6)
                       & (cat["cover"] >= 0.75) & (cat["cover_flux"] >= 0.6),
        "lopsided": ~sat & (cat["asym"] > 0.3) & (cat["area"] >= 60) & (cat["elong"] < 6)
                    & (cat["blendiness"] < 0.6) & (cat["npeaks"] <= 1),
        # two or more stars/galaxies touching: common, not curious
        # leftover blend the deblender could not split (faint neighbour on a bright star)
        "blend": (cat["asym"] > 0.1) & (cat["blendiness"] >= 0.6),
        "huge": cat["area"] >= 5000,
        "spike": (cat["sharpness"] > 0.4) & (cat["area"] <= 8),
        "negative": cat["sign"] < 0,
        # bright star whose core is saturated (NaN in the file): common, not curious
        "saturated": sat,
    }
    for name, m in rules.items():
        for i in np.flatnonzero(m):
            tags[i].append(name)
    return [",".join(t) for t in tags]


def robust_z(X):
    med = np.median(X, axis=0)
    mad = 1.4826 * np.median(np.abs(X - med), axis=0)
    mad[mad == 0] = 1.0
    return (X - med) / mad


def score_diff(cat, pair_radius=40.0):
    """Difference images: anything left over is interesting. Rank by signal
    strength and label what kind of change it is."""
    n = len(cat["area"])
    tags = ["brightened" if s > 0 else "faded" for s in cat["sign"]]
    y, x, sgn = cat["y"], cat["x"], cat["sign"]
    for i in range(n):  # a + and - blob close together = something moved
        d2 = (y - y[i]) ** 2 + (x - x[i]) ** 2
        if np.any((d2 < pair_radius ** 2) & (sgn != sgn[i])):
            tags[i] += ",mover_pair"
    scores = np.log10(np.maximum(cat["peak_snr"], 1)) * 5 + np.array([5.0 if "mover" in t else 0 for t in tags])
    tags = [t + ("," + e if e else "") for t, e in zip(tags, tags_for(cat))]
    tags = [",".join(dict.fromkeys(x for x in t.split(",") if x and x != "negative")) for t in tags]
    return scores, ["signal" for _ in range(n)], tags


def score(cat, use_iforest=True, seed=0):
    X = feature_matrix(cat)
    n = X.shape[0]
    z = np.abs(robust_z(X)) if n >= 10 else np.zeros_like(X)
    zscore = np.sqrt((np.clip(z, 0, 50) ** 2).mean(axis=1))
    # Shapes of faint blobs are mostly noise: trust them less.
    zscore = zscore * np.clip(cat["peak_snr"] / 30.0, 0.2, 1.0)
    why = [FEATURES[j] for j in z.argmax(axis=1)]
    if use_iforest and n >= 200:
        try:
            from sklearn.ensemble import IsolationForest
            sub = X if n <= 20000 else X[np.random.default_rng(seed).choice(n, 20000, replace=False)]
            iso = IsolationForest(n_estimators=100, random_state=seed, n_jobs=1).fit(sub)
            iso_s = -iso.score_samples(X)          # ~0.35 normal, >0.6 very odd
            zscore = zscore * (1 + 2 * np.clip(iso_s - 0.5, 0, None))
        except ImportError:
            pass
    tags = tags_for(cat)
    # A star sitting next to another star is common, not curious: damp it.
    is_blend = np.array([("blend" in t or "saturated" in t) and "streak" not in t and "arc" not in t
                         for t in tags])
    zscore = np.where(is_blend, zscore * 0.3, zscore)
    # How much each tag lifts an object. Streaks and arcs are rare and wanted;
    # 'lopsided' is common (star next to a galaxy) so it only nudges.
    weights = {"streak": 10.0, "arc_or_ring": 10.0, "huge": 5.0, "lopsided": 2.0, "spike": 1.0}
    bonus = np.array([0.0 if is_blend[i] else max([weights.get(x, 0.0) for x in t.split(",")] + [0.0])
                      for i, t in enumerate(tags)])
    return zscore + bonus, why, tags
