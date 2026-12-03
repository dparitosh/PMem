import { ontologyDisplayName } from './ontologyName';

test('separates prefix words run together with the description', () => {
  expect(ontologyDisplayName({ prefix: 'qms_d4_test_results', ontology_name: 'qms d4 test resultsQMS bearing plant - D4 verification test results' }))
    .toBe('qms d4 test results · QMS bearing plant - D4 verification test results');
  expect(ontologyDisplayName({ prefix: 'coem_npi_module_v2', ontology_name: 'Computer OEM NPI module v2' })).toBe('Computer OEM NPI module v2');
  expect(ontologyDisplayName({ prefix: 'x', label: 'x · already separated' })).toBe('x · already separated');
});
