import { businessId, isTechnicalId, shortId } from './displayId';

test('technical ids are never shown as business ids', () => {
  expect(isTechnicalId('4:c93486aa-5da6-41af-b276-da6767c63944:246')).toBe(true);
  expect(isTechnicalId('0081b143-7d0d-5c24-853c-f8b9b7bb5af8')).toBe(true);
  expect(businessId('4:c93486aa-5da6-41af-b276-da6767c63944:246')).toBeNull();
  expect(businessId('REQ-TEMP-001')).toBe('REQ-TEMP-001');
  expect(businessId('https://example.org/req/REQ-TEMP-001')).toBe('REQ-TEMP-001');
  expect(businessId('https://example.org/v1/0081b143-7d0d-5c24-853c-f8b9b7bb5af8')).toBeNull();
  expect(shortId('4:c93486aa-5da6-41af-b276-da6767c63944:246')).toBe('c93486aa');
});
