import { describe, expect, it, vi } from 'vitest';
import { isStaleBuildError, reloadForNewBuild } from './staleBuildReload';

const store = () => { const m = new Map(); return { getItem: k => m.get(k) ?? null, setItem: (k, v) => m.set(k, v) }; };

describe('stale build reload', () => {
  it('recognises a missing page chunk', () => {
    expect(isStaleBuildError(new TypeError('Failed to fetch dynamically imported module: http://x/assets/A.js'))).toBe(true);
    expect(isStaleBuildError(new Error('boom'))).toBe(false);
  });
  it('reloads once per minute, never in a loop', () => {
    const s = store(), reload = vi.fn();
    expect(reloadForNewBuild(s, reload, 1000)).toBe(true);
    expect(reloadForNewBuild(s, reload, 20000)).toBe(false);
    expect(reloadForNewBuild(s, reload, 70000)).toBe(true);
    expect(reload).toHaveBeenCalledTimes(2);
  });
});
