-- Historical definition only. Run only in an isolated authorised database session.
-- Creates session-local new_export. This version predates the final timing checks.
BEGIN;
SET LOCAL statement_timeout = '90min';

CREATE TEMP TABLE ml_base_stays AS
SELECT
    i.stay_id,
    i.subject_id,
    i.hadm_id,
    i.intime,
    i.outtime,
    EXTRACT(EPOCH FROM (i.outtime-i.intime))/3600.0 AS icu_hours,
    CASE
      WHEN p.anchor_age > 89 THEN 91
      ELSE p.anchor_age + EXTRACT(YEAR FROM i.intime)::integer - p.anchor_year
    END::numeric AS age_years,
    (p.gender='F')::integer AS female,
    a.hospital_expire_flag::integer AS hospital_mortality,
    a.deathtime,
    COALESCE((a.deathtime>=i.intime AND a.deathtime<=i.outtime)::integer,0) AS icu_mortality,
    a.dischtime,
    p.dod
FROM mimiciv_icu.icustays i
JOIN mimiciv_hosp.patients p USING (subject_id)
JOIN mimiciv_hosp.admissions a USING (hadm_id)
WHERE i.outtime>i.intime
  AND p.anchor_age + EXTRACT(YEAR FROM i.intime)::integer - p.anchor_year >=18;

CREATE UNIQUE INDEX ON ml_base_stays(stay_id);
CREATE INDEX ON ml_base_stays(hadm_id);

CREATE TEMP TABLE ml_invasive_vent AS
SELECT b.stay_id,v.starttime,v.endtime
FROM ml_base_stays b
JOIN mimiciv_derived.ventilation v USING (stay_id)
WHERE v.ventilation_status='InvasiveVent'
  AND v.endtime>v.starttime
  AND v.starttime<b.outtime
  AND v.endtime>b.intime;

CREATE INDEX ON ml_invasive_vent(stay_id,starttime,endtime);

CREATE TEMP TABLE ml_pf_events AS
SELECT DISTINCT ON (b.stay_id,bg.charttime)
    b.stay_id,
    bg.charttime,
    bg.po2::numeric AS pao2,
    COALESCE(bg.fio2,bg.fio2_chartevents)::numeric AS fio2_percent,
    (bg.po2*100.0/NULLIF(COALESCE(bg.fio2,bg.fio2_chartevents),0))::numeric AS pf_ratio
FROM ml_base_stays b
JOIN mimiciv_derived.bg bg
  ON bg.hadm_id=b.hadm_id
 AND bg.charttime>=b.intime
 AND bg.charttime<LEAST(b.outtime,b.intime+INTERVAL '120 hours')
WHERE bg.specimen='ART.'
  AND bg.po2 BETWEEN 20 AND 800
  AND COALESCE(bg.fio2,bg.fio2_chartevents) BETWEEN 21 AND 100
  AND (bg.po2*100.0/NULLIF(COALESCE(bg.fio2,bg.fio2_chartevents),0)) BETWEEN 20 AND 800
  AND EXISTS (
      SELECT 1 FROM ml_invasive_vent v
      WHERE v.stay_id=b.stay_id
        AND bg.charttime>=v.starttime
        AND bg.charttime<v.endtime
  )
ORDER BY b.stay_id,bg.charttime,
         CASE WHEN bg.fio2 IS NOT NULL THEN 0 ELSE 1 END;

CREATE INDEX ON ml_pf_events(stay_id,charttime);

CREATE TEMP TABLE ml_study_index AS
WITH sepsis_stays AS (
    SELECT DISTINCT stay_id
    FROM mimiciv_derived.sepsis3
    WHERE sepsis3
), ranked AS (
    SELECT
        b.*,
        p.charttime AS index_time,
        p.pao2 AS index_pao2,
        p.fio2_percent AS index_fio2_percent,
        p.pf_ratio AS index_pf,
        ROW_NUMBER() OVER (PARTITION BY b.stay_id ORDER BY p.charttime) AS rn
    FROM ml_base_stays b
    
    JOIN ml_pf_events p USING (stay_id)
    WHERE p.charttime>=b.intime
      AND p.charttime<LEAST(b.outtime,b.intime+INTERVAL '24 hours')
      AND p.pf_ratio<=300
)
SELECT * FROM ranked WHERE rn=1;

CREATE UNIQUE INDEX ON ml_study_index(stay_id);

CREATE TEMP TABLE ml_lab_events AS
SELECT
    i.stay_id,
    l.charttime,
    l.labevent_id,
    CASE l.itemid
      WHEN 51265 THEN 'platelet'
      WHEN 50813 THEN 'lactate'
      WHEN 50912 THEN 'creatinine'
      WHEN 50885 THEN 'bilirubin'
      WHEN 51301 THEN 'wbc'
      WHEN 51222 THEN 'hemoglobin'
      WHEN 51237 THEN 'inr'
    END AS variable,
    l.valuenum::numeric AS value
FROM ml_study_index i
JOIN mimiciv_hosp.labevents l
  ON l.hadm_id=i.hadm_id
 AND l.charttime>=i.index_time-INTERVAL '6 hours'
 AND l.charttime<=LEAST(i.outtime,i.index_time+INTERVAL '96 hours')
WHERE l.itemid IN (51265,50813,50912,50885,51301,51222,51237)
  AND l.valuenum IS NOT NULL
  AND CASE l.itemid
        WHEN 51265 THEN l.valuenum BETWEEN 1 AND 2000
        WHEN 50813 THEN l.valuenum BETWEEN 0.1 AND 50
        WHEN 50912 THEN l.valuenum BETWEEN 0.1 AND 30
        WHEN 50885 THEN l.valuenum BETWEEN 0.1 AND 80
        WHEN 51301 THEN l.valuenum BETWEEN 0.1 AND 500
        WHEN 51222 THEN l.valuenum BETWEEN 1 AND 30
        WHEN 51237 THEN l.valuenum BETWEEN 0.5 AND 20
      END;

CREATE INDEX ON ml_lab_events(stay_id,variable,charttime);

CREATE TEMP TABLE ml_baseline_labs AS
WITH ranked AS (
    SELECT
        i.stay_id,e.variable,e.value,e.charttime,e.labevent_id,
        ROW_NUMBER() OVER (
          PARTITION BY i.stay_id,e.variable
          ORDER BY ABS(EXTRACT(EPOCH FROM (e.charttime-i.index_time))),
                   e.charttime,e.labevent_id
        ) AS rn
    FROM ml_study_index i
    JOIN ml_lab_events e USING (stay_id)
    WHERE e.charttime BETWEEN i.index_time-INTERVAL '6 hours'
                          AND i.index_time+INTERVAL '6 hours'
)
SELECT
    stay_id,
    MAX(value) FILTER (WHERE variable='platelet' AND rn=1) AS baseline_platelet,
    MAX(value) FILTER (WHERE variable='lactate' AND rn=1) AS baseline_lactate,
    MAX(value) FILTER (WHERE variable='creatinine' AND rn=1) AS baseline_creatinine,
    MAX(value) FILTER (WHERE variable='bilirubin' AND rn=1) AS baseline_bilirubin,
    MAX(value) FILTER (WHERE variable='wbc' AND rn=1) AS baseline_wbc,
    MAX(value) FILTER (WHERE variable='hemoglobin' AND rn=1) AS baseline_hemoglobin,
    MAX(value) FILTER (WHERE variable='inr' AND rn=1) AS baseline_inr
FROM ranked
GROUP BY stay_id;

CREATE TEMP TABLE ml_landmarks AS
SELECT
    i.*,
    h.landmark_hours,
    i.index_time + make_interval(hours=>h.landmark_hours) AS landmark_time
FROM ml_study_index i
CROSS JOIN (VALUES (72)) AS h(landmark_hours);

CREATE INDEX ON ml_landmarks(stay_id,landmark_hours);

CREATE TEMP TABLE ml_landmark_labs AS
WITH ranked AS (
    SELECT
        l.stay_id,l.landmark_hours,e.variable,e.value,e.charttime,e.labevent_id,
        ROW_NUMBER() OVER (
          PARTITION BY l.stay_id,l.landmark_hours,e.variable
          ORDER BY e.charttime DESC,e.labevent_id DESC
        ) AS rn
    FROM ml_landmarks l
    JOIN ml_lab_events e USING (stay_id)
    WHERE e.charttime>l.landmark_time-INTERVAL '24 hours'
      AND e.charttime<=l.landmark_time
)
SELECT
    stay_id,landmark_hours,
    MAX(value) FILTER (WHERE variable='platelet' AND rn=1) AS current_platelet,
    MAX(value) FILTER (WHERE variable='lactate' AND rn=1) AS current_lactate,
    MAX(value) FILTER (WHERE variable='creatinine' AND rn=1) AS current_creatinine,
    MAX(value) FILTER (WHERE variable='bilirubin' AND rn=1) AS current_bilirubin,
    MAX(value) FILTER (WHERE variable='wbc' AND rn=1) AS current_wbc,
    MAX(value) FILTER (WHERE variable='hemoglobin' AND rn=1) AS current_hemoglobin,
    MAX(value) FILTER (WHERE variable='inr' AND rn=1) AS current_inr
FROM ranked
GROUP BY stay_id,landmark_hours;

CREATE TEMP TABLE ml_landmark_pf AS
WITH ranked AS (
    SELECT
        l.stay_id,l.landmark_hours,p.pf_ratio,p.charttime,
        ROW_NUMBER() OVER (
          PARTITION BY l.stay_id,l.landmark_hours ORDER BY p.charttime DESC
        ) AS rn
    FROM ml_landmarks l
    JOIN ml_pf_events p USING (stay_id)
    WHERE p.charttime>l.landmark_time-INTERVAL '24 hours'
      AND p.charttime<=l.landmark_time
)
SELECT stay_id,landmark_hours,
       MAX(pf_ratio) FILTER (WHERE rn=1) AS current_pf
FROM ranked
GROUP BY stay_id,landmark_hours;


CREATE TEMP TABLE new_order AS SELECT stay_id,ROW_NUMBER() OVER (PARTITION BY subject_id ORDER BY index_time,stay_id) AS stay_order FROM ml_study_index;
CREATE TEMP TABLE new_export AS
SELECT 'MIMIC-IV' AS database,l.stay_id::text,l.subject_id::text,'MIMIC'::text AS hospital_id,l.age_years,l.female,
l.index_time,l.landmark_time,l.icu_hours,l.hospital_mortality,l.icu_mortality,
(l.outtime>l.landmark_time AND (l.deathtime IS NULL OR l.deathtime>l.landmark_time))::int AS landmark_eligible,
l.index_pf AS baseline_pf,pf.current_pf,b.baseline_platelet,b.baseline_creatinine,b.baseline_wbc,b.baseline_lactate,b.baseline_bilirubin,b.baseline_hemoglobin,cl.current_platelet,cl.current_creatinine,cl.current_wbc,
(EXISTS (SELECT 1 FROM mimiciv_derived.sepsis3 s WHERE s.stay_id=l.stay_id AND s.sepsis3 AND s.sofa_time<=l.landmark_time AND s.suspected_infection_time<=l.landmark_time))::int AS sepsis_subgroup,o.stay_order
FROM ml_landmarks l LEFT JOIN ml_baseline_labs b USING(stay_id)
LEFT JOIN ml_landmark_labs cl USING(stay_id,landmark_hours)
LEFT JOIN ml_landmark_pf pf USING(stay_id,landmark_hours) JOIN new_order o USING(stay_id);

COMMIT;
