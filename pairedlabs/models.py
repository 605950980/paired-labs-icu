"""Historical functions retained for inspection. Only the function definitions are imported."""
import numpy as np
from scipy.special import logit
from scipy.optimize import minimize
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (roc_auc_score, log_loss, average_precision_score,
                             brier_score_loss)
from sklearn.model_selection import StratifiedKFold, StratifiedGroupKFold
from sklearn.preprocessing import SplineTransformer, StandardScaler

SEED = 20261108

GRID = [0.0001, 0.001, 0.01, 0.1, 1, 10, 100]

endpoints = ['baseline_platelet', 'baseline_creatinine', 'baseline_wbc', 'current_platelet', 'current_creatinine', 'current_wbc']

other = ['age_years', 'female', 'baseline_pf', 'baseline_lactate', 'baseline_bilirubin', 'baseline_hemoglobin', 'current_pf', 'heart_rate', 'map', 'spo2', 'respiratory_rate']

features = endpoints + other

logvars = endpoints + ['baseline_lactate', 'baseline_bilirubin']

class Preprocess:

    def fit(self, d):
        self.medians = d[features].median()
        assert self.medians.notna().all(), self.medians[self.medians.isna()]
        raw = self.raw(d)
        self.spline = SplineTransformer(n_knots=4, degree=2, include_bias=False, extrapolation='linear').fit(raw[:, :6])
        return self

    def raw(self, d):
        a = d[features].copy().fillna(self.medians)
        for v in logvars:
            a[v] = np.log(a[v].clip(lower=1e-05))
        return a.to_numpy(float)

    def transform(self, d):
        x = self.raw(d)
        miss = d[features].isna().astype(float).to_numpy()
        base = np.c_[self.spline.transform(x[:, :6]), x[:, 6:], miss]
        a = d[features].fillna(self.medians)
        delta = np.c_[(a.baseline_platelet - a.current_platelet) / a.baseline_platelet * 10, np.log2(a.current_creatinine / a.baseline_creatinine), np.log2(a.current_wbc / a.baseline_wbc)]
        products = np.c_[x[:, 0] * x[:, 3], x[:, 1] * x[:, 4], x[:, 2] * x[:, 5]]
        return {'C': base, 'D': np.c_[base, delta], 'E': np.c_[base, products], 'F': np.c_[base, products, delta]}

def fit_pair(train, y, models=['C', 'D']):
    folds = list(StratifiedKFold(3, shuffle=True, random_state=SEED).split(train, y))
    loss = {m: {c: [] for c in GRID} for m in models}
    for a, b in folds:
        prep = Preprocess().fit(train.iloc[a])
        xa = prep.transform(train.iloc[a])
        xb = prep.transform(train.iloc[b])
        for m in models:
            sc = StandardScaler().fit(xa[m])
            u = sc.transform(xa[m])
            v = sc.transform(xb[m])
            for c in GRID:
                model = LogisticRegression(C=c, max_iter=2000, tol=1e-06).fit(u, y[a])
                loss[m][c].append(log_loss(y[b], model.predict_proba(v)[:, 1]))
    chosen = {m: min(GRID, key=lambda c: (np.mean(loss[m][c]), c)) for m in models}
    prep = Preprocess().fit(train)
    x = prep.transform(train)
    fitted = {}
    for m in models:
        sc = StandardScaler().fit(x[m])
        model = LogisticRegression(C=chosen[m], max_iter=2000, tol=1e-06).fit(sc.transform(x[m]), y)
        fitted[m] = (sc, model)
    return (prep, fitted, chosen, {m: {str(c): float(np.mean(vals)) for c, vals in by.items()} for m, by in loss.items()})

def predict(fit, d):
    prep, models = fit[:2]
    x = prep.transform(d)
    return {m: mod.predict_proba(sc.transform(x[m]))[:, 1] for m, (sc, mod) in models.items()}

def metrics(y, p):
    z = logit(np.clip(p, 1e-08, 1 - 1e-08))
    n = len(y)
    citl = minimize(lambda a: np.logaddexp(0, z + a[0]).mean() - np.mean(y * (z + a[0])), [0.0], method='BFGS').x[0]
    par = minimize(lambda a: np.logaddexp(0, a[0] + a[1] * z).mean() - np.mean(y * (a[0] + a[1] * z)), [0.0, 1.0], method='BFGS').x
    return {'n': n, 'events': int(sum(y)), 'event_rate': float(np.mean(y)), 'auc': roc_auc_score(y, p), 'average_precision': average_precision_score(y, p), 'brier': brier_score_loss(y, p), 'logloss': log_loss(y, p), 'mean_prediction': float(p.mean()), 'citl': citl, 'joint_intercept': par[0], 'calibration_slope': par[1]}

def delta(y, a, b):
    return [roc_auc_score(y, b) - roc_auc_score(y, a), brier_score_loss(y, a) - brier_score_loss(y, b), log_loss(y, a) - log_loss(y, b)]

def bootstrap(y, p, q, groups, n=2000):
    rng = np.random.default_rng(SEED)
    groups = np.asarray(groups)
    unique = np.unique(groups)
    ix = [np.flatnonzero(groups == g) for g in unique]
    values = []
    attempt = 0
    while len(values) < n and attempt < n * 2:
        attempt += 1
        ind = np.concatenate([ix[i] for i in rng.integers(0, len(ix), len(ix))])
        if len(np.unique(y[ind])) < 2:
            continue
        values.append(delta(y[ind], p[ind], q[ind]))
    assert len(values) == n
    a = np.asarray(values)
    return {'auc_delta': delta(y, p, q)[0], 'auc_low': float(np.quantile(a[:, 0], 0.025)), 'auc_high': float(np.quantile(a[:, 0], 0.975)), 'brier_improvement': delta(y, p, q)[1], 'brier_low': float(np.quantile(a[:, 1], 0.025)), 'brier_high': float(np.quantile(a[:, 1], 0.975)), 'logloss_improvement': delta(y, p, q)[2], 'logloss_low': float(np.quantile(a[:, 2], 0.025)), 'logloss_high': float(np.quantile(a[:, 2], 0.975)), 'resamples': n, 'ci_type': 'conditional fixed predictions; does not repeat training'}

def bootfit(train, y, groups):
    cv = StratifiedGroupKFold(3, shuffle=True, random_state=SEED)
    loss = {m: {c: [] for c in GRID} for m in ['C', 'D']}
    for a, b in cv.split(train, y, groups):
        assert set(groups[a]).isdisjoint(set(groups[b]))
        prep = Preprocess().fit(train.iloc[a])
        xa = prep.transform(train.iloc[a])
        xb = prep.transform(train.iloc[b])
        for m in ['C', 'D']:
            sc = StandardScaler().fit(xa[m])
            u = sc.transform(xa[m])
            v = sc.transform(xb[m])
            for c in GRID:
                model = LogisticRegression(C=c, max_iter=2000, tol=1e-06).fit(u, y[a])
                loss[m][c].append(log_loss(y[b], model.predict_proba(v)[:, 1]))
    chosen = {m: min(GRID, key=lambda c: (np.mean(loss[m][c]), c)) for m in ['C', 'D']}
    prep = Preprocess().fit(train)
    x = prep.transform(train)
    fit = {}
    for m in ['C', 'D']:
        sc = StandardScaler().fit(x[m])
        model = LogisticRegression(C=chosen[m], max_iter=2000, tol=1e-06).fit(sc.transform(x[m]), y)
        fit[m] = (sc, model)
    return (prep, fit, chosen)

class OrthogonalChanges:

    def fit(self, data):
        self.prep = Preprocess().fit(data)
        x = self.prep.transform(data)
        base = np.c_[np.ones(len(data)), x['C']]
        changes = x['D'][:, -3:]
        self.coefficients = np.linalg.lstsq(base, changes, rcond=1e-12)[0]
        residual = changes - base @ self.coefficients
        self.relative = np.linalg.norm(residual, axis=0) / np.maximum(np.linalg.norm(changes, axis=0), 1e-15)
        self.keep = self.relative > 1e-10
        return self

    def transform(self, data):
        x = self.prep.transform(data)
        residual = x['D'][:, -3:] - np.c_[np.ones(len(data)), x['C']] @ self.coefficients
        return dict(C=x['C'], G=np.c_[x['C'], residual[:, self.keep]])

def fit_models(data, y):
    losses = {m: {c: [] for c in GRID} for m in ('C', 'G')}
    for train, test in StratifiedKFold(3, shuffle=True, random_state=SEED).split(data, y):
        prep = OrthogonalChanges().fit(data.iloc[train])
        a, b = (prep.transform(data.iloc[train]), prep.transform(data.iloc[test]))
        for name in losses:
            scaler = StandardScaler().fit(a[name])
            aa, bb = (scaler.transform(a[name]), scaler.transform(b[name]))
            for c in GRID:
                model = LogisticRegression(C=c, max_iter=2000, tol=1e-06).fit(aa, y[train])
                losses[name][c].append(log_loss(y[test], model.predict_proba(bb)[:, 1]))
    chosen = {name: min(GRID, key=lambda c: (np.mean(losses[name][c]), c)) for name in losses}
    prep = OrthogonalChanges().fit(data)
    x = prep.transform(data)
    fitted = {}
    for name in losses:
        scaler = StandardScaler().fit(x[name])
        fitted[name] = (scaler, LogisticRegression(C=chosen[name], max_iter=2000, tol=1e-06).fit(scaler.transform(x[name]), y))
    return (prep, fitted, chosen)

def fitted(train, y):
    groups = train.subject_id.to_numpy()
    cv = StratifiedGroupKFold(3, shuffle=True, random_state=SEED)
    losses = {name: {c: [] for c in GRID} for name in ('C', 'G')}
    retained = []
    for a, b in cv.split(train, y, groups):
        assert set(groups[a]).isdisjoint(set(groups[b]))
        prep = OrthogonalChanges().fit(train.iloc[a])
        retained.append(prep.keep.tolist())
        xa, xb = (prep.transform(train.iloc[a]), prep.transform(train.iloc[b]))
        for name in losses:
            scaler = StandardScaler().fit(xa[name])
            u, v = (scaler.transform(xa[name]), scaler.transform(xb[name]))
            for c in GRID:
                model = LogisticRegression(C=c, max_iter=2000, tol=1e-06).fit(u, y[a])
                losses[name][c].append(log_loss(y[b], model.predict_proba(v)[:, 1]))
    chosen = {m: min(GRID, key=lambda c: (np.mean(losses[m][c]), c)) for m in losses}
    prep = OrthogonalChanges().fit(train)
    retained.append(prep.keep.tolist())
    x = prep.transform(train)
    models = {}
    for name in losses:
        scaler = StandardScaler().fit(x[name])
        models[name] = (scaler, LogisticRegression(C=chosen[name], max_iter=2000, tol=1e-06).fit(scaler.transform(x[name]), y))
    return (prep, models, chosen, all((k == [True, False, False] for k in retained)))
