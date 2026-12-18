import React from 'react';
import { useTranslation } from 'react-i18next';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';

/** Format an amount in the currency the analytics endpoint totalled. */
export function formatAnalyticsAmount(amount: number, currency?: string): string {
  const code = currency || 'USD';
  try {
    return new Intl.NumberFormat(undefined, { style: 'currency', currency: code }).format(amount || 0);
  } catch {
    return `${(amount || 0).toFixed(2)} ${code}`;
  }
}

interface Props {
  value: string;
  currencies?: string[];
  onChange: (currency: string) => void;
}

/**
 * Expense analytics total one currency at a time (amounts in different
 * currencies are never added). Shown only when expenses use more than one.
 */
export const AnalyticsCurrencySelect: React.FC<Props> = ({ value, currencies, onChange }) => {
  const { t } = useTranslation();
  if (!currencies || currencies.length < 2) return null;
  return (
    <div className="flex items-center gap-2">
      <label className="text-sm font-medium">{t('expenses.analytics_currency')}:</label>
      <Select value={value} onValueChange={onChange}>
        <SelectTrigger className="w-[100px]" aria-label={t('expenses.analytics_currency')}>
          <SelectValue />
        </SelectTrigger>
        <SelectContent>
          {currencies.map((code) => (
            <SelectItem key={code} value={code}>{code}</SelectItem>
          ))}
        </SelectContent>
      </Select>
    </div>
  );
};
