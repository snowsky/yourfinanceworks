import React, { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { ArrowDownRight, ArrowUpRight, Camera, Scale, Settings2 } from 'lucide-react';
import { Link } from 'react-router-dom';

import { networthApi } from '@/lib/api/networth';
import { useFeatures } from '@/contexts/FeatureContext';
import {
  ProfessionalCard,
  ProfessionalCardContent,
  ProfessionalCardHeader,
  ProfessionalCardTitle,
} from '@/components/ui/professional-card';
import { Button } from '@/components/ui/button';
import { Badge } from '@/components/ui/badge';
import { LiabilitiesDialog } from '@/components/networth/LiabilitiesDialog';
import {
  formatCurrency,
  monthOverMonthDelta,
} from '@/components/networth/networth-helpers';

export const NetWorthWidget: React.FC = () => {
  const { isFeatureEnabled } = useFeatures();
  const enabled = isFeatureEnabled('net_worth');
  const qc = useQueryClient();
  const [liabilitiesOpen, setLiabilitiesOpen] = useState(false);

  const summaryQuery = useQuery({
    queryKey: ['networth', 'summary'],
    queryFn: () => networthApi.summary(),
    enabled,
  });

  const historyQuery = useQuery({
    queryKey: ['networth', 'history'],
    queryFn: () => networthApi.history(12),
    enabled,
  });

  const snapshotMutation = useMutation({
    mutationFn: () => networthApi.snapshot(),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['networth'] });
    },
  });

  if (!enabled) return null;

  const summary = summaryQuery.data;
  const history = historyQuery.data?.points ?? [];
  const delta = monthOverMonthDelta(history);
  const isLoading = summaryQuery.isLoading || historyQuery.isLoading;
  const hasData = summary && summary.snapshot_date;

  return (
    <>
      <ProfessionalCard data-tour="dashboard-net-worth">
        <ProfessionalCardHeader className="flex flex-row flex-wrap items-center justify-between gap-3">
          <ProfessionalCardTitle className="text-lg flex items-center gap-2">
            <Scale className="h-4 w-4 text-info" />
            Net Worth
            <Link
              to="/finances?tab=networth"
              className="text-xs font-normal text-muted-foreground hover:text-foreground"
            >
              View all
            </Link>
          </ProfessionalCardTitle>
          <div className="flex flex-wrap items-center gap-2">
            <Button
              size="sm"
              variant="outline"
              onClick={() => setLiabilitiesOpen(true)}
            >
              <Settings2 className="h-3 w-3 mr-1" />
              Liabilities
            </Button>
            <Button
              size="sm"
              onClick={() => snapshotMutation.mutate()}
              disabled={snapshotMutation.isPending}
            >
              <Camera className="h-3 w-3 mr-1" />
              {snapshotMutation.isPending ? 'Snapshotting…' : 'Snapshot now'}
            </Button>
          </div>
        </ProfessionalCardHeader>
        <ProfessionalCardContent>
          {isLoading ? (
            <div className="text-sm text-muted-foreground">Loading…</div>
          ) : !hasData ? (
            <div className="text-sm text-muted-foreground">
              No snapshot yet. Click <strong>Snapshot now</strong> to capture
              your current balances.
            </div>
          ) : (
            <div className="space-y-4">
              <div className="flex items-baseline justify-between flex-wrap gap-2">
                <div>
                  <div className="text-3xl font-semibold">
                    {formatCurrency(summary.net_worth, summary.currency)}
                  </div>
                  <div className="text-xs text-muted-foreground">
                    as of {summary.snapshot_date}
                    {summary.unconverted_currencies?.length
                      ? ` · excludes ${summary.unconverted_currencies.join(', ')} (no exchange rate)`
                      : ''}
                  </div>
                </div>
                {delta.pct !== null && history.length > 1 ? (
                  <Badge
                    className={
                      delta.direction === 'up'
                        ? 'bg-success/10 text-success'
                        : delta.direction === 'down'
                          ? 'bg-destructive/10 text-destructive'
                          : 'bg-muted text-muted-foreground'
                    }
                  >
                    {delta.direction === 'up' ? (
                      <ArrowUpRight className="h-3 w-3 mr-1" />
                    ) : delta.direction === 'down' ? (
                      <ArrowDownRight className="h-3 w-3 mr-1" />
                    ) : null}
                    {delta.delta >= 0 ? '+' : ''}
                    {formatCurrency(delta.delta, summary.currency)} ({delta.pct.toFixed(1)}%)
                  </Badge>
                ) : null}
              </div>

              {history.length > 1 ? (
                <div className="h-24">
                  <ResponsiveContainer width="100%" height="100%">
                    <LineChart data={history}>
                      <XAxis dataKey="snapshot_date" hide />
                      <YAxis hide domain={['dataMin', 'dataMax']} />
                      <Tooltip
                        formatter={(value: number) => formatCurrency(value, summary.currency)}
                        labelFormatter={(label) => `Date: ${label}`}
                        contentStyle={{
                          fontSize: 12,
                          backgroundColor: 'hsl(var(--popover))',
                          color: 'hsl(var(--popover-foreground))',
                          border: '1px solid hsl(var(--border))',
                          borderRadius: 'var(--radius)',
                        }}
                      />
                      <Line
                        type="monotone"
                        dataKey="net_worth"
                        stroke={`hsl(var(--${delta.direction === 'down' ? 'destructive' : 'success'}))`}
                        strokeWidth={2}
                        dot={false}
                      />
                    </LineChart>
                  </ResponsiveContainer>
                </div>
              ) : null}

              <div className="grid grid-cols-3 gap-2 text-xs break-words *:min-w-0">
                <div>
                  <div className="text-muted-foreground">Bank</div>
                  <div className="font-medium">
                    {formatCurrency(summary.bank_total, summary.currency)}
                  </div>
                </div>
                <div>
                  <div className="text-muted-foreground">Investments</div>
                  <div className="font-medium">
                    {formatCurrency(summary.investment_total, summary.currency)}
                  </div>
                </div>
                <div>
                  <div className="text-muted-foreground">Liabilities</div>
                  <div className="font-medium text-outflow">
                    -{formatCurrency(summary.liability_total, summary.currency)}
                  </div>
                </div>
              </div>
            </div>
          )}
        </ProfessionalCardContent>
      </ProfessionalCard>

      <LiabilitiesDialog
        open={liabilitiesOpen}
        onClose={() => setLiabilitiesOpen(false)}
      />
    </>
  );
};
