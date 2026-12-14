"""Learn what *you* find interesting (the Hubble AnomalyMatch idea, Pi-sized).

AnomalyMatch (ESA/NASA, 2025) started from 3 example oddities, let experts
label the top of its ranking, retrained, and repeated. It used a deep network
on a GPU. On a Pi we do the same loop on the shape measurements we already
have for every object, which trains in well under a second:

- few labels (< 3 of a kind): "more like this" = distance to your interesting
  examples vs your boring ones (k-nearest neighbours)
- 3+ of each: logistic regression; 50+ labels: gradient-boosted trees (scikit-learn)

The new ranking mixes the original weirdness score with P(interesting).
Active learning: the review page can also show the objects the model is
least sure about, because labelling those teaches it the most.
"""
import numpy as np

FEATS = ["area", "flux", "peak_snr", "elong", "asym", "npeaks", "a", "b", "offset",
         "sharpness", "cover", "cover_flux", "gini", "blendiness", "centre_on", "score"]
LOGS = {"area", "flux", "peak_snr", "elong", "a", "b"}


def matrix(rows):
    X = np.array([[float(r[f]) if r[f] is not None else np.nan for f in FEATS] for r in rows])
    for j, f in enumerate(FEATS):
        if f in LOGS:
            X[:, j] = np.log10(np.clip(X[:, j], 1e-3, None))
    med = np.nanmedian(X, axis=0)
    med = np.where(np.isfinite(med), med, 0.0)
    X = np.where(np.isfinite(X), X, med)
    return X


def _norm(v):
    lo, hi = np.percentile(v, [1, 99.9])
    return np.clip((v - lo) / max(hi - lo, 1e-9), 0, 1)


def rerank(rows, labels, weight=0.6):
    """rows: list of object dicts; labels: {(run_key, y, x): 1 interesting / 0 boring}.
    Returns (new_score array, p_interesting array or None, method name)."""
    base = _norm(np.array([r["score"] for r in rows]))
    if not labels:
        return base, None, "weirdness score only (no labels yet)"
    X = matrix(rows)
    mu, sd = X.mean(0), X.std(0) + 1e-9
    Z = (X - mu) / sd
    key = [(r["run_key"], round(r["y"], 1), round(r["x"], 1)) for r in rows]
    li = [(i, labels[k]) for i, k in enumerate(key) if k in labels]
    pos = [i for i, l in li if l == 1]
    neg = [i for i, l in li if l == 0]
    if len(pos) >= 3 and len(neg) >= 3:
        idx = [i for i, _ in li]
        y = [l for _, l in li]
        if len(li) < 50:   # few labels: a simple, hard-to-overfit linear model
            from sklearn.linear_model import LogisticRegression
            clf = LogisticRegression(C=1.0, class_weight="balanced", max_iter=1000)
            kind = "linear model"
        else:
            from sklearn.ensemble import HistGradientBoostingClassifier
            clf = HistGradientBoostingClassifier(max_iter=150, learning_rate=0.1, max_leaf_nodes=15,
                                                 min_samples_leaf=5, class_weight="balanced",
                                                 random_state=0)
            kind = "tree model"
        clf.fit(Z[idx], y)
        p = clf.predict_proba(Z)[:, 1]
        method = f"{kind} trained on {len(pos)} interesting + {len(neg)} boring"
    elif pos:
        # similarity to interesting examples, minus similarity to boring ones
        dpos = np.min(((Z[:, None, :] - Z[pos][None]) ** 2).sum(-1), axis=1)
        p = np.exp(-dpos / Z.shape[1])
        if neg:
            dneg = np.min(((Z[:, None, :] - Z[neg][None]) ** 2).sum(-1), axis=1)
            p = p / (p + np.exp(-dneg / Z.shape[1]))
        method = f"'more like this' from {len(pos)} interesting + {len(neg)} boring"
    else:
        dneg = np.min(((Z[:, None, :] - Z[neg][None]) ** 2).sum(-1), axis=1)
        p = 1 - np.exp(-dneg / Z.shape[1])
        method = f"'less like this' from {len(neg)} boring"
    new = (1 - weight) * base + weight * p
    for i, l in li:   # labelled ones go to the very top / bottom
        new[i] = 2.0 if l == 1 else -1.0
    return new, p, method
