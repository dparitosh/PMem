import React, { useEffect, useState } from 'react';
import { apiClient } from '../../services/apiClient';
import { buildUrl } from '../../config';
import { apiErrorMessage } from '../../utils/apiErrorMessage';
import './OntologyStack.css';

const STATUS = { approved: 'Approved', in_review: 'In review', draft: 'Draft', embedded: 'Embedded' };

/** The four-layer ontology stack, top layer first: each ontology in its layer with one current version.
 *  Layer rules come from the ontology service (resources/ontology-stack.json). */
export default function OntologyStack({ onOpen }) {
  const [stack, setStack] = useState(null);
  const [error, setError] = useState('');
  useEffect(() => {
    const controller = new AbortController();
    apiClient.get(buildUrl('/api/v1/ontologies/stack'), { signal: controller.signal })
      .then(response => Array.isArray(response?.data?.layers) ? setStack(response.data) : setError('The ontology stack could not be read. Refresh the ontology service and try again.'))
      .catch(failure => { if (!controller.signal.aborted) setError(apiErrorMessage(failure)); });
    return () => controller.abort();
  }, []);
  if (error) return <p role="alert">{error}</p>;
  if (!stack) return <p role="status">Loading the ontology stack…</p>;
  return (
    <section className="ontology-stack" aria-label="Ontology stack">
      <p className="ontology-stack__intro">Each layer builds on the one below it. {stack.registered_total} registered ontology versions form {stack.families} ontologies; older versions are kept as history.</p>
      {[...stack.layers].reverse().map(layer => (
        <section key={layer.id} className={`ontology-stack__layer ontology-stack__layer--${layer.id}`} aria-label={`Layer ${layer.number}: ${layer.title}`}>
          <header>
            <span className="ontology-stack__number">{layer.number}</span>
            <div><h3>{layer.title}</h3><p>{layer.purpose}</p></div>
          </header>
          <ul className="ontology-stack__items">
            {layer.ontologies.map(o => (
              <li key={o.family || o.name} className="ontology-stack__item">
                <strong>{o.family || o.name}</strong>
                <span className={`ontology-stack__status ontology-stack__status--${o.status}`}>{STATUS[o.status] || o.status}</span>
                <small>
                  {o.standard && <>{o.standard} · </>}
                  {o.version && <>version {o.version} · </>}
                  {o.classes != null && <>{o.classes} classes · </>}
                  {o.history?.length ? `${o.history.length} earlier version${o.history.length === 1 ? '' : 's'}` : o.builds_on ? `builds on ${o.builds_on}` : layer.source === 'embedded' ? 'shipped with EIF' : 'one version'}
                </small>
                {o.ontology_id && onOpen && <button type="button" onClick={() => onOpen(o.ontology_id)}>Open</button>}
              </li>
            ))}
            {layer.not_registered?.map(s => (
              <li key={s.name} className="ontology-stack__item ontology-stack__item--missing">
                <strong>{s.name}</strong><span className="ontology-stack__status">Not registered yet</span>
                <small>{s.standard} · {s.describes}</small>
              </li>
            ))}
          </ul>
        </section>
      ))}
      {stack.not_placed?.length > 0 && (
        <section className="ontology-stack__layer" aria-label="Not placed in the stack">
          <header><div><h3>Not placed in the stack</h3><p>No layer rule matches these ontologies yet.</p></div></header>
          <ul className="ontology-stack__items">{stack.not_placed.map(o => <li key={o.ontology_id} className="ontology-stack__item"><strong>{o.name}</strong><small>{o.prefix}</small></li>)}</ul>
        </section>
      )}
    </section>
  );
}
