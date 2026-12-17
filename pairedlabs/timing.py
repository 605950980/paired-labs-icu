"""A specification test for the manuscript rule, separate from the historical SQL."""
import numpy as np


def six_hour_bins(relative_hours):
    """Right-closed hourly bins 0..5 for (-6, 0]. A value of -1 means excluded."""
    relative = np.asarray(relative_hours, dtype=float)
    valid = np.isfinite(relative) & (relative > -6) & (relative <= 0)
    return np.where(valid, np.ceil(relative) + 5, -1).astype(int)
