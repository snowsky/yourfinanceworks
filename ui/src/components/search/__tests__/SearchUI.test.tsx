import React from 'react';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const get = vi.fn();
const post = vi.fn();
vi.mock('@/lib/api', () => ({
  apiClient: { get: (...a: unknown[]) => get(...a), post: (...a: unknown[]) => post(...a) },
}));
// A stable t, as i18next gives: a new function per render would re-run the search effect forever.
vi.mock('react-i18next', () => {
  const t = (key: string, fallback?: unknown) => (typeof fallback === 'string' ? fallback : key);
  return { useTranslation: () => ({ t }) };
});
vi.mock('@/components/FeatureGate', () => ({
  FeatureGate: ({ children }: { children: React.ReactNode }) => children,
}));
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

import { SearchDialog } from '../SearchDialog';
import { SearchProvider, useSearch } from '../SearchProvider';
import { SearchStatus } from '../SearchStatus';

function Opener() {
  const { setIsOpen } = useSearch();
  return <button onClick={() => setIsOpen(true)}>open</button>;
}

function renderDialog() {
  render(
    <MemoryRouter>
      <SearchProvider>
        <Opener />
        <SearchDialog />
      </SearchProvider>
    </MemoryRouter>,
  );
  fireEvent.click(screen.getByText('open'));
}

const hit = (id: string, title: string) => ({
  id, type: 'expenses', title, subtitle: '', url: `/expenses/view/${id}`, score: 1, highlights: {},
});

describe('SearchDialog', () => {
  beforeEach(() => {
    get.mockReset();
  });

  it('shows server results even when the title does not contain the query', async () => {
    // The server matched "lunch" in the expense notes; the title is the vendor.
    get.mockResolvedValue({ query: 'lunch', results: [hit('1', 'Acme Catering')], total: 1, types_searched: [] });
    renderDialog();
    fireEvent.change(screen.getByPlaceholderText('search.placeholder'), { target: { value: 'lunch' } });
    expect(await screen.findByText('Acme Catering', {}, { timeout: 2000 })).toBeInTheDocument();
  });

  it('ignores a slower response to an older query', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      let resolveOld: (v: unknown) => void = () => {};
      get
        .mockImplementationOnce(() => new Promise((r) => { resolveOld = r; }))
        .mockResolvedValueOnce({ query: 'abcd', results: [hit('2', 'New result')], total: 1, types_searched: [] });
      renderDialog();
      const input = screen.getByPlaceholderText('search.placeholder');
      fireEvent.change(input, { target: { value: 'abc' } });
      await act(async () => { vi.advanceTimersByTime(350); });
      fireEvent.change(input, { target: { value: 'abcd' } });
      await act(async () => { vi.advanceTimersByTime(350); });
      expect(await screen.findByText('New result')).toBeInTheDocument();
      // The first request answers last; it must not replace the newer results.
      await act(async () => {
        resolveOld({ query: 'abc', results: [hit('1', 'Old result')], total: 1, types_searched: [] });
      });
      expect(screen.queryByText('Old result')).not.toBeInTheDocument();
      expect(screen.getByText('New result')).toBeInTheDocument();
    } finally {
      vi.useRealTimers();
    }
  });
});

function renderStatus(canReindex: boolean) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <SearchStatus canReindex={canReindex} />
    </QueryClientProvider>,
  );
}

const baseStatus = { opensearch_enabled: true, opensearch_connected: true, fallback_available: true };

describe('SearchStatus', () => {
  beforeEach(() => {
    get.mockReset();
    post.mockReset();
  });

  it('hides the reindex button from non-admins', async () => {
    get.mockResolvedValue(baseStatus);
    renderStatus(false);
    await screen.findByText('settings.search_settings.refresh_status');
    expect(screen.queryByText('settings.search_settings.reindex_data')).not.toBeInTheDocument();
  });

  it('disables reindex when the search index is not available', async () => {
    get.mockResolvedValue({ ...baseStatus, opensearch_enabled: false, opensearch_connected: false });
    renderStatus(true);
    const button = await screen.findByRole('button', { name: /settings.search_settings.reindex_data/ });
    expect(button).toBeDisabled();
  });

  it('tells admins to reindex when the index is stale', async () => {
    get.mockResolvedValue({ ...baseStatus, index_stale: true, host: 'opensearch', port: 9200 });
    renderStatus(true);
    expect(await screen.findByText('settings.search_settings.index_stale_admin')).toBeInTheDocument();
    expect(screen.getByText('opensearch:9200')).toBeInTheDocument();
  });

  it('does not show a host row when the server leaves it out', async () => {
    get.mockResolvedValue({ ...baseStatus, index_stale: true });
    renderStatus(false);
    expect(await screen.findByText('settings.search_settings.index_stale')).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByText('settings.search_settings.host')).not.toBeInTheDocument());
  });
});
