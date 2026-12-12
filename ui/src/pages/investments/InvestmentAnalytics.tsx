import React from 'react';
import { useQuery } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router-dom';
import {
  Activity, BarChart3, PieChart, Target, TrendingUp,
  Filter, Calendar, Layers
} from 'lucide-react';
import { PageHeader, ContentSection } from '@/components/ui/professional-layout';
import { ProfessionalCard, MetricCard } from '@/components/ui/professional-card';
import { investmentApi } from '@/lib/api';
import { InvestmentLoadError } from '@/components/investments/InvestmentLoadError';

const InvestmentAnalytics: React.FC = () => {
  const { t } = useTranslation();

  const { data: analytics, isLoading, isFetching, refetch } = useQuery({
    queryKey: ['investments', 'aggregated-analytics', 'all'],
    queryFn: () => investmentApi.getAggregatedAnalytics(),
  });

  if (isLoading) {
    return (
      <div className="flex flex-col items-center justify-center p-12 min-h-[400px] space-y-4">
        <div className="animate-spin rounded-full h-12 w-12 border-b-2 border-primary"></div>
        <p className="text-muted-foreground animate-pulse font-medium">{t('Aggregating analytics across portfolios...')}</p>
      </div>
    );
  }

  if (!analytics) {
    return (
      <div className="space-y-4">
        <PageHeader title={t('Investment Analytics')} />
        <InvestmentLoadError
          message={t('Unable to load investment analytics.')}
          retry={() => void refetch()}
          isRetrying={isFetching}
        />
      </div>
    );
  }

  const allocation = Object.entries(analytics.asset_allocation ?? {});
  const topAssetClasses = [...allocation].sort((a, b) => b[1].value - a[1].value).slice(0, 3);

  const formatCurrency = (amount: number) => {
    return new Intl.NumberFormat('en-US', {
      style: 'currency',
      currency: 'USD',
    }).format(amount);
  };

  const formatPercentage = (percentage: number) => {
    return `${percentage >= 0 ? '+' : ''}${percentage.toFixed(2)}%`;
  };

  return (
    <div className="space-y-8 animate-in fade-in duration-700 pb-20">
      <PageHeader
        title={t('Investment Analytics')}
        description={t('Consolidated performance and allocation insights across your entire investment ecosystem.')}
        actions={
          <div className="flex flex-wrap gap-2">
            <Link
              to="/investments/cross-portfolio"
              className="inline-flex items-center gap-2 bg-background border border-border/50 rounded-xl px-4 py-2 text-sm font-medium shadow-sm hover:bg-primary hover:text-white hover:border-primary transition-all"
            >
              <Layers className="w-4 h-4" />
              <span>Cross-Portfolio</span>
            </Link>
            <div className="flex items-center gap-2 bg-background border border-border/50 rounded-xl px-4 py-2 text-sm font-medium shadow-sm">
              <Calendar className="w-4 h-4 text-primary" />
              <span>Inception - Present</span>
            </div>
            <div className="flex items-center gap-2 bg-background border border-border/50 rounded-xl px-4 py-2 text-sm font-medium shadow-sm">
              <Filter className="w-4 h-4 text-primary" />
              <span>All Portfolios</span>
            </div>
          </div>
        }
      />

      <ContentSection>
        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-6">
          <MetricCard
            title="Total Assets"
            value={formatCurrency(analytics?.total_value || 0)}
            icon={Activity}
            description="Combined value of all portfolios"
          />
          <MetricCard
            title="Aggregated Return"
            value={formatPercentage(analytics?.total_return_percentage || 0)}
            change={{
              value: analytics?.total_gain_loss || 0,
              type: (analytics?.total_gain_loss || 0) >= 0 ? 'increase' : 'decrease'
            }}
            icon={TrendingUp}
            variant={(analytics?.total_return_percentage || 0) >= 0 ? 'success' : 'danger'}
            description="Weighted performance across accounts"
          />
          <MetricCard
            title="Dividend Yield (LTM)"
            value={formatCurrency(analytics?.dividend_income_last_12_months || 0)}
            icon={Target}
            description="Income generated in the last 12 months"
          />
          <MetricCard
            title="Account Count"
            value={analytics?.portfolio_count || 0}
            icon={BarChart3}
            description="Active managed portfolios"
          />
        </div>
      </ContentSection>

      <div className="grid grid-cols-1 lg:grid-cols-3 gap-8">
        <div className="lg:col-span-2 space-y-8">
          <ProfessionalCard title={t('Asset Allocation')} variant="elevated" className="border-border/40">
            <div className="pt-6">
              {allocation.length > 0 ? (
                <div className="space-y-6">
                  {allocation.map(([assetClass, data]) => (
                    <div key={assetClass} className="space-y-2">
                      <div className="flex justify-between items-center text-sm">
                        <span className="font-bold uppercase tracking-wider text-xs">{assetClass}</span>
                        <span className="font-bold">{formatPercentage(data.percentage)}</span>
                      </div>
                      <div className="h-2 w-full bg-muted rounded-full overflow-hidden">
                        <div
                          className="h-full bg-primary transition-all duration-1000 ease-out shadow-[0_0_10px_rgba(var(--primary),0.3)]"
                          style={{ width: `${data.percentage}%` }}
                        />
                      </div>
                      <div className="flex justify-between items-center text-[10px] text-muted-foreground uppercase font-bold tracking-tighter">
                        <span>{data.holdings_count} {t('Holdings')}</span>
                        <span>{formatCurrency(data.value)}</span>
                      </div>
                    </div>
                  ))}
                </div>
              ) : (
                <div className="h-64 flex flex-col items-center justify-center bg-muted/10 rounded-2xl border-2 border-dashed border-border/50">
                  <PieChart className="w-12 h-12 text-muted-foreground opacity-20 mb-4" />
                  <p className="text-muted-foreground font-medium">{t('No allocation data available')}</p>
                </div>
              )}
            </div>
          </ProfessionalCard>

        </div>

        <div className="space-y-6">
          <ProfessionalCard title={t('Top Asset Classes')} className="border-border/40 overflow-hidden">
             <div className="space-y-2 mt-2">
               {topAssetClasses.map(([name, data]) => (
                 <div key={name} className="flex items-center justify-between p-3 rounded-xl hover:bg-muted/50 transition-colors">
                   <div className="flex items-center gap-3">
                     <div className="w-2 h-10 bg-primary rounded-full" />
                     <div className="space-y-0.5">
                       <p className="text-xs font-bold uppercase tracking-tighter">{name}</p>
                       <p className="text-[10px] text-muted-foreground">{data.holdings_count} active positions</p>
                     </div>
                   </div>
                   <div className="text-right">
                     <p className="text-sm font-bold">{formatPercentage(data.percentage)}</p>
                     <p className="text-[10px] text-muted-foreground">{formatCurrency(data.value)}</p>
                   </div>
                 </div>
               ))}
               {topAssetClasses.length === 0 && (
                 <p className="text-center py-8 text-muted-foreground text-sm italic">{t('No data to display')}</p>
               )}
             </div>
          </ProfessionalCard>
        </div>
      </div>
    </div>
  );
};

export default InvestmentAnalytics;
