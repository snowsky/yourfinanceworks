import * as React from 'react';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { Badge } from '@/components/ui/badge';
import { TrendingUp, DollarSign, Calendar, CreditCard } from 'lucide-react';
import { useTranslation } from 'react-i18next';

interface CurrencyTotal {
  currency: string;
  amount: number;
  count: number;
  average: number;
}

// `currency` and `totals_by_currency` are absent in chart data saved in older
// chat messages; those were always single-currency USD-formatted.
interface PaymentChartData {
  timeline: Array<{ date: string; amount: number; currency?: string }>;
  by_method: Array<{ method: string; amount: number; currency?: string }>;
  summary: {
    total_amount: number | null;
    total_payments: number;
    average_amount: number | null;
    totals_by_currency?: CurrencyTotal[];
    date_range: {
      earliest: string | null;
      latest: string | null;
    };
  };
}

interface PaymentChartsProps {
  chartData: PaymentChartData;
}

const LEGACY_CURRENCY = 'USD';

const PaymentCharts: React.FC<PaymentChartsProps> = ({ chartData }) => {
  const { t } = useTranslation();

  const totals: CurrencyTotal[] = chartData.summary.totals_by_currency ?? [{
    currency: LEGACY_CURRENCY,
    amount: chartData.summary.total_amount ?? 0,
    count: chartData.summary.total_payments,
    average: chartData.summary.average_amount ?? 0,
  }];
  const totalFor = (currency: string) => totals.find((x) => x.currency === currency)?.amount ?? 0;
  const share = (amount: number, currency: string) => {
    const total = totalFor(currency);
    return total > 0 ? (amount / total) * 100 : 0;
  };

  const formatCurrency = (amount: number, currency: string = LEGACY_CURRENCY) => {
    try {
      return new Intl.NumberFormat(undefined, { style: 'currency', currency }).format(amount);
    } catch {
      return `${amount.toFixed(2)} ${currency}`;
    }
  };

  const formatDate = (dateString: string) => {
    // Dates are calendar days (YYYY-MM-DD); format in UTC so they don't shift.
    return new Date(dateString).toLocaleDateString(undefined, {
      year: 'numeric',
      month: 'short',
      day: 'numeric',
      timeZone: 'UTC',
    });
  };

  const getMethodIcon = (method: string) => {
    switch (method.toLowerCase()) {
      case 'credit_card':
      case 'card':
        return <CreditCard className="h-4 w-4" />;
      case 'cash':
        return <DollarSign className="h-4 w-4" />;
      case 'check':
      case 'bank_transfer':
        return <TrendingUp className="h-4 w-4" />;
      default:
        return <Calendar className="h-4 w-4" />;
    }
  };

  const getMethodColor = (method: string) => {
    switch (method.toLowerCase()) {
      case 'credit_card':
      case 'card':
        return 'bg-primary/10 text-primary';
      case 'cash':
        return 'bg-success/10 text-success';
      case 'check':
      case 'bank_transfer':
        return 'bg-accent/10 text-accent';
      default:
        return 'bg-muted text-muted-foreground';
    }
  };

  return (
    <div className="space-y-4 w-full">
      {/* Summary Cards - Grid optimized for chat width (2 cols) */}
      <div className="grid grid-cols-2 gap-3">
        <Card className="bg-card border-border shadow-none">
          <CardContent className="p-3">
            <div className="flex items-start justify-between">
              <div>
                <p className="text-xs font-medium text-muted-foreground">Total Amount</p>
                {totals.map((x) => (
                  <p key={x.currency} className="text-lg font-bold text-foreground mt-1">
                    {formatCurrency(x.amount, x.currency)}
                  </p>
                ))}
              </div>
              <div className="bg-primary/10 p-1.5 rounded-full shrink-0">
                <DollarSign className="h-4 w-4 text-primary" />
              </div>
            </div>
          </CardContent>
        </Card>

        <Card className="bg-card border-border shadow-none">
          <CardContent className="p-3">
            <div className="flex items-start justify-between">
              <div>
                <p className="text-xs font-medium text-muted-foreground">Total Payments</p>
                <p className="text-lg font-bold text-foreground mt-1">
                  {chartData.summary.total_payments}
                </p>
              </div>
              <div className="bg-primary/10 p-1.5 rounded-full shrink-0">
                <TrendingUp className="h-4 w-4 text-primary" />
              </div>
            </div>
          </CardContent>
        </Card>

        <Card className="bg-card border-border shadow-none">
          <CardContent className="p-3">
            <div className="flex items-start justify-between">
              <div>
                <p className="text-xs font-medium text-muted-foreground">Average</p>
                {totals.map((x) => (
                  <p key={x.currency} className="text-lg font-bold text-foreground mt-1">
                    {formatCurrency(x.average, x.currency)}
                  </p>
                ))}
              </div>
              <div className="bg-primary/10 p-1.5 rounded-full shrink-0">
                <Calendar className="h-4 w-4 text-primary" />
              </div>
            </div>
          </CardContent>
        </Card>

        <Card className="bg-card border-border shadow-none">
          <CardContent className="p-3">
            <div className="flex items-start justify-between">
              <div className="min-w-0">
                <p className="text-xs font-medium text-muted-foreground">Date Range</p>
                <p className="text-[10px] sm:text-xs font-medium text-foreground mt-1 truncate">
                  {chartData.summary.date_range.earliest && chartData.summary.date_range.latest
                    ? `${new Date(chartData.summary.date_range.earliest).toLocaleDateString(undefined, { month: 'numeric', day: 'numeric' })} - ${new Date(chartData.summary.date_range.latest).toLocaleDateString(undefined, { month: 'numeric', day: 'numeric', year: '2-digit' })}`
                    : 'N/A'}
                </p>
              </div>
              <div className="bg-primary/10 p-1.5 rounded-full shrink-0 ml-1">
                <Calendar className="h-4 w-4 text-primary" />
              </div>
            </div>
          </CardContent>
        </Card>
      </div>

      {/* Payment Methods Chart */}
      <div className="bg-card/50 border border-border/20 backdrop-blur-sm rounded-xl overflow-hidden">
        <div className="px-4 py-3 border-b border-border/50 flex items-center gap-2">
          <CreditCard className="h-4 w-4 text-muted-foreground" />
          <h3 className="font-semibold text-sm">{t('dashboard.paymentMethodsDistribution')}</h3>
        </div>
        <div className="p-3">
          <div className="space-y-2">
            {chartData.by_method.map((method) => {
              const currency = method.currency ?? LEGACY_CURRENCY;
              const pct = share(method.amount, currency);
              return (
              <div key={`${method.method}-${currency}`} className="flex items-center justify-between p-2.5 bg-card/60 rounded-lg border border-border/50">
                <div className="flex items-center gap-2">
                  <div className={`p-1.5 rounded-md ${getMethodColor(method.method)}`}>
                    {getMethodIcon(method.method)}
                  </div>
                  <div>
                    <p className="font-medium capitalize text-xs">
                      {method.method.replace('_', ' ')}
                    </p>
                    <div className="w-24 h-1.5 bg-muted rounded-full mt-1 overflow-hidden">
                      <div
                        className="h-full rounded-full"
                        style={{ backgroundColor: "hsl(var(--chart-1))", width: `${pct}%` }}
                      />
                    </div>
                  </div>
                </div>
                <div className="text-right">
                  <p className="font-bold text-xs">{formatCurrency(method.amount, currency)}</p>
                  <p className="text-[10px] text-muted-foreground">{pct.toFixed(0)}%</p>
                </div>
              </div>
              );
            })}
          </div>
        </div>
      </div>

      {/* Timeline Chart - simplified for chat */}
      {chartData.timeline.length > 0 && (
        <div className="bg-card/50 border border-border/20 backdrop-blur-sm rounded-xl overflow-hidden">
          <div className="px-4 py-3 border-b border-border/50 flex items-center gap-2">
            <TrendingUp className="h-4 w-4 text-muted-foreground" />
            <h3 className="font-semibold text-sm">Recent Activity</h3>
          </div>
          <div className="p-3 max-h-[200px] overflow-y-auto custom-scrollbar">
            <div className="space-y-2">
              {chartData.timeline.slice(-5).reverse().map((item) => (
                <div key={`${item.date}-${item.currency ?? LEGACY_CURRENCY}`} className="flex items-center justify-between text-xs py-1">
                  <span className="text-muted-foreground">{formatDate(item.date)}</span>
                  <span className="font-medium">{formatCurrency(item.amount, item.currency ?? LEGACY_CURRENCY)}</span>
                </div>
              ))}
            </div>
          </div>
        </div>
      )}
    </div>
  );
};

export default PaymentCharts;