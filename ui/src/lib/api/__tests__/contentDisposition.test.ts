import { describe, expect, it } from 'vitest';
import { filenameFromContentDisposition } from '../_base';

describe('filenameFromContentDisposition', () => {
  it('prefers the UTF-8 filename*', () => {
    expect(filenameFromContentDisposition(`attachment; filename="__.pdf"; filename*=UTF-8''%E6%8A%A5%E5%91%8A.pdf`)).toBe('报告.pdf');
  });
  it('reads a quoted or bare filename', () => {
    expect(filenameFromContentDisposition('attachment; filename="bill 1.pdf"')).toBe('bill 1.pdf');
    expect(filenameFromContentDisposition('attachment; filename=bill.pdf')).toBe('bill.pdf');
  });
  it('drops any directory part', () => {
    expect(filenameFromContentDisposition('attachment; filename="../../etc/passwd"')).toBe('passwd');
    expect(filenameFromContentDisposition(`attachment; filename*=UTF-8''..%2F..%2Fx.pdf`)).toBe('x.pdf');
  });
  it('returns undefined when there is no name', () => {
    expect(filenameFromContentDisposition(null)).toBeUndefined();
    expect(filenameFromContentDisposition('attachment')).toBeUndefined();
  });
});
