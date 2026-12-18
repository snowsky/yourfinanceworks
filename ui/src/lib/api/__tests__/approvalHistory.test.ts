import { describe, expect, it } from 'vitest';
import { toHistoryEntry } from '../approvals';

const base = {
  id: 7,
  approver_id: 3,
  approver_name: 'Dana Approver',
  approver_email: 'dana@example.com',
  approval_level: 1,
  submitted_at: '2026-12-01T10:00:00Z',
};

describe('toHistoryEntry', () => {
  it('maps an approved item to the entry the expense page shows', () => {
    const entry = toHistoryEntry({ ...base, status: 'approved', decided_at: '2026-12-02T09:00:00Z', notes: 'ok' }, 42);
    expect(entry).toMatchObject({
      expense_id: 42,
      action: 'approved',
      status: 'approved',
      timestamp: '2026-12-02T09:00:00Z',
      approved_by_username: 'Dana Approver',
      notes: 'ok',
      approver: { id: 3, name: 'Dana Approver', email: 'dana@example.com' },
    });
    expect(entry.rejected_by_username).toBeUndefined();
  });

  it('credits a delegate who decided instead of the assigned approver', () => {
    const entry = toHistoryEntry(
      { ...base, status: 'approved', decided_at: '2026-12-02T09:00:00Z', decided_by_user_id: 9, decided_by_name: 'Del Egate' },
      42,
    );
    expect(entry).toMatchObject({ approved_by_user_id: 9, approved_by_username: 'Del Egate', approver: { name: 'Dana Approver' } });
  });

  it('maps rejected and pending items', () => {
    const rejected = toHistoryEntry({ ...base, status: 'rejected', decided_at: '2026-12-02T09:00:00Z', rejection_reason: 'no receipt' }, 42);
    expect(rejected).toMatchObject({ action: 'rejected', rejected_by_username: 'Dana Approver', rejection_reason: 'no receipt' });

    const pending = toHistoryEntry({ ...base, status: 'pending', decided_at: null }, 42);
    expect(pending).toMatchObject({ action: 'submitted', timestamp: '2026-12-01T10:00:00Z' });
    expect(pending.decided_at).toBeUndefined();
  });
});
