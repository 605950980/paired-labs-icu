# Paired laboratory values and ICU mortality

**Version 0.1.0rc1 · methods and synthetic examples**

This package examines whether adding two-point laboratory changes improves prediction once a model already includes both measurements. It contains extracted historical functions, database-specific query templates and new, offline wrappers. This snapshot documents individual methods. It omits the complete data preparation and reporting pipeline. Use the synthetic tests to check the functions without clinical records.

## Run without clinical data

Use a clean environment with Python 3.12. The requirements describe the local test environment. Install dependencies before entering any protected environment. From this directory, run

```shell
python -m pip install -r requirements.txt
python -m unittest discover -s tests -v
python -m pairedlabs.demo
```

The demo creates artificial matrices in memory. It takes no file paths or credentials, opens no database and prints synthetic aggregate metrics. Its small resampling count is for testing only. None of the demonstration results are scientific estimates.

## Code map

| Location | Contents | Status |
| --- | --- | --- |
| `pairedlabs/models.py` | Paired comparator C, change extension D, product models E/F, projected residual G, tuning, prediction and resampling primitives | Historical definitions |
| `pairedlabs/scoring.py` | Independent metric and calibration calculations | Extracted audit functions |
| `pairedlabs/analysis.py` | Nested internal evaluation, external comparison and paired full-pipeline resampling | New wrappers, not the original runner |
| `pairedlabs/hirid.py` | Candidate index and vital-sign processing from in-memory batches | Adapted historical logic |
| `pairedlabs/liberation.py` | Exploratory coded liberation endpoint rules | Historical functions only |
| `historical_sql/` | Seven PostgreSQL templates for MIMIC-IV and eICU | Historical extraction logic, no data exports |
| `pairedlabs/timing.py` | Six right-closed hours, tested at exact boundaries | Independent specification, not integrated into legacy extraction |
| `tests/` | Synthetic tests and static SQL checks | No real records required |

## Conditions of use

The controlled sources are [MIMIC-IV 3.1](https://physionet.org/content/mimiciv/3.1/), [eICU-CRD 2.0](https://physionet.org/content/eicu-crd/2.0/) and [HiRID 1.1.1](https://physionet.org/content/hirid/1.1.1/). Access each separately under its terms. This repository confers no access. Keep input records, linkage keys, times, predictions, logs, fitted objects and all clinical outputs outside the repository in the approved environment. Do not send them to external services, code assistants or issue trackers.

See [Methods and limitations](METHODS.md) for input conventions, model evaluation and the distinction between the six hourly intervals and the historical extraction templates.
