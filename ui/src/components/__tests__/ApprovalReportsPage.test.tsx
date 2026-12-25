import { screen, fireEvent, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { vi, describe, it, expect, beforeEach } from 'vitest';
import { render } from '../../test/test-utils';
import ApprovalReportsPage from '../../pages/ApprovalReportsPage';
import { apiRequest } from '@/lib/api';

vi.mock('@/lib/api', () => ({ apiRequest: vi.fn() }));

vi.mock('@/components/ui/date-range-picker', () => ({
  DatePickerWithRange: ({ onDateChange }: any) => (
    <div data-testid="date-range-picker">
      <button onClick={() => onDateChange({ from: new Date('2024-01-01'), to: new Date('2024-01-31') })}>
        Select Date Range
      </button>
    </div>
  ),
}));

// Mock recharts - improved to prevent DOM prop warnings
vi.mock('recharts', () => ({
  BarChart: ({ children, data, ...props }: any) => (
    <div data-testid="bar-chart" data-length={data?.length}>
      {children}
    </div>
  ),
  Bar: ({ dataKey, ...props }: any) => <div data-testid="bar" data-key={dataKey} />,
  XAxis: ({ dataKey, ...props }: any) => <div data-testid="x-axis" data-key={dataKey} />,
  YAxis: (props: any) => <div data-testid="y-axis" />,
  CartesianGrid: (props: any) => <div data-testid="cartesian-grid" />,
  Tooltip: (props: any) => <div data-testid="tooltip" />,
  ResponsiveContainer: ({ children, ...props }: any) => (
    <div data-testid="responsive-container">
      {children}
    </div>
  ),
  LineChart: ({ children, data, ...props }: any) => (
    <div data-testid="line-chart" data-length={data?.length}>
      {children}
    </div>
  ),
  Line: ({ dataKey, ...props }: any) => <div data-testid="line" data-key={dataKey} />,
  PieChart: ({ children, data, ...props }: any) => (
    <div data-testid="pie-chart" data-length={data?.length}>
      {children}
    </div>
  ),
  Pie: ({ dataKey, ...props }: any) => <div data-testid="pie" data-key={dataKey} />,
  Cell: (props: any) => <div data-testid="cell" />,
}));

describe('ApprovalReportsPage', () => {
  const mockMetricsData = {
    total_approvals: 100,
    pending_approvals: 10,
    approved_count: 80,
    rejected_count: 10,
    average_approval_time: 24.5,
    median_approval_time: 18.0,
    approval_rate: 88.9,
    rejection_rate: 11.1,
    bottlenecks: [
      {
        approver_id: 1,
        approver_name: 'John Doe',
        average_time_hours: 48.0,
        approval_count: 20,
        is_bottleneck: true,
      },
    ],
    approver_performance: [
      {
        approver_id: 1,
        approver_name: 'John Doe',
        total_assigned: 25,
        approved: 20,
        rejected: 3,
        pending: 2,
        approval_rate: 87.0,
        average_time_hours: 36.0,
        efficiency_score: 75.5,
      },
    ],
    category_breakdown: {
      travel: {
        total: 50,
        approved: 45,
        rejected: 3,
        pending: 2,
        approval_rate: 93.8,
        average_time_hours: 20.0,
        total_amount: 25000.0,
        average_amount: 500.0,
      },
    },
    monthly_trends: {
      '2024-01': {
        total_submitted: 30,
        approved: 25,
        rejected: 3,
        pending: 2,
        approval_rate: 89.3,
        average_time_hours: 22.0,
        total_amount: 15000.0,
      },
    },
    compliance_issues: [
      {
        type: 'delayed_approval',
        approval_id: 123,
        expense_id: 456,
        approver_id: 1,
        delay_hours: 168.0,
        description: 'Approval took 7.0 days to complete',
      },
    ],
  };

  const mockPatternsData = {
    common_rejection_reasons: [
      {
        reason: 'Missing receipt',
        count: 15,
        total_amount: 7500.0,
      },
    ],
    approval_time_by_amount: {
      '0-100': 2.0,
      '100-500': 8.0,
      '500-1000': 16.0,
      '1000-5000': 24.0,
      '5000+': 48.0,
    },
    approval_time_by_category: {
      travel: 18.0,
      meals: 12.0,
      office: 6.0,
    },
    peak_submission_times: {
      by_hour: { '9': 25, '10': 30, '14': 20 },
      by_day: { Monday: 40, Tuesday: 35, Wednesday: 25 },
    },
    escalation_patterns: [
      {
        expense_id: 789,
        levels: 2,
        total_time_hours: 72.0,
        level_times: [
          { level: 1, time_hours: 24.0, approver_id: 1 },
          { level: 2, time_hours: 48.0, approver_id: 2 },
        ],
      },
    ],
    recommendations: [
      {
        type: 'process_optimization',
        priority: 'high',
        title: 'Optimize High-Value Expense Approvals',
        description: 'High-value expenses take significantly longer to approve.',
        impact: 'Reduce approval time for high-value expenses by up to 50%',
      },
    ],
  };

  const mockComplianceData = {
    total_expenses: 500,
    expenses_requiring_approval: 300,
    expenses_bypassed_approval: 15,
    compliance_rate: 95.0,
    policy_violations: [
      {
        expense_id: 101,
        amount: 750.0,
        category: 'travel',
        expense_date: '2024-01-15T10:00:00Z',
        violation_type: 'bypassed_approval',
        description: 'Expense bypassed approval workflow',
      },
    ],
    rule_effectiveness: [
      {
        rule_id: 1,
        rule_name: 'Travel Expenses',
        approval_count: 150,
        is_active: true,
        effectiveness_score: 85.0,
      },
    ],
    delegation_usage: {
      total_delegations: 25,
      active_delegations: 5,
      average_duration_days: 7.5,
      most_delegating_approvers: [{ approver_id: 1, delegation_count: 8 }],
    },
  };

  const request = vi.mocked(apiRequest);
  const requested = (report: string) => request.mock.calls.map(([url]) => url as string).filter((url) => url.includes(report));

  function answer(reports: Record<string, unknown>) {
    request.mockImplementation(async (url: string) => {
      const report = Object.keys(reports).find((name) => url.startsWith(`/approval-reports/${name}?`));
      if (!report) throw new Error('unavailable');
      return reports[report] as any;
    });
  }

  async function renderLoaded() {
    render(<ApprovalReportsPage />);
    await screen.findByText('Total Approvals');
    await waitFor(() => expect(screen.getByRole('button', { name: 'Refresh' })).toBeEnabled());
  }

  const openTab = (name: string) => userEvent.click(screen.getByRole('tab', { name }));

  beforeEach(() => {
    vi.clearAllMocks();
    answer({ metrics: mockMetricsData, patterns: mockPatternsData, compliance: mockComplianceData });
  });

  it('shows a loading message, then the page', async () => {
    render(<ApprovalReportsPage />);

    expect(screen.getByText('Loading approval reports...')).toBeInTheDocument();
    expect(await screen.findByText('Approval Reports & Analytics')).toBeInTheDocument();
    expect(screen.queryByText('Loading approval reports...')).not.toBeInTheDocument();
  });

  it('labels its filters and offers a CSV export', async () => {
    await renderLoaded();

    expect(screen.getByText('Date Range')).toBeInTheDocument();
    expect(screen.getByLabelText('Approver')).toBeInTheDocument();
    expect(screen.getByLabelText('Category')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Export CSV' })).toBeEnabled();
  });

  it('shows the key figures', async () => {
    await renderLoaded();

    const figure = (label: string) => within(screen.getByText(label).parentElement as HTMLElement);
    expect(figure('Total Approvals').getByText('100')).toBeInTheDocument();
    expect(figure('Approval Rate').getByText('89%')).toBeInTheDocument();
    expect(figure('Avg. Approval Time').getByText('1d')).toBeInTheDocument();
    expect(figure('Pending Approvals').getByText('10')).toBeInTheDocument();
  });

  it('shows monthly trends and the category breakdown', async () => {
    await renderLoaded();

    expect(screen.getByText('Monthly Approval Trends')).toBeInTheDocument();
    expect(screen.getByTestId('line-chart')).toHaveAttribute('data-length', '1');
    expect(screen.getByText('Approval Breakdown by Category')).toBeInTheDocument();
    expect(screen.getByText('travel')).toBeInTheDocument();
  });

  it('loads everything again on refresh', async () => {
    await renderLoaded();
    expect(request).toHaveBeenCalledTimes(3);

    await userEvent.click(screen.getByRole('button', { name: 'Refresh' }));

    await waitFor(() => expect(request).toHaveBeenCalledTimes(6));
  });

  it('asks for the chosen dates', async () => {
    await renderLoaded();

    await userEvent.click(screen.getByRole('button', { name: 'Select Date Range' }));

    await waitFor(() => expect(requested('metrics')).toHaveLength(2));
    const query = new URLSearchParams(requested('metrics')[1].split('?')[1]);
    expect(query.get('date_from')).toContain('2024-01-01');
    expect(query.get('date_to')).toContain('2024-01-31');
  });

  it('says so when the report cannot be loaded', async () => {
    answer({});
    render(<ApprovalReportsPage />);

    expect(await screen.findByText('Failed to load report data')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Export CSV' })).toBeDisabled();
  });

  it('shows bottlenecks on the performance tab', async () => {
    await renderLoaded();
    expect(screen.queryByText('Approval Bottlenecks')).not.toBeInTheDocument();

    await openTab('Performance');

    expect(screen.getByText('Approval Bottlenecks')).toBeInTheDocument();
    expect(screen.getAllByText('John Doe').length).toBeGreaterThan(0);
    expect(screen.queryByText('Total Approvals')).not.toBeInTheDocument();
  });

  it('shows rejection reasons and recommendations on the patterns tab', async () => {
    await renderLoaded();

    await openTab('Patterns');

    expect(screen.getByText('Common Rejection Reasons')).toBeInTheDocument();
    expect(screen.getByText('Missing receipt')).toBeInTheDocument();
    expect(screen.getByText('Process Improvement Recommendations')).toBeInTheDocument();
    expect(screen.getByText('Optimize High-Value Expense Approvals')).toBeInTheDocument();
  });

  it('shows the compliance rate on the compliance tab', async () => {
    await renderLoaded();

    await openTab('Compliance');

    expect(screen.getByText('Compliance Rate')).toBeInTheDocument();
    expect(screen.getByText('95%')).toBeInTheDocument();
  });

  it('still shows the other reports when compliance is unavailable', async () => {
    answer({ metrics: mockMetricsData, patterns: mockPatternsData });
    await renderLoaded();

    await openTab('Compliance');

    expect(screen.getByText('Compliance Reports Unavailable')).toBeInTheDocument();
    expect(screen.queryByText('Failed to load report data')).not.toBeInTheDocument();
  });

  it('downloads the figures as a CSV file', async () => {
    const saved: string[] = [];
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
      saved.push(this.download);
    });
    await renderLoaded();

    fireEvent.click(screen.getByRole('button', { name: 'Export CSV' }));

    expect(saved).toEqual([expect.stringMatching(/^approval-report-\d{4}-\d{2}-\d{2}\.csv$/)]);
    const file = vi.mocked(URL.createObjectURL).mock.lastCall?.[0] as Blob;
    expect(file.type).toContain('text/csv');
    expect(file.size).toBeGreaterThan(0);
    click.mockRestore();
  });
});
