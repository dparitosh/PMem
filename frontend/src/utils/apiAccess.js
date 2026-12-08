// Missing or rejected credentials are fixed in Admin → API access, not by retrying the action.
export const accessProblem = text => /api key|credential|scope|unauthori[sz]ed|sign-?in/i.test(text || '');

// Opens the Admin page on its API access tab. Mirrors the other Admin links in the app.
export function openApiAccess() {
  try { sessionStorage.setItem('eif:admin-tab', 'access'); } catch { /* storage may be blocked */ }
  window.dispatchEvent(new CustomEvent('eif:admin-section', { detail: 'access' }));
}
