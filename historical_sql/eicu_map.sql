-- Historical definition only. Run only in an isolated authorised database session.
-- Requires session-local pg_temp.cc_input (stay_id, lm). No embedded records or file exports.
BEGIN;
SET LOCAL work_mem='256MB'; CREATE TEMP TABLE r AS SELECT stay_id, lm FROM pg_temp.cc_input;
CREATE UNIQUE INDEX ON r(stay_id); ANALYZE r;
CREATE TEMP TABLE cuff AS SELECT r.stay_id,floor((v.observationoffset-r.lm)/60) AS hr,v.noninvasivemean AS value FROM r JOIN eicu_crd.vitalaperiodic v ON v.patientunitstayid=r.stay_id AND v.observationoffset>r.lm-360 AND v.observationoffset<=r.lm WHERE v.noninvasivemean BETWEEN 20 AND 200;
CREATE TEMP TABLE inv AS SELECT r.stay_id,floor((v.observationoffset-r.lm)/60) AS hr,v.systemicmean AS value FROM eicu_crd.vitalperiodic v JOIN r ON v.patientunitstayid=r.stay_id AND v.observationoffset>r.lm-360 AND v.observationoffset<=r.lm WHERE v.systemicmean BETWEEN 20 AND 200;
CREATE TEMP TABLE out AS WITH raw AS(SELECT * FROM cuff UNION ALL SELECT * FROM inv),h AS(SELECT stay_id,hr,percentile_cont(.5) WITHIN GROUP(ORDER BY value) AS value FROM raw GROUP BY stay_id,hr) SELECT stay_id,percentile_cont(.5) WITHIN GROUP(ORDER BY value) AS map FROM h GROUP BY stay_id;
COMMIT;
