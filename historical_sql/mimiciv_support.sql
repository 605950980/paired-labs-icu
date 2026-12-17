-- Historical definition only. Run only in an isolated authorised database session.
-- Requires session-local pg_temp.cc_input (stay_id, ix, lm). No embedded records or file exports.
BEGIN;
CREATE TEMP TABLE r AS SELECT stay_id, ix, lm FROM pg_temp.cc_input;
SET LOCAL work_mem='256MB'; SET LOCAL enable_nestloop=off;
CREATE TEMP TABLE s_vaso AS SELECT e.* FROM mimiciv_icu.inputevents e JOIN r ON r.stay_id=e.stay_id WHERE e.itemid IN(221906,221289,221662,221749,222315) AND e.statusdescription IS DISTINCT FROM 'Rewritten' AND (e.rate>0 OR e.amount>0);
CREATE INDEX ON s_vaso(stay_id,starttime,endtime); ANALYZE s_vaso;
CREATE TEMP TABLE s_rrt AS SELECT e.* FROM mimiciv_icu.procedureevents e JOIN r ON r.stay_id=e.stay_id WHERE e.itemid IN(225802,225803,225809,225955) AND e.statusdescription IS DISTINCT FROM 'Rewritten';
CREATE INDEX ON s_rrt(stay_id,starttime,endtime); ANALYZE s_rrt;
CREATE TEMP TABLE s_imv AS SELECT v.* FROM mimiciv_derived.ventilation v JOIN r ON r.stay_id=v.stay_id WHERE v.ventilation_status='InvasiveVent';
CREATE INDEX ON s_imv(stay_id,starttime,endtime); ANALYZE s_imv; SET LOCAL enable_nestloop=on;
CREATE TEMP TABLE supports AS SELECT r.stay_id,(EXISTS(SELECT 1 FROM s_vaso e WHERE e.stay_id=r.stay_id AND e.itemid IN(221906,221289,221662,221749,222315) AND e.statusdescription IS DISTINCT FROM 'Rewritten' AND e.starttime<=r.ix AND e.endtime>r.ix AND (e.rate>0 OR e.amount>0)))::int AS baseline_vasopressor_evidence,(EXISTS(SELECT 1 FROM s_rrt e WHERE e.stay_id=r.stay_id AND e.itemid IN(225802,225803,225809,225955) AND e.statusdescription IS DISTINCT FROM 'Rewritten' AND e.starttime<=r.ix AND e.endtime>r.ix))::int AS baseline_rrt_evidence,(EXISTS(SELECT 1 FROM s_vaso e WHERE e.stay_id=r.stay_id AND e.itemid IN(221906,221289,221662,221749,222315) AND e.statusdescription IS DISTINCT FROM 'Rewritten' AND e.starttime<=r.lm AND e.endtime>r.lm AND (e.rate>0 OR e.amount>0)))::int AS current_vasopressor_evidence,(EXISTS(SELECT 1 FROM s_rrt e WHERE e.stay_id=r.stay_id AND e.itemid IN(225802,225803,225809,225955) AND e.statusdescription IS DISTINCT FROM 'Rewritten' AND e.starttime<=r.lm AND e.endtime>r.lm))::int AS current_rrt_evidence,(EXISTS(SELECT 1 FROM s_imv v WHERE v.stay_id=r.stay_id AND v.ventilation_status='InvasiveVent' AND v.starttime<=r.lm AND v.endtime>r.lm))::int AS current_imv_evidence FROM r;
COMMIT;
