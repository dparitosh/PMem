"""Typed checks of explicit numeric criteria against agent-retrieved alternatives."""
import re
from decimal import Decimal, InvalidOperation

OPERATORS={'<=':lambda a,b:a<=b,'>=':lambda a,b:a>=b,'<':lambda a,b:a<b,'>':lambda a,b:a>b,'=':lambda a,b:a==b}
FIELDS={'temperature':'temperature','vibration':'vibration','speed':'speed','outerdiameter':'outerDiameter','leadtime':'leadTime'}
LABELS={'temperature':'temperature','vibration':'vibration','speed':'speed','outerDiameter':'outer diameter','leadTime':'lead time'}
UNITS={'degc':'degC','c':'degC','mm/srms':'mm/s RMS','rpm':'rpm','mm':'mm','day':'day','days':'day','µm':'µm','μm':'µm','um':'µm'}

def number(value):
    if isinstance(value,bool):raise ValueError('Boolean is not a measurement')
    try:result=Decimal(str(value))
    except (InvalidOperation,TypeError):raise ValueError('Measurement is not numeric')
    if not result.is_finite():raise ValueError('Measurement is not finite')
    return result

def unit(value):return UNITS.get(re.sub(r'\s+','',str(value)).lower())

LENGTH_IN_MM = {'mm': Decimal(1), 'µm': Decimal('0.001')}
DIAMETER_FIELDS = {'shaftDiameter', 'boreDiameter', 'outerDiameter', 'diameter'}


def requirement_criterion(record):
    facts = record['values']
    operands = (facts.get('minuendProperty'), facts.get('subtrahendProperty'))
    measurement_unit = unit(facts.get('unit'))
    if (facts.get('comparisonCalculation') != 'difference'
            or len(set(operands)) != 2 or not set(operands) <= DIAMETER_FIELDS
            or measurement_unit not in LENGTH_IN_MM or not facts.get('configurationId')):
        raise ValueError('The linked requirement needs a supported calculation, unit and configuration')
    lower, upper = number(facts.get('lowerLimit')), number(facts.get('upperLimit'))
    if lower > upper:
        raise ValueError('The linked requirement has reversed limits')
    return {
        'property': facts.get('name') or facts.get('externalId') or record['record_id'],
        'operator': 'between', 'limit': f'{lower}–{upper}', 'unit': measurement_unit,
        'requirement_id': facts.get('externalId') or record['record_id'],
        'configuration_id': facts['configurationId'],
        'operands': operands,
        'lower': str(lower), 'upper': str(upper),
    }


def check_requirement(criterion, evaluations):
    values, sources = [], []
    check = {**criterion, 'status': 'unknown', 'values': values, 'sources': sources}
    invalid_sources = []
    for evaluation in evaluations:
        facts = evaluation.get('values', {})
        if not any(field in facts for field in criterion['operands']):
            continue
        source = facts.get('externalId') or evaluation['record_id']
        if facts.get('configurationId') != criterion['configuration_id']:
            continue
        try:
            left, right = (
                number(facts.get(field)) * LENGTH_IN_MM[unit(facts.get(field + '_unit'))]
                for field in criterion['operands']
            )
        except (ValueError, KeyError):
            invalid_sources.append(source)
            continue
        difference = (left - right) / LENGTH_IN_MM[criterion['unit']]
        values.append(str(difference))
        sources.append(source)
    if invalid_sources:
        check.update(reason='invalid_measurement', invalid_sources=invalid_sources)
    elif values:
        meets = [number(criterion['lower']) <= number(value) <= number(criterion['upper'])
                 for value in values]
        if all(meets):
            check['status'] = 'met'
        elif not any(meets):
            check['status'] = 'not_met'
        else:
            check['reason'] = 'conflicting_measurements'
    else:
        check['reason'] = 'missing_configuration_measurements'
    return check


def evaluate(question,evidence):
    if evidence.get('truncated') or (evidence.get('view') or {}).get('truncated'):
        raise ValueError('The investigation evidence is incomplete. Narrow the graph scope before comparing options.')
    # Require a complete, explicitly stated supported comparison clause. Unknown
    # fields/units/operators hold the result rather than silently ignoring them.
    case = evidence.get('comparison_case') or {}
    eight_d = str(case.get('decisionMethod', '')).strip().casefold() == '8d' or any(
        case.get(field) for field in ('rootCauseStatus', 'escapePointStatus')
    )
    d4_summary = (
        'Verify the occurrence cause and inspection escape point, and link the proposed correction '
        'to verified evidence before selecting it.'
    )
    criteria=[]
    pattern=r'([A-Za-z][A-Za-z ]{0,50}?)\s*(<=|>=|<|>|=)\s*(-?\d+(?:\.\d+)?)\s*([^,;.<>=]+?)(?=\s+and\s+[A-Za-z ]+\s*[<>=]|[,;.]|$)'
    for match in re.finditer(pattern,question):
        name=re.sub(r'^(?:and |require )+','',match[1].strip(),flags=re.I)
        field=FIELDS.get(name.replace(' ','').lower())
        supplied_unit=unit(re.split(r'\band\b',match[4],maxsplit=1,flags=re.I)[0].strip())
        if not field or not supplied_unit:raise ValueError('Use supported numeric property names and explicit units for each criterion')
        if any(row['property']==field for row in criteria):raise ValueError('Supply one unambiguous limit for each property')
        criteria.append({'property':field,'operator':match[2],'limit':str(number(match[3])),'unit':supplied_unit})
    if len(criteria)!=len(re.findall(r'<=|>=|(?<![<>=])[<>=](?![=])',question)):
        raise ValueError('State explicit numeric comparison criteria with units')
    recorded_requirements = evidence.get('comparison_requirements', [])
    requirements = []
    for record in recorded_requirements:
        facts = record['values']
        if facts.get('comparisonCalculation'):
            requirements.append(requirement_criterion(record))
            continue
        field = facts.get('comparisonProperty')
        operator = facts.get('operator')
        measurement_unit = unit(facts.get('unit'))
        if field not in LABELS or operator not in OPERATORS or not measurement_unit:
            raise ValueError('A linked requirement needs a supported measurement property, operator and unit')
        criteria.append({'property': field, 'operator': operator, 'limit': str(number(facts.get('limit'))),
                         'unit': measurement_unit, 'requirement_id': facts.get('externalId') or record['record_id'],
                         'configuration_id': facts.get('configurationId')})
    if not criteria and not requirements:
        rows = evidence.get('comparison_rows') or []
        if not rows or (evidence.get('view') or {}).get('type') != 'decision-evidence':
            raise ValueError('No measurable decision requirements are linked to this investigation')
        lines = ['Recorded alternatives for engineering review. A preferred option requires linked decision criteria and verification results.']
        for row in rows:
            facts = row['option_values']
            rationale = facts.get('comment') or facts.get('description')
            sources = [test['values'].get('externalId') or test.get('label') or test['record_id'] for test in row['evaluations']]
            line = (row['option'] or row['option_record_id']) + ('. ' + rationale if rationale else '')
            if sources:
                line += ' Evidence: ' + ', '.join(sources)
            lines.append(line)
        for row in evidence.get('comparison_findings', []):
            detail = row['values'].get('comment') or row['values'].get('description')
            lines.append(row['label'] + ('. ' + detail if detail else ''))
        return {
            'disposition': 'd4_evidence_required' if eight_d else 'needs_evidence',
            'business_summary': '\n\n'.join([d4_summary, *lines] if eight_d else lines),
        }
    rows=evidence.get('comparison_rows')
    if not isinstance(rows,list) or not rows:raise ValueError('No recorded alternatives with linked evaluations were returned')
    outcomes=[]
    for row in rows:
        values=row.get('option_values') or {};tests=row.get('evaluations') or []
        checks=[]
        for criterion in criteria:
            field=criterion['property'];readings=[]
            configuration = criterion.get('configuration_id')
            records = [(row['option_record_id'], values)]
            records.extend((test['record_id'], test.get('values') or {}) for test in tests)
            for record_id, facts in records:
                if field not in facts or (configuration and facts.get('configurationId') != configuration):
                    continue
                readings.append((facts[field], facts.get(field+'_unit'), facts.get('externalId') or record_id))
            check={**criterion,'status':'unknown','values':[],'sources':[]}
            try:
                if not readings or any(unit(u)!=criterion['unit'] for _,u,_ in readings):
                    raise ValueError('missing_measurement_or_incompatible_unit')
                distinct={number(v) for v,_,_ in readings}
                if len(distinct)!=1:raise ValueError('conflicting_measurements')
                value=next(iter(distinct));check.update(status='met' if OPERATORS[criterion['operator']](value,number(criterion['limit'])) else 'not_met',values=[str(value)],sources=list(dict.fromkeys(source for _,_,source in readings)))
            except ValueError as exc:
                check.update(reason=str(exc), sources=list(dict.fromkeys(source for _,_,source in readings)))
            checks.append(check)
        checks.extend(check_requirement(criterion, tests) for criterion in requirements)
        try:cost=str(number(values.get('estimatedIncrementalCost')))
        except ValueError:cost=None
        outcomes.append({'name':row.get('option'),'record_id':row['option_record_id'],'external_id':values.get('externalId'),
            'checks':checks,'feasible':all(c['status']=='met' for c in checks),'cost':cost,'cost_unit':values.get('cost_unit'),
            'evaluation_ids':[test.get('values',{}).get('externalId') or test.get('record_id') for test in tests]})
    unresolved = any(not any(c['status']=='not_met' for c in row['checks']) and any(c['status']=='unknown' for c in row['checks']) for row in outcomes)
    if unresolved and not recorded_requirements:
        raise ValueError('A potentially feasible alternative has unresolved criteria')
    eligible=[row for row in outcomes if row['feasible']]
    # Case status fields do not prove who verified D4 or what evidence they reviewed.
    # Until the authorized verification is available in the graph contract, hold permanent correction.
    if eight_d:
        return {
            'disposition': 'd4_evidence_required',
            'business_summary': d4_summary,
            'comparison': {'criteria': criteria + requirements, 'alternatives': outcomes,
                           'preferred_record_ids': [], 'method': 'typed_numeric_constraints', 'advisory_only': True},
        }
    objectives = set(evidence.get('comparison_objectives', []))
    objective = next(iter(objectives)) if len(objectives) == 1 else question if not objectives else ''
    if not re.search(r'lowest.*(?:cost|incremental)|minimi[sz]e.*cost', objective, re.I):
        raise ValueError('No single supported ranking objective is recorded for this investigation')
    if unresolved or not eligible or any(row['cost'] is None or not row['cost_unit'] for row in eligible) or len({row['cost_unit'] for row in eligible})!=1:
        if recorded_requirements:
            return {
                'disposition': 'needs_evidence',
                'business_summary': 'No preferred option established. Review the requirement checks and supporting measurements.',
                'comparison': {'criteria': criteria + requirements, 'alternatives': outcomes,
                               'preferred_record_ids': [], 'method': 'typed_numeric_constraints', 'advisory_only': True},
            }
        raise ValueError('No fully evidenced feasible lowest-cost alternative can be established')
    cheapest=min(number(row['cost']) for row in eligible)
    preferred=[row for row in eligible if number(row['cost'])==cheapest]
    chosen='; '.join(row['name'] for row in preferred)
    summary=f'Recommend {chosen} for engineering review. '
    if len(preferred)>1:summary+='These alternatives tie for the lowest recorded incremental cost. '
    best=preferred[0]
    summary+='All '+str(len(best['checks']))+' stated criteria are met: '+', '.join(LABELS.get(c['property'], c['property'])+' '+' / '.join(c['values'])+' '+c['unit'] for c in best['checks'])+'. '
    summary+='Incremental cost: '+best['cost']+' '+best['cost_unit']+'. Evidence: '+', '.join([best['external_id'] or best['record_id'],*best['evaluation_ids']])+'. '
    for row in outcomes:
        if row in preferred:continue
        failed=[c for c in row['checks'] if c['status']!='met']
        summary+='\n\n'+row['name']+': '+('; '.join(LABELS.get(c['property'], c['property'])+' '+('/'.join(c['values'])+' '+c['unit'] if c['values'] else 'not established')+' against '+c['operator']+' '+c['limit']+' '+c['unit'] for c in failed) if failed else 'meets criteria, with a higher recorded cost')+'. Incremental cost: '+(row['cost']+' '+str(row['cost_unit']) if row['cost'] is not None else 'not established')+'. '
    return {'business_summary':summary.strip(),'comparison':{'criteria':criteria + requirements,'alternatives':outcomes,'preferred_record_ids':[row['record_id'] for row in preferred],'method':'typed_numeric_constraints','advisory_only':True}}
