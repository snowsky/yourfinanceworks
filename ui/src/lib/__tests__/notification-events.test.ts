import { describe, it, expect } from 'vitest';
import { isEmittedNotificationEvent, visibleNotificationGroups } from '../notification-events';

describe('visibleNotificationGroups', () => {
  const groups = [
    { value: 'users', ops: [{ key: 'user_created' }, { key: 'user_login' }] },
    { value: 'invoices', ops: [{ key: 'invoice_created' }, { key: 'invoice_updated' }, { key: 'invoice_overdue' }] },
    { value: 'security', ops: [{ key: 'anomaly_alert' }] },
  ];

  it('drops switches for events nothing sends', () => {
    const result = visibleNotificationGroups(groups);
    expect(result.find((g) => g.value === 'invoices')?.ops.map((o) => o.key)).toEqual(['invoice_created', 'invoice_overdue']);
  });

  it('drops a group when none of its events are sent', () => {
    expect(visibleNotificationGroups(groups).map((g) => g.value)).toEqual(['invoices', 'security']);
  });

  it('keeps the other fields on a group and does not change the input', () => {
    const result = visibleNotificationGroups(groups);
    expect(result[0].value).toBe('invoices');
    expect(groups[0].ops).toHaveLength(2);
  });

  it('knows the approval and reminder events', () => {
    for (const key of ['expense_fully_approved', 'invoice_rejected', 'reminder_overdue', 'anomaly_alert']) {
      expect(isEmittedNotificationEvent(key)).toBe(true);
    }
    for (const key of ['user_login', 'inventory_created', 'statement_sent', 'daily_summary']) {
      expect(isEmittedNotificationEvent(key)).toBe(false);
    }
  });
});
