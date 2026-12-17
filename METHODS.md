# Interfaces and limitations

## Prepared matrices

The analysis functions expect one harmonised pandas DataFrame per source, already restricted to the relevant landmark cohort. These frames must remain inside the approved environment. There is no reader for private files in the demo.

- Keys for the mapping passed to `full_pipeline` are `mimiciv`, `eicu` and `hirid`.
- Use one row per MIMIC-IV subject with a unique `subject_id`. Keep eICU `hospital_id` for hospital-level resampling. Resample HiRID by admission.
- Endpoints are `hospital_mortality` and `icu_mortality` (0 or 1). Exclude unknown status separately for each endpoint. The HiRID comparison uses ICU mortality only.
- The six paired predictors combine `baseline_` and `current_` with `platelet`, `creatinine` and `wbc`. Counts are expressed in 10^9/L and creatinine in mg/dL.
- Additional columns are `age_years`, `female`, `baseline_pf`, `baseline_lactate`, `baseline_bilirubin`, `baseline_hemoglobin`, `current_pf`, `heart_rate`, `map`, `spo2` and `respiratory_rate`. Use the manuscript units, including mmHg for the oxygenation ratio, mg/dL for bilirubin and g/dL for haemoglobin. Use NaN for missing values.

## Analysis APIs

- `analysis.internal(train, target)` returns aggregate out-of-fold C and D estimates with five outer folds. The training folds repeat preprocessing and three-fold tuning.
- `analysis.compare(train, external, target, cluster="hospital_id", conditional=2000)` returns point estimates and fixed-model paired uncertainty for eICU. For HiRID, use the ICU endpoint and omit the cluster argument. The optional models argument can include E and F.
- `analysis.full_pipeline(matrices, repeats=200)` fits C and D with grouped inner folds for resampled subjects. Set `residual=True` for C and G. The wrapper returns percentile limits only. A failed draw stops the wrapper. The tests run a small number of artificial draws without treating the limits as evidence.
- `models.fit_models` estimates C and G on the supplied training matrix. `models.predict` returns row-level probabilities. Keep them in memory in the approved environment.
- The score differences are D minus C for AUROC and C minus D for Brier score and log loss. Positive values favour the extension. For G, substitute G for D.

The historical fitting code learns medians in training, logs positive endpoint values and applies quadratic splines. C has 24 spline columns, 11 other predictors and 17 missingness indicators. D adds 10 times the relative platelet decline and two base-2 log ratios. Model G projects the change columns onto C with an intercept. The historical metrics function uses BFGS. The new aggregate wrapper replaces the calibration components with the separate score-equation calculation. The wrappers do not reproduce study-specific exception handling or ordering guarantees.

## Historical source interfaces

The PostgreSQL files expect appropriately provisioned schemas. Use a separate authorised session for each template. The cohort files create a temporary `new_export` table. For vitals and cuff MAP templates, supply the session-local temporary table `pg_temp.cc_input` with `stay_id` and `lm`. Support templates also require `ix`. These stand for the stay key, landmark and index. eICU times use minute offsets and MIMIC-IV times use timestamps. Create inputs locally from authorised extracts through approved procedures. Templates contain no list of stay keys, inline data, connection settings or exports. The synthetic tests check SQL text only.

HiRID adapters take an admissions frame and a fresh iterable of Arrow batches for each pass. See the artificial fixture in the extraction tests for the schema. Variable codes are dictionary entries. The historical index uses a last-measured-record proxy, which does not by itself implement the revised evidence rule. Numeric stay keys in the vitals adapter replace the archived CSV round trip. The function returns a frame indexed by stay. No files are written.

## Hourly intervals and scope

Use six right-closed hourly intervals relative to the landmark, from (−6, −5] through (−1, 0] hours. The function `timing.six_hour_bins` returns −1 outside that window. The boundary test covers observations exactly on the hour. The historical floor-based calculation can assign a seventh bin at the landmark. The historical templates do not call the six-bin function automatically.

The templates illustrate source-specific extraction. They do not implement the full set of study checks for conflicting outcome times, oxygenation pairing, HiRID retention or cuff pressure integration. The harmonisation driver, adjudication workflow, complete sensitivity analyses, figure and table generation and final batch runner are outside this snapshot. Synthetic tests check behaviour on artificial inputs and cannot establish agreement with clinical estimates.
