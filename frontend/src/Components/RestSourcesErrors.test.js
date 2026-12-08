import { describe, expect, it } from 'vitest';
import { distinctErrors } from './RestSourcesPanel';
import { accessProblem } from '../utils/apiAccess';

describe('REST source load errors', () => {
  it('shows one message when two loads fail with the same problem', () => {
    const text = distinctErrors([
      'Required API key is missing Request ID: aaa-1',
      'Required API key is missing Request ID: bbb-2',
    ]);
    expect(text).toBe('Required API key is missing Request ID: aaa-1');
  });

  it('keeps distinct messages and their own request IDs', () => {
    const text = distinctErrors([
      'Source catalog unavailable Request ID: r1',
      'Job catalog unavailable Request ID: r2',
    ]);
    expect(text).toBe('Source catalog unavailable Request ID: r1; Job catalog unavailable Request ID: r2');
  });

  it('marks missing or rejected credentials as access problems', () => {
    expect(accessProblem('Required API key is missing Request ID: x')).toBe(true);
    expect(accessProblem('Authentication expired or is missing. Reconnect in Admin → Service credentials.')).toBe(true);
    expect(accessProblem('The service failed while processing this request.')).toBe(false);
    expect(accessProblem('')).toBe(false);
  });
});
