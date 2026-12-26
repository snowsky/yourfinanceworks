import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import ReportDetail from '../ReportDetail';
import { downloadReportWhenReady, reportApi } from '@/lib/api';

vi.mock('@/lib/api', () => ({
  reportApi: { getReportTypes: vi.fn(), previewReport: vi.fn(), generateReport: vi.fn() },
  downloadReportWhenReady: vi.fn(),
}));
vi.mock('@/utils/auth', () => ({ ensureAuthenticated: () => true }));
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn() } }));
vi.mock('@/components/reports/ReportFilters', () => ({
  ReportFilters: ({ filters }: any) => <output data-testid="filters">{JSON.stringify(filters)}</output>,
}));
vi.mock('@/components/reports/ReportRelationshipCloud', () => ({ ReportRelationshipCloud: () => null }));
vi.mock('@/components/reports/ReportRelationshipSummary', () => ({ ReportRelationshipSummary: () => null }));

const preview = {
  report_type: 'client',
  summary: { total_records: 1, key_metrics: {} },
  data: [{ name: 'Client A' }],
  metadata: { generated_at: '2026-01-31T10:00:00Z', generated_by: 1, export_format: 'json' },
  filters: {},
};

const open = async () => {
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={['/reports/client']}>
        <Routes><Route path="/reports/:reportType" element={<ReportDetail />} /></Routes>
      </MemoryRouter>
    </QueryClientProvider>
  );
  await screen.findByText('Client Report');
};

const chosen = () => JSON.parse(screen.getByTestId('filters').textContent!);

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(reportApi.getReportTypes).mockResolvedValue({
    report_types: [{ type: 'client', name: 'Client Report', description: 'All clients' }],
  } as any);
  vi.mocked(reportApi.previewReport).mockResolvedValue(preview as any);
});

afterEach(() => vi.useRealTimers());

describe('ReportDetail', () => {
  it('can export only after a preview', async () => {
    vi.mocked(reportApi.generateReport).mockResolvedValue({ success: true, report_id: 7 } as any);
    await open();
    expect(screen.getByRole('button', { name: 'Export as PDF' })).toBeDisabled();

    fireEvent.click(screen.getByRole('button', { name: 'Preview Report' }));
    expect(await screen.findByText('Client A')).toBeInTheDocument();
    expect(reportApi.previewReport).toHaveBeenCalledWith({ report_type: 'client', filters: {}, limit: 10 });

    fireEvent.click(screen.getByRole('button', { name: 'Export as PDF' }));
    await waitFor(() => expect(downloadReportWhenReady).toHaveBeenCalledWith(7, 'pdf'));
  });

  it('says why a preview failed', async () => {
    vi.mocked(reportApi.previewReport).mockRejectedValue(new Error('Start date cannot be after end date'));
    await open();

    fireEvent.click(screen.getByRole('button', { name: 'Preview Report' }));

    expect(await screen.findByText(/Start date cannot be after end date/)).toBeInTheDocument();
  });

  // Just after midnight and just before it: the UTC date differs from the
  // local one at one of the two, whichever side of UTC the tests run on.
  it.each([[0, 15], [23, 45]])('quick date ranges use the local calendar at %i:%i', async (hour, minute) => {
    vi.useFakeTimers({ toFake: ['Date'], now: new Date(2026, 2, 31, hour, minute) });
    await open();

    fireEvent.click(screen.getByText('This Month'));
    expect(chosen()).toEqual({ date_from: '2026-03-01', date_to: '2026-03-31' });

    fireEvent.click(screen.getByText('Last Month'));
    expect(chosen()).toEqual({ date_from: '2026-02-01', date_to: '2026-02-28' });

    fireEvent.click(screen.getByText('Year to Date'));
    expect(chosen()).toEqual({ date_from: '2026-01-01', date_to: '2026-03-31' });

    fireEvent.click(screen.getByText('Clear Filters'));
    expect(chosen()).toEqual({});
  });
});
