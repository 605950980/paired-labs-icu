"""Separate verification estimators, including Newton calibration."""
import numpy as np

def auc_ap(y, p):
    order = np.argsort(-p, kind='stable')
    probs = p[order]
    start = np.r_[0, np.flatnonzero(probs[:-1] != probs[1:]) + 1]
    sizes = np.diff(np.r_[start, len(y)])
    pos = np.add.reduceat(y[order], start)
    neg = sizes - pos
    npos = pos.sum()
    return (np.dot(pos, neg.sum() - np.cumsum(neg) + neg / 2) / (npos * neg.sum()), np.dot(pos, np.cumsum(pos) / np.cumsum(sizes)) / npos)

def sig(z):
    return 1 / (1 + np.exp(-np.clip(z, -700, 700)))

def cal(y, p):
    probs = np.clip(p, 1e-08, 1 - 1e-08)
    z = np.log(probs / (1 - probs))
    offset = 0.0
    for _ in range(15):
        q = sig(z + offset)
        step = (q - y).sum() / (q * (1 - q)).sum()
        offset -= step
        if abs(step) < 1e-11:
            break
    x = np.c_[np.ones(len(y)), z]
    coef = np.array([0.0, 1.0])
    for _ in range(15):
        q = sig(x @ coef)
        step = np.linalg.solve(x.T @ ((q * (1 - q))[:, None] * x), x.T @ (q - y))
        coef -= step
        if max(abs(step)) < 1e-11:
            break
    return np.r_[offset, coef]

def logloss(y, p):
    p = np.clip(p, np.finfo(float).eps, 1 - np.finfo(float).eps)
    return -np.mean(np.where(y, np.log(p), np.log1p(-p)))

def change(y, p, q):
    return np.array([auc_ap(y, q)[0] - auc_ap(y, p)[0], np.mean((p - y) ** 2 - (q - y) ** 2), logloss(y, p) - logloss(y, q)])
