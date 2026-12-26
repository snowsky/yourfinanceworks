import en from '@/i18n/locales/en.json';
import React from 'react';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { vi, describe, it, expect, beforeEach } from 'vitest';
import { ReportHistory } from '../reports/ReportHistory';
import { reportApi, downloadReportWhenReady } from '@/lib/api';
import { toast } from 'sonner';
import { format } from 'date-fns';

// Mock dependencies
vi.mock('@/lib/api', () => ({
  reportApi: {
    getHistory: vi.fn(),
    downloadReport: vi.fn(),
    deleteReport: vi.fn(),
    generateReport: vi.fn()
  },
  downloadReportWhenReady: vi.fn(),
}));

vi.mock('sonner', () => ({
  toast: {
    success: vi.fn(),
    error: vi.fn()
  }
}));

const mockReports = [
  {
    id: 1,
    report_type: 'client',
    status: 'completed',
    generated_at: '2024-01-15T10:30:00Z',
    expires_at: '2024-02-15T10:30:00Z',
    parameters: {
      export_format: 'pdf',
      filters: {
        client_name: 'Test Client'
      }
    },
    template_id: null
  },
  {
    id: 2,
    report_type: 'invoice',
    status: 'generating',
    generated_at: '2024-01-16T14:20:00Z',
    expires_at: '2024-02-16T14:20:00Z',
    parameters: {
      export_format: 'csv',
      filters: {}
    },
    template_id: 1
  },
  {
    id: 3,
    report_type: 'payment',
    status: 'failed',
    generated_at: '2024-01-17T09:15:00Z',
    expires_at: null,
    parameters: {
      export_format: 'excel',
      filters: {}
    },
    template_id: null
  }
];

describe('ReportHistory', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    (reportApi.getHistory as any).mockResolvedValue({
      reports: mockReports,
      total: mockReports.length
    });
  });

  it('shows a loading state, then the history', async () => {
    render(<ReportHistory />);

    expect(screen.getByText('Loading reports...')).toBeInTheDocument();
    expect(await screen.findByText('Client Reports')).toBeInTheDocument();
    expect(screen.queryByText('Loading reports...')).not.toBeInTheDocument();
  });

  it.each([
    ['cash_flow', 'Cash Flow Reports'],
    ['inventory', 'Inventory Reports'],
    ['expense', 'Expense Reports'],
    ['statement', 'Statement Reports'],
  ])('names %s reports', async (report_type, label) => {
    (reportApi.getHistory as any).mockResolvedValue({ reports: [{ ...mockReports[0], report_type }], total: 1 });

    render(<ReportHistory />);

    expect(await screen.findByText(label)).toBeInTheDocument();
  });

  it.each([
    ['Report Type', 'Cash Flow Reports', ['cash_flow', undefined]],
    ['Status', 'Failed', [undefined, 'failed']],
  ])('filters by %s', async (filter, choice, expected) => {
    render(<ReportHistory />);
    await screen.findByText('Client Reports');

    fireEvent.keyDown(screen.getByRole('combobox', { name: filter }), { key: 'Enter' });
    fireEvent.keyDown(await screen.findByRole('option', { name: choice }), { key: 'Enter' });

    await waitFor(() => expect(reportApi.getHistory).toHaveBeenLastCalledWith(20, 0, ...expected));
  });

  it('gives the icon buttons names', async () => {
    render(<ReportHistory />);

    expect(await screen.findByRole('button', { name: 'Download report' })).toBeInTheDocument();
    expect(screen.getAllByRole('button', { name: 'More actions' })).toHaveLength(3);
  });

  it('shows when each report was generated, in local time', async () => {
    render(<ReportHistory />);

    expect(await screen.findByText(
      format(new Date('2024-01-15T10:30:00Z'), 'MMM dd, yyyy HH:mm')
    )).toBeInTheDocument();
  });

  it('displays reports in table format', async () => {
    render(<ReportHistory />);
    
    await waitFor(() => {
      expect(screen.getByText('Client Reports')).toBeInTheDocument();
      expect(screen.getByText('Invoice Reports')).toBeInTheDocument();
      expect(screen.getByText('Payment Reports')).toBeInTheDocument();
    });

    // Check status badges
    expect(screen.getByText('Completed')).toBeInTheDocument();
    expect(screen.getByText('Generating')).toBeInTheDocument();
    expect(screen.getByText('Failed')).toBeInTheDocument();

    // Check format badges
    expect(screen.getByText('PDF')).toBeInTheDocument();
    expect(screen.getByText('CSV')).toBeInTheDocument();
    expect(screen.getByText('EXCEL')).toBeInTheDocument();
  });

  it('filters reports by search term', async () => {
    render(<ReportHistory />);
    
    await waitFor(() => {
      expect(screen.getByText('Client Reports')).toBeInTheDocument();
    });

    const searchInput = screen.getByPlaceholderText(en.reports.search_placeholder);
    fireEvent.change(searchInput, { target: { value: 'client' } });

    // Should show only client reports
    expect(screen.getByText('Client Reports')).toBeInTheDocument();
    expect(screen.queryByText('Invoice Reports')).not.toBeInTheDocument();
  });

  const findIconButton = (iconClass: string) => {
    const button = screen.getAllByRole('button').find(btn =>
      btn.querySelector('svg')?.classList.contains(iconClass)
    );
    expect(button).toBeDefined();
    return button!;
  };

  it('handles report download', async () => {
    (downloadReportWhenReady as any).mockResolvedValue(undefined);
    render(<ReportHistory />);

    await waitFor(() => {
      expect(screen.getByText('Completed')).toBeInTheDocument();
    });
    fireEvent.click(findIconButton('lucide-download'));

    await waitFor(() => {
      expect(downloadReportWhenReady).toHaveBeenCalledWith(1, 'pdf');
      expect(toast.success).toHaveBeenCalledWith('Report downloaded');
    });
  });

  it('handles download failure', async () => {
    (downloadReportWhenReady as any).mockRejectedValue(new Error('Download failed'));
    render(<ReportHistory />);

    await waitFor(() => {
      expect(screen.getByText('Completed')).toBeInTheDocument();
    });
    fireEvent.click(findIconButton('lucide-download'));

    await waitFor(() => {
      expect(toast.error).toHaveBeenCalledWith('Download failed');
    });
  });

  it('goes back a page after deleting the last report on it', async () => {
    (reportApi.getHistory as any)
      .mockResolvedValueOnce({ reports: Array.from({ length: 20 }, (_, i) => ({ ...mockReports[0], id: i + 1 })), total: 21 })
      .mockResolvedValueOnce({ reports: [{ ...mockReports[0], id: 21 }], total: 21 })
      .mockResolvedValue({ reports: Array.from({ length: 20 }, (_, i) => ({ ...mockReports[0], id: i + 1 })), total: 20 });
    (reportApi.deleteReport as any).mockResolvedValue({});

    render(<ReportHistory />);
    await waitFor(() => expect(screen.getByText('Next')).toBeInTheDocument());
    fireEvent.click(screen.getByText('Next'));
    await waitFor(() => expect(reportApi.getHistory).toHaveBeenLastCalledWith(20, 20, undefined, undefined));

    const more = screen.getAllByRole('button').find(btn =>
      btn.querySelector('svg')?.classList.contains('lucide-more-horizontal')
      || btn.querySelector('svg')?.classList.contains('lucide-ellipsis'));
    expect(more).toBeDefined();
    fireEvent.pointerDown(more!, { button: 0, ctrlKey: false });
    fireEvent.click(await screen.findByText('Delete'));
    fireEvent.click(await screen.findByRole('button', { name: 'Delete Report' }));

    await waitFor(() => {
      expect(reportApi.deleteReport).toHaveBeenCalledWith(21);
      expect(reportApi.getHistory).toHaveBeenLastCalledWith(20, 0, undefined, undefined);
    });
  });

  it('opens delete confirmation dialog', async () => {
    render(<ReportHistory />);
    
    await waitFor(() => {
      expect(screen.getByText('Client Reports')).toBeInTheDocument();
    });

    // Find and click more options button
    const moreButtons = screen.getAllByRole('button');
    const moreButton = moreButtons.find(btn => 
      btn.querySelector('svg')?.classList.contains('lucide-more-horizontal')
    );
    
    if (moreButton) {
      fireEvent.click(moreButton);
      
      // Click delete option
      const deleteOption = screen.getByText('Delete');
      fireEvent.click(deleteOption);
      
      await waitFor(() => {
        expect(screen.getByText('Delete Report')).toBeInTheDocument();
        expect(screen.getByText('Are you sure you want to delete this report?')).toBeInTheDocument();
      });
    }
  });

  it('handles pagination', async () => {
    const manyReports = Array.from({ length: 25 }, (_, i) => ({
      ...mockReports[0],
      id: i + 1
    }));

    (reportApi.getHistory as any).mockResolvedValue({
      reports: manyReports.slice(0, 20),
      total: 25
    });

    render(<ReportHistory />);
    
    await waitFor(() => {
      expect(screen.getByText('Showing 1 to 20 of 25 reports')).toBeInTheDocument();
    });

    // Click next page
    const nextButton = screen.getByText('Next');
    fireEvent.click(nextButton);

    await waitFor(() => {
      expect(reportApi.getHistory).toHaveBeenCalledWith(20, 20, undefined, undefined);
    });
  });

  it('refreshes report list', async () => {
    render(<ReportHistory />);
    
    await waitFor(() => {
      expect(screen.getByText('Client Reports')).toBeInTheDocument();
    });

    const refreshButton = screen.getByText('Refresh');
    fireEvent.click(refreshButton);

    await waitFor(() => {
      expect(reportApi.getHistory).toHaveBeenCalledTimes(2);
    });
  });

  it('shows empty state when no reports', async () => {
    (reportApi.getHistory as any).mockResolvedValue({
      reports: [],
      total: 0
    });

    render(<ReportHistory />);
    
    await waitFor(() => {
      expect(screen.getByText('No reports found')).toBeInTheDocument();
      expect(screen.getByText('Generate your first report to see it here')).toBeInTheDocument();
    });
  });

  it('handles API errors gracefully', async () => {
    (reportApi.getHistory as any).mockRejectedValue(new Error('API Error'));

    render(<ReportHistory />);
    
    await waitFor(() => {
      expect(toast.error).toHaveBeenCalledWith('Failed to load report history');
    });
  });

  it('shows correct status icons', async () => {
    render(<ReportHistory />);
    
    await waitFor(() => {
      // Check that status icons are rendered (we can't easily test the specific icons)
      const statusBadges = screen.getAllByText(/Completed|Generating|Failed/);
      expect(statusBadges).toHaveLength(3);
    });
  });

  it('shows client name in report details when available', async () => {
    render(<ReportHistory />);
    
    await waitFor(() => {
      expect(screen.getByText('Client: Test Client')).toBeInTheDocument();
    });
  });

  it('disables download for non-completed reports', async () => {
    render(<ReportHistory />);
    
    await waitFor(() => {
      expect(screen.getByText('Generating')).toBeInTheDocument();
    });

    // Download button should not be present for generating/failed reports
    const downloadButtons = screen.queryAllByRole('button').filter(btn => 
      btn.querySelector('svg')?.classList.contains('lucide-download')
    );
    
    // Should only have download button for completed report
    expect(downloadButtons).toHaveLength(1);
  });
});