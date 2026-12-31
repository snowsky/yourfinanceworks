import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { Toaster } from 'sonner';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import '@/i18n';
import CreateHoldingDialog from '@/components/investments/CreateHoldingDialog';
import EditHoldingDialog from '@/components/investments/EditHoldingDialog';
import EditPortfolioDialog from '@/components/investments/EditPortfolioDialog';
import HoldingsList from '@/components/investments/HoldingsList';
import { formatPrice, type Holding } from '@/lib/investmentForm';
import CreatePortfolio from '@/pages/investments/CreatePortfolio';
import InvestmentDashboard from '@/pages/investments/InvestmentDashboard';
import PortfolioDetail from '@/pages/investments/PortfolioDetail';
import de from '@/plugins/investments/plugin/ui/locales/de.json';
import en from '@/plugins/investments/plugin/ui/locales/en.json';
import es from '@/plugins/investments/plugin/ui/locales/es.json';
import fr from '@/plugins/investments/plugin/ui/locales/fr.json';

const HOLDING: Holding = {
  id: 3, portfolio_id: 7, security_symbol: 'SAP.DE', security_name: 'SAP SE', security_type: 'stock',
  asset_class: 'stocks', quantity: 10, cost_basis: 1000, purchase_date: '2026-01-05', currency: 'EUR',
  current_price: 120, price_updated_at: null, is_closed: false, average_cost_per_share: 100,
  current_value: 1200, unrealized_gain_loss: 200, created_at: '2026-05-01T10:00:00Z', updated_at: '2026-05-01T10:00:00Z',
};
const PORTFOLIO = {
  id: 7, name: 'Euro', portfolio_type: 'taxable', currency: 'EUR', is_archived: false, holdings_count: 0,
  created_at: '2026-05-01T10:00:00Z', updated_at: '2026-05-01T10:00:00Z',
};

type Reply = { status?: number; body: unknown };
let replies: Record<string, Reply>;
let role: string;
let sent: { method: string; path: string; body: Record<string, unknown> }[];

beforeEach(() => {
  sent = [];
  replies = {
    'GET /currency/supported': { body: ['USD', 'EUR', 'GBP'].map((code, id) => ({ id, code, name: code, symbol: code, decimal_places: 2, is_active: true })) },
  };
  role = 'admin';
  // The test setup's localStorage stores nothing
  vi.mocked(localStorage.getItem).mockImplementation((key) => (key === 'user' ? JSON.stringify({ id: 1, role, tenant_id: 1 }) : null));
  vi.spyOn(console, 'error').mockImplementation(() => undefined);
  vi.stubGlobal('fetch', vi.fn(async (url: string, init: RequestInit = {}) => {
    const path = String(url).replace('/api/v1', '').split('?')[0];
    const method = init.method ?? 'GET';
    if (method !== 'GET') sent.push({ method, path, body: JSON.parse(String(init.body)) });
    const { status = 200, body } = replies[`${method} ${path}`] ?? { body: [] };
    return new Response(JSON.stringify(body), { status });
  }));
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  vi.mocked(localStorage.getItem).mockImplementation(() => null);
});

const show = (ui: React.ReactNode, path = '/') => render(
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
    <MemoryRouter initialEntries={[path]}>{ui}</MemoryRouter>
    <Toaster />
  </QueryClientProvider>,
);
const type = (label: RegExp, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } });
const press = (name: string | RegExp) => fireEvent.click(screen.getByRole('button', { name }));

describe('adding a position', () => {
  const open = (onOpenChange = vi.fn()) => {
    show(<CreateHoldingDialog portfolioId={7} currency="EUR" open onOpenChange={onOpenChange} />);
    return onOpenChange;
  };
  const fill = () => { type(/Security Symbol/, 'sap.de'); type(/Quantity/, '0.12345678'); type(/Total Cost/, '1000'); };

  it('records it in the portfolio currency, with every decimal', async () => {
    const onOpenChange = open();
    fill();
    press('Add Position');
    await waitFor(() => expect(onOpenChange).toHaveBeenCalledWith(false));
    expect(sent[0]).toMatchObject({
      path: '/investments/portfolios/7/holdings',
      body: { security_symbol: 'SAP.DE', currency: 'EUR', quantity: '0.12345678' },
    });
  });

  it('shows a refused value next to its field instead of crashing', async () => {
    replies['POST /investments/portfolios/7/holdings'] = {
      status: 400,
      body: { detail: [{ type: 'value_error', loc: ['body', 'purchase_date'], msg: 'Value error, Purchase date cannot be in the future', input: 'x', ctx: {} }] },
    };
    open();
    fill();
    press('Add Position');
    await waitFor(() => expect(screen.getByLabelText(/Purchase Date/)).toHaveAccessibleDescription('Purchase date cannot be in the future'));
    await waitFor(() => expect(screen.getByLabelText(/Purchase Date/)).toHaveFocus());
    expect(screen.getByLabelText(/Security Symbol/)).toHaveValue('SAP.DE');
  });

  it('explains missing values by the field and sends nothing', async () => {
    open();
    type(/Purchase Date/, '2999-01-01');
    press('Add Position');
    await waitFor(() => expect(screen.getByLabelText(/Security Symbol/)).toHaveFocus());
    expect(screen.getByLabelText(/Security Symbol/)).toBeInvalid();
    expect(screen.getByLabelText(/Quantity/)).toHaveAccessibleDescription(en.form.quantity_invalid);
    expect(screen.getByLabelText(/Purchase Date/)).toHaveAccessibleDescription(en.form.date_future);
    expect(sent).toEqual([]);
  });

  it('names its dropdowns', () => {
    open();
    expect(screen.getByRole('combobox', { name: 'Security Type' })).toBeVisible();
    expect(screen.getByRole('combobox', { name: 'Asset Class' })).toBeVisible();
  });

  it('asks before typed data is dropped', async () => {
    const onOpenChange = open();
    type(/Security Symbol/, 'SAP');
    press('Cancel');
    fireEvent.click(await screen.findByRole('button', { name: 'Keep editing' }));
    expect(onOpenChange).not.toHaveBeenCalled();
    press('Cancel');
    fireEvent.click(await screen.findByRole('button', { name: 'Discard changes' }));
    await waitFor(() => expect(onOpenChange).toHaveBeenCalledWith(false));
  });
});

describe('editing a position', () => {
  const open = (onOpenChange = vi.fn()) => {
    show(<EditHoldingDialog holding={HOLDING} portfolioId={7} open onOpenChange={onOpenChange} />);
    return onOpenChange;
  };
  const tab = (name: string) => fireEvent.mouseDown(screen.getByRole('tab', { name }), { button: 0 });

  it('can correct the symbol, date and currency', async () => {
    replies['PUT /investments/holdings/3'] = { body: HOLDING };
    open();
    type(/Security Symbol/, 'SAP');
    type(/Purchase Date/, '2025-03-01');
    await waitFor(() => expect(screen.getByRole('combobox', { name: 'Currency' })).toBeEnabled());
    press('Save Changes');
    await waitFor(() => expect(sent[0]?.body).toMatchObject({ security_symbol: 'SAP', purchase_date: '2025-03-01', currency: 'EUR' }));
  });

  it('works out the average cost from what is typed', () => {
    open();
    type(/Total Cost/, '2000');
    expect(screen.getByText('€200.00')).toBeVisible();
  });

  it('stays open for unsaved details after the price is saved, with the new value', async () => {
    replies['PUT /investments/holdings/3/price'] = { body: { ...HOLDING, current_price: 0.0045, current_value: 0.05 } };
    const onOpenChange = open();
    type(/Total Cost/, '2000');
    tab('Price');
    type(/Current Price/, '0.0045');
    press('Save Price');
    expect(await screen.findByText('€0.05')).toBeVisible();
    expect(sent[0].body).toEqual({ current_price: '0.0045' });
    expect(onOpenChange).not.toHaveBeenCalled();
    tab('Details');
    expect(screen.getByLabelText(/Total Cost/)).toHaveValue(2000);
  });
});

describe('editing a portfolio', () => {
  it('locks the currency once there are positions', async () => {
    show(<EditPortfolioDialog portfolio={{ ...PORTFOLIO, holdings_count: 2 }} open onOpenChange={vi.fn()} />);
    const currency = await screen.findByRole('combobox', { name: 'Base Currency' });
    expect(currency).toBeDisabled();
    expect(currency).toHaveAccessibleDescription(en.form.currency_locked);
  });

  it('locks it when only sold positions are left', async () => {
    show(<EditPortfolioDialog portfolio={{ ...PORTFOLIO, currency_locked: true }} open onOpenChange={vi.fn()} />);
    expect(await screen.findByRole('combobox', { name: 'Base Currency' })).toBeDisabled();
  });

  it('leaves it open while the portfolio is empty', async () => {
    show(<EditPortfolioDialog portfolio={PORTFOLIO} open onOpenChange={vi.fn()} />);
    await waitFor(() => expect(screen.getByRole('combobox', { name: 'Base Currency' })).toBeEnabled());
  });
});

describe('creating a portfolio', () => {
  it('opens the new portfolio', async () => {
    replies['POST /investments/portfolios'] = { status: 201, body: { portfolio: PORTFOLIO, attachment: null } };
    show(
      <Routes>
        <Route path="/new" element={<CreatePortfolio />} />
        <Route path="/investments/portfolio/7" element={<p>portfolio seven</p>} />
      </Routes>,
      '/new',
    );
    type(/Portfolio Name/, ' Euro ');
    press('Create Portfolio');
    expect(await screen.findByText('portfolio seven')).toBeVisible();
    expect(sent[0].body.name).toBe('Euro');
  });
});

describe('portfolio page', () => {
  const page = () => show(
    <Routes><Route path="/p/:id" element={<PortfolioDetail />} /></Routes>, '/p/7',
  );

  it('offers a retry when loading fails, and says "not found" only for a missing one', async () => {
    replies['GET /investments/portfolios/7'] = { status: 500, body: { detail: 'Failed to retrieve portfolio' } };
    page();
    expect(await screen.findByRole('alert')).toHaveTextContent(en.errors.failed_to_load_portfolio);
    replies['GET /investments/portfolios/7'] = { status: 404, body: { detail: 'Portfolio 7 not found' } };
    fireEvent.click(screen.getByRole('button', { name: /again|retry/i }));
    expect(await screen.findByText(en.portfolio.portfolio_not_found)).toBeVisible();
  });

  it.each([['admin', true], ['viewer', false]])('shows a %s the change buttons: %s', async (as, allowed) => {
    role = String(as);
    replies['GET /investments/portfolios/7/holdings'] = { body: [HOLDING] };
    show(<HoldingsList portfolioId={7} currency="EUR" />);
    expect(await screen.findByText('SAP.DE')).toBeVisible();
    for (const name of [/Add Position/, /Refresh/, /Actions for/]) {
      expect(screen.queryAllByRole('button', { name }).length > 0).toBe(allowed);
    }
  });
});

it.each([['admin', true, true], ['user', true, false], ['viewer', false, false]])(
  'recycle bin for a %s: restore %s, erase %s', async (as, restore, erase) => {
    role = String(as);
    replies['GET /investments/portfolios'] = { body: { items: [], total: 0 } };
    replies['GET /investments/portfolios/deleted'] = { body: { items: [{ ...PORTFOLIO, name: 'Old one', is_archived: true }], total: 1 } };
    show(<InvestmentDashboard />);
    fireEvent.click(await screen.findByRole('button', { name: /Recycle Bin/i }));
    expect(await screen.findByText('Old one')).toBeVisible();
    expect(screen.queryAllByTitle(/Restore/i).length > 0).toBe(restore);
    expect(screen.queryAllByTitle(/Delete Permanently/i).length > 0).toBe(erase);
    expect(screen.queryAllByRole('button', { name: /Empty.*Bin/i }).length > 0).toBe(erase);
  },
);

it.each(['grid', 'table'])('shows a loss as a loss in the %s', async (view) => {
  replies['GET /investments/portfolios'] = { body: { items: [
    { ...PORTFOLIO, id: 1, name: 'Up', total_cost: '900', total_value: '1000' },
    { ...PORTFOLIO, id: 2, name: 'Down', total_cost: '1000', total_value: '900' },
  ], total: 2 } };
  show(<InvestmentDashboard />, `/?view=${view}`);
  expect((await screen.findByText('-10.00%')).closest('.text-destructive')).not.toBeNull();
  expect(screen.getByText('+11.11%').closest('.text-success')).not.toBeNull();
});

it('offers only working actions for a position', async () => {
  replies['GET /investments/portfolios/7/holdings'] = { body: [HOLDING] };
  show(<HoldingsList portfolioId={7} currency="EUR" />);
  fireEvent.keyDown(await screen.findByRole('button', { name: /Actions for/ }), { key: 'Enter' });
  await screen.findByRole('menu');
  expect(screen.getAllByRole('menuitem').map((item) => item.textContent?.trim())).toEqual([
    en.holdings.edit_position, en.holdings.remove_position,
  ]);
});

it('shows prices with the decimals they need', () => {
  expect(formatPrice(0.0045, 'USD', 'en')).toBe('$0.0045');
  expect(formatPrice(12.3456, 'USD', 'en')).toBe('$12.3456');
  expect(formatPrice(120.330002, 'USD', 'en')).toBe('$120.33');
});

it('has every text of these screens in all languages', () => {
  const src = resolve(__dirname, '../../..');
  const files = [
    'pages/investments/CreatePortfolio.tsx', 'pages/investments/PortfolioDetail.tsx', 'pages/investments/InvestmentDashboard.tsx', 'lib/investmentForm.ts',
    ...['HoldingsList', 'InvestmentFields', 'CreateHoldingDialog', 'EditHoldingDialog', 'EditPortfolioDialog'].map((f) => `components/investments/${f}.tsx`),
  ];
  const text = (locale: unknown, key: string) =>
    key.split('.').reduce<unknown>((node, part) => (node as Record<string, unknown> | undefined)?.[part], locale);
  const missing: string[] = [];
  for (const file of files) {
    for (const [, key] of readFileSync(resolve(src, file), 'utf8').matchAll(/(?<![\w.])t\(\s*'([^':]+)'(?!, \{ ns:)/g)) {
      for (const [language, locale] of Object.entries({ en, de, es, fr })) {
        if (![key, `${key}_one`].some((name) => typeof text(locale, name) === 'string')) missing.push(`${file} ${language}: ${key}`);
      }
    }
  }
  expect(missing).toEqual([]);
});
