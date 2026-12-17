-- Historical definition only. Run only in an isolated authorised database session.
-- Creates session-local new_export. This version predates the final timing checks.
BEGIN;
SET LOCAL statement_timeout = '90min';

CREATE TEMP TABLE ml_base_stays AS
SELECT
    p.patientunitstayid,
    p.patienthealthsystemstayid,
    p.hospitalid,
    p.unitvisitnumber,
    CASE WHEN p.age LIKE '>%' THEN 91
         ELSE NULLIF(regexp_replace(p.age,'[^0-9.]','','g'),'')::numeric END AS age_years,
    (p.gender='Female')::integer AS female,
    p.apacheadmissiondx,
    p.unitdischargeoffset::numeric,
    p.hospitaldischargeoffset::numeric,
    (p.unitdischargeoffset/60.0)::numeric AS icu_hours,
    CASE WHEN p.hospitaldischargestatus IN ('Alive','Expired') THEN (p.hospitaldischargestatus='Expired')::integer END AS hospital_mortality,
 CASE WHEN p.unitdischargestatus IN ('Alive','Expired') THEN (p.unitdischargestatus='Expired')::integer END AS icu_mortality
FROM eicu_crd.patient p
WHERE p.unitdischargeoffset>0
  AND CASE WHEN p.age LIKE '>%' THEN 91
           ELSE NULLIF(regexp_replace(p.age,'[^0-9.]','','g'),'')::numeric END>=18;

CREATE UNIQUE INDEX ON ml_base_stays(patientunitstayid);

CREATE TEMP TABLE ml_sepsis_proxy AS
SELECT
    b.patientunitstayid,
    (
      COALESCE(b.apacheadmissiondx,'') ~* '(sepsis|septic shock|severe sepsis)'
      OR EXISTS (
          SELECT 1 FROM eicu_crd.diagnosis d
          WHERE d.patientunitstayid=b.patientunitstayid
            AND COALESCE(d.diagnosisstring,'') ~* '(sepsis|septic shock|severe sepsis)'
      )
    )::integer AS sepsis_proxy
FROM ml_base_stays b;

CREATE TEMP TABLE ml_ventilation_proxy AS
SELECT
    b.patientunitstayid,
    (
      EXISTS (
        SELECT 1 FROM eicu_crd.treatment t
        WHERE t.patientunitstayid=b.patientunitstayid
          AND t.treatmentoffset BETWEEN 0 AND 1440
          AND COALESCE(t.treatmentstring,'') ~* '(mechanical ventilation|ventilator|intubat)'
      )
      OR EXISTS (
        SELECT 1 FROM eicu_crd.respiratorycare r
        WHERE r.patientunitstayid=b.patientunitstayid
          AND r.respcarestatusoffset BETWEEN 0 AND 1440
          AND COALESCE(r.airwaytype,'') ~* '(endotracheal|tracheostomy|oral|nasal)'
      )
    )::integer AS invasive_vent_proxy_24h
FROM ml_base_stays b;

CREATE TEMP TABLE ml_respiratory_values AS
WITH raw AS (
    SELECT
        r.patientunitstayid,r.respchartoffset,
        lower(COALESCE(r.respchartvaluelabel,'')) AS label,
        CASE
          WHEN regexp_replace(COALESCE(r.respchartvalue,''),'[^0-9.]','','g')
               ~ '^[0-9]*[.]?[0-9]+$'
          THEN regexp_replace(COALESCE(r.respchartvalue,''),'[^0-9.]','','g')::numeric
        END AS value
    FROM eicu_crd.respiratorycharting r
    JOIN ml_base_stays b USING (patientunitstayid)
    WHERE r.respchartoffset BETWEEN 0 AND LEAST(b.unitdischargeoffset,7200)
      AND (
        lower(COALESCE(r.respchartvaluelabel,'')) LIKE '%fio2%'
        OR lower(COALESCE(r.respchartvaluelabel,'')) LIKE '%fraction of inspired oxygen%'
        OR lower(COALESCE(r.respchartvaluelabel,'')) LIKE '%peep%'
      )
)
SELECT
    patientunitstayid,respchartoffset,
    CASE WHEN label LIKE '%fio2%' OR label LIKE '%fraction of inspired oxygen%'
         THEN CASE WHEN value BETWEEN 0.20 AND 1.50 THEN value*100.0 ELSE value END
    END AS fio2_percent,
    CASE WHEN label LIKE '%peep%' THEN value END AS peep
FROM raw
WHERE value IS NOT NULL;

CREATE INDEX ON ml_respiratory_values(patientunitstayid,respchartoffset);

CREATE TEMP TABLE ml_pf_events AS
SELECT
    b.patientunitstayid,
    l.labresultoffset AS chart_offset_min,
    l.labresult::numeric AS pao2,
    f.fio2_percent,
    (l.labresult*100.0/NULLIF(f.fio2_percent,0))::numeric AS pf_ratio
FROM ml_base_stays b
JOIN eicu_crd.lab l USING (patientunitstayid)
LEFT JOIN LATERAL (
    SELECT rv.fio2_percent
    FROM ml_respiratory_values rv
    WHERE rv.patientunitstayid=b.patientunitstayid
      AND rv.fio2_percent BETWEEN 21 AND 100
      AND ABS(rv.respchartoffset-l.labresultoffset)<=120
    ORDER BY ABS(rv.respchartoffset-l.labresultoffset),rv.respchartoffset
    LIMIT 1
) f ON TRUE
WHERE l.labresultoffset BETWEEN 0 AND LEAST(b.unitdischargeoffset,7200)
  AND lower(COALESCE(l.labname,'')) IN ('pao2','po2','pao2 arterial')
  AND l.labresult BETWEEN 20 AND 800
  AND f.fio2_percent BETWEEN 21 AND 100
  AND (l.labresult*100.0/NULLIF(f.fio2_percent,0)) BETWEEN 20 AND 800;

CREATE INDEX ON ml_pf_events(patientunitstayid,chart_offset_min);
ANALYZE ml_pf_events;
ANALYZE ml_base_stays;

CREATE TEMP TABLE ml_study_index AS
WITH ranked AS (
    SELECT
        b.*,
        p.chart_offset_min AS index_offset_min,
        p.pao2 AS index_pao2,
        p.fio2_percent AS index_fio2_percent,
        p.pf_ratio AS index_pf,
        ROW_NUMBER() OVER (
          PARTITION BY b.patientunitstayid ORDER BY p.chart_offset_min
        ) AS rn
    FROM ml_base_stays b
    
    JOIN ml_ventilation_proxy v USING (patientunitstayid)
    JOIN ml_pf_events p USING (patientunitstayid)
    WHERE v.invasive_vent_proxy_24h=1
      AND p.chart_offset_min BETWEEN 0 AND 1440
      AND p.pf_ratio<=300
 AND (EXISTS(SELECT 1 FROM eicu_crd.treatment t WHERE t.patientunitstayid=b.patientunitstayid AND t.treatmentoffset BETWEEN p.chart_offset_min-360 AND p.chart_offset_min AND t.treatmentstring ~* '(invasive mechanical ventilation|mechanical ventilation)' AND t.treatmentstring !~* '(non.?invasive|bipap|cpap|prepar|evaluation|standby)') OR EXISTS(SELECT 1 FROM eicu_crd.respiratorycare r WHERE r.patientunitstayid=b.patientunitstayid AND r.respcarestatusoffset BETWEEN p.chart_offset_min-360 AND p.chart_offset_min AND r.airwaytype ~* '(endotracheal|tracheostomy)' AND EXISTS(SELECT 1 FROM ml_respiratory_values rv WHERE rv.patientunitstayid=b.patientunitstayid AND rv.respchartoffset BETWEEN p.chart_offset_min-360 AND p.chart_offset_min AND rv.peep>0)))
)
SELECT * FROM ranked WHERE rn=1;

CREATE UNIQUE INDEX ON ml_study_index(patientunitstayid);

CREATE TEMP TABLE ml_lab_events AS
SELECT
    i.patientunitstayid,
    l.labresultoffset,
    l.labid,
    CASE
      WHEN lower(COALESCE(l.labname,''))='platelets x 1000' THEN 'platelet'
      WHEN lower(COALESCE(l.labname,''))='lactate' THEN 'lactate'
      WHEN lower(COALESCE(l.labname,''))='creatinine' THEN 'creatinine'
      WHEN lower(COALESCE(l.labname,''))='total bilirubin' THEN 'bilirubin'
      WHEN lower(COALESCE(l.labname,''))='wbc x 1000' THEN 'wbc'
      WHEN lower(COALESCE(l.labname,''))='hgb' THEN 'hemoglobin'
      WHEN lower(COALESCE(l.labname,'')) IN ('inr','pt - inr') THEN 'inr'
    END AS variable,
    l.labresult::numeric AS value
FROM ml_study_index i
JOIN eicu_crd.lab l USING (patientunitstayid)
WHERE l.labresultoffset BETWEEN i.index_offset_min-360
                            AND LEAST(i.unitdischargeoffset,i.index_offset_min+5760)
  AND lower(COALESCE(l.labname,'')) IN (
      'platelets x 1000','lactate','creatinine','total bilirubin',
      'wbc x 1000','hgb','inr','pt - inr'
  )
  AND l.labresult IS NOT NULL
  AND CASE
        WHEN lower(l.labname)='platelets x 1000' THEN l.labresult BETWEEN 1 AND 2000
        WHEN lower(l.labname)='lactate' THEN l.labresult BETWEEN 0.1 AND 50
        WHEN lower(l.labname)='creatinine' THEN l.labresult BETWEEN 0.1 AND 30
        WHEN lower(l.labname)='total bilirubin' THEN l.labresult BETWEEN 0.1 AND 80
        WHEN lower(l.labname)='wbc x 1000' THEN l.labresult BETWEEN 0.1 AND 500
        WHEN lower(l.labname)='hgb' THEN l.labresult BETWEEN 1 AND 30
        WHEN lower(l.labname) IN ('inr','pt - inr') THEN l.labresult BETWEEN 0.5 AND 20
      END;

CREATE INDEX ON ml_lab_events(patientunitstayid,variable,labresultoffset);
ANALYZE ml_lab_events;

CREATE TEMP TABLE ml_baseline_labs AS
WITH ranked AS (
    SELECT
        i.patientunitstayid,e.variable,e.value,e.labresultoffset,e.labid,
        ROW_NUMBER() OVER (
          PARTITION BY i.patientunitstayid,e.variable
          ORDER BY ABS(e.labresultoffset-i.index_offset_min),
                   e.labresultoffset,e.labid
        ) AS rn
    FROM ml_study_index i
    JOIN ml_lab_events e USING (patientunitstayid)
    WHERE e.labresultoffset BETWEEN i.index_offset_min-360
                                AND i.index_offset_min+360
)
SELECT
    patientunitstayid,
    MAX(value) FILTER (WHERE variable='platelet' AND rn=1) AS baseline_platelet,
    MAX(value) FILTER (WHERE variable='lactate' AND rn=1) AS baseline_lactate,
    MAX(value) FILTER (WHERE variable='creatinine' AND rn=1) AS baseline_creatinine,
    MAX(value) FILTER (WHERE variable='bilirubin' AND rn=1) AS baseline_bilirubin,
    MAX(value) FILTER (WHERE variable='wbc' AND rn=1) AS baseline_wbc,
    MAX(value) FILTER (WHERE variable='hemoglobin' AND rn=1) AS baseline_hemoglobin,
    MAX(value) FILTER (WHERE variable='inr' AND rn=1) AS baseline_inr
FROM ranked
GROUP BY patientunitstayid;

CREATE TEMP TABLE ml_landmarks AS
SELECT
    i.*,
    h.landmark_hours,
    i.index_offset_min+h.landmark_hours*60 AS landmark_offset_min
FROM ml_study_index i
CROSS JOIN (VALUES (72)) AS h(landmark_hours);

CREATE INDEX ON ml_landmarks(patientunitstayid,landmark_hours);

CREATE TEMP TABLE ml_landmark_labs AS
WITH ranked AS (
    SELECT
        l.patientunitstayid,l.landmark_hours,e.variable,e.value,
        e.labresultoffset,e.labid,
        ROW_NUMBER() OVER (
          PARTITION BY l.patientunitstayid,l.landmark_hours,e.variable
          ORDER BY e.labresultoffset DESC,e.labid DESC
        ) AS rn
    FROM ml_landmarks l
    JOIN ml_lab_events e USING (patientunitstayid)
    WHERE e.labresultoffset>l.landmark_offset_min-1440
      AND e.labresultoffset<=l.landmark_offset_min
)
SELECT
    patientunitstayid,landmark_hours,
    MAX(value) FILTER (WHERE variable='platelet' AND rn=1) AS current_platelet,
    MAX(value) FILTER (WHERE variable='lactate' AND rn=1) AS current_lactate,
    MAX(value) FILTER (WHERE variable='creatinine' AND rn=1) AS current_creatinine,
    MAX(value) FILTER (WHERE variable='bilirubin' AND rn=1) AS current_bilirubin,
    MAX(value) FILTER (WHERE variable='wbc' AND rn=1) AS current_wbc,
    MAX(value) FILTER (WHERE variable='hemoglobin' AND rn=1) AS current_hemoglobin,
    MAX(value) FILTER (WHERE variable='inr' AND rn=1) AS current_inr
FROM ranked
GROUP BY patientunitstayid,landmark_hours;

CREATE TEMP TABLE ml_landmark_pf AS
WITH ranked AS (
    SELECT
        l.patientunitstayid,l.landmark_hours,p.pf_ratio,p.chart_offset_min,
        ROW_NUMBER() OVER (
          PARTITION BY l.patientunitstayid,l.landmark_hours
          ORDER BY p.chart_offset_min DESC
        ) AS rn
    FROM ml_landmarks l
    JOIN ml_pf_events p USING (patientunitstayid)
    WHERE p.chart_offset_min>l.landmark_offset_min-1440
      AND p.chart_offset_min<=l.landmark_offset_min
)
SELECT patientunitstayid,landmark_hours,
       MAX(pf_ratio) FILTER (WHERE rn=1) AS current_pf
FROM ranked
GROUP BY patientunitstayid,landmark_hours;


CREATE TEMP TABLE new_order AS SELECT patientunitstayid,ROW_NUMBER() OVER(PARTITION BY patienthealthsystemstayid ORDER BY unitvisitnumber,patientunitstayid) AS stay_order FROM ml_study_index;
CREATE TEMP TABLE new_sepsis_timing AS SELECT patientunitstayid,min(diagnosisoffset) AS first_sepsis_offset FROM eicu_crd.diagnosis WHERE diagnosisstring ~* '(sepsis|septic shock|severe sepsis)' GROUP BY patientunitstayid;
CREATE UNIQUE INDEX ON new_sepsis_timing(patientunitstayid);
ANALYZE new_sepsis_timing;
CREATE TEMP TABLE new_export AS
SELECT 'eICU' AS database,l.patientunitstayid::text AS stay_id,l.patienthealthsystemstayid::text AS subject_id,l.hospitalid::text AS hospital_id,l.age_years,l.female,
l.index_offset_min AS index_time,l.landmark_offset_min AS landmark_time,l.icu_hours,l.hospital_mortality,l.icu_mortality,
(l.unitdischargeoffset>l.landmark_offset_min)::int AS landmark_eligible,l.index_pf AS baseline_pf,pf.current_pf,
b.baseline_platelet,b.baseline_creatinine,b.baseline_wbc,b.baseline_lactate,b.baseline_bilirubin,b.baseline_hemoglobin,
cl.current_platelet,cl.current_creatinine,cl.current_wbc,
(COALESCE(l.apacheadmissiondx,'') ~* '(sepsis|septic shock|severe sepsis)' OR COALESCE(st.first_sepsis_offset<=l.landmark_offset_min,false))::int AS sepsis_subgroup,o.stay_order
FROM ml_landmarks l LEFT JOIN ml_baseline_labs b USING(patientunitstayid)
LEFT JOIN ml_landmark_labs cl USING(patientunitstayid,landmark_hours)
LEFT JOIN ml_landmark_pf pf USING(patientunitstayid,landmark_hours) JOIN new_order o USING(patientunitstayid) LEFT JOIN new_sepsis_timing st ON st.patientunitstayid=l.patientunitstayid;

COMMIT;
