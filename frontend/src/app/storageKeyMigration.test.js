import { describe, expect, it } from 'vitest';
import { migrateStorageKeys } from './storageKeyMigration';

function memoryStorage(initial) {
  const values = new Map(Object.entries(initial));
  const storage = {
    getItem: key => (values.has(key) ? values.get(key) : null),
    setItem: (key, value) => values.set(key, String(value)),
    removeItem: key => values.delete(key),
  };
  return new Proxy(storage, { ownKeys: () => [...values.keys()], getOwnPropertyDescriptor: () => ({ enumerable: true, configurable: true }) });
}

describe('storage key migration', () => {
  it('moves earlier-release keys to the eif prefix without overwriting newer values', () => {
    const storage = memoryStorage({
      'depo.import.jobs.v2': '[1]', 'depo:rest-source-submission:v1': '{"a":1}', '["depo:graph","x"]': 'g',
      'depo.sessionId.v1': 'old', 'eif.sessionId.v1': 'new', 'other.key': 'keep',
    });
    expect(migrateStorageKeys(storage)).toBe(4);
    expect(storage.getItem('eif.import.jobs.v2')).toBe('[1]');
    expect(storage.getItem('eif:rest-source-submission:v1')).toBe('{"a":1}');
    expect(storage.getItem('["eif:graph","x"]')).toBe('g');
    expect(storage.getItem('eif.sessionId.v1')).toBe('new');
    expect(storage.getItem('depo.import.jobs.v2')).toBeNull();
    expect(storage.getItem('other.key')).toBe('keep');
    expect(migrateStorageKeys(storage)).toBe(0);
  });
});
