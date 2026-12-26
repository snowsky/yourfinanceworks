import { todayDateString } from '@/lib/utils';

/**
 * Approval report → CSV, built in the browser from the data already shown on
 * the page (the server only returns JSON for this report).
 */

type Row = Array<string | number | null | undefined>;

export interface ApprovalReportCsvInput {
  dateFrom?: Date;
  dateTo?: Date;
  metrics: {
    total_approvals: number;
    pending_approvals: number;
    approved_count: number;
    rejected_count: number;
    average_approval_time: number;
    median_approval_time: number;
    approval_rate: number;
    rejection_rate: number;
    approver_performance?: Array<{
      approver_name: string;
      total_assigned: number;
      approved: number;
      rejected: number;
      pending: number;
      approval_rate: number;
      average_time_hours: number;
    }>;
    category_breakdown?: Record<string, {
      total: number;
      approved: number;
      rejected: number;
      pending: number;
      approval_rate: number;
      average_time_hours: number;
    }>;
    monthly_trends?: Record<string, {
      total_submitted: number;
      approved: number;
      rejected: number;
      pending: number;
      approval_rate: number;
      average_time_hours: number;
    }>;
  };
}

/** Quote a CSV cell; text that a spreadsheet would run as a formula is prefixed with '. */
export function csvCell(value: string | number | null | undefined): string {
  if (value === null || value === undefined) return '';
  let text = typeof value === 'number' ? String(Math.round(value * 100) / 100) : String(value);
  if (typeof value === 'string' && /^[=+\-@\t\r]/.test(text)) text = `'${text}`;
  return /[",\n\r]/.test(text) ? `"${text.replace(/"/g, '""')}"` : text;
}

const isoDay = (d?: Date) => (d ? todayDateString(d) : '');

export function buildApprovalReportCsv({ dateFrom, dateTo, metrics }: ApprovalReportCsvInput): string {
  const rows: Row[] = [
    ['Approval report'],
    ['From', isoDay(dateFrom), 'To', isoDay(dateTo)],
    [],
    ['Summary'],
    ['Total approvals', metrics.total_approvals],
    ['Pending', metrics.pending_approvals],
    ['Approved', metrics.approved_count],
    ['Rejected', metrics.rejected_count],
    ['Approval rate (%)', metrics.approval_rate],
    ['Rejection rate (%)', metrics.rejection_rate],
    ['Average approval time (hours)', metrics.average_approval_time],
    ['Median approval time (hours)', metrics.median_approval_time],
    [],
    ['Approvers'],
    ['Approver', 'Assigned', 'Approved', 'Rejected', 'Pending', 'Approval rate (%)', 'Average time (hours)'],
    ...(metrics.approver_performance || []).map((a) => [
      a.approver_name, a.total_assigned, a.approved, a.rejected, a.pending, a.approval_rate, a.average_time_hours,
    ]),
    [],
    ['Categories'],
    ['Category', 'Total', 'Approved', 'Rejected', 'Pending', 'Approval rate (%)', 'Average time (hours)'],
    ...Object.entries(metrics.category_breakdown || {}).map(([name, c]) => [
      name, c.total, c.approved, c.rejected, c.pending, c.approval_rate, c.average_time_hours,
    ]),
    [],
    ['Months'],
    ['Month', 'Submitted', 'Approved', 'Rejected', 'Pending', 'Approval rate (%)', 'Average time (hours)'],
    ...Object.entries(metrics.monthly_trends || {}).map(([month, m]) => [
      month, m.total_submitted, m.approved, m.rejected, m.pending, m.approval_rate, m.average_time_hours,
    ]),
  ];
  return rows.map((row) => row.map(csvCell).join(',')).join('\r\n') + '\r\n';
}
