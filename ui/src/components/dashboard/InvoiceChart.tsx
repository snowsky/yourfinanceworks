import React, { useState, useEffect } from "react";
import { BarChart, Bar, XAxis, YAxis, Tooltip, ResponsiveContainer, CartesianGrid, Legend } from "recharts";
import { Loader2 } from "lucide-react";
import { invoiceApi, Invoice } from "@/lib/api";
import { toast } from "sonner";
import { useTranslation } from "react-i18next";
import { fetchAllInvoices } from "./invoiceChartData";

export function InvoiceChart({ refreshKey = 0 }: { refreshKey?: number }) {
  const { t } = useTranslation();
  const [error, setError] = useState(false);
  const [retryKey, setRetryKey] = useState(0);
  const [chartData, setChartData] = useState<Array<Record<string, string | number>>>([]);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    const fetchInvoices = async () => {
      setLoading(true);
      try {
        const invoices = await fetchAllInvoices(invoiceApi.getInvoices);
        prepareChartData(invoices);
        setError(false);
      } catch (error) {
        console.error("Failed to fetch invoices for chart:", error);
        setError(true);
        toast.error(t("dashboard.chart.load_failed", "Failed to load invoice data for chart"));
      } finally {
        setLoading(false);
      }
    };
    
    fetchInvoices();
  }, [refreshKey, retryKey, t]);

  const prepareChartData = (invoiceData: Invoice[]) => {

    
    // Group invoices by currency and month
    const chartDataByCurrency = new Map<string, Map<string, { paid: number; pending: number; partiallyPaid: number }>>();

    // Initialize chart data for the last 6 months for each currency
    const months = [];
    const today = new Date();
    
    for (let i = 0; i < 6; i++) {
      // Calculate target month and year more reliably
      let targetMonth = today.getMonth() - 5 + i;
      let targetYear = today.getFullYear();
      
      // Handle year boundary crossing
      while (targetMonth < 0) {
        targetMonth += 12;
        targetYear -= 1;
      }
      
      // Create date with first day of target month to avoid day overflow issues
      const month = new Date(targetYear, targetMonth, 1);
      const monthName = month.toLocaleString('default', { month: 'short' });
      const year = month.getFullYear().toString().slice(2);
      const label = `${monthName} '${year}`;
      months.push(label);
    }
    


    // Process invoices and group by currency
    invoiceData.forEach(invoice => {
      const currency = invoice.currency || 'USD';
      const invoiceDate = new Date(invoice.date || invoice.created_at);
      if (isNaN(invoiceDate.getTime())) return;

      const month = new Date(invoiceDate.getFullYear(), invoiceDate.getMonth(), 1);
      const monthName = month.toLocaleString('default', { month: 'short' });
      const year = month.getFullYear().toString().slice(2);
      const label = `${monthName} '${year}`;

      if (!chartDataByCurrency.has(currency)) {
        chartDataByCurrency.set(currency, new Map());
        // Initialize all months for this currency
        months.forEach(monthLabel => {
          chartDataByCurrency.get(currency)!.set(monthLabel, { paid: 0, pending: 0, partiallyPaid: 0 });
        });
      }

      const currencyData = chartDataByCurrency.get(currency)!;
      if (currencyData.has(label)) {
        const currentData = currencyData.get(label)!;
        if (invoice.status === 'paid') {
          currentData.paid += invoice.amount;
        } else if (invoice.status === 'partially_paid') {
          currentData.partiallyPaid += (invoice.paid_amount || 0);
          currentData.pending += (invoice.amount - (invoice.paid_amount || 0));
        } else if (invoice.status === 'pending' || invoice.status === 'overdue') {
          currentData.pending += invoice.amount;
        }
        currencyData.set(label, currentData);
      }
    });

    // Convert to chart data format with currency information
    const finalChartData = months.map(monthName => {
      const monthData: Record<string, string | number> = { name: monthName };
      
      chartDataByCurrency.forEach((currencyData, currency) => {
        const data = currencyData.get(monthName) || { paid: 0, pending: 0, partiallyPaid: 0 };
        monthData[`paid_${currency}`] = parseFloat(data.paid.toFixed(2));
        monthData[`pending_${currency}`] = parseFloat(data.pending.toFixed(2));
        monthData[`partiallyPaid_${currency}`] = parseFloat(data.partiallyPaid.toFixed(2));
      });
      
      return monthData;
    });
    
    setChartData(finalChartData);
  };

  return (
    <div className="w-full h-full flex flex-col">
      {loading ? (
        <div className="flex-1 flex justify-center items-center">
          <Loader2 className="h-6 w-6 animate-spin text-muted-foreground" />
        </div>
      ) : error ? (
        <div role="alert" className="text-sm text-destructive"><p>{t("dashboard.chart.load_failed", "Failed to load invoice data for chart")}</p><button type="button" className="underline mt-2" onClick={() => setRetryKey(key => key + 1)}>{t("common.retry", "Retry")}</button></div>
      ) : (
        <div className="flex-1 min-h-0">
          <div className="h-72"><ResponsiveContainer width="100%" height="100%">
              <BarChart
                data={chartData}
                margin={{
                  top: 5,
                  right: 30,
                  left: 20,
                  bottom: 25,
                }}
              >
                <CartesianGrid strokeDasharray="3 3" stroke="hsl(var(--chart-grid))" />
                <XAxis dataKey="name" tick={{ fontSize: 12 }} />
                <YAxis 
                  tick={{ fontSize: 12 }} 

                />
                <Legend />
                <Tooltip
                  contentStyle={{
                    backgroundColor: "hsl(var(--popover))",
                    color: "hsl(var(--popover-foreground))",
                    border: "1px solid hsl(var(--border))",
                    borderRadius: "var(--radius)",
                    boxShadow: "0 2px 8px rgba(0, 0, 0, 0.15)",
                  }}
                  formatter={(value, name, props) => {
                    // Extract currency from dataKey (e.g., "paid_USD" -> "USD")
                    const dataKey = props.dataKey as string;
                    const currency = dataKey.split('_')[1] || 'USD';
                    const category = dataKey.split('_')[0];
                    
                  let categoryName = '';
                    if (category === 'paid') {
                    categoryName = t('dashboard.chart.paid', 'Paid');
                    } else if (category === 'partiallyPaid') {
                    categoryName = t('dashboard.chart.partially_paid', 'Partially paid');
                    } else if (category === 'pending') {
                    categoryName = t('dashboard.chart.pending', 'Pending');
                  } else {
                    categoryName = name; // Fallback
                  }
                    
                    // Format currency with symbol
                    const symbols: { [key: string]: string } = {
                      'USD': '$',
                      'EUR': '€',
                      'GBP': '£',
                      'CAD': 'C$',
                      'AUD': 'A$',
                      'JPY': '¥',
                      'CHF': 'CHF',
                      'CNY': '¥',
                      'INR': '₹',
                      'BRL': 'R$',
                      'BTC': '₿',
                      'ETH': 'Ξ',
                      'XRP': 'XRP',
                      'SOL': '◎'
                    };
                    
                    const symbol = symbols[currency.toUpperCase()] || currency;
                    const formattedValue = `${symbol}${Number(value).toLocaleString(undefined, {minimumFractionDigits: 2, maximumFractionDigits: 2})}`;
                    
                    return [formattedValue, categoryName];
                }}
                />
                {Array.from(new Set((chartData || []).flatMap(item => 
                  Object.keys(item || {}).filter(key => key.startsWith('paid_') || key.startsWith('pending_') || key.startsWith('partiallyPaid_'))
                    .map(key => key.split('_')[1])
                ))).map((currency, currencyIndex) => {
                  // Semantic, theme-driven series colors; currencies are
                  // distinguished by opacity so every theme stays on-palette.
                  const seriesColors = {
                    paid: "hsl(var(--chart-1))",
                    partiallyPaid: "hsl(var(--chart-2))",
                    pending: "hsl(var(--chart-3))",
                  };
                  const CURRENCY_OPACITIES = [1, 0.78, 0.6, 0.45, 0.34];
                  const fillOpacity =
                    CURRENCY_OPACITIES[currencyIndex % CURRENCY_OPACITIES.length];

                  return (
                    <React.Fragment key={currency}>
                      <Bar
                        dataKey={`paid_${currency}`}
                        name={`${t('dashboard.chart.paid', 'Paid')} (${currency})`}
                        fill={seriesColors.paid}
                        fillOpacity={fillOpacity}
                        radius={[4, 4, 0, 0]}
                        stackId={`stack_${currency}`}
                      />
                      <Bar
                        dataKey={`partiallyPaid_${currency}`}
                        name={`${t('dashboard.chart.partially_paid', 'Partially paid')} (${currency})`}
                        fill={seriesColors.partiallyPaid}
                        fillOpacity={fillOpacity}
                        radius={[4, 4, 0, 0]}
                        stackId={`stack_${currency}`}
                      />
                      <Bar
                        dataKey={`pending_${currency}`}
                        name={`${t('dashboard.chart.pending', 'Pending')} (${currency})`}
                        fill={seriesColors.pending}
                        fillOpacity={fillOpacity}
                        radius={[4, 4, 0, 0]}
                        stackId={`stack_${currency}`}
                      />
                    </React.Fragment>
                  );
                })}
              </BarChart>
            </ResponsiveContainer></div>
            <details className="mt-4"><summary className="cursor-pointer text-sm font-medium">{t('dashboard.chart.show_data', 'View chart data')}</summary>
            <div className="overflow-x-auto mt-4">
              <table className="w-full text-sm text-left">
                <caption className="text-left font-medium mb-2">{t('dashboard.chart.data_table', 'Invoice totals by month and currency')}</caption>
                <thead><tr><th scope="col">{t('dashboard.chart.month', 'Month')}</th><th scope="col">{t('dashboard.chart.currency', 'Currency')}</th><th scope="col">{t('dashboard.chart.paid', 'Paid')}</th><th scope="col">{t('dashboard.chart.partially_paid', 'Partially paid')}</th><th scope="col">{t('dashboard.chart.pending', 'Pending')}</th></tr></thead>
                <tbody>{chartData.flatMap(row => Array.from(new Set(Object.keys(row).filter(key => key.startsWith('paid_')).map(key => key.slice(5)))).map(currency => (
                  <tr key={`${row.name}-${currency}`}><th scope="row">{row.name}</th><td>{currency}</td><td>{row[`paid_${currency}`]}</td><td>{row[`partiallyPaid_${currency}`]}</td><td>{row[`pending_${currency}`]}</td></tr>
                )))}</tbody>
              </table>
            </div></details>
          </div>
        )}
    </div>
  );
}
