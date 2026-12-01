"""Allowlisted, bounded descriptions for search; no arbitrary node properties."""
import json
import re

BUSINESS_FIELDS = {'name','title','partNumber','part_number','revision','material','mass','weight',
                   'diameter','length','tolerance','value','unit','units','status',
                   'quantity','datum','nominal','upperTolerance','lowerTolerance',
                   'shape','geometry','representation','requirementText','identifier','description',
                   'nominalValue','measuredValue','lowerLimit','upperLimit','boreDiameter','nominalDiameter',
                   'geometryType','documentId','documentType','fileName','modelType','operationNumber',
                   'processType','bomType','requirementId','verificationStatus','releaseStatus','result','studyId',
                   'externalId','finding','rootCauseStatus','escapePointStatus','decisionMethod','applicability','lesson','rule','rationale',
                   'recommendation','objective','containment','memoryType','dataOrigin','evidenceOrigin',
                   'engineeringApproved','implementationStatus','effectiveFrom','effectiveTo','assessmentDate',
                   'temperature','temperature_unit','vibration','vibration_unit','speed','speed_unit',
                   'outerDiameter','outerDiameter_unit','width','leadTime','leadTime_unit',
                   'estimatedIncrementalCost','cost_unit','limit','operator','station','measuredAt',
                   'comparisonCalculation','comparisonProperty','minuendProperty','subtrahendProperty','configurationId',
                   'shaftDiameter','shaftDiameter_unit','boreDiameter_unit',
                   'selectedLot','selectedProduct','asOf','storageStatus','toleranceBasis','recordFormat',
                   'source_filename','source_file','filename','source_revision','source_element_name'}

PREDICATES = {
    'http://www.w3.org/2004/02/skos/core#definition':'definition',
    'http://www.w3.org/2000/01/rdf-schema#comment':'comment',
    'http://purl.org/dc/terms/description':'description',
    'http://www.w3.org/2004/02/skos/core#prefLabel':'prefLabel',
    'http://www.w3.org/2004/02/skos/core#altLabel':'altLabel',
}


def search_properties(node):
    output={}
    projected = node.get('business_properties')
    if isinstance(projected, dict):
        node = {**projected, **node}
    for field in BUSINESS_FIELDS:
        if isinstance(node.get(field),(str,int,float,bool)):
            output[field]=str(node[field])[:1000]
    if isinstance(node.get('description'),str):output['description']=node['description'][:1000]
    raw=node.get('rdf_properties')
    if isinstance(raw,str) and len(raw)<=16384:
        try:annotations=json.loads(raw)
        except ValueError:annotations={}
        if isinstance(annotations,dict):
            for predicate,name in PREDICATES.items():
                values=annotations.get(predicate)
                if isinstance(values,list):
                    text=[item['value'][:1000] for item in values[:8] if isinstance(item,dict) and isinstance(item.get('value'),str)]
                    if text:output[name]='; '.join(text)[:1000]
            for predicate, values in annotations.items():
                name=predicate.rsplit('#',1)[-1].rsplit('/',1)[-1]
                if name in BUSINESS_FIELDS and isinstance(values,list):
                    text=[str(item['value'])[:1000] for item in values[:8] if isinstance(item,dict)
                          and isinstance(item.get('value'),(str,int,float,bool))]
                    if text:output[name]='; '.join(text)[:1000]
    for name in ('prefix','updated_at','publication_revision'):
        if isinstance(node.get(name),str):output[name]=node[name][:256]
    return output


def local(value):
    return re.sub(r'[^a-z0-9]', '', re.split(r'[/#]', str(value))[-1].lower())


def kind(record):
    """Only declared types/roles classify a business object; names are not types."""
    props = record.get('properties') or {}
    def declared_values(value):
        return value if isinstance(value, (list, tuple, set)) else [value] if isinstance(value, str) else []
    types = [*declared_values(record.get('labels')), *declared_values(props.get('rdf_types')), *declared_values(props.get('inferred_rdf_types')), *declared_values(record.get('mapped_types')),
             props.get('element_type', ''), props.get('semantic_role', '')]
    names = {local(value).removesuffix('type') for value in types}
    groups = [('resource', {'resource'}),
              ('requirement', {'requirement', 'requirementspecification'}),
              ('process', {'process', 'operation', 'processinstance', 'manufacturingprocess', 'workplan'}),
              ('change', {'change', 'changerequest', 'changenotice', 'engineeringchange'}),
              ('document', {'document', 'engineeringdocument', 'caddocument', 'cadmodel', 'specification', 'documentspecification'}),
              ('dataset', {'dataset', 'simulationdataset'}),
              ('geometry', {'geometry', 'geometrybody', 'shaperepresentation'}),
              ('pmi', {'pmiannotation', 'dimensionalcharacteristic', 'tolerancedcharacteristic', 'datum', 'datumreferenceframe'}),
              ('system', {'systemcomponent', 'system', 'block'}),
              ('test', {'test', 'testcase', 'testresult'}),
              ('measurement', {'measurement', 'qualitymeasurement'}),
              ('assembly', {'assembly', 'productassembly'}),
              ('part', {'part', 'product', 'productrevision', 'productinstance', 'component', 'item', 'itemrevision'}),
              ('carrier', {'generalrelation', 'relationshipcarrier'})]
    return next((group for group, members in groups if names & members), 'unclassified')
