"""Historical coded endpoint rules. No database interface."""
from collections import Counter
from datetime import datetime, timedelta
from statistics import median

EXT = {227194, 225477, 225468}

TRACH = {225448, 226237}

OFF = {'NonInvasiveVent', 'HFNC', 'SupplementalOxygen', 'None'}

HOUR = timedelta(hours=1)

DAY = timedelta(days=1)

def parse(value):
    return datetime.fromisoformat(value) if value else None

def prepare(row):
    for key in ('lm', 'icu_exit', 'hospital_exit', 'death', 'dod'):
        row[key] = parse(row[key])
    row['vent'] = [(parse(start), parse(end), mode) for start, end, mode in row['vent']]
    row['procedures'] = [(parse(time), item) for time, item in row['procedures']]
    row['airway'] = [(parse(time), device) for time, device in row['airway']]
    row['restart'] = {start for start, _, mode in row['vent'] if mode == 'InvasiveVent'}
    row['restart'].update((time for time, item in row['procedures'] if item in {224385, 225792}))
    return row

def candidates(row):
    last = row['lm'] + 7 * DAY
    grouped = []
    for time, item in row['procedures']:
        if item not in EXT or time > last:
            continue
        if grouped:
            previous, labels = grouped[-1]
            if time <= previous + 6 * HOUR and (not any((previous < t <= time for t in row['restart']))):
                labels.add(item)
                continue
        grouped.append((time, {item}))
    return grouped

def transition_candidates(row, documented):
    """Exploratory proxy based on a positive noninvasive mode after IMV."""
    for start, _, mode in row['vent']:
        if mode not in OFF or not row['lm'] < start <= row['lm'] + 7 * DAY:
            continue
        if any((abs(start - time) <= 6 * HOUR for time, _ in documented)):
            continue
        if any((old_mode == 'InvasiveVent' and old_start < start and (old_end is not None) and (start - 2 * HOUR <= old_end <= start) for old_start, old_end, old_mode in row['vent'])):
            yield (start, set())

def death_by(row, cutoff):
    if row['death'] is not None:
        return 'death' if row['death'] <= cutoff else None
    if row['dod'] is not None:
        if row['dod'] + DAY <= cutoff:
            return 'death'
        if row['dod'] <= cutoff:
            return 'death_time_unclear'
    if row['expired'] == 1 and row['hospital_exit'] <= cutoff:
        return 'death_time_unclear'
    return None

def attempt(row, time, hours, require_off, check_airway=False):
    if row['hospital_exit'] <= row['lm']:
        return 'discharge_time_conflict'
    finish = time + hours * HOUR
    death = death_by(row, finish)
    if death == 'death':
        return death
    if any((time < restart <= finish for restart in row['restart'])):
        return 'imv_restart'
    if death:
        return death
    if row['icu_exit'] < finish or row['hospital_exit'] < finish:
        return 'early_exit'
    if time in row['restart'] or any((mode == 'InvasiveVent' and start < time and (end is not None) and (end > time + 2 * HOUR) for start, end, mode in row['vent'])):
        return 'conflicting_imv'
    if check_airway and any((time + 2 * HOUR < t <= finish and device == 'Endotracheal tube' for t, device in row['airway'])):
        return 'conflicting_imv'
    if any((mode == 'Tracheostomy' and start <= finish and (start >= time or (end is not None and end > time)) for start, end, mode in row['vent'])) or any((time <= t <= finish and item in TRACH for t, item in row['procedures'])):
        return 'tracheostomy_unclear'
    if check_airway and any((time <= t <= finish and device != 'Endotracheal tube' for t, device in row['airway'])):
        return 'tracheostomy_unclear'
    if require_off and (not any((mode in OFF and time <= start <= time + 6 * HOUR for start, _, mode in row['vent']))):
        return 'no_positive_off_record'
    return 'success'

UNKNOWN = {'death_time_unclear', 'conflicting_imv', 'tracheostomy_unclear', 'no_positive_off_record', 'discharge_time_conflict'}

def classify(row, attempts):
    if row['hospital_exit'] <= row['lm']:
        return 'uncertain_record'
    statuses = {status for _, status in attempts}
    if 'success' in statuses:
        return 'success'
    if 'early_exit' in statuses:
        return 'early_exit'
    if statuses & UNKNOWN:
        return 'uncertain_record'
    last = row['lm'] + 7 * DAY
    death = death_by(row, last)
    if death == 'death' and (row['death'] is None or row['death'] <= row['icu_exit']):
        return 'death_by_day7'
    if row['icu_exit'] < last or row['hospital_exit'] < last:
        return 'early_exit'
    if death == 'death_time_unclear':
        return 'uncertain_record'
    return 'no_success_documented'

def summarize(rows):
    results = {name: Counter() for name in ['primary', 'procedure_only', 'planned_only', 'transition_proxy', 'airway_check', '24h', '72h']}
    first = Counter()
    hours_to_success = []
    success_day = Counter()
    coverage = Counter()
    for row in rows:
        records = candidates(row)
        coverage['hospital_discharge_not_after_landmark'] += row['hospital_exit'] <= row['lm']
        coverage['patients_with_procedure'] += bool(records)
        coverage['patients_with_unplanned'] += any((labels - {227194} for _, labels in records))
        coverage['patients_with_multiple_attempts'] += len(records) > 1
        coverage['patients_with_trach_at_landmark'] += any((mode == 'Tracheostomy' and start <= row['lm'] < end for start, end, mode in row['vent'] if end is not None))
        proxy = list(transition_candidates(row, records))
        coverage['patients_with_additional_transition_proxy'] += bool(proxy)
        for name, record_set, hours, strict in (('primary', records, 48, True), ('procedure_only', records, 48, False), ('planned_only', [(t, labels) for t, labels in records if labels == {227194}], 48, True), ('transition_proxy', sorted(records + proxy, key=lambda item: item[0]), 48, True), ('airway_check', records, 48, True), ('24h', records, 24, True), ('72h', records, 72, True)):
            attempts = [(time, attempt(row, time, hours, strict, check_airway=name == 'airway_check')) for time, _ in record_set]
            state = classify(row, attempts)
            results[name][state] += 1
            if name == 'primary' and state == 'no_success_documented':
                last = row['lm'] + 7 * DAY
                coverage['no_success_and_imv_at_day7'] += any((mode == 'InvasiveVent' and end is not None and (start <= last < end) for start, end, mode in row['vent']))
            if name == 'primary' and attempts:
                first[attempts[0][1]] += 1
                if state == 'success':
                    time = next((time for time, status in attempts if status == 'success'))
                    hours_to_success.append((time - row['lm']) / HOUR)
                    success_day[next((day for day in range(1, 8) if time <= row['lm'] + day * DAY))] += 1
                    coverage['success_after_unsuccessful_first_record'] += attempts[0][1] != 'success'
    n = len(rows)
    assert all((sum(result.values()) == n for result in results.values()))
    assert results['72h']['success'] <= results['primary']['success'] <= results['24h']['success']
    assert results['planned_only']['success'] <= results['primary']['success'] <= results['procedure_only']['success']
    assert results['primary']['success'] <= results['transition_proxy']['success']
    assert results['airway_check']['success'] <= results['primary']['success']
    assert sum(first.values()) == coverage['patients_with_procedure']
    assert sum(success_day.values()) == results['primary']['success']
    return dict(risk_set=n, coverage=coverage, outcomes=results, first_documented_attempt=first, successful_initiation_day=success_day, median_hours_to_successful_initiation=median(hours_to_success))
