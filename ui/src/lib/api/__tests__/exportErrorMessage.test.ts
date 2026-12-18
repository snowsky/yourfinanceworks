import { describe, expect, it } from 'vitest';
import { exportErrorMessage } from '../_base';

describe('exportErrorMessage', () => {
  it('uses a string detail', () => {
    expect(exportErrorMessage('{"detail":"Your access is limited"}', 403)).toBe('Your access is limited');
  });
  it('joins validation errors', () => {
    expect(exportErrorMessage('{"detail":[{"msg":"bad date"},{"msg":"bad range"}]}', 422)).toBe('bad date; bad range');
  });
  it('never shows raw HTML or JSON', () => {
    expect(exportErrorMessage('<html>502 Bad Gateway</html>', 502)).toBe('Failed to export CSV (HTTP 502)');
    expect(exportErrorMessage('{"other":1}', 500)).toBe('Failed to export CSV (HTTP 500)');
  });
});
