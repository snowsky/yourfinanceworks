import { formatTotals } from '@/lib/currency-totals';
import React, { useState, useEffect, useRef } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { loadPluginTranslations, arePluginTranslationsLoaded } from '@/i18n';
import {
  TrendingUp, TrendingDown, PieChart, Plus, BarChart3, Calendar,
  Wallet, Target, Activity, Archive, Trash2, RotateCcw,
  Search, List, Grid, ChevronDown, ChevronUp, RefreshCw,
  MoreHorizontal, Eye, Filter, LayoutGrid, Layers
} from 'lucide-react';
import { CardContent, CardDescription, CardHeader, CardTitle, Card } from '@/components/ui/card';
import { Button } from '@/components/ui/button';
import { Badge } from '@/components/ui/badge';
import { Input } from '@/components/ui/input';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table';
import {
  DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger
} from '@/components/ui/dropdown-menu';
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from '@/components/ui/collapsible';
import {
  AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent,
  AlertDialogDescription, AlertDialogFooter, AlertDialogHeader, AlertDialogTitle
} from '@/components/ui/alert-dialog';
import { PageHeader, ContentSection, EmptyState } from '@/components/ui/professional-layout';
import { ProfessionalCard, MetricCard } from '@/components/ui/professional-card';
import { ProfessionalButton } from '@/components/ui/professional-button';
import { canPerformActions, isAdmin } from '@/utils/auth';
import { investmentApi, InvestmentPortfolio, DeletedPortfolio } from '@/lib/api';
import { toast } from 'sonner';
import { cn, formatDate } from '@/lib/utils';

const InvestmentDashboard: React.FC = () => {
  const { t } = useTranslation('investments');
  const canEdit = canPerformActions();
  const canErase = isAdmin();
  const queryClient = useQueryClient();
  const [searchParams, setSearchParams] = useSearchParams();
  const [translationsReady, setTranslationsReady] = useState(false);

  // Ensure plugin translations are loaded
  useEffect(() => {
    const loadTranslations = async () => {
      if (!arePluginTranslationsLoaded('investments')) {
        try {
          await loadPluginTranslations('investments');
          console.log('Investment translations loaded on page mount');
          setTranslationsReady(true);
        } catch (error) {
          console.warn('Failed to load investment translations:', error);
          setTranslationsReady(true); // Still mark as ready to avoid infinite loading
        }
      } else {
        setTranslationsReady(true);
      }
    };

    loadTranslations();
  }, []);

  const positiveInteger = (key: string, fallback: number) => {
    const value = Number(searchParams.get(key));
    return Number.isSafeInteger(value) && value > 0 ? value : fallback;
  };
  const page = positiveInteger('page', 1);
  const pageSize = Math.min(200, positiveInteger('pageSize', 12));
  const typeFilter = searchParams.get('type') || 'all';
  const labelFilter = searchParams.get('label') || '';
  const searchQuery = searchParams.get('search') || '';
  const viewMode = searchParams.get('view') === 'table' ? 'table' : 'grid';
  const updateParams = (changes: Record<string, string>, replace = false) => {
    setSearchParams(previous => {
      const next = new URLSearchParams(previous);
      for (const [key, value] of Object.entries(changes)) {
        if (value) next.set(key, value);
        else next.delete(key);
      }
      return next;
    }, { replace });
  };
  const setViewMode = (view: string) => updateParams({ view });
  const setPage = (value: number) => updateParams({ page: String(value) });
  const [selectedPortfolio, setSelectedPortfolio] = useState<InvestmentPortfolio | null>(null);

  // Recycle Bin State
  const [showRecycleBin, setShowRecycleBin] = useState(false);
  const [recycleBinPage, setRecycleBinPage] = useState(1);
  const [recycleBinPageSize] = useState(10);
  const prevDeletedCount = useRef<number>(0);

  // Confirmation dialog state
  const [deleteId, setDeleteId] = useState<number | null>(null);
  const [permanentDeleteId, setPermanentDeleteId] = useState<number | null>(null);
  const [emptyBinDialogOpen, setEmptyBinDialogOpen] = useState(false);

  const {
    data: portfolioData,
    isLoading: portfoliosLoading,
    isFetching: portfoliosFetching,
    refetch: refetchPortfolios
  } = useQuery({
    queryKey: ['portfolios', page, pageSize, typeFilter, labelFilter, searchQuery.trim()],
    queryFn: () => investmentApi.list({
      skip: (page - 1) * pageSize,
      limit: pageSize,
      portfolio_type: typeFilter === 'all' ? undefined : typeFilter,
      search: searchQuery.trim() || undefined,
      label: labelFilter || undefined
    }),
  });

  const portfolios = portfolioData?.items ?? [];
  const totalPortfolios = portfolioData?.total ?? 0;

  // Fetch deleted portfolios
  const {
    data: deletedData,
    isLoading: recycleBinLoading,
    refetch: refetchDeleted
  } = useQuery({
    queryKey: ['portfolios', 'deleted', recycleBinPage, recycleBinPageSize],
    queryFn: () => investmentApi.getDeleted((recycleBinPage - 1) * recycleBinPageSize, recycleBinPageSize),
  });

  const deletedPortfolios = deletedData?.items || [];
  const totalDeletedCount = deletedData?.total || 0;

  // Auto-close recycle bin if it becomes empty
  useEffect(() => {
    if (showRecycleBin && totalDeletedCount === 0 && prevDeletedCount.current > 0) {
      setShowRecycleBin(false);
    }
    prevDeletedCount.current = totalDeletedCount;
  }, [showRecycleBin, totalDeletedCount]);

  // Handle Portfolio Actions
  const handleDelete = async (id: number) => {
    try {
      await investmentApi.delete(id);
      toast.success(t('portfolio.portfolio_deleted_successfully'));
      queryClient.invalidateQueries({ queryKey: ['portfolios'] });
    } catch (error: any) {
      const message = error instanceof Error ? error.message : t('portfolio.failed_to_delete_portfolio');
      // If the message is a generic code or contains "Error:", it's already processed by api.ts
      toast.error(message);
    } finally {
      setDeleteId(null);
    }
  };

  const handleRestore = async (id: number) => {
    try {
      await investmentApi.restore(id);
      toast.success(t('portfolio.portfolio_restored_successfully'));
      queryClient.invalidateQueries({ queryKey: ['portfolios'] });
    } catch (error: any) {
      const message = error instanceof Error ? error.message : t('portfolio.failed_to_restore_portfolio');
      toast.error(message);
    }
  };

  const handlePermanentDelete = async (id: number) => {
    try {
      await investmentApi.permanentDelete(id);
      toast.success(t('portfolio.portfolio_permanently_deleted'));
      queryClient.invalidateQueries({ queryKey: ['portfolios'] });
    } catch (error: any) {
      const message = error instanceof Error ? error.message : t('portfolio.failed_to_delete_permanently');
      toast.error(message);
    } finally {
      setPermanentDeleteId(null);
    }
  };

  const handleEmptyBin = async () => {
    try {
      await investmentApi.emptyRecycleBin();
      toast.success(t('portfolio.recycle_bin_emptied_successfully'));
      queryClient.invalidateQueries({ queryKey: ['portfolios'] });
    } catch (error: any) {
      const message = error instanceof Error ? error.message : t('portfolio.failed_to_empty_recycle_bin');
      toast.error(message);
    } finally {
      setEmptyBinDialogOpen(false);
    }
  };

  const formatPercentage = (percentage: number) => {
    return `${percentage >= 0 ? '+' : ''}${percentage.toFixed(2)}%`;
  };

  // Amounts can arrive as text, which would compare letter by letter
  const isLoss = (portfolio: InvestmentPortfolio) => Number(portfolio.total_value) < Number(portfolio.total_cost);

  const getPortfolioTypeColor = (type: string) => {
    switch (type) {
      case 'taxable': return 'bg-primary/10 text-primary border-primary/20';
      case 'retirement': return 'bg-success/10 text-success border-success/20';
      case 'business': return 'bg-warning/10 text-warning border-warning/20';
      default: return 'bg-muted text-muted-foreground border-border';
    }
  };

  const getPortfolioTypeLabel = (type: string) => {
    switch (type) {
      case 'taxable': return t('portfolio.type_taxable');
      case 'retirement': return t('portfolio.type_retirement');
      case 'business': return t('portfolio.type_business');
      default: return type.charAt(0).toUpperCase() + type.slice(1);
    }
  };

  // Fetch aggregated analytics
  const {
    data: aggregatedData,
  } = useQuery({
    queryKey: ['portfolios', 'analytics', typeFilter],
    queryFn: () => investmentApi.getAggregatedAnalytics(typeFilter === 'all' ? undefined : typeFilter),
  });

  const groups = Object.entries(aggregatedData?.by_currency ?? {});
  const metric = (field: 'total_value' | 'total_gain_loss') => {
    if (!aggregatedData) return '—';
    if (groups.length) return formatTotals(Object.fromEntries(groups.map(([code, group]) => [code, group[field]])));
    // Legacy analytics do not identify the denomination of unseen portfolios.
    if (aggregatedData.portfolio_count === 0) return '0';
    if (portfolios.length !== aggregatedData.portfolio_count || new Set(portfolios.map(p => p.currency)).size !== 1) return '—';
    return formatTotals({ [portfolios[0].currency]: aggregatedData[field] });
  };
  const returns = groups.length
    ? groups.map(([code, group]) => [code, formatPercentage(group.total_return_percentage)].join(' ')).join(' · ')
    : aggregatedData && metric('total_value') !== '—' ? formatPercentage(aggregatedData.total_return_percentage) : '—';

  const totalPages = Math.max(1, Math.ceil(totalPortfolios / pageSize));
  useEffect(() => {
    if (!portfolioData || page <= totalPages) return;
    const next = new URLSearchParams(searchParams);
    next.set('page', String(totalPages));
    setSearchParams(next, { replace: true });
  }, [portfolioData, page, totalPages, searchParams, setSearchParams]);

  if (!translationsReady) {
    return (
      <div className="flex flex-col items-center justify-center p-12 min-h-[400px] space-y-4">
        <div className="animate-spin rounded-full h-12 w-12 border-b-2 border-primary"></div>
        <p className="text-muted-foreground animate-pulse font-medium">{t('translation:common.loading')}</p>
      </div>
    );
  }

  return (
    <div className="space-y-8 animate-in fade-in duration-700 pb-20">
      {/* Hero Header - Refined to match Expenses page */}
      <div className="bg-gradient-to-r from-primary/10 via-primary/5 to-transparent rounded-2xl border border-primary/20 p-4 sm:p-8 backdrop-blur-sm">
        <div className="flex flex-col gap-4 lg:flex-row lg:items-center lg:justify-between">
          <div className="space-y-2">
            <h1 className="break-words text-3xl sm:text-4xl font-bold tracking-tight">{t('portfolio.investment_portfolio')}</h1>
            <p className="text-lg text-muted-foreground">{t('portfolio.track_wealth_performance')}</p>
          </div>
          <div className="flex flex-wrap gap-3 items-center justify-end">
            <ProfessionalButton
              variant="outline"
              size="default"
              onClick={() => refetchPortfolios()}
              className="bg-background/50 border-border/50 backdrop-blur-sm hover:bg-background hover:text-foreground transition-colors"
            >
              <RefreshCw className={cn("w-4 h-4 mr-2", portfoliosFetching && "animate-spin")} />
              {t('portfolio.refresh')}
            </ProfessionalButton>
            <ProfessionalButton
              variant="outline"
              className="bg-background/50 border-border/50 backdrop-blur-sm hover:bg-background hover:text-foreground transition-colors"
              onClick={() => setShowRecycleBin(!showRecycleBin)}
            >
              <Trash2 className="w-4 h-4 mr-2" />
              {t('portfolio.recycle_bin')}
              {totalDeletedCount > 0 && (
                <Badge variant="destructive" className="ml-2 h-5 w-5 p-0 flex items-center justify-center rounded-full text-[10px]">
                  {totalDeletedCount}
                </Badge>
              )}
            </ProfessionalButton>
            <ProfessionalButton
              asChild
              variant="outline"
              className="bg-background/50 border-border/50 backdrop-blur-sm hover:bg-background hover:text-foreground transition-colors"
            >
              <Link to="/investments/analytics">
                <BarChart3 className="w-4 h-4 mr-2" />
                {t('portfolio.analytics')}
              </Link>
            </ProfessionalButton>
            {canEdit && (
              <ProfessionalButton asChild variant="default" className="shadow-lg shadow-primary/20 font-bold px-6">
                <Link to="/investments/portfolio/new">
                  <Plus className="w-4 h-4 mr-2" />
                  {t('portfolio.new_portfolio')}
                </Link>
              </ProfessionalButton>
            )}
          </div>
        </div>
      </div>

      {/* Recycle Bin Collapsible Section - Match Expenses Style */}
      <Collapsible open={showRecycleBin} onOpenChange={setShowRecycleBin}>
        <CollapsibleContent>
          <ProfessionalCard className="slide-in mb-8 border-l-4 border-l-destructive overflow-hidden bg-card/50 backdrop-blur-sm" variant="elevated">
            <div className="absolute top-0 right-0 w-40 h-40 bg-destructive/5 rounded-full -mr-20 -mt-20 blur-3xl"></div>
            <div className="relative space-y-6 p-6">
              <div className="flex items-center justify-between">
                <div className="flex items-center gap-4">
                  <div className="p-3 rounded-xl bg-destructive/10 border border-destructive/20 shadow-sm">
                    <Trash2 className="h-6 w-6 text-destructive" />
                  </div>
                  <div>
                    <h3 className="font-bold text-xl tracking-tight">{t('portfolio.recycle_bin')}</h3>
                    <p className="text-sm text-muted-foreground flex items-center">
                      <Trash2 className="h-3 w-3 mr-1 opacity-60" />
                      {totalDeletedCount} {t('portfolio.items_found')} • {t('portfolio.restore_or_permanently_erase')}
                    </p>
                  </div>
                </div>
                {canErase && totalDeletedCount > 0 && (
                  <Button
                    variant="outline"
                    size="sm"
                    className="text-destructive hover:bg-destructive/10 hover:text-destructive border-destructive/30 hover:border-destructive font-semibold rounded-xl"
                    onClick={() => setEmptyBinDialogOpen(true)}
                  >
                    <Trash2 className="h-4 w-4 mr-2" />
                    {t('portfolio.empty_bin')}
                  </Button>
                )}
              </div>

              <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
                {recycleBinLoading ? (
                  <div className="col-span-full flex items-center justify-center py-12">
                    <RefreshCw className="h-8 w-8 animate-spin text-muted-foreground" />
                  </div>
                ) : deletedPortfolios.length === 0 ? (
                  <div className="col-span-full flex flex-col items-center justify-center py-12 text-center space-y-3 bg-muted/20 rounded-2xl border-2 border-dashed border-border/50">
                    <div className="h-12 w-12 rounded-full bg-muted/30 flex items-center justify-center">
                      <Archive className="h-6 w-6 text-muted-foreground/30" />
                    </div>
                    <div>
                      <h4 className="font-bold">{t('portfolio.your_bin_is_empty')}</h4>
                      <p className="text-xs text-muted-foreground">{t('portfolio.deleted_portfolios_will_appear_here')}</p>
                    </div>
                  </div>
                ) : (
                  deletedPortfolios.map((portfolio) => (
                    <div
                      key={portfolio.id}
                      className="flex flex-col p-4 rounded-xl bg-background/50 border border-border/50 hover:border-primary/20 transition-all hover:shadow-md group"
                    >
                      <div className="flex items-start justify-between mb-3">
                        <div className="space-y-1">
                          <h4 className="font-bold text-sm tracking-tight">{portfolio.name}</h4>
                          <Badge variant="outline" className={cn("text-[9px] h-4 rounded-md uppercase", getPortfolioTypeColor(portfolio.portfolio_type))}>
                            {getPortfolioTypeLabel(portfolio.portfolio_type)}
                          </Badge>
                        </div>
                        <div className="flex gap-1">
                          {canEdit && (
                            <Button
                              variant="ghost"
                              size="icon"
                              className="h-9 w-9 rounded-lg hover:bg-primary/10 hover:text-primary"
                              onClick={() => handleRestore(portfolio.id)}
                              title={t('portfolio.restore')}
                              aria-label={t('portfolio.restore')}
                            >
                              <RotateCcw className="h-3.5 w-3.5" />
                            </Button>
                          )}
                          {canErase && (
                            <Button
                              variant="ghost"
                              size="icon"
                              className="h-9 w-9 rounded-lg hover:bg-destructive/10 hover:text-destructive"
                              onClick={() => setPermanentDeleteId(portfolio.id)}
                              title={t('portfolio.delete_permanently')}
                              aria-label={t('portfolio.delete_permanently')}
                            >
                              <Trash2 className="h-3.5 w-3.5" />
                            </Button>
                          )}
                        </div>
                      </div>
                      <div className="mt-auto pt-3 border-t border-border/10 flex items-center justify-between">
                        <span className="text-[10px] text-muted-foreground font-medium">
                          {t('portfolio.deleted_on')} {new Date(portfolio.updated_at || '').toLocaleDateString()}
                        </span>
                        <div className="flex items-center gap-1 text-[10px] font-bold text-foreground/70">
                          {formatTotals({ [portfolio.currency || 'USD']: portfolio.total_value || 0 })}
                        </div>
                      </div>
                    </div>
                  ))
                )}
              </div>

              {totalDeletedCount > recycleBinPageSize && (
                <div className="pt-4 border-t border-border/10 flex justify-between items-center">
                  <span className="text-xs text-muted-foreground">{t('translation:common.page_of', { current: recycleBinPage, total: Math.ceil(totalDeletedCount / recycleBinPageSize) })}</span>
                  <div className="flex gap-2">
                    <Button variant="ghost" size="sm" className="h-8 rounded-xl px-4" disabled={recycleBinPage === 1} onClick={() => setRecycleBinPage(p => p - 1)}>
                      {t('translation:common.previous')}
                    </Button>
                    <Button variant="ghost" size="sm" className="h-8 rounded-xl px-4" disabled={deletedPortfolios.length < recycleBinPageSize} onClick={() => setRecycleBinPage(p => p + 1)}>
                      {t('translation:common.next')}
                    </Button>
                  </div>
                </div>
              )}
            </div>
          </ProfessionalCard>
        </CollapsibleContent>
      </Collapsible>

      {/* Metric Cards - Detailed Overview */}
      <ContentSection>
        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-6">
          <MetricCard
            title={t('portfolio.total_value')}
            value={metric('total_value')}
            icon={Wallet}
            description={t('portfolio.total_market_value')}
          />
          <MetricCard
            title={t('portfolio.total_return')}
            value={returns}
            icon={TrendingUp}
            description={t('portfolio.total_return_description')}
            variant={groups.length > 1 || !aggregatedData ? 'default' : aggregatedData.total_return_percentage >= 0 ? 'success' : 'danger'}
          />
          <MetricCard
            title={t('portfolio.holdings_count')}
            value={portfolios.reduce((acc, p) => acc + (p.holdings_count || 0), 0)}
            icon={Target}
            description={t('portfolio.currently_tracked_securities')}
          />
          <MetricCard
            title={t('portfolio.total_gain_loss')}
            value={metric('total_gain_loss')}
            icon={TrendingUp}
            description={t('portfolio.total_gain_loss_description')}
            variant={groups.length > 1 || !aggregatedData ? 'default' : aggregatedData.total_gain_loss >= 0 ? 'success' : 'danger'}
          />
        </div>
      </ContentSection>

      {/* Main Content Area */}
      <ContentSection>
        <div className="space-y-6">
          {/* Filter Bar */}
          <div className="flex flex-col lg:flex-row gap-4 items-center justify-between bg-card/50 backdrop-blur-sm p-4 rounded-2xl border border-border/50 shadow-sm">
            <div className="flex min-w-0 flex-1 flex-wrap items-center gap-3 w-full">
              <div className="relative w-full lg:flex-1 lg:min-w-48 lg:max-w-md group">
                <Search className="absolute left-3 top-1/2 -translate-y-1/2 h-4 w-4 text-muted-foreground group-focus-within:text-primary transition-colors" />
                <Input
                  placeholder={t('portfolio.search_portfolios_placeholder')}
                  className="pl-10 h-10 bg-background/50 border-border/50 focus-visible:ring-primary/20 focus-visible:border-primary transition-all rounded-xl"
                  value={searchQuery}
                  onChange={(e) => updateParams({ search: e.target.value, page: '' }, true)}
                />
              </div>

              <Select value={typeFilter} onValueChange={type => updateParams({ type, page: '' })}>
                <SelectTrigger aria-label={t('portfolio.type_filter')} className="w-[180px] h-10 rounded-xl bg-background/50 border-border/50">
                  <div className="flex items-center gap-2">
                    <Filter className="w-4 h-4 text-muted-foreground" />
                    <SelectValue placeholder={t('portfolio.all_types')} />
                  </div>
                </SelectTrigger>
                <SelectContent className="rounded-xl border-border/50 shadow-xl">
                  <SelectItem value="all">{t('portfolio.all_types')}</SelectItem>
                  <SelectItem value="taxable">{t('portfolio.type_taxable')}</SelectItem>
                  <SelectItem value="retirement">{t('portfolio.type_retirement')}</SelectItem>
                  <SelectItem value="business">{t('portfolio.type_business')}</SelectItem>
                </SelectContent>
              </Select>
            </div>

            <div className="flex items-center gap-2 bg-background/50 p-1.5 rounded-xl border border-border/50 shadow-inner">
              <Button
                variant={viewMode === 'grid' ? 'secondary' : 'ghost'}
                size="sm"
                className={cn(
                  "h-8 px-3 rounded-lg font-medium transition-all duration-200",
                  viewMode === 'grid' && "bg-card shadow-sm text-primary"
                )}
                onClick={() => setViewMode('grid')}
              >
                <LayoutGrid className="h-4 w-4 mr-2" />
                {t('portfolio.grid_view')}
              </Button>
              <Button
                variant={viewMode === 'table' ? 'secondary' : 'ghost'}
                size="sm"
                className={cn(
                  "h-8 px-3 rounded-lg font-medium transition-all duration-200",
                  viewMode === 'table' && "bg-card shadow-sm text-primary"
                )}
                onClick={() => setViewMode('table')}
              >
                <List className="h-4 w-4 mr-2" />
                {t('portfolio.table_view')}
              </Button>
            </div>
          </div>

          {/* Table/Grid View */}
          {portfoliosLoading ? (
            <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-6">
              {[1, 2, 3, 4, 5, 6].map((i) => (
                <div key={i} className="h-48 rounded-2xl bg-muted/50 animate-pulse border border-border/50 shadow-sm"></div>
              ))}
            </div>
          ) : portfolios.length === 0 ? (
            <EmptyState
              title={t('portfolio.no_portfolios')}
              description={searchQuery || typeFilter !== 'all'
                ? t('portfolio.no_matching_portfolios')
                : t('portfolio.no_portfolios_yet')}
              icon={<PieChart className="w-12 h-12" />}
              action={searchQuery || typeFilter !== 'all' ? (
                <Button variant="outline" onClick={() => updateParams({ search: '', type: '', label: '', page: '' })}>
                  {t('portfolio.clear_filters')}
                </Button>
              ) : canEdit ? (
                <Button asChild>
                  <Link to="/investments/portfolio/new">
                    <Plus className="w-4 h-4 mr-2" />
                    {t('portfolio.create_your_first_portfolio')}
                  </Link>
                </Button>
              ) : undefined}
            />
          ) : viewMode === 'grid' ? (
            <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-6">
              {portfolios.map((portfolio) => (
                <ProfessionalCard
                  key={portfolio.id}
                  variant="elevated"
                  interactive
                  className="group relative overflow-hidden border-border/40 hover:border-primary/30"
                >
                  <div className="absolute top-0 right-0 p-4">
                    <DropdownMenu>
                      <DropdownMenuTrigger asChild>
                        <Button variant="ghost" size="icon" aria-label={t('common.actions_for', { ns: 'translation', name: portfolio.name })} className="h-8 w-8 rounded-full bg-background/80 backdrop-blur-sm border border-border/50">
                          <MoreHorizontal className="h-4 w-4" />
                        </Button>
                      </DropdownMenuTrigger>
                      <DropdownMenuContent align="end" className="rounded-xl border-border/50 shadow-xl w-48">
                        <DropdownMenuItem asChild className="cursor-pointer rounded-lg m-1">
                          <Link to={`/investments/portfolio/${portfolio.id}`}>
                            <Eye className="w-4 h-4 mr-2 opacity-60" /> {t('portfolio.view_details')}
                          </Link>
                        </DropdownMenuItem>
                        <DropdownMenuItem asChild className="cursor-pointer rounded-lg m-1">
                          <Link to={`/investments/portfolio/${portfolio.id}/performance`}>
                            <BarChart3 className="w-4 h-4 mr-2 opacity-60" /> {t('portfolio.analytics')}
                          </Link>
                        </DropdownMenuItem>
                        {canEdit && (
                          <DropdownMenuItem
                            className="cursor-pointer text-destructive focus:text-destructive rounded-lg m-1"
                            onClick={() => setDeleteId(portfolio.id)}
                          >
                            <Trash2 className="w-4 h-4 mr-2 opacity-60" /> {t('portfolio.delete')}
                          </DropdownMenuItem>
                        )}
                      </DropdownMenuContent>
                    </DropdownMenu>
                  </div>

                  <CardHeader className="p-6">
                    <div className="flex items-center justify-between mb-4">
                      <div className="p-2 rounded-xl bg-primary/5 text-primary group-hover:bg-primary group-hover:text-primary-foreground transition-all duration-300 shadow-sm border border-primary/10">
                        <Wallet className="w-5 h-5" />
                      </div>
                      <Badge variant="outline" className={cn("px-2.5 py-0.5 rounded-full border border-border/50 font-medium", getPortfolioTypeColor(portfolio.portfolio_type))}>
                        {getPortfolioTypeLabel(portfolio.portfolio_type)}
                      </Badge>
                    </div>
                    <div>
                      <CardTitle className="text-xl font-bold group-hover:text-primary transition-colors line-clamp-1">{portfolio.name}</CardTitle>
                      <CardDescription className="flex items-center mt-1 text-muted-foreground">
                        <Calendar className="w-3.5 h-3.5 mr-1.5 opacity-60" />
                        {portfolio.created_at
                          ? t('portfolio.added_on', { date: new Date(portfolio.created_at).toLocaleDateString() })
                          : t('portfolio.unknown_date')}
                      </CardDescription>
                    </div>
                  </CardHeader>
                  <CardContent className="p-6 pt-0">
                    <div className="flex items-end justify-between mt-2">
                      <div>
                        <p className="text-xs font-semibold text-muted-foreground uppercase tracking-wider mb-1">{t('portfolio.total_value')}</p>
                        <p className="text-2xl font-bold tracking-tight">{formatTotals({ [portfolio.currency || 'USD']: portfolio.total_value || 0 })}</p>
                      </div>
                      <div className="text-right">
                        <div className={cn("flex items-center justify-end gap-1 font-semibold mb-1", isLoss(portfolio) ? "text-destructive" : "text-success")}>
                          {portfolio.total_cost && portfolio.total_value ? (
                            <>
                              {isLoss(portfolio) ? <TrendingDown className="w-4 h-4" /> : <TrendingUp className="w-4 h-4" />}
                              <span>{formatPercentage(((portfolio.total_value - portfolio.total_cost) / portfolio.total_cost) * 100)}</span>
                            </>
                          ) : (
                            <span className="text-muted-foreground">{t('portfolio.no_performance_data')}</span>
                          )}
                        </div>
                        <p className="text-xs text-muted-foreground font-medium">{portfolio.holdings_count || 0} {t('portfolio.holdings_count')}</p>
                      </div>
                    </div>

                    <div className="mt-6 pt-6 border-t border-border/30">
                      <ProfessionalButton
                        asChild
                        variant="outline"
                        className="w-full rounded-xl font-semibold shadow-sm border-secondary/30 text-foreground hover:bg-primary hover:text-primary-foreground group-hover:bg-primary group-hover:text-primary-foreground group-hover:border-primary transition-all duration-300"
                      >
                        <Link to={`/investments/portfolio/${portfolio.id}`}>
                          {t('portfolio.manage_portfolio')}
                        </Link>
                      </ProfessionalButton>
                    </div>
                  </CardContent>
                </ProfessionalCard>
              ))}
            </div>
          ) : (
            <Card className="overflow-hidden border-border/50 shadow-lg rounded-2xl">
              <Table>
                <TableHeader className="bg-muted/30">
                  <TableRow className="hover:bg-transparent border-border/50">
                    <TableHead className="py-4 pl-6 font-semibold">{t('portfolio.portfolio_name')}</TableHead>
                    <TableHead className="font-semibold">{t('portfolio.type')}</TableHead>
                    <TableHead className="font-semibold">{t('portfolio.holdings_count')}</TableHead>
                    <TableHead className="text-right font-semibold">{t('portfolio.value')}</TableHead>
                    <TableHead className="text-right pr-6 font-semibold">{t('portfolio.actions')}</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {portfolios.map((portfolio) => (
                    <TableRow key={portfolio.id} className="group hover:bg-primary/5 transition-colors border-border/50">
                      <TableCell className="py-4 pl-6">
                        <div className="flex items-center gap-3">
                          <div className="p-2 rounded-lg bg-primary/5 text-primary group-hover:bg-primary group-hover:text-primary-foreground transition-colors">
                            <Wallet className="w-4 h-4" />
                          </div>
                          <span className="font-bold text-base">{portfolio.name}</span>
                        </div>
                      </TableCell>
                      <TableCell>
                        <Badge variant="outline" className={cn("rounded-full border border-border/50 font-medium", getPortfolioTypeColor(portfolio.portfolio_type))}>
                          {getPortfolioTypeLabel(portfolio.portfolio_type)}
                        </Badge>
                      </TableCell>
                      <TableCell>
                        <div className="flex items-center text-muted-foreground font-medium">
                          <LayoutGrid className="w-3.5 h-3.5 mr-1.5 opacity-60" />
                          {portfolio.holdings_count || 0} {t('portfolio.securities')}
                        </div>
                      </TableCell>
                      <TableCell className="text-right">
                        <div className="font-bold text-base tracking-tight">
                          {formatTotals({ [portfolio.currency || 'USD']: portfolio.total_value || 0 })}
                        </div>
                        {portfolio.total_cost && portfolio.total_value ? (
                          <div className={cn("text-[10px] font-bold", isLoss(portfolio) ? "text-destructive" : "text-success")}>
                            {formatPercentage(((portfolio.total_value - portfolio.total_cost) / portfolio.total_cost) * 100)}
                          </div>
                        ) : null}
                      </TableCell>
                      <TableCell className="text-right pr-6">
                        <div className="flex items-center justify-end gap-1">
                          <ProfessionalButton variant="ghost" size="icon" className="h-9 w-9 rounded-xl hover:bg-primary/10 hover:text-primary" asChild>
                            <Link to={`/investments/portfolio/${portfolio.id}`} aria-label={t('portfolio.view_details')}>
                              <Eye className="w-4 h-4" />
                            </Link>
                          </ProfessionalButton>
                          <ProfessionalButton variant="ghost" size="icon" className="h-9 w-9 rounded-xl hover:bg-primary/10 hover:text-primary" asChild>
                            <Link to={`/investments/portfolio/${portfolio.id}/performance`} aria-label={t('portfolio.analytics')}>
                              <BarChart3 className="w-4 h-4" />
                            </Link>
                          </ProfessionalButton>
                          {canEdit && (
                            <ProfessionalButton
                              variant="ghost"
                              size="icon"
                              className="h-9 w-9 rounded-xl hover:bg-destructive/10 hover:text-destructive"
                              aria-label={t('portfolio.delete')}
                              onClick={() => setDeleteId(portfolio.id)}
                            >
                              <Trash2 className="w-4 h-4" />
                            </ProfessionalButton>
                          )}
                        </div>
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </Card>
          )}

          {/* Pagination */}
          {totalPages > 1 && (
            <div className="flex flex-wrap gap-3 items-center justify-between bg-card/50 p-4 rounded-2xl border border-border/50 shadow-sm mt-6">
              <p className="text-sm text-muted-foreground font-medium">
                {t('portfolio.showing_portfolios', { shown: portfolios.length, total: totalPortfolios })}
              </p>
              <nav aria-label={t('portfolio.investment_portfolio')} className="flex flex-wrap items-center gap-3">
                <Button variant="outline" disabled={page === 1} onClick={() => setPage(page - 1)}>
                  {t('translation:common.previous')}
                </Button>
                <span aria-live="polite">{page} / {totalPages}</span>
                <Button variant="outline" disabled={page === totalPages} onClick={() => setPage(page + 1)}>
                  {t('translation:common.next')}
                </Button>
              </nav>
            </div>
          )}
        </div>
      </ContentSection>


      {/* Quick Actions Footer */}
      <ContentSection>
        <div className="mt-8">
          <h2 className="text-2xl font-bold mb-6 tracking-tight flex items-center gap-2">
            <Target className="w-6 h-6 text-primary" />
            {t('portfolio.strategic_actions')}
          </h2>
          <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-6">
            {canEdit && (
              <ProfessionalCard variant="elevated" className="group p-6 hover:border-primary/40 transition-colors">
                <Link to="/investments/portfolio/new" className="flex flex-col gap-4">
                  <div className="p-3 rounded-2xl bg-primary/10 text-primary w-fit group-hover:bg-primary group-hover:text-primary-foreground transition-all shadow-sm">
                    <Plus className="w-6 h-6" />
                  </div>
                  <div>
                    <h3 className="font-bold text-lg mb-1 group-hover:text-primary transition-colors">{t('portfolio.expand_portfolio')}</h3>
                    <p className="text-sm text-muted-foreground leading-relaxed">{t('portfolio.expand_portfolio_description')}</p>
                  </div>
                </Link>
              </ProfessionalCard>
            )}

            <ProfessionalCard variant="elevated" className="group p-6 hover:border-primary/40 transition-colors">
              <Link to="/investments/analytics" className="flex flex-col gap-4">
                <div className="p-3 rounded-2xl bg-primary/10 text-primary w-fit group-hover:bg-primary group-hover:text-primary-foreground transition-all shadow-sm">
                  <BarChart3 className="w-6 h-6" />
                </div>
                <div>
                  <h3 className="font-bold text-lg mb-1 group-hover:text-primary transition-colors">{t('portfolio.advanced_analysis')}</h3>
                  <p className="text-sm text-muted-foreground leading-relaxed">{t('portfolio.advanced_analysis_description')}</p>
                </div>
              </Link>
            </ProfessionalCard>

            <ProfessionalCard variant="elevated" className="group p-6 hover:border-primary/40 transition-colors">
              <Link to="/investments/tax-export" className="flex flex-col gap-4">
                <div className="p-3 rounded-2xl bg-primary/10 text-primary w-fit group-hover:bg-primary group-hover:text-primary-foreground transition-all shadow-sm">
                  <Calendar className="w-6 h-6" />
                </div>
                <div>
                  <h3 className="font-bold text-lg mb-1 group-hover:text-primary transition-colors">{t('portfolio.tax_efficiency')}</h3>
                  <p className="text-sm text-muted-foreground leading-relaxed">{t('portfolio.tax_efficiency_description')}</p>
                </div>
              </Link>
            </ProfessionalCard>

            <ProfessionalCard variant="elevated" className="group p-6 hover:border-primary/40 transition-colors">
              <Link to="/investments/cross-portfolio" className="flex flex-col gap-4">
                <div className="p-3 rounded-2xl bg-primary/10 text-primary w-fit group-hover:bg-primary group-hover:text-primary-foreground transition-all shadow-sm">
                  <Layers className="w-6 h-6" />
                </div>
                <div>
                  <h3 className="font-bold text-lg mb-1 group-hover:text-primary transition-colors">{t('portfolio.cross_portfolio')}</h3>
                  <p className="text-sm text-muted-foreground leading-relaxed">{t('portfolio.cross_portfolio_description')}</p>
                </div>
              </Link>
            </ProfessionalCard>
          </div>
        </div>
      </ContentSection>

      {/* Confirmation Dialogs */}
      <AlertDialog open={!!deleteId} onOpenChange={(open) => !open && setDeleteId(null)}>
        <AlertDialogContent className="rounded-3xl border-border/50 shadow-2xl scale-in duration-300">
          <AlertDialogHeader>
            <AlertDialogTitle className="text-2xl font-bold tracking-tight">{t('portfolio.delete_portfolio_question')}</AlertDialogTitle>
            <AlertDialogDescription className="text-muted-foreground leading-relaxed">
              {t('portfolio.move_to_bin_description')}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter className="gap-2">
            <AlertDialogCancel className="rounded-xl font-semibold">{t('translation:common.cancel')}</AlertDialogCancel>
            <AlertDialogAction
              className="rounded-xl font-semibold bg-destructive hover:bg-destructive/90 shadow-lg shadow-destructive/20"
              onClick={() => deleteId && handleDelete(deleteId)}
            >
              {t('portfolio.delete_portfolio')}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>

      <AlertDialog open={!!permanentDeleteId} onOpenChange={(open) => !open && setPermanentDeleteId(null)}>
        <AlertDialogContent className="rounded-3xl border-border/50 shadow-2xl scale-in duration-300">
          <AlertDialogHeader>
            <AlertDialogTitle className="text-2xl font-bold tracking-tight text-destructive">{t('portfolio.destroy_question')}</AlertDialogTitle>
            <AlertDialogDescription className="text-muted-foreground leading-relaxed">
              {t('portfolio.destroy_description')}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter className="gap-2">
            <AlertDialogCancel className="rounded-xl font-semibold">{t('portfolio.keep_portfolio')}</AlertDialogCancel>
            <AlertDialogAction
              className="rounded-xl font-semibold bg-destructive hover:bg-destructive/90 shadow-lg shadow-destructive/20"
              onClick={() => permanentDeleteId && handlePermanentDelete(permanentDeleteId)}
            >
              {t('portfolio.delete_permanently')}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>

      <AlertDialog open={emptyBinDialogOpen} onOpenChange={setEmptyBinDialogOpen}>
        <AlertDialogContent className="rounded-3xl border-border/50 shadow-2xl scale-in duration-300">
          <AlertDialogHeader>
            <AlertDialogTitle className="text-2xl font-bold tracking-tight">{t('portfolio.empty_bin_question')}</AlertDialogTitle>
            <AlertDialogDescription className="text-muted-foreground leading-relaxed font-medium">
              {t('portfolio.empty_bin_description', { count: totalDeletedCount })}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter className="gap-2">
            <AlertDialogCancel className="rounded-xl font-semibold">{t('translation:common.cancel')}</AlertDialogCancel>
            <AlertDialogAction
              className="rounded-xl font-semibold bg-destructive hover:bg-destructive/90 shadow-lg shadow-destructive/20"
              onClick={handleEmptyBin}
            >
              {t('portfolio.empty_everything')}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
};

export default InvestmentDashboard;
