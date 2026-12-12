"""Read one reporting mart as KPIs, daily history, breakdowns and snapshot-to-snapshot change.

Every number is read or counted in PostgreSQL from retained mart rows. Nothing is written.
Daily history applies each KPI's own approved definition to the records of one day.
"""
import re
from decimal import Decimal

DAY = r'^\d{4}-\d{2}-\d{2}([T ].*)?$'
MAX_DAYS, MAX_GROUPS, MAX_SNAPSHOTS, MAX_NAMED = 366, 12, 50, 50
AGGREGATES = {'sum': 'sum', 'average': 'avg', 'minimum': 'min', 'maximum': 'max'}
RECORDS = ('FROM eif_analytics_profile_dim d JOIN eif_analytics_ods_value v ON v.mart_id=d.mart_id '
           "AND v.entity_iri=d.entity_iri AND v.value_kind='literal' WHERE d.mart_id=%s")


def label(iri):
    """Last part of a property address in plain words."""
    name = re.split(r'[#/:]', str(iri).rstrip('/#'))[-1]
    return re.sub(r'(?<=[a-z0-9])(?=[A-Z])|_+', ' ', name).strip().lower().capitalize()


def number(value):
    if value is None:
        return None
    value = Decimal(value)
    return int(value) if value == value.to_integral_value() else round(float(value), 4)


def _fields(cursor, mart_id):
    """Find each record type's day field and its small sets of repeated values."""
    cursor.execute('SELECT d.role,v.property_iri,count(*),count(DISTINCT v.value),count(*) FILTER (WHERE v.value ~ %s),'
                   'count(v.numeric_value),count(DISTINCT v.entity_iri) ' + RECORDS +
                   ' GROUP BY d.role,v.property_iri ORDER BY d.role,v.property_iri', (DAY, mart_id))
    days, groups = {}, []
    for role, iri, total, distinct, dated, numeric, records in cursor.fetchall():
        if dated == total == records:
            days.setdefault(role, iri)
        elif not numeric and 2 <= distinct <= MAX_GROUPS and distinct < total and not iri.endswith(('#label', '/identifier', '/source')):
            groups.append((role, iri))
    return days, groups


def _history(cursor, mart_id, kpi, roles, days):
    """One KPI per day, or None when its records carry no day."""
    role = kpi.get('role') or roles.get(kpi.get('measure'))
    if role not in days:
        return None
    sql = ("FROM eif_analytics_profile_dim d JOIN eif_analytics_ods_value t ON t.mart_id=d.mart_id AND t.entity_iri=d.entity_iri "
           "AND t.property_iri=%s AND t.value_kind='literal' ")
    values = [days[role]]
    if kpi['op'] == 'count':
        select = 'count(DISTINCT d.entity_iri)'
        if 'where' in kpi:
            # Count every day with records, so a day without a match is a recorded zero.
            select = 'count(DISTINCT d.entity_iri) FILTER (WHERE w.value IS NOT NULL)'
            sql += ('LEFT JOIN eif_analytics_ods_value w ON w.mart_id=d.mart_id AND w.entity_iri=d.entity_iri '
                    'AND w.property_iri=%s AND w.value=%s ')
            values += [kpi['where']['property_iri'], str(kpi['where']['equals'])]
    elif kpi['op'] in AGGREGATES:
        select = AGGREGATES[kpi['op']] + '(m.value)'
        sql += 'JOIN eif_analytics_profile_measure m ON m.mart_id=d.mart_id AND m.role=d.role AND m.entity_iri=d.entity_iri AND m.measure=%s '
        values.append(kpi['measure'])
    else:
        return None
    cursor.execute(f'SELECT left(t.value,10) AS day,{select} {sql}WHERE d.mart_id=%s AND d.role=%s '
                   f'GROUP BY 1 ORDER BY 1 DESC LIMIT {MAX_DAYS + 1}', (*values, mart_id, role))
    rows = cursor.fetchall()
    return {'by': label(days[role]), 'points': [{'day': day, 'value': number(value)} for day, value in reversed(rows[:MAX_DAYS])],
            'limited': len(rows) > MAX_DAYS}


def _breakdowns(cursor, mart_id, groups, sizes, relations):
    found = []
    for role, iri in groups:
        cursor.execute("SELECT v.value,count(DISTINCT d.entity_iri),(array_agg(DISTINCT d.name))[1:%s] " + RECORDS +
                       ' AND d.role=%s AND v.property_iri=%s GROUP BY v.value ORDER BY 2 DESC,1', (MAX_NAMED, mart_id, role, iri))
        values = [{'name': value, 'count': count, **({'records': names} if sizes.get(role, 0) <= MAX_NAMED else {})}
                  for value, count, names in cursor.fetchall()]
        # Two fields that split the records the same way are one chart.
        if not any(item['role'] == role and [g['count'] for g in item['groups']] == [g['count'] for g in values] for item in found):
            found.append({'role': role, 'name': label(iri), 'limited': False, 'groups': values})
    for relation in relations:
        cursor.execute('SELECT t.name,count(DISTINCT l.source_iri) FROM eif_analytics_profile_link l JOIN eif_analytics_profile_dim t '
                       'ON t.mart_id=l.mart_id AND t.role=l.target_role AND t.entity_iri=l.target_iri '
                       'WHERE l.mart_id=%s AND l.relation=%s AND l.source_role=%s AND l.target_role=%s '
                       f'GROUP BY t.entity_iri,t.name ORDER BY 2 DESC,1 LIMIT {MAX_GROUPS + 1}',
                       (mart_id, relation['property_iri'], relation['from_role'], relation['to_role']))
        rows = cursor.fetchall()
        # Targets used once each describe a record's parts, not a comparison between groups.
        if rows and rows[0][1] > 1:
            found.append({'role': relation['from_role'], 'name': relation['name'], 'limited': len(rows) > MAX_GROUPS, 'linked': True,
                          'groups': [{'name': name, 'count': count} for name, count in rows[:MAX_GROUPS]]})
    return found


def build_report(cursor, mart_id, find=()):
    cursor.execute("SELECT m.created_at,m.receipt,a.name,a.version,a.status,a.definition->'profile' FROM eif_analytics_marts m "
                   'JOIN eif_analytics_models a ON a.model_id=m.model_id WHERE m.mart_id=%s', (mart_id,))
    row = cursor.fetchone()
    if not row:
        return None
    created, receipt, name, version, status, profile = row
    if not profile:
        raise ValueError('This older reporting data has no KPI profile; open its tables instead')
    cursor.execute('SELECT role,count(*) FROM eif_analytics_profile_dim WHERE mart_id=%s GROUP BY role', (mart_id,))
    sizes = dict(cursor.fetchall())
    days, groups = _fields(cursor, mart_id)
    labels = {item['role']: item.get('label') or label(item['role']) for item in profile['dimensions']}
    measured = {item['name']: item['role'] for item in profile.get('measures', [])}
    defined = {item['name']: item for item in profile.get('kpis', [])}
    cursor.execute('SELECT measure,value,unit,population,formula FROM eif_analytics_fact_kpi WHERE mart_id=%s', (mart_id,))
    recorded = {item[0]: item[1:] for item in cursor.fetchall()}
    cursor.execute('SELECT f.measure,s.mart_id,s.created_at,f.value FROM (SELECT m.mart_id,m.created_at FROM eif_analytics_marts m '
                   "JOIN eif_analytics_models a ON a.model_id=m.model_id WHERE a.name=%s AND a.status='approved' AND m.created_at<=%s "
                   'ORDER BY m.created_at DESC LIMIT %s) s JOIN eif_analytics_fact_kpi f ON f.mart_id=s.mart_id ORDER BY s.created_at',
                   (name, created, MAX_SNAPSHOTS))
    snapshots = {}
    for measure, _, at, value in cursor.fetchall():
        snapshots.setdefault(measure, []).append({'at': at.isoformat(), 'value': number(value)})
    kpis = []
    for measure in [item for item in defined if item in recorded] + sorted(set(recorded) - set(defined)):
        value, unit, population, formula = recorded[measure]
        kpi = defined.get(measure)
        kpis.append({'name': measure, 'value': number(value), 'unit': unit, 'population': population, 'formula': formula,
                     'record': labels.get((kpi or {}).get('role') or measured.get((kpi or {}).get('measure')), ''),
                     'history': _history(cursor, mart_id, kpi, measured, days) if kpi else None,
                     'snapshots': snapshots.get(measure, [])})
        condition = (kpi or {}).get('where')
        if condition and sizes.get(kpi['role'], 0) <= MAX_NAMED:
            cursor.execute('SELECT DISTINCT d.name ' + RECORDS + ' AND d.role=%s AND v.property_iri=%s AND v.value=%s ORDER BY 1',
                           (mart_id, kpi['role'], condition['property_iri'], str(condition['equals'])))
            kpis[-1]['records'] = [item[0] for item in cursor.fetchall()]
        elif kpi and kpi['op'] == 'count' and not condition and sizes.get(kpi['role'], 0) <= MAX_GROUPS:
            cursor.execute('SELECT name FROM eif_analytics_profile_dim WHERE mart_id=%s AND role=%s ORDER BY name', (mart_id, kpi['role']))
            kpis[-1]['records'] = [item[0] for item in cursor.fetchall()]
    missing = [item for item in defined if item not in recorded]
    breakdowns = _breakdowns(cursor, mart_id, groups, sizes, profile.get('relations', []))
    for item in breakdowns:
        item['record'] = labels.get(item.pop('role'), '')
    matches = {}
    for term in find:
        cursor.execute('SELECT EXISTS(SELECT 1 FROM eif_analytics_profile_dim WHERE mart_id=%s AND strpos(lower(name),lower(%s))>0) OR '
                       # A record's own number, never a mention of it in another record's text.
                       "EXISTS(SELECT 1 FROM eif_analytics_ods_value WHERE mart_id=%s AND ltrim(lower(value),'0')=ltrim(lower(%s),'0'))",
                       (mart_id, term, mart_id, term))
        matches[term] = cursor.fetchone()[0]
    return {'mart_id': mart_id, 'model_name': name, 'model_version': version, 'model_status': status, 'created_at': created.isoformat(),
            'scope': receipt.get('scope', ''), 'kpis': kpis, 'not_assessed': missing, 'breakdowns': breakdowns, 'matches': matches,
            'note': 'A snapshot of retained records; it changes only when reporting data is prepared again.'}
