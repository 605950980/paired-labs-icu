"""Historical HiRID transformations for review, not the final timing revision."""
import collections
import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.compute as pc


VARIABLES = {'pao2': 20000200, 'fio2': 2010, 'airway': 15001552, 'mode': 3845, 'platelet': 20000110, 'creatinine': 20000600, 'wbc': 20000700, 'lactate': 24000524, 'bilirubin': 20004300, 'hemoglobin': 20000900}


def build_index(admissions, observation_batches):
    """Takes a DataFrame and a fresh iterable of Arrow RecordBatch objects."""
    g = admissions.copy()

    g.admissiontime = pd.to_datetime(g.admissiontime)

    adm = g.set_index('patientid').admissiontime

    ids = [20000110, 20000600, 20000700, 20000200, 2010, 3845, 15001552, 24000524, 20004300, 20000900]

    parts = []

    last = {}

    n = 0

    for batch in observation_batches:
        tab = pa.Table.from_batches([batch])
        valid = pc.and_(pc.equal(pc.bit_wise_and(pc.fill_null(tab['status'], 0), 35), 0), pc.is_valid(tab['value']))
        tab = tab.filter(valid)
        a = tab.select(['patientid', 'datetime']).to_pandas()
        mx = a.groupby('patientid').datetime.max()
        for k, v in mx.items():
            if pd.notna(v) and (k not in last or v > last[k]):
                last[k] = v
        small = tab.filter(pc.is_in(tab['variableid'], value_set=pa.array(ids, type=pa.int32()))).to_pandas()
        small = small[~small.type.fillna('').eq('P')]
        small['hour'] = (small.datetime - small.patientid.map(adm)).dt.total_seconds() / 3600
        small = small[small.hour.between(0, 120)]
        parts.append(small[['patientid', 'hour', 'variableid', 'value']])
        n += 1

    data = pd.concat(parts, ignore_index=True)

    del parts

    records = []

    flow = collections.Counter()

    flow['released_admissions'] = len(g)

    for pid, t in data.groupby('patientid', sort=False):
        a = g.loc[g.patientid.eq(pid)].iloc[0]
        if a.age < 18:
            continue

        def series(v):
            x = t[t.variableid.eq(v)].groupby('hour').value.median().sort_index()
            return (x.index.to_numpy(), x.to_numpy())
        po, pv = series(20000200)
        fo, fv = series(2010)
        aw, av = series(15001552)
        mo, mv = series(3845)
        eligible_fio2 = np.isfinite(fv) & (fv >= 21) & (fv <= 100)
        fo, fv = (fo[eligible_fio2], fv[eligible_fio2])

        def nearest(times, vals, h, limit, backward=False):
            ix = np.searchsorted(times, h)
            cand = [j for j in [ix - 1, ix] if 0 <= j < len(times) and abs(times[j] - h) <= limit and (not backward or times[j] <= h)]
            if not cand:
                return np.nan
            j = min(cand, key=lambda j: (abs(times[j] - h), times[j]))
            return vals[j]
        pf = []
        for h, v in zip(po, pv):
            f = nearest(fo, fv, h, 2)
            if 20 <= v <= 800 and 21 <= f <= 100 and (20 <= v * 100 / f <= 800):
                pf.append((h, v * 100 / f))
        cand = []
        for h, v in pf:
            if h >= 24 or v > 300:
                continue
            airway = nearest(aw, av, h, 6, True)
            mode = nearest(mo, mv, h, 6, True)
            if airway in [1, 2] and mode in [2, 3, 4, 5, 6, 7, 8, 10, 11, 15]:
                cand.append((h, v))
        if not cand:
            continue
        flow['index_eligible'] += 1
        ix, pfr = min(cand)
        lm = ix + 72
        r = {'database': 'HiRID', 'stay_id': str(pid), 'subject_id': str(pid), 'hospital_id': 'HiRID', 'age_years': a.age, 'female': float(a.sex == 'F') if a.sex in ['F', 'M'] else np.nan, 'index_time': ix, 'landmark_time': lm, 'baseline_pf': pfr, 'hospital_mortality': np.nan, 'icu_mortality': {'alive': 0, 'dead': 1}.get(a.discharge_status, np.nan), 'sepsis_subgroup': np.nan, 'stay_order': 1, 'landmark_eligible': int((last.get(pid, pd.NaT) - a.admissiontime).total_seconds() / 3600 > lm), 'icu_hours': (last.get(pid, pd.NaT) - a.admissiontime).total_seconds() / 3600, 'riskset_source': 'last_measured_record_proxy'}
        for v, name, div, lo, hi in [(20000110, 'platelet', 1, 1, 2000), (20000600, 'creatinine', 88.4, 0.1, 30), (20000700, 'wbc', 1, 0.1, 500), (24000524, 'lactate', 1, 0.1, 50), (20004300, 'bilirubin', 17.1, 0.1, 80), (20000900, 'hemoglobin', 10, 1, 30)]:
            times, vals = series(v)
            vals = vals / div
            ok = (vals >= lo) & (vals <= hi)
            times, vals = (times[ok], vals[ok])
            r['baseline_' + name] = nearest(times, vals, ix, 6)
            mask = (times > lm - 24) & (times <= lm)
            r['current_' + name] = vals[mask][-1] if mask.any() else np.nan
        current = [(h, v) for h, v in pf if lm - 24 < h <= lm]
        r['current_pf'] = current[-1][1] if current else np.nan
        records.append(r)

    if not records:
        raise ValueError('No eligible index in these batches')
    df = pd.DataFrame(records)

    flow['landmark_retained_proxy'] = int(df.landmark_eligible.sum())

    flow['landmark_baseline_platelets'] = int((df.landmark_eligible.eq(1) & df.baseline_platelet.notna()).sum())

    flow['known_icu_status_and_platelets'] = int((df.landmark_eligible.eq(1) & df.baseline_platelet.notna() & df.icu_mortality.notna()).sum())
    return df, dict(flow)


def vitals(admissions, cohort, observation_batches):
    """Returns an in-memory frame. Historical floor-based hour grouping."""
    d = cohort.copy()
    g = admissions.copy()
    d = d[d.landmark_eligible.eq(1) & d.baseline_platelet.notna()]

    # The archived CSV round trip inferred a numeric key. Restore it in memory.
    d = d.copy()
    d["stay_id"] = pd.to_numeric(d["stay_id"], errors="raise")
    lm = d.set_index('stay_id').landmark_time

    adm = pd.to_datetime(g.set_index('patientid').admissiontime)

    selected = pa.array(d.stay_id.astype(int).tolist(), type=pa.int32())

    ids = {200: ('heart_rate', 20, 300), 110: ('map', 20, 200), 610: ('map', 20, 200), 4000: ('spo2', 20, 100), 8280: ('spo2', 20, 100), 300: ('respiratory_rate', 1, 100)}

    frames = []

    for b in observation_batches:
        t = pa.Table.from_batches([b])
        t = t.filter(pc.and_(pc.is_in(t['patientid'], value_set=selected), pc.is_in(t['variableid'], value_set=pa.array(list(ids), type=pa.int32()))))
        x = t.to_pandas()
        if not len(x):
            continue
        x = x[(x.status.fillna(0).astype(int) & 35).eq(0)]
        x['rel'] = (x.datetime - x.patientid.map(adm)).dt.total_seconds() / 3600 - x.patientid.map(lm)
        x = x[(x.rel > -6) & (x.rel <= 0)]
        if not len(x):
            continue
        x['variable'] = x.variableid.map(lambda v: ids[v][0])
        x = x[x.apply(lambda r: ids[r.variableid][1] <= r.value <= ids[r.variableid][2], axis=1)]
        x['hr'] = np.floor(x.rel)
        frames.append(x[['patientid', 'variable', 'hr', 'value']])

    if not frames:
        raise ValueError('No eligible vital measurements')
    z = pd.concat(frames)

    h = z.groupby(['patientid', 'variable', 'hr']).value.median().reset_index()

    out = h.groupby(['patientid', 'variable']).value.median().unstack()

    out.index.name = 'stay_id'
    return out
