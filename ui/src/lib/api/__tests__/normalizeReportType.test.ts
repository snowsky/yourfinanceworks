import { describe, expect, it } from 'vitest';
import { normalizeReportType } from '../reports';

describe('normalizeReportType', () => {
  it('fills the template-form fields from the /reports/types shape', () => {
    const t = normalizeReportType({
      type: 'client', name: 'Client Reports', description: '',
      filters: [{ name: 'date_from', type: 'datetime' }, { name: 'client_ids' }],
      columns: ['client_name', 'email'],
    });
    expect(t.available_columns).toEqual(['client_name', 'email']);
    expect(t.default_columns).toEqual(['client_name', 'email']);
    expect(t.available_filters).toEqual(['date_from', 'client_ids']);
    expect((t as any).filters).toHaveLength(2); // raw shape kept for other screens
  });

  it('keeps fields the server already provides', () => {
    const t = normalizeReportType({ type: 'x', name: 'X', description: '', available_columns: ['a', 'b'], default_columns: ['a'], available_filters: ['f'] });
    expect(t.default_columns).toEqual(['a']);
    expect(t.available_filters).toEqual(['f']);
  });
});
