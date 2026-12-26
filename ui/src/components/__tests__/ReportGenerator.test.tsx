import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { vi, describe, it, expect } from 'vitest';
import { ReportGenerator } from '../reports/ReportGenerator';

vi.mock('@/lib/api', () => ({
  reportApi: {
    getReportTypes: vi.fn().mockResolvedValue({
      report_types: [
        { type: 'client', name: 'Client Report', description: 'Comprehensive client analysis' },
        { type: 'invoice', name: 'Invoice Report', description: 'Invoice performance analysis' },
      ],
    }),
  },
}));

const renderPage = () =>
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={['/reports']}>
        <Routes>
          <Route path="/reports" element={<ReportGenerator />} />
          <Route path="/reports/client" element={<p>Client report page</p>} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>
  );

describe('ReportGenerator', () => {
  it('lists the report types', async () => {
    renderPage();

    expect(await screen.findByText('Client Report')).toBeInTheDocument();
    expect(screen.getByText('Invoice Report')).toBeInTheDocument();
  });

  it('opens the page of the chosen report', async () => {
    renderPage();

    await userEvent.setup().click(await screen.findByText('Client Report'));

    expect(screen.getByText('Client report page')).toBeInTheDocument();
  });
});
