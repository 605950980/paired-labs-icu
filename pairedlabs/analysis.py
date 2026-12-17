"""Convenience wrappers for a pre-harmonised matrix. No file or network I/O."""
import numpy as np
from sklearn.model_selection import StratifiedKFold
from threadpoolctl import threadpool_limits

from . import models as m
from . import scoring


def check(frame, target):
    """Check structure without including row contents in diagnostics."""
    if target not in ("hospital_mortality", "icu_mortality"):
        raise ValueError("Unknown endpoint")
    required = set(m.features) | {target}
    if not required <= set(frame.columns):
        raise ValueError("Incomplete analysis schema")
    x = frame.dropna(subset=[target]).reset_index(drop=True)
    if not x[target].isin([0, 1]).all() or x[target].nunique() != 2:
        raise ValueError("Binary outcome with both classes required")
    if np.isinf(x[m.features].to_numpy(dtype=float)).any():
        raise ValueError("Nonfinite predictors must be resolved upstream")
    if x[m.features].isna().all().any() or (x[m.logvars] <= 0).any().any():
        raise ValueError("Check positivity and availability of predictors")
    return x, x[target].to_numpy(dtype=int)


def estimate(y, p):
    """Use the separate audit implementation for calibration."""
    stats = m.metrics(y, p)
    score = scoring.cal(y, p)
    if not np.isfinite(score).all():
        raise ValueError("Nonfinite calibration estimate")
    for k, val in zip(("citl", "joint_intercept", "calibration_slope"), score):
        stats[k] = float(val)
    return {k: float(v) if isinstance(v, np.floating) else v for k, v in stats.items()}


def compare(train, external, target="hospital_mortality", *, conditional=0,
            cluster=None, models=("C", "D")):
    """Return aggregate estimates only. A row represents one eligible stay."""
    dev, y = check(train, target)
    val, z = check(external, target)
    if "subject_id" in dev and (dev.subject_id.isna().any() or dev.subject_id.duplicated().any()):
        raise ValueError("Expected one eligible development stay per subject")
    if cluster is not None and (cluster not in val or val[cluster].isna().any()):
        raise ValueError("Missing resampling cluster")
    if not {"C", "D"} <= set(models) <= {"C", "D", "E", "F"}:
        raise ValueError("Require C and D, optionally E and F")
    with threadpool_limits(limits=1):
        fit = m.fit_pair(dev, y, list(models))
        scores = m.predict(fit, val)
        out = {key: estimate(z, scores[key]) for key in models}
        out["inverse_penalty"] = fit[2]
        out["D_vs_C"] = dict(zip(("auc_delta", "brier_improvement",
                                 "logloss_improvement"),
                                 map(float, m.delta(z, scores["C"], scores["D"]))))
        if conditional:
            groups = val[cluster].to_numpy() if cluster else np.arange(len(z))
            out["conditional"] = m.bootstrap(z, scores["C"], scores["D"],
                                             groups, n=conditional)
    return out


def internal(train, target):
    """Five outer folds, each with preprocessing and tuning fitted anew."""
    dev, y = check(train, target)
    if (dev.subject_id.isna().any() or dev.subject_id.duplicated().any()):
        raise ValueError("Internal evaluation requires unique subjects")
    cv = StratifiedKFold(5, shuffle=True, random_state=m.SEED)
    oof = {key: np.full(len(y), np.nan) for key in ("C", "D")}
    with threadpool_limits(limits=1):
        for tr, te in cv.split(dev, y):
            fit = m.fit_pair(dev.iloc[tr], y[tr])
            pred = m.predict(fit, dev.iloc[te])
            for key in oof:
                oof[key][te] = pred[key]
        return {key: estimate(y, p) for key, p in oof.items()}


def full_pipeline(matrices, repeats=200, *, residual=False):
    """Replay the historical random stream across both outcomes and cohorts.

    Assumes one row per MIMIC-IV subject. Order matters. No failed draw is
    silently dropped. The caller must investigate a failed draw offline.
    """
    if repeats < 1:
        raise ValueError("At least one draw is needed")
    dev = matrices["mimiciv"]
    if dev.subject_id.isna().any() or dev.subject_id.duplicated().any():
        raise ValueError("Expected unique development subjects")
    if matrices["eicu"].hospital_id.isna().any():
        raise ValueError("Each eICU stay needs a hospital cluster")
    key = "G" if residual else "D"
    collected = {}
    with threadpool_limits(limits=1):
        for rep in range(repeats):
            rng = np.random.default_rng(m.SEED + 10000 + rep)
            for target in ("hospital_mortality", "icu_mortality"):
                train, y = check(dev, target)
                idx = rng.integers(0, len(y), len(y))
                boot = train.iloc[idx].reset_index(drop=True)
                if np.unique(y[idx]).size < 2:
                    raise ValueError("Single-class development draw")
                fit = (m.fitted(boot, y[idx]) if residual else
                       m.bootfit(boot, y[idx], boot.subject_id.to_numpy()))
                sources = ("eicu",) if target == "hospital_mortality" else ("eicu", "hirid")
                for source in sources:
                    val, z = check(matrices[source], target)
                    if source == "eicu":
                        hospitals = val.hospital_id.unique()
                        sampled = rng.choice(hospitals, len(hospitals), replace=True)
                        j = np.concatenate([np.flatnonzero(val.hospital_id.to_numpy() == h)
                                            for h in sampled])
                    else:
                        j = rng.integers(0, len(z), len(z))
                    if np.unique(z[j]).size < 2:
                        raise ValueError("Single-class validation draw")
                    pred = m.predict(fit, val.iloc[j])
                    delta = m.delta(z[j], pred["C"], pred[key])
                    if not np.isfinite(delta).all():
                        raise ValueError("Undefined bootstrap metric")
                    collected.setdefault(source + "/" + target, []).append(delta)
    return {name: dict(zip(("auc_delta", "brier_improvement", "logloss_improvement"),
                           np.quantile(np.asarray(vals), [.025, .975], axis=0).T.tolist()))
            for name, vals in collected.items()}
