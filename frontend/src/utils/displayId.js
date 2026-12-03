// Readable identifiers for tables: never show a bare UUID or graph element id as a business ID.
const TECHNICAL = /^(?:\d+:)?[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}(?::\d+)?$/i;

export const isTechnicalId = (value) => TECHNICAL.test(String(value || '').trim());

// Business identifier or null. URIs reduce to their last path segment unless that is technical.
export function businessId(value) {
  const text = String(value || '').trim();
  if (!text || isTechnicalId(text)) return null;
  if (/^(https?|urn):/i.test(text)) {
    const last = decodeURIComponent(text.split(/[/#:]/).filter(Boolean).pop() || '');
    return last && !isTechnicalId(last) ? last : null;
  }
  return text;
}

// Short reference for technical ids that must stay visible (for example run ids).
export const shortId = (value) => String(value || '').replace(/^\d+:/, '').slice(0, 8);
