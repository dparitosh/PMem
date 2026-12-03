// Readable ontology names for lists. Some registrations stored the prefix words and the
// description run together ("qms d4 test resultsQMS bearing plant ..."); show a separator.
export function ontologyDisplayName(ontology = {}) {
  const raw = String(ontology.label || ontology.ontology_name || ontology.name || ontology.ontology_id || '').trim();
  const prefix = String(ontology.prefix || '').replace(/_/g, ' ').trim();
  if (prefix && raw.toLowerCase().startsWith(prefix.toLowerCase()) && raw.length > prefix.length && !/[\s·:-]/.test(raw[prefix.length])) {
    return `${raw.slice(0, prefix.length)} · ${raw.slice(prefix.length).trim()}`;
  }
  return raw;
}
