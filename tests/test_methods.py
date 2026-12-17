"""Data-free regression tests. Never point this suite at a study database."""
import unittest
import numpy as np
import pandas as pd
from threadpoolctl import threadpool_limits

from pairedlabs.demo import artificial
from pairedlabs import models as m, scoring
from pairedlabs.analysis import check, compare, full_pipeline, internal


class Methods(unittest.TestCase):
    def setUp(self):
        self.dev = artificial()
        self.ext = artificial(220, 319)
        self.y = self.dev.hospital_mortality.to_numpy()

    def test_seed_grid_and_design(self):
        self.assertEqual(m.SEED, 20261108)
        self.assertEqual(list(m.GRID), [1e-4, .001, .01, .1, 1, 10, 100])
        design = m.Preprocess().fit(self.dev).transform(self.ext)
        self.assertEqual([design[k].shape[1] for k in "CDEF"], [52, 55, 55, 58])
        np.testing.assert_allclose(design["D"][:, :52], design["C"])
        np.testing.assert_allclose(design["F"][:, -3:], design["D"][:, -3:])

    def test_training_median_before_change(self):
        prep = m.Preprocess().fit(self.dev)
        batch = self.ext.iloc[:5].copy()
        batch["current_wbc"] = np.nan
        batch["current_platelet"] = batch["baseline_platelet"] * .8
        design = prep.transform(batch)["D"]
        np.testing.assert_allclose(design[:, -3], 2)
        np.testing.assert_allclose(design[:, -1],
                                   np.log2(self.dev.current_wbc.median() / batch.baseline_wbc))
        self.assertTrue(np.all(design[:, 35 + m.features.index("current_wbc")] == 1))

    def test_projection(self):
        proj = m.OrthogonalChanges().fit(self.dev)
        self.assertEqual(proj.keep.tolist(), [True, False, False])
        x = proj.transform(self.dev)
        self.assertEqual(x["G"].shape[1], 53)
        np.testing.assert_allclose(x["C"].T @ x["G"][:, -1], 0, atol=1e-7)

    def test_metrics_and_orientation(self):
        p = np.linspace(.2, .8, len(self.y))
        q = .2 + .6 * self.y
        np.testing.assert_allclose(m.delta(self.y, p, q), scoring.change(self.y, p, q))
        self.assertTrue(np.all(np.asarray(m.delta(self.y, p, q)) > 0))
        ref = m.metrics(self.y, p)
        np.testing.assert_allclose(scoring.cal(self.y, p),
                                   [ref[k] for k in ("citl", "joint_intercept", "calibration_slope")],
                                   atol=.002)

    def test_exclusions_and_errors(self):
        bad = self.dev.copy()
        bad["icu_mortality"] = bad.icu_mortality.astype(float)
        bad.loc[0, "icu_mortality"] = np.nan
        self.assertEqual(len(check(bad, "icu_mortality")[0]), len(bad) - 1)
        self.assertEqual(len(check(bad, "hospital_mortality")[0]), len(bad))
        bad["baseline_platelet"] = 0
        with self.assertRaises(ValueError):
            check(bad, "hospital_mortality")

    def test_cross_validation_and_external(self):
        result = compare(self.dev, self.ext, conditional=6, cluster="hospital_id",
                         models=list("CDEF"))
        self.assertEqual(result["C"]["n"], len(self.ext))
        self.assertAlmostEqual(result["D"]["auc"] - result["C"]["auc"],
                               result["D_vs_C"]["auc_delta"])
        self.assertAlmostEqual(result["C"]["brier"] - result["D"]["brier"],
                               result["D_vs_C"]["brier_improvement"])
        self.assertEqual(internal(self.dev, "hospital_mortality")["C"]["n"], len(self.dev))

    def test_bootstrap_paths(self):
        frames = dict(mimiciv=self.dev, eicu=self.ext, hirid=artificial(180, 161))
        for residual in [False, True]:
            limits = full_pipeline(frames, repeats=2, residual=residual)
            self.assertEqual(len(limits), 3)
            for values in limits.values():
                for low, high in values.values():
                    self.assertTrue(np.isfinite(low) and low <= high)

    def test_orthogonal_point_fit(self):
        with threadpool_limits(limits=1):
            fit = m.fit_models(self.dev, self.y)
            out = m.predict(fit, self.ext)
        self.assertEqual(set(out), {"C", "G"})

    def test_time_binning(self):
        from pairedlabs.timing import six_hour_bins
        actual = six_hour_bins(np.array([-6., -5.9, -5., -4., -1., -.01, 0., .01, np.nan]))
        np.testing.assert_equal(actual, [-1, 0, 0, 1, 4, 5, 5, -1, -1])


if __name__ == "__main__":
    unittest.main()
