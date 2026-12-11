import { act, fireEvent, render, screen, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { apiRequest } from '@/lib/api';
import CurrencyRates from './CurrencyRates';

vi.mock('@/lib/api', () => ({ apiRequest: vi.fn() }));

const request = vi.mocked(apiRequest);

function rates(base: string, eur: number) {
  return { base, source: 'live', fetched_at: 0, rates: { EUR: eur } };
}

async function selectBase(currency: string) {
  fireEvent.keyDown(screen.getByRole('combobox', { name: 'From currency' }), { key: 'ArrowDown' });
  fireEvent.click(within(await screen.findByRole('listbox')).getByRole('option', { name: currency }));
}

describe('CurrencyRates', () => {
  beforeEach(() => request.mockReset());

  it('hides a previous base after a failed request and lets users refresh', async () => {
    request.mockResolvedValueOnce(rates('USD', 0.9)).mockRejectedValueOnce(new Error('Rates unavailable'))
      .mockResolvedValueOnce(rates('CAD', 0.65));
    render(<CurrencyRates />);
    expect(await screen.findByText('1 USD = 0.9 EUR')).toBeVisible();

    await selectBase('CAD');
    expect(await screen.findByRole('alert')).toHaveTextContent('Rates unavailable');
    expect(screen.queryByText(/1 CAD =/)).toBeNull();
    expect(screen.getByRole('status')).toHaveTextContent('—');

    fireEvent.click(screen.getByRole('button', { name: 'Refresh' }));
    expect(await screen.findByText('1 CAD = 0.65 EUR')).toBeVisible();
  });

  it('keeps the latest rates when an older request finishes last', async () => {
    let resolveOlder!: (value: ReturnType<typeof rates>) => void;
    request.mockResolvedValueOnce(rates('USD', 0.9))
      .mockImplementationOnce(() => new Promise(resolve => { resolveOlder = resolve; }))
      .mockResolvedValueOnce(rates('GBP', 1.2));
    render(<CurrencyRates />);
    await screen.findByText('1 USD = 0.9 EUR');

    await selectBase('CAD');
    await selectBase('GBP');
    expect(await screen.findByText('1 GBP = 1.2 EUR')).toBeVisible();

    await act(async () => { resolveOlder(rates('CAD', 0.65)); });
    expect(screen.getByText('1 GBP = 1.2 EUR')).toBeVisible();
  });

  it('rejects a response for a different base currency', async () => {
    request.mockResolvedValueOnce(rates('GBP', 1.2));
    render(<CurrencyRates />);
    expect(await screen.findByRole('alert')).toHaveTextContent('different base currency');
    expect(screen.getByRole('status')).toHaveTextContent('—');
  });
});
