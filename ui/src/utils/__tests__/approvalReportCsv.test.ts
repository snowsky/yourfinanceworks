import { describe, expect, it } from 'vitest';
import { buildApprovalReportCsv, csvCell } from '../approvalReportCsv';

describe('csvCell', () => {
  it('quotes separators and neutralises formulas', () => {
    expect(csvCell('a,b')).toBe('"a,b"');
    expect(csvCell('say "hi"')).toBe('"say ""hi"""');
    expect(csvCell('=HYPERLINK("x")')).toBe(`"'=HYPERLINK(""x"")"`);
    expect(csvCell('-1+1')).toBe("'-1+1");
    expect(csvCell(-12.346)).toBe('-12.35');
    expect(csvCell(null)).toBe('');
  });
});

describe('buildApprovalReportCsv', () => {
  it('writes summary, approver, category and month sections', () => {
    const csv = buildApprovalReportCsv({
      dateFrom: new Date('2026-11-01T00:00:00Z'),
      dateTo: new Date('2026-11-30T00:00:00Z'),
      metrics: {
        total_approvals: 3, pending_approvals: 1, approved_count: 1, rejected_count: 1,
        average_approval_time: 5.5, median_approval_time: 4, approval_rate: 50, rejection_rate: 50,
        approver_performance: [{ approver_name: 'Dana, Ops', total_assigned: 3, approved: 1, rejected: 1, pending: 1, approval_rate: 50, average_time_hours: 5.5 }],
        category_breakdown: { Travel: { total: 2, approved: 1, rejected: 1, pending: 0, approval_rate: 50, average_time_hours: 3 } },
        monthly_trends: { '2026-11': { total_submitted: 3, approved: 1, rejected: 1, pending: 1, approval_rate: 50, average_time_hours: 5.5 } },
      },
    });
    const lines = csv.split('\r\n');
    expect(lines[1]).toBe('From,2026-11-01,To,2026-11-30');
    expect(lines).toContain('Total approvals,3');
    expect(lines).toContain('"Dana, Ops",3,1,1,1,50,5.5');
    expect(lines).toContain('Travel,2,1,1,0,50,3');
    expect(lines).toContain('2026-11,3,1,1,1,50,5.5');
  });
});
