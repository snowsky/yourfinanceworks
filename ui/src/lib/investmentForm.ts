import type { QueryClient } from '@tanstack/react-query';
import type { TFunction } from 'i18next';
import { todayDateString } from '@/lib/utils';

export type PortfolioType = 'taxable' | 'retirement' | 'business';

export interface PortfolioValues {
  name: string;
  portfolio_type: PortfolioType;
  currency: string;
}

export interface HoldingValues {
  security_symbol: string;
  security_name: string;
  security_type: string;
  asset_class: string;
  quantity: string;
  cost_basis: string;
  purchase_date: string;
  currency: string;
}

export interface Holding {
  id: number;
  portfolio_id: number;
  security_symbol: string;
  security_name?: string;
  security_type: string;
  asset_class: string;
  quantity: number;
  cost_basis: number;
  purchase_date: string;
  currency?: string;
  current_price?: number | null;
  price_updated_at?: string | null;
  imported_price?: number | null;
  imported_price_date?: string | null;
  is_closed: boolean;
  average_cost_per_share: number;
  current_value: number;
  unrealized_gain_loss: number;
  created_at: string;
  updated_at: string;
}

/** Message per field name. */
export type FieldErrors = Record<string, string>;
type Translate = TFunction<'investments'>;

export const SECURITY_TYPES = ['stock', 'bond', 'mutual_fund', 'etf', 'cash'] as const;
export const ASSET_CLASSES = ['stocks', 'bonds', 'cash', 'real_estate', 'commodities'] as const;

export const emptyHolding = (currency: string): HoldingValues => ({
  security_symbol: '',
  security_name: '',
  security_type: 'stock',
  asset_class: 'stocks',
  quantity: '',
  cost_basis: '',
  purchase_date: todayDateString(),
  currency,
});

export const toHoldingValues = (holding: Holding): HoldingValues => ({
  security_symbol: holding.security_symbol,
  security_name: holding.security_name || '',
  security_type: holding.security_type,
  asset_class: holding.asset_class,
  quantity: String(holding.quantity),
  cost_basis: String(holding.cost_basis),
  purchase_date: holding.purchase_date,
  currency: holding.currency || 'USD',
});

// The smallest amounts the server can store; anything below is rounded to zero.
const atLeast = (value: string, smallest: number) => Number(value) >= smallest;

export function validatePortfolio(values: PortfolioValues, t: Translate): FieldErrors {
  const name = values.name.trim();
  if (!name) return { name: t('errors.validation_portfolio_name_required') };
  if (name.length > 100) return { name: t('errors.validation_portfolio_name_length') };
  return {};
}

export function validateHolding(values: HoldingValues, t: Translate): FieldErrors {
  const errors: FieldErrors = {};
  const symbol = values.security_symbol.trim();
  if (!symbol) errors.security_symbol = t('errors.validation_holding_symbol_required');
  else if (symbol.length > 20) errors.security_symbol = t('errors.validation_symbol_length');
  if (values.security_name.trim().length > 200) errors.security_name = t('errors.validation_name_too_long');
  if (!atLeast(values.quantity, 0.00000001)) errors.quantity = t('form.quantity_invalid');
  if (!atLeast(values.cost_basis, 0.01)) errors.cost_basis = t('form.cost_invalid');
  if (!values.purchase_date) errors.purchase_date = t('form.date_required');
  else if (values.purchase_date > todayDateString()) errors.purchase_date = t('form.date_future');
  return errors;
}

export function validatePrice(price: string, t: Translate): FieldErrors {
  return atLeast(price, 0.000001) ? {} : { current_price: t('form.price_invalid') };
}

/** The request body. Amounts stay text, so no digit is lost on the way. */
export const toHoldingPayload = (values: HoldingValues) => ({
  ...values,
  security_symbol: values.security_symbol.trim(),
  security_name: values.security_name.trim(),
});

export function isChanged<T extends object>(values: T, saved: T): boolean {
  return (Object.keys(values) as (keyof T)[]).some((key) => values[key] !== saved[key]);
}

/** Per-field messages from a server refusal, for the fields the form shows. */
export function serverFieldErrors(error: unknown, fields: string[]): FieldErrors {
  const list = (error as { fieldErrors?: { loc?: unknown[]; msg?: string }[] } | null)?.fieldErrors ?? [];
  const errors: FieldErrors = {};
  for (const { loc, msg } of list) {
    const field = String(loc?.[loc.length - 1]);
    if (msg && fields.includes(field)) errors[field] = msg.replace('Value error, ', '');
  }
  return errors;
}

/** A position changes its portfolio's totals, and through them the overviews. */
export function refreshPortfolio(queryClient: QueryClient, portfolioId: number) {
  for (const queryKey of [
    ['holdings', portfolioId],
    ['holdings-price-status'],
    ['portfolio', portfolioId],
    ['portfolios'],
    ['investments'],
    ['cross-portfolio'],
    ['networth'],
  ]) {
    queryClient.invalidateQueries({ queryKey });
  }
}

/** A price per share: fund prices need four decimals, and prices below one more. */
export function formatPrice(price: number, currency: string | undefined, locale: string): string {
  return new Intl.NumberFormat(locale, {
    style: 'currency',
    currency: currency || 'USD',
    minimumFractionDigits: 2,
    maximumFractionDigits: Math.abs(price) < 1 ? 6 : 4,
  }).format(price);
}
