// Browser storage keys were renamed to the eif prefix. Carry values saved by earlier releases over once,
// before any module reads storage. An existing eif value always wins; the old entry is then removed.
const LEGACY = /^(\["?)?depo([.:])/;

export function migrateStorageKeys(storage) {
  if (!storage) return 0;
  let moved = 0;
  for (const key of Object.keys(storage)) {
    const match = LEGACY.exec(key);
    if (!match) continue;
    const renamed = key.replace(LEGACY, `${match[1] || ''}eif${match[2]}`);
    try {
      if (storage.getItem(renamed) === null) storage.setItem(renamed, storage.getItem(key));
      storage.removeItem(key);
      moved += 1;
    } catch { /* restricted or full storage: keep the old entry */ }
  }
  return moved;
}

try {
  migrateStorageKeys(window.localStorage);
  migrateStorageKeys(window.sessionStorage);
} catch { /* storage unavailable (privacy mode): nothing to migrate */ }
