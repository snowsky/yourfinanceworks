import React, { useState, useEffect } from 'react';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import { CalendarIcon, TrendingUp, TrendingDown, DollarSign, Calendar, BarChart3, RefreshCw } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { expenseApi } from '@/lib/api';
import { Loader2 } from 'lucide-react';
import { format } from 'date-fns';
import { AnalyticsCurrencySelect, formatAnalyticsAmount } from './AnalyticsCurrencySelect';

interface ExpenseSummaryProps {
  className?: string;
}

interface SummaryData {
  period: {
    start_date: string;
    end_date: string;
    period_type: string;
  };
  currency: string;
  currencies: string[];
  current_period: {
    total_amount: number;
    total_count: number;
    average_amount: number;
  };
  previous_period?: {
    total_amount: number;
    total_count: number;
    average_amount: number;
  };
  changes?: {
    total_amount_change_percent: number | null;
    count_change_percent: number | null;
  };
  category_breakdown: Array<{
    category: string;
    amount: number;
    percentage: number;
  }>;
  daily_totals: Array<{
    date: string;
    amount: number;
  }>;
}

const ExpenseSummary: React.FC<ExpenseSummaryProps> = ({ className }) => {
  const { t } = useTranslation();
  const [summaryData, setSummaryData] = useState<SummaryData | null>(null);
  const [loading, setLoading] = useState(true);
  const [period, setPeriod] = useState('month');
  const [currency, setCurrency] = useState('');
  const [error, setError] = useState<string | null>(null);

  const loadSummary = async () => {
    try {
      setLoading(true);
      setError(null);
      const data = await expenseApi.getExpenseSummary({
        period,
        compare_with_previous: true,
        currency: currency || undefined,
      });
      setSummaryData(data as SummaryData);
    } catch (err) {
      console.error('Failed to load expense summary:', err);
      setError('Failed to load expense summary');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadSummary();
  }, [period, currency]);

  const formatCurrency = (amount: number) => formatAnalyticsAmount(amount, summaryData?.currency);

  const formatDate = (dateString: string) => {
    try {
      return format(new Date(dateString), 'MMM dd, yyyy');
    } catch {
      return dateString;
    }
  };

  if (loading) {
    return (
      <Card className={className}>
        <CardContent className="flex items-center justify-center p-8">
          <Loader2 className="h-6 w-6 animate-spin mr-2" />
          Loading expense summary...
        </CardContent>
      </Card>
    );
  }

  if (error) {
    return (
      <Card className={className}>
        <CardContent className="flex items-center justify-center p-8">
          <div className="text-center">
            <p className="text-destructive mb-4">{error}</p>
            <Button onClick={loadSummary} size="sm">
              <RefreshCw className="h-4 w-4 mr-2" />
              Try Again
            </Button>
          </div>
        </CardContent>
      </Card>
    );
  }

  if (!summaryData) return null;

  return (
    <div className={`space-y-6 ${className}`}>
      {/* Summary Cards */}
      <div className="grid grid-cols-1 md:grid-cols-4 gap-4">
        <Card className="bg-card border-border">
          <CardContent className="p-4">
            <div className="flex items-center justify-between">
              <div>
                <p className="text-sm font-medium text-muted-foreground">{t('expenses.total_expenses')}</p>
                <p className="text-2xl font-bold text-foreground">
                  {formatCurrency(summaryData.current_period.total_amount)}
                </p>
                {summaryData.changes?.total_amount_change_percent !== null && (
                  <div className="flex items-center gap-1 mt-1">
                    {summaryData.changes.total_amount_change_percent >= 0 ? (
                      <TrendingUp className="h-3 w-3 text-destructive" />
                    ) : (
                      <TrendingDown className="h-3 w-3 text-success" />
                    )}
                    <span className={`text-xs ${summaryData.changes.total_amount_change_percent >= 0 ? 'text-destructive' : 'text-success'}`}>
                      {Math.abs(summaryData.changes.total_amount_change_percent).toFixed(1)}%
                    </span>
                  </div>
                )}
              </div>
              <DollarSign className="h-8 w-8 text-primary" />
            </div>
          </CardContent>
        </Card>

        <Card className="bg-card border-border">
          <CardContent className="p-4">
            <div className="flex items-center justify-between">
              <div>
                <p className="text-sm font-medium text-muted-foreground">{t('expenses.total_transactions')}</p>
                <p className="text-2xl font-bold text-foreground">
                  {summaryData.current_period.total_count}
                </p>
                {summaryData.changes?.count_change_percent !== null && (
                  <div className="flex items-center gap-1 mt-1">
                    {summaryData.changes.count_change_percent >= 0 ? (
                      <TrendingUp className="h-3 w-3 text-destructive" />
                    ) : (
                      <TrendingDown className="h-3 w-3 text-success" />
                    )}
                    <span className={`text-xs ${summaryData.changes.count_change_percent >= 0 ? 'text-destructive' : 'text-success'}`}>
                      {Math.abs(summaryData.changes.count_change_percent).toFixed(1)}%
                    </span>
                  </div>
                )}
              </div>
              <BarChart3 className="h-8 w-8 text-primary" />
            </div>
          </CardContent>
        </Card>

        <Card className="bg-card border-border">
          <CardContent className="p-4">
            <div className="flex items-center justify-between">
              <div>
                <p className="text-sm font-medium text-muted-foreground">{t('expenses.average_expense')}</p>
                <p className="text-2xl font-bold text-foreground">
                  {formatCurrency(summaryData.current_period.average_amount)}
                </p>
              </div>
              <Calendar className="h-8 w-8 text-primary" />
            </div>
          </CardContent>
        </Card>

        <Card className="bg-card border-border">
          <CardContent className="p-4">
            <div className="flex items-center justify-between">
              <div>
                <p className="text-sm font-medium text-muted-foreground">{t('expenses.date_range')}</p>
                <p className="text-xs font-medium text-foreground">
                  {formatDate(summaryData.period.start_date)} - {formatDate(summaryData.period.end_date)}
                </p>
                <p className="text-xs text-muted-foreground mt-1 capitalize">
                  {summaryData.period.period_type} view
                </p>
              </div>
              <CalendarIcon className="h-8 w-8 text-primary" />
            </div>
          </CardContent>
        </Card>
      </div>

      {/* Controls */}
      <Card>
        <CardContent className="p-4">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-4">
              <div className="flex items-center gap-2">
                <label className="text-sm font-medium">Period:</label>
                <AnalyticsCurrencySelect
                  value={summaryData.currency}
                  currencies={summaryData.currencies}
                  onChange={setCurrency}
                />
                <Select value={period} onValueChange={setPeriod}>
                  <SelectTrigger className="w-[120px]">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="day">Daily</SelectItem>
                    <SelectItem value="week">Weekly</SelectItem>
                    <SelectItem value="month">Monthly</SelectItem>
                    <SelectItem value="quarter">Quarterly</SelectItem>
                    <SelectItem value="year">Yearly</SelectItem>
                  </SelectContent>
                </Select>
              </div>
            </div>
            <Button onClick={loadSummary} size="sm" variant="outline">
              <RefreshCw className="h-4 w-4 mr-2" />
              Refresh
            </Button>
          </div>
        </CardContent>
      </Card>

      {/* Category Breakdown */}
      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <BarChart3 className="h-5 w-5" />
            {t('expenses.expense_categories')}
          </CardTitle>
        </CardHeader>
        <CardContent>
          <div className="space-y-4">
            {summaryData.category_breakdown.map((category) => (
              <div key={category.category} className="flex items-center justify-between p-3 bg-muted rounded-lg">
                <div className="flex items-center gap-3">
                  <div className="w-3 h-3 bg-primary rounded-full"></div>
                  <div>
                    <p className="font-medium">{category.category}</p>
                    <p className="text-sm text-muted-foreground">
                      {category.percentage.toFixed(1)}% of total
                    </p>
                  </div>
                </div>
                <div className="text-right">
                  <p className="font-bold text-lg">{formatCurrency(category.amount)}</p>
                </div>
              </div>
            ))}
          </div>
        </CardContent>
      </Card>
    </div>
  );
};

export default ExpenseSummary;
