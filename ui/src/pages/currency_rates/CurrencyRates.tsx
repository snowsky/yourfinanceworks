/**
 * Currency Rates Page
 *
 * A sample plugin page that demonstrates:
 *  1. Calling a plugin API endpoint from the frontend
 *  2. Using a 3rd-party external service (open.er-api.com) via the backend
 *  3. Showing the user whether data is live or from a static fallback
 *  4. A simple currency conversion calculator
 *
 * How the data flow works
 * -----------------------
 *
 *   [Browser]
 *      │  GET /api/v1/currency-rates?base=USD
 *      ▼
 *   [Plugin Router — api/plugins/currency_rates/router.py]
 *      │  1. Check module-level cache (1 h TTL)
 *      │  2. If stale → fetch https://open.er-api.com/v6/latest/USD
 *      │  3. If fetch fails → use FALLBACK_RATES (hardcoded static dict)
 *      ▼
 *   [Response JSON]
 *      { base, source: "live"|"fallback", fetched_at, rates: {...} }
 *      │
 *      ▼
 *   [This page — renders conversion calculator & source badge]
 *
 * Why go via the backend instead of calling the API directly from the browser?
 * ---------------------------------------------------------------------------
 *  • CORS: open.er-api.com doesn't allow arbitrary browser origins.
 *  • Caching: one server-side cache entry serves all users; avoids hammering
 *    the free tier rate limit (1,500 req/month).
 *  • Security: keeps the API URL and any future API key server-side.
 */

import React, { useState, useEffect } from 'react';
import { apiRequest } from '@/lib/api';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import { Badge } from '@/components/ui/badge';
import { RefreshCw, Wifi, WifiOff, ArrowRight, Info } from 'lucide-react';
import { Button } from '@/components/ui/button';
import {
  Tooltip,
  TooltipContent,
  TooltipProvider,
  TooltipTrigger,
} from '@/components/ui/tooltip';

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

interface RatesResponse {
  base: string;
  source: 'live' | 'fallback';
  fetched_at: number;
  rates: Record<string, number>;
}

const COMMON_CURRENCIES = ['USD', 'EUR', 'GBP', 'JPY', 'CAD', 'AUD', 'CHF', 'CNY', 'HKD', 'SGD', 'INR', 'BRL'];

// ---------------------------------------------------------------------------
// Component
// ---------------------------------------------------------------------------

const CurrencyRates: React.FC = () => {
  const [response, setResponse] = useState<RatesResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [refreshCount, setRefreshCount] = useState(0);

  const [base, setBase] = useState('USD');
  const [amount, setAmount] = useState<number>(100);
  const [targetCurrency, setTargetCurrency] = useState('EUR');

  useEffect(() => {
    let active = true;
    setLoading(true);
    setError(null);

    void apiRequest<RatesResponse>(`/currency-rates?base=${base}`)
      .then(result => {
        if (!active) return;
        if (result.base !== base) {
          setError('The server returned rates for a different base currency.');
          return;
        }
        setResponse(result);
      })
      .catch((err: unknown) => {
        if (active) setError(err instanceof Error ? err.message : 'Failed to fetch rates');
      })
      .finally(() => {
        if (active) setLoading(false);
      });

    return () => { active = false; };
  }, [base, refreshCount]);

  // ---------------------------------------------------------------------------
  // Derived values
  // ---------------------------------------------------------------------------
  const data = !error && response?.base === base ? response : null;
  const rate = loading ? null : (data?.rates[targetCurrency] ?? null);
  const converted = rate !== null ? (amount * rate).toFixed(4) : null;

  const fetchedAt = data?.fetched_at
    ? data.fetched_at > 0
      ? new Date(data.fetched_at * 1000).toLocaleString()
      : 'Static fallback'
    : null;

  const availableCurrencies = [
    ...new Set([...COMMON_CURRENCIES, base, targetCurrency, ...Object.keys(response?.rates ?? {})]),
  ].sort();

  // ---------------------------------------------------------------------------
  // Render
  // ---------------------------------------------------------------------------
  return (
    <TooltipProvider>
      <div className="max-w-3xl mx-auto p-6 space-y-6">

        {/* ── Header ── */}
        <div>
          <h1 className="text-2xl font-bold tracking-tight">Currency Rates</h1>
          <p className="text-muted-foreground mt-1">
            Live exchange rates for invoicing in multiple currencies.
          </p>
        </div>

        {/* ── How it works ── */}
        <Card className="border-primary/30 bg-primary/10">
          <CardHeader className="pb-2">
            <CardTitle className="flex items-center gap-2 text-sm font-semibold text-primary">
              <Info className="h-4 w-4" />
              How this plugin works
            </CardTitle>
          </CardHeader>
          <CardContent className="text-sm text-primary space-y-2">
            <p>
              This is a <strong>sample plugin</strong> that demonstrates how YourFinanceWORKS plugins
              can integrate with third-party services.
            </p>
            <ol className="list-decimal list-inside space-y-1 ml-1">
              <li>
                Your browser calls <code className="bg-primary/10 px-1 rounded text-xs">/api/v1/currency-rates</code> on <em>this server</em> — not the external API directly.
              </li>
              <li>
                The plugin's backend checks a <strong>1-hour server-side cache</strong>. If stale, it
                fetches fresh rates from{' '}
                <a href="https://open.er-api.com" target="_blank" rel="noopener noreferrer"
                   className="underline hover:no-underline">open.er-api.com</a>{' '}
                (free, no API key).
              </li>
              <li>
                If the external service is <strong>unreachable</strong>, the plugin automatically
                falls back to a set of hardcoded static rates so you're never left with a broken page.
              </li>
              <li>
                The <strong>source badge</strong> below always tells you whether you're seeing live
                or fallback data.
              </li>
            </ol>
            <p className="text-xs mt-2 opacity-75">
              This proxy pattern keeps external API calls server-side: it avoids browser CORS issues,
              protects any future API keys, and reduces calls against free-tier rate limits.
            </p>
          </CardContent>
        </Card>

        {/* ── Status bar ── */}
        <div className="flex flex-wrap items-center gap-3 text-sm text-muted-foreground">
            {data?.source === 'live' ? (
              <Badge variant="outline" className="text-success border-success/30 gap-1">
                <Wifi className="h-3 w-3" /> Live rates
              </Badge>
            ) : data?.source === 'fallback' && (
              <Tooltip>
                <TooltipTrigger asChild>
                  <Badge variant="outline" className="text-warning border-warning/30 gap-1 cursor-help">
                    <WifiOff className="h-3 w-3" /> Fallback rates
                  </Badge>
                </TooltipTrigger>
                <TooltipContent>
                  The live API was unreachable. Showing approximate static rates.
                </TooltipContent>
              </Tooltip>
            )}
            {fetchedAt && <span className="text-xs">Updated: {fetchedAt}</span>}
            <Button
              variant="ghost"
              size="sm"
              className="ml-auto h-7 gap-1 text-xs"
              onClick={() => setRefreshCount(count => count + 1)}
              disabled={loading}
            >
              <RefreshCw className={`h-3 w-3 ${loading ? 'motion-safe:animate-spin' : ''}`} />
              Refresh
            </Button>
        </div>

        {error && (
          <p role="alert" className="text-sm text-destructive bg-destructive/10 rounded p-3">{error}</p>
        )}

        {/* ── Converter ── */}
        <Card>
          <CardHeader>
            <CardTitle className="text-base">Converter</CardTitle>
            <CardDescription>Enter an amount and pick currencies to convert.</CardDescription>
          </CardHeader>
          <CardContent className="space-y-4">
            <div className="grid grid-cols-1 items-center gap-3 sm:grid-cols-[minmax(0,1fr)_auto_minmax(0,1fr)]">

              {/* From */}
              <div className="space-y-1">
                <label htmlFor="currency-amount" className="text-xs text-muted-foreground font-medium">From amount</label>
                <div className="flex gap-2">
                  <Input
                    id="currency-amount"
                    type="number"
                    min={0}
                    value={amount}
                    onChange={e => setAmount(parseFloat(e.target.value) || 0)}
                    className="min-w-0 flex-1"
                  />
                  <Select value={base} onValueChange={setBase}>
                    <SelectTrigger aria-label="From currency" className="w-20 shrink-0">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      {availableCurrencies.map(c => (
                        <SelectItem key={c} value={c}>{c}</SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </div>
              </div>

              <ArrowRight aria-hidden="true" className="mt-5 hidden h-4 w-4 text-muted-foreground sm:block" />

              {/* To */}
              <div className="space-y-1">
                <label htmlFor="converted-amount" className="text-xs text-muted-foreground font-medium">Converted amount</label>
                <div className="flex gap-2">
                  <output id="converted-amount" htmlFor="currency-amount" className="flex min-w-0 flex-1 items-center break-all rounded-md border bg-muted px-3 font-mono text-sm">
                    {loading ? '…' : (converted ?? '—')}
                  </output>
                  <Select value={targetCurrency} onValueChange={setTargetCurrency}>
                    <SelectTrigger aria-label="To currency" className="w-20 shrink-0">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      {availableCurrencies.map(c => (
                        <SelectItem key={c} value={c}>{c}</SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </div>
              </div>
            </div>

            {rate !== null && (
              <p className="text-xs text-muted-foreground">
                1 {base} = {rate} {targetCurrency}
              </p>
            )}
          </CardContent>
        </Card>

        {/* ── Rate table ── */}
        {data && (
          <Card>
            <CardHeader>
              <CardTitle className="text-base">Common rates (base: {data.base})</CardTitle>
            </CardHeader>
            <CardContent>
              <div className="grid grid-cols-2 sm:grid-cols-3 gap-2">
                {COMMON_CURRENCIES.filter(c => c !== data.base && data.rates[c]).map(c => (
                  <div key={c} className="flex justify-between items-center px-3 py-2 rounded-md bg-muted/50 text-sm">
                    <span className="font-medium">{c}</span>
                    <span className="font-mono text-muted-foreground">{data.rates[c]?.toFixed(4)}</span>
                  </div>
                ))}
              </div>
            </CardContent>
          </Card>
        )}
      </div>
    </TooltipProvider>
  );
};

export default CurrencyRates;
