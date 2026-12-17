"""Synthetic in-memory review fixtures. These are not records from any ICU."""
import unittest
from pathlib import Path
import numpy as np
import pandas as pd
import pyarrow as pa

from pairedlabs import hirid
from pairedlabs import timing
from pairedlabs import liberation


class Extraction(unittest.TestCase):
    def test_arbitrary_synthetic_admission(self):
        epoch = pd.Timestamp(0)
        admissions = pd.DataFrame(dict(patientid=[1], admissiontime=[epoch],
                                       age=[42], sex=["F"], discharge_status=["alive"]))
        lab = hirid.VARIABLES
        what = [lab["pao2"], lab["fio2"], lab["airway"], lab["mode"],
                lab["platelet"], 200, 200, 200]
        hrs = [1, 1, 1, 1, 1, 70.5, 71.5, 74]
        observations = pa.record_batch({
            "patientid": pa.array([1] * len(hrs), type=pa.int32()),
            "datetime": pa.array([epoch + pd.Timedelta(hours=h) for h in hrs]),
            "variableid": pa.array(what, type=pa.int32()),
            "value": pa.array([85., 50., 1., 2., 170., 60., 80., 150.]),
            "status": pa.array([0] * len(hrs), type=pa.int32()),
            "type": pa.array(["X"] * len(hrs)),
        })
        cohort, flow = hirid.build_index(admissions, [observations])
        self.assertEqual(flow["index_eligible"], 1)
        self.assertEqual(cohort.iloc[0].landmark_time, 73)
        self.assertEqual(cohort.iloc[0].baseline_pf, 170)
        vitals = hirid.vitals(admissions, cohort, [observations])
        self.assertEqual(vitals.loc[1, "heart_rate"], 70)

    def test_legacy_hour_discrepancy(self):
        # An exact landmark can create a separate seventh group with floor().
        x = np.array([-5.5, -4.5, -3.5, -2.5, -1.5, -.5, 0.])
        self.assertEqual(len(np.unique(np.floor(x))), 7)
        self.assertEqual(len(np.unique(timing.six_hour_bins(x))), 6)

    def test_sql_templates(self):
        sql = Path(__file__).resolve().parents[1] / "historical_sql"
        self.assertEqual(len(list(sql.glob("*.sql"))), 7)
        for path in sql.glob("*.sql"):
            text = path.read_text(encoding="utf8").lower()
            self.assertNotIn("insert into", text)
            self.assertNotIn(chr(92) + "copy", text)
            self.assertIn("create temp table", text)
            if "cohort" not in path.name:
                self.assertIn("from pg_temp.cc_input", text)
            self.assertEqual(text.count("begin;"), text.count("commit;"))

    def test_liberation_parsing(self):
        self.assertIsNone(liberation.parse(None))
        self.assertEqual(liberation.parse("2000-01-01").year, 2000)
