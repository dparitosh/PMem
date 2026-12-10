// After a redeploy, a tab opened on the previous build asks for page files that no longer exist.
// Reload once to pick up the current build instead of showing an error; never loop.
const KEY = 'eif:stale-build-reload';
const WINDOW_MS = 60000;

export function isStaleBuildError(error) {
  const text = String(error?.message || error || '');
  return /Failed to fetch dynamically imported module|Importing a module script failed|error loading dynamically imported module/i.test(text);
}

export function reloadForNewBuild(storage = window.sessionStorage, reload = () => window.location.reload(), now = Date.now()) {
  const last = Number(storage.getItem(KEY) || 0);
  if (last && now - last < WINDOW_MS) return false;
  storage.setItem(KEY, String(now));
  reload();
  return true;
}

export function installStaleBuildReload() {
  window.addEventListener('vite:preloadError', event => {
    if (reloadForNewBuild()) event.preventDefault();
  });
}
