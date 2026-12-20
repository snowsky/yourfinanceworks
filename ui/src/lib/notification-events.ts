/**
 * Notification events the backend actually sends today. The settings screen only offers
 * on/off switches for these, so a switch is never shown for something that can't happen.
 *
 * Source: every call into `send_operation_notification` / `send_notification` in `api/`
 * (reminder events are built as `reminder_<due|overdue|upcoming>`). When a new event starts
 * being emitted, add its settings column name here to show its switch.
 */
export const EMITTED_NOTIFICATION_EVENTS: ReadonlySet<string> = new Set([
  'client_created',
  'invoice_created',
  'invoice_overdue',
  'payment_created',
  'expense_created',
  'expense_approved',
  'expense_rejected',
  'expense_level_approved',
  'expense_fully_approved',
  'expense_auto_approved',
  'expense_submitted_for_approval',
  'invoice_submitted_for_approval',
  'invoice_fully_approved',
  'invoice_rejected',
  'reminder_due',
  'reminder_overdue',
  'reminder_upcoming',
  'anomaly_alert',
]);

export const isEmittedNotificationEvent = (key: string): boolean => EMITTED_NOTIFICATION_EVENTS.has(key);

/** Keep only the switches whose event is sent, and drop groups left with none. */
export function visibleNotificationGroups<G extends { ops: { key: string }[] }>(groups: G[]): G[] {
  return groups
    .map((group) => ({ ...group, ops: group.ops.filter((op) => isEmittedNotificationEvent(op.key)) }))
    .filter((group) => group.ops.length > 0);
}
