"""An offline smoke test with artificial inputs unrelated to the study."""
import json
import numpy as np
import pandas as pd

from .analysis import compare
from .models import features


def artificial(n=320, seed=817):
    # Mathematical fixtures only. No distributions estimated from clinical data.
    rng = np.random.default_rng(seed)
    a = rng.standard_normal((n, len(features)))
    frame = pd.DataFrame(np.exp(0.35 * a), columns=features)
    frame["female"] = rng.integers(0, 2, n)
    frame["subject_id"] = np.arange(n)
    frame["hospital_id"] = np.arange(n) % 12
    frame.loc[::7, "current_wbc"] = np.nan
    frame.loc[::11, "baseline_creatinine"] = np.nan
    for key in ("hospital_mortality", "icu_mortality"):
        p = 1.0 / (1.0 + np.exp(0.7 - 0.7 * a[:, 1] + 0.45 * a[:, 4]))
        frame[key] = (rng.random(n) < p).astype(int)
    return frame


if __name__ == "__main__":
    result = compare(artificial(), artificial(220, 319), cluster="hospital_id",
                     conditional=8)
    print(json.dumps({"source": "synthetic smoke test only", "aggregate": result},
                     allow_nan=False, indent=2))
