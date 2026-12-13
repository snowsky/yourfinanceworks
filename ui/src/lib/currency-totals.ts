export type CurrencyTotals = Record<string, number>;

export function currencyTotals<T>(
  items: T[],
  currency: (item: T) => string,
  amount: (item: T) => number,
): CurrencyTotals {
  const totals: CurrencyTotals = Object.create(null);
  for (const item of items) {
    const code = currency(item).toUpperCase();
    totals[code] = (totals[code] ?? 0) + amount(item);
  }
  return totals;
}

export function formatTotals(totals: CurrencyTotals, empty = '0') {
  return Object.entries(totals).sort(([a], [b]) => a.localeCompare(b)).map(([currency, value]) => {
    try {
      return new Intl.NumberFormat(undefined, {
        style: 'currency', currency, currencyDisplay: 'code',
      }).format(value);
    } catch {
      return [currency, value.toFixed(2)].join(' ');
    }
  }).join(' · ') || empty;
}
