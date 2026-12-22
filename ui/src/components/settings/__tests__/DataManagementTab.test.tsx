import { render, screen } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { describe, expect, it, vi } from 'vitest';
import { DataManagementTab } from '../DataManagementTab';

vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key }) }));

describe('DataManagementTab', () => {
  it('offers export but no import', () => {
    const { container } = render(
      <QueryClientProvider client={new QueryClient()}>
        <DataManagementTab isAdmin />
      </QueryClientProvider>,
    );

    expect(screen.getByRole('button', { name: /export_data_button/ })).toBeEnabled();
    expect(container.querySelector('input[type="file"]')).toBeNull();
    expect(screen.getByText('settings.data_management.import_unavailable')).toBeInTheDocument();
  });
});
