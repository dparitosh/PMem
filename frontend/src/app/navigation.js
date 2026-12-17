import { ixIconName } from '../ui/ixIconRegistry';

export const navigationItems = [
  { id: 'home', label: 'Home', icon: ixIconName.home },
  { id: 'import', label: 'Import', icon: ixIconName.cloudUpload },
  { id: 'changes', label: 'Changes', icon: ixIconName.refresh },
  { id: 'change-control', label: 'Change Control', icon: ixIconName.refreshSettings },
  { id: 'quality-management', label: 'Quality Management', icon: ixIconName.check },
  { id: 'data-flow', label: 'Data Flow', icon: ixIconName.gauge },
  { id: 'ontology', label: 'Ontology & Vocabularies', icon: ixIconName.assetNetwork },
  { id: 'catalog', label: 'Data Catalog', icon: ixIconName.database },
  { id: 'data-products', label: 'Data Products', icon: ixIconName.networkDevice },
  { id: 'registry', label: 'Data Dictionary', icon: ixIconName.tagEye },
  { id: 'graph', label: 'Graph Explorer', icon: ixIconName.graph },
  { id: 'code-audit', label: 'Code Dependencies', icon: ixIconName.code },
  { id: 'modeling', label: 'Modeling', icon: ixIconName.chartDiagram },
  { id: 'requirements', label: 'Requirements (ReqIF)', icon: ixIconName.documentReference },
  { id: 'qif', label: 'QIF', icon: ixIconName.processControl },
  { id: 'golden-config', label: 'Golden Configuration', icon: ixIconName.documentInfo },
  { id: 'whereused', label: 'Where Used', icon: ixIconName.listGraphics },
  { id: 'data-quality', label: 'Data Quality', icon: ixIconName.auditReport },
  { id: 'graph-analytics', hidden: true, label: 'Graph Analytics', icon: ixIconName.search },
  { id: 'recommendations', label: 'Engineering Insights', icon: ixIconName.shieldCheck },
  { id: 'change-impact', label: 'Change Impact', icon: ixIconName.warning },
  { id: 'reports', label: 'Memory insights', icon: ixIconName.documentCode },
  { id: 'admin', label: 'Admin', icon: ixIconName.projectSettings },
];

export const pageAliases = {
  'change-control': 'change-control',
  changes: 'changes',
  'windchill-changes': 'changes',
  'quality-management': 'quality-management',
  'data-quality': 'data-quality',
  catalog: 'catalog',
  'data-catalog': 'catalog',
  'data-products': 'data-products',
  products: 'data-products',
  graph: 'graph',
  'code-audit': 'code-audit',
  code: 'code-audit',
  modeling: 'modeling',
  model: 'modeling',
  workbench: 'modeling',
  home: 'home',
  ingestion: 'import',
  ontology: 'ontology',
  registry: 'registry',
  metadata: 'registry',
  'metadata-registry': 'registry',
  table: 'graph',
  reports: 'reports',
  architecture: 'modeling',
  archimate: 'modeling',
  requirements: 'requirements',
  reqif: 'requirements',
  qif: 'qif',
  'golden-config': 'golden-config',
  'oem-npi': 'golden-config',
  'graph-analytics': 'graph-analytics',
  recommendations: 'recommendations',
  'change-impact': 'change-impact',
  'supplier-risk': 'change-impact',
  quality: 'quality-management',
  admin: 'admin',
  whereused: 'whereused',
  workspace: 'graph',
  import: 'import',
  'data-flow': 'data-flow',
  dataflow: 'data-flow',
  pipeline: 'data-flow',
};

export const navigationGroups = [
  {label:'Decision intelligence', pages:['changes','recommendations','change-impact','whereused','reports']},
  {label:'Ingest', pages:['import','data-flow']},
  {label:'Ontology Junction', pages:['ontology','registry','catalog','data-products','data-quality']},
  {label:'Model Explore', pages:['graph','modeling','requirements','qif','golden-config']},
  {label:'Administer', pages:['change-control','quality-management','admin','code-audit']},
].map(group=>({...group,items:group.pages.map(id=>navigationItems.find(item=>item.id===(pageAliases[id]||id)))}));

export function normalizePage(page) {
  if (typeof page !== 'string') return 'graph';
  const candidate = page.trim().toLowerCase();
  return pageAliases[candidate] || 'graph';
}

export function pageLabel(page) {
  if (page === 'whereused') return 'Where Used';
  const item = navigationItems.find((nav) => nav.id === page);
  return item?.label || 'Graph Explorer';
}
