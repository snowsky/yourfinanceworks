import { Button } from "@/components/ui/button";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Badge } from "@/components/ui/badge";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Plus, Search, Loader2, Pencil, Trash2, Eye, Package, AlertTriangle, TrendingUp, DollarSign, BarChart3, Zap, Target, Lightbulb, Image as ImageIcon, MoreHorizontal } from "lucide-react";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuSeparator, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { useState, useEffect } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useDebounce } from "@/hooks/use-debounce";
import { inventoryApi, InventoryItem, InventoryCategory, InventoryAnalytics, getErrorMessage } from "@/lib/api";
import { toast } from "sonner";
import { Link } from "react-router-dom";
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogFooter } from "@/components/ui/dialog";
import { canPerformActions } from "@/utils/auth";
import { useTranslation } from 'react-i18next';
import { BarcodeScanner } from "@/components/inventory/BarcodeScanner";
import { CurrencyDisplay } from "@/components/ui/currency-display";
import { formatDateTime } from "@/lib/utils";
import { ProfessionalCard, MetricCard } from "@/components/ui/professional-card";
import { ProfessionalButton } from "@/components/ui/professional-button";
import { useColumnVisibility, type ColumnDef } from "@/hooks/useColumnVisibility";
import { ColumnPicker } from "@/components/ui/column-picker";

const INVENTORY_PAGE_SIZE = 100;

const INVENTORY_COLUMNS: ColumnDef[] = [
  { key: 'name', label: 'Name', essential: true },
  { key: 'sku', label: 'SKU' },
  { key: 'category', label: 'Category' },
  { key: 'price', label: 'Price', essential: true },
  { key: 'stock', label: 'Stock', essential: true },
  { key: 'created', label: 'Created' },
  { key: 'updated', label: 'Updated' },
  { key: 'status', label: 'Status', essential: true },
  { key: 'actions', label: 'Actions', essential: true },
];

const Inventory = () => {
  const { t } = useTranslation();
  const { isVisible, toggle, reset, hiddenCount } = useColumnVisibility('inventory', INVENTORY_COLUMNS);
  const queryClient = useQueryClient();
  const [page, setPage] = useState(0);
  const [categories, setCategories] = useState<InventoryCategory[]>([]);
  const [analytics, setAnalytics] = useState<InventoryAnalytics | null>(null);
  const [advancedAnalytics, setAdvancedAnalytics] = useState<any>(null);
  const [salesVelocity, setSalesVelocity] = useState<any>(null);
  const [forecasting, setForecasting] = useState<any>(null);
  const [analyticsLoading, setAnalyticsLoading] = useState(false);
  const [searchQuery, setSearchQuery] = useState("");
  const [selectedCategory, setSelectedCategory] = useState<number | "all">("all");
  const [itemToDelete, setItemToDelete] = useState<InventoryItem | null>(null);
  const [deleting, setDeleting] = useState(false);
  const [activeTab, setActiveTab] = useState("overview");

  // Check if user can perform actions (not a viewer)
  const canPerformAction = canPerformActions();

  // Detect user's business type for contextual messaging
  const getUserBusinessType = () => {
    try {
      const userStr = localStorage.getItem('user');
      if (userStr) {
        const user = JSON.parse(userStr);
        return user.business_type || 'service';
      }
    } catch (e) {
      console.error('Error getting business type:', e);
    }
    return 'service';
  };

  const businessType = getUserBusinessType();

  // Get current tenant ID to trigger refetch when organization switches
  const getCurrentTenantId = () => {
    try {
      const selectedTenantId = localStorage.getItem('selected_tenant_id');
      if (selectedTenantId) {
        return selectedTenantId;
      }
      const userStr = localStorage.getItem('user');
      if (userStr) {
        const user = JSON.parse(userStr);
        return user?.tenant_id?.toString() ?? null;
      }
    } catch (e) {
      console.error('Error getting tenant ID:', e);
    }
    return null;
  };

  const [currentTenantId, setCurrentTenantId] = useState<string | null>(getCurrentTenantId);

  // Update tenant ID when it changes
  useEffect(() => {
    const updateTenantId = () => {
      const tenantId = getCurrentTenantId();
      if (tenantId !== currentTenantId) {
        console.log(`🔄 Inventory: Tenant ID changed from ${currentTenantId} to ${tenantId}`);
        setCurrentTenantId(tenantId);
        setPage(0);
      }
    };

    updateTenantId();

    // Listen for storage changes
    const handleStorageChange = () => {
      updateTenantId();
    };

    window.addEventListener('storage', handleStorageChange);
    return () => window.removeEventListener('storage', handleStorageChange);
  }, [currentTenantId]);

  // Fetch advanced analytics data
  const fetchAdvancedAnalytics = async () => {
    try {
      setAnalyticsLoading(true);
      const [advancedData, velocityData, forecastData] = await Promise.all([
        inventoryApi.getAdvancedAnalytics(),
        inventoryApi.getSalesVelocity(),
        inventoryApi.getForecasting()
      ]);

      setAdvancedAnalytics(advancedData);
      setSalesVelocity(velocityData);
      setForecasting(forecastData);
    } catch (error) {
      console.error("Failed to fetch advanced analytics:", error);
      // Don't show error toast for analytics as it's secondary
    } finally {
      setAnalyticsLoading(false);
    }
  };

  const search = useDebounce(searchQuery.trim(), 300);
  const itemsQuery = useQuery({
    queryKey: ['inventory-items', currentTenantId, search, selectedCategory, page],
    queryFn: () => inventoryApi.getItems({
      query: search || undefined,
      category_id: selectedCategory === 'all' ? undefined : selectedCategory,
      skip: page * INVENTORY_PAGE_SIZE,
      limit: INVENTORY_PAGE_SIZE,
    }),
    enabled: search === searchQuery.trim(),
    // Item forms navigate back here after saving, so refresh even a fresh cached page.
    refetchOnMount: 'always',
  });
  const items = itemsQuery.data?.items ?? [];
  const total = itemsQuery.data?.total ?? 0;

  useEffect(() => {
    if (itemsQuery.data && page > 0 && page * INVENTORY_PAGE_SIZE >= total) {
      setPage(Math.max(0, Math.ceil(total / INVENTORY_PAGE_SIZE) - 1));
    }
  }, [itemsQuery.data, page, total]);

  useEffect(() => {
    const fetchData = async () => {
      try {
        const [categoriesData, analyticsData] = await Promise.all([
          inventoryApi.getCategories(),
          inventoryApi.getAnalytics()
        ]);

        setCategories(categoriesData);
        setAnalytics(analyticsData);

        // Fetch advanced analytics in background
        fetchAdvancedAnalytics();
      } catch (error) {
        console.error("Failed to fetch inventory data:", error);
        toast.error(getErrorMessage(error, t));
      }
    };

    fetchData();
  }, [currentTenantId]);

  const handleDelete = async () => {
    if (!itemToDelete) return;

    setDeleting(true);
    try {
      await inventoryApi.deleteItem(itemToDelete.id);
      await queryClient.invalidateQueries({ queryKey: ['inventory-items', currentTenantId] });
      toast.success(t('inventory.item_deleted', { name: itemToDelete.name }));
    } catch (error) {
      console.error("Failed to delete item:", error);
      toast.error(getErrorMessage(error, t));
    } finally {
      setDeleting(false);
      setItemToDelete(null);
    }
  };

  const getStockStatus = (item: InventoryItem) => {
    if (!item.track_stock) return { status: 'not-tracked', label: t('inventory.stock_status.not_tracked') };

    if (item.current_stock <= item.minimum_stock) {
      return { status: 'critical', label: t('inventory.stock_status.low_stock'), color: 'destructive' as const };
    } else if (item.current_stock <= item.minimum_stock * 1.5) {
      return { status: 'warning', label: t('inventory.stock_status.low_stock'), color: 'secondary' as const };
    } else {
      return { status: 'normal', label: t('inventory.stock_status.in_stock'), color: 'default' as const };
    }
  };

  return (
    <>
      <div className="h-full space-y-8 fade-in dashboard-highlight-mode dashboard-shell">
        <div className="dashboard-highlight-block dashboard-highlight-block-primary dashboard-hero bg-gradient-to-r from-primary/10 via-primary/5 to-transparent rounded-2xl border border-primary/20 p-6 md:p-7 backdrop-blur-sm">
          <div className="flex flex-col gap-5 xl:flex-row xl:items-center xl:justify-between">
            <div className="space-y-2 flex-1">
              <h1 className="text-3xl md:text-4xl font-bold tracking-tight leading-tight">
                {t('inventory.title')}
              </h1>
              <p className="text-muted-foreground text-sm md:text-base max-w-2xl">
                {businessType === 'service'
                  ? t('inventory.service_description')
                  : t('inventory.product_description')
                }
              </p>
              <div className="flex flex-wrap items-center gap-2 pt-1">
                <span className="inline-flex items-center rounded-md border border-primary/25 bg-primary/10 px-2.5 py-1 text-xs font-medium text-primary">
                  {t('common.total')}: {analytics?.total_items ?? (!search && selectedCategory === 'all' && itemsQuery.isSuccess ? total : '—')}
                </span>
                <span className="inline-flex items-center rounded-md border border-warning/20 bg-warning/10 px-2.5 py-1 text-xs font-medium text-warning">
                  {t('inventory.analytics.low_stock_items')}: {analytics?.low_stock_items ?? 0}
                </span>
              </div>
            </div>
            {canPerformAction && (
              <div className="flex gap-2 flex-wrap justify-end">
                <Link to="/inventory/new">
                  <ProfessionalButton className="sm:self-end whitespace-nowrap shadow-lg">
                    <Plus className="mr-2 h-4 w-4" /> {t('inventory.add_item')}
                  </ProfessionalButton>
                </Link>
                <BarcodeScanner
                  onItemFound={(item) => {
                    toast.success(`Found item: ${item.name}`);
                  }}
                  autoClose={false}
                />
              </div>
            )}
          </div>
        </div>

        <Tabs value={activeTab} onValueChange={setActiveTab} className="w-full tabs-professional">
          <TabsList className="flex w-full justify-start overflow-x-auto scrollbar-hide *:flex-1 md:grid md:grid-cols-4 bg-muted/50 border border-border/50 rounded-lg p-1">
            <TabsTrigger value="overview" className="flex items-center gap-2 data-[state=active]:bg-primary data-[state=active]:text-primary-foreground transition-all duration-200">
              <Package className="h-4 w-4" />
              {t('inventory.tabs.overview')}
            </TabsTrigger>
            <TabsTrigger value="analytics" className="flex items-center gap-2 data-[state=active]:bg-primary data-[state=active]:text-primary-foreground transition-all duration-200">
              <BarChart3 className="h-4 w-4" />
              {t('inventory.tabs.analytics')}
            </TabsTrigger>
            <TabsTrigger value="forecasting" className="flex items-center gap-2 data-[state=active]:bg-primary data-[state=active]:text-primary-foreground transition-all duration-200">
              <Target className="h-4 w-4" />
              {t('inventory.tabs.forecasting')}
            </TabsTrigger>
            <TabsTrigger value="insights" className="flex items-center gap-2 data-[state=active]:bg-primary data-[state=active]:text-primary-foreground transition-all duration-200">
              <Lightbulb className="h-4 w-4" />
              {t('inventory.tabs.insights')}
            </TabsTrigger>
          </TabsList>

          <TabsContent value="overview" className="space-y-6">
            {/* Analytics Cards */}
            {analytics && (
              <div className="grid gap-4 md:grid-cols-2 lg:grid-cols-4">
                <MetricCard
                  title={t('inventory.analytics.total_items')}
                  value={analytics.total_items}
                  icon={Package}
                  description={`${analytics.active_items} ${t('inventory.analytics.active')}`}
                />

                <MetricCard
                  title={t('inventory.analytics.low_stock_items')}
                  value={analytics.low_stock_items}
                  icon={AlertTriangle}
                  description={t('inventory.analytics.need_attention')}
                  variant="warning"
                />

                <MetricCard
                  title={t('inventory.analytics.inventory_value')}
                  value={<CurrencyDisplay amount={analytics.total_value} currency={analytics.currency} /> as any}
                  icon={DollarSign}
                  description={t('inventory.total')}
                />

                <MetricCard
                  title={t('inventory.analytics.categories')}
                  value={categories.length}
                  icon={TrendingUp}
                  description={t('inventory.analytics.product_categories')}
                />
              </div>
            )}

            <ProfessionalCard className="slide-in dashboard-highlight-block dashboard-highlight-block-primary" variant="elevated">
              <CardHeader className="pb-3">
                <div className="flex flex-col sm:flex-row justify-between gap-4">
                  <CardTitle>{t('inventory.items_list')}</CardTitle>
                  <div className="flex gap-2">
                    <Select
                      value={String(selectedCategory)}
                      onValueChange={(val) => {
                        setSelectedCategory(val === 'all' ? 'all' : Number(val));
                        setPage(0);
                      }}
                    >
                      <SelectTrigger aria-label={t('inventory.category')} className="w-full sm:w-[170px] h-10 rounded-lg border-border/50 bg-muted/30">
                        <SelectValue placeholder={t('inventory.all_categories')} />
                      </SelectTrigger>
                      <SelectContent>
                        <SelectItem value="all">{t('inventory.all_categories')}</SelectItem>
                        {categories.map(category => (
                          <SelectItem key={category.id} value={String(category.id)}>
                            {category.name}
                          </SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
                    <div className="relative max-w-sm">
                      <Search className="absolute left-2.5 top-2.5 h-4 w-4 text-muted-foreground" />
                      <Input
                        placeholder={t('inventory.search_placeholder')}
                        className="pl-8"
                        value={searchQuery}
                        aria-label={t('inventory.search_placeholder')}
                        onChange={(e) => {
                          setSearchQuery(e.target.value);
                          setPage(0);
                        }}
                      />
                    </div>
                    <ColumnPicker
                      columns={INVENTORY_COLUMNS}
                      isVisible={isVisible}
                      onToggle={toggle}
                      onReset={reset}
                      hiddenCount={hiddenCount}
                    />
                  </div>
                </div>
              </CardHeader>
              <CardContent>
                <div className="rounded-xl border border-border/50 overflow-hidden shadow-sm">
                  <Table>
                    <TableHeader>
                      <TableRow className="bg-gradient-to-r from-muted/50 to-muted/30 hover:bg-gradient-to-r hover:from-muted/50 hover:to-muted/30 border-b border-border/50">
                        <TableHead>{t('inventory.table.name')}</TableHead>
                        {isVisible('sku') && <TableHead>{t('inventory.table.sku')}</TableHead>}
                        {isVisible('category') && <TableHead>{t('inventory.table.category')}</TableHead>}
                        <TableHead className="text-right">{t('inventory.table.price')}</TableHead>
                        <TableHead className="text-right">{t('inventory.table.stock')}</TableHead>
                        {isVisible('created') && <TableHead>{t('inventory.table.created_date')}</TableHead>}
                        {isVisible('updated') && <TableHead>{t('inventory.table.updated_date')}</TableHead>}
                        <TableHead>{t('inventory.table.status')}</TableHead>
                        <TableHead className="w-[100px]">{t('inventory.table.actions')}</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {itemsQuery.isPending || search !== searchQuery.trim() ? (
                        <TableRow>
                          <TableCell colSpan={9} className="h-24 text-center">
                            <div className="flex justify-center items-center">
                              <Loader2 className="h-12 w-12 animate-spin text-primary/60 mr-3" />
                              <span className="text-muted-foreground">{t('inventory.loading')}</span>
                            </div>
                          </TableCell>
                        </TableRow>
                      ) : itemsQuery.isError ? (
                        <TableRow>
                          <TableCell colSpan={9} className="text-center">
                            <p role="alert">{t('inventory.items_load_failed', 'Could not load inventory items.')}</p>
                            <Button variant="outline" onClick={() => itemsQuery.refetch()}>{t('common.retry', 'Try again')}</Button>
                          </TableCell>
                        </TableRow>
                      ) : items.length > 0 ? (
                        items.map((item) => {
                          const stockStatus = getStockStatus(item);
                          return (
                            <TableRow key={item.id} className="hover:bg-muted/50 transition-all duration-200 border-b border-border/30">
                              <TableCell className="font-medium">
                                <div className="flex items-start gap-2">
                                  <div className="flex-1">
                                    <div className="font-medium">{item.name}</div>
                                    {item.description && (
                                      <div className="text-sm text-muted-foreground truncate max-w-xs">
                                        {item.description}
                                      </div>
                                    )}
                                  </div>
                                  {/* Attachment indicator - can be enhanced when API provides attachment counts */}
                                  <div className="flex items-center gap-1 text-xs text-muted-foreground">
                                    <ImageIcon className="w-3 h-3" />
                                    {/* Placeholder for attachment count - will be populated when API is enhanced */}
                                  </div>
                                </div>
                              </TableCell>
                              {isVisible('sku') && <TableCell>{item.sku || '-'}</TableCell>}
                              {isVisible('category') && <TableCell>{item.category?.name || '-'}</TableCell>}
                              <TableCell className="text-right font-medium">
                                <CurrencyDisplay amount={item.unit_price} currency={item.currency} />
                              </TableCell>
                              <TableCell className="text-right">
                                {item.track_stock ? (
                                  <span className={item.current_stock <= item.minimum_stock ? 'text-destructive font-medium' : ''}>
                                    {item.current_stock}
                                  </span>
                                ) : (
                                  <span className="text-muted-foreground">-</span>
                                )}
                              </TableCell>
                              {isVisible('created') && (
                                <TableCell className="text-sm text-muted-foreground">
                                  {formatDateTime(item.created_at)}
                                </TableCell>
                              )}
                              {isVisible('updated') && (
                                <TableCell className="text-sm text-muted-foreground">
                                  {formatDateTime(item.updated_at)}
                                </TableCell>
                              )}
                              <TableCell>
                                <Badge variant={stockStatus.color || 'default'} className="whitespace-nowrap">
                                  {stockStatus.label}
                                </Badge>
                              </TableCell>
                              <TableCell className="text-right">
                                <DropdownMenu>
                                  <DropdownMenuTrigger asChild>
                                    <Button variant="ghost" size="icon" aria-label={t('common.actions_for', { name: item.name })}>
                                      <MoreHorizontal className="h-4 w-4" />
                                    </Button>
                                  </DropdownMenuTrigger>
                                  <DropdownMenuContent align="end">
                                    <DropdownMenuItem asChild>
                                      <Link to={`/inventory/view/${item.id}`} className="flex items-center">
                                        <Eye className="mr-2 h-4 w-4" /> {t('common.view')}
                                      </Link>
                                    </DropdownMenuItem>
                                    {canPerformAction && (
                                      <>
                                        <DropdownMenuItem asChild>
                                          <Link to={`/inventory/edit/${item.id}`} className="flex items-center">
                                            <Pencil className="mr-2 h-4 w-4" /> {t('common.edit')}
                                          </Link>
                                        </DropdownMenuItem>
                                        <DropdownMenuSeparator />
                                        <DropdownMenuItem className="text-destructive focus:text-destructive" onClick={() => setItemToDelete(item)}>
                                          <Trash2 className="mr-2 h-4 w-4" /> {t('common.delete')}
                                        </DropdownMenuItem>
                                      </>
                                    )}
                                  </DropdownMenuContent>
                                </DropdownMenu>
                              </TableCell>
                            </TableRow>
                          );
                        })
                      ) : search || selectedCategory !== 'all' ? (
                        <TableRow>
                          <TableCell colSpan={9} className="py-8 text-center">{t('common.no_results')}</TableCell>
                        </TableRow>
                      ) : (
                        <TableRow>
                          <TableCell colSpan={9} className="h-auto p-0 border-none">
                            <div className="text-center py-20 bg-gradient-to-br from-muted/5 via-muted/2 to-transparent rounded-xl border-2 border-dashed border-muted-foreground/20 m-4">
                              <div className="bg-gradient-to-br from-primary/15 to-primary/5 w-16 h-16 rounded-full flex items-center justify-center mx-auto mb-4 shadow-lg">
                                <Package className="h-8 w-8 text-primary" />
                              </div>
                              <h3 className="text-2xl font-bold mb-2">
                                {businessType === 'service'
                                  ? t('inventory.no_service_items')
                                  : t('inventory.no_product_items')
                                }
                              </h3>
                              <p className="text-muted-foreground max-w-sm mx-auto mb-6">
                                {businessType === 'service'
                                  ? t('inventory.service_description_empty')
                                  : t('inventory.product_description_empty')
                                }
                              </p>
                              {canPerformAction && (
                                <Link to="/inventory/new">
                                  <ProfessionalButton>
                                    <Plus className="mr-2 h-4 w-4" /> {t('inventory.add_item')}
                                  </ProfessionalButton>
                                </Link>
                              )}
                            </div>
                          </TableCell>
                        </TableRow>
                      )}
                    </TableBody>
                  </Table>
                </div>
                {itemsQuery.isSuccess && search === searchQuery.trim() && (
                  <div className="mt-4 flex flex-wrap items-center justify-between gap-3">
                    <p role="status" className="text-sm text-muted-foreground">
                      {t('inventory.match_count', { defaultValue: 'Matching items: {{count}}', count: total })}
                    </p>
                    {(page > 0 || itemsQuery.data.has_more) && (
                      <div className="flex gap-2">
                        <Button variant="outline" disabled={page === 0} onClick={() => setPage(page - 1)}>{t('common.previous')}</Button>
                        <Button variant="outline" disabled={!itemsQuery.data.has_more} onClick={() => setPage(page + 1)}>{t('common.next')}</Button>
                      </div>
                    )}
                  </div>
                )}
              </CardContent>
            </ProfessionalCard>
          </TabsContent>

          <TabsContent value="analytics" className="space-y-6">
            <div className="flex items-center justify-between bg-gradient-to-r from-primary/10 via-primary/5 to-transparent rounded-2xl border border-primary/20 p-8 backdrop-blur-sm">
              <div>
                <h2 className="text-4xl font-bold mb-2">Advanced Analytics</h2>
                <p className="text-muted-foreground">Detailed insights into your inventory performance</p>
              </div>
              <ProfessionalButton onClick={fetchAdvancedAnalytics} disabled={analyticsLoading}>
                {analyticsLoading ? (
                  <Loader2 className="h-4 w-4 animate-spin mr-2" />
                ) : (
                  <BarChart3 className="h-4 w-4 mr-2" />
                )}
                Refresh Analytics
              </ProfessionalButton>
            </div>

            {advancedAnalytics && (
              <>
                {/* Key Metrics Cards */}
                <div className="grid gap-4 md:grid-cols-2 lg:grid-cols-4">
                  <MetricCard
                    title="Revenue Growth"
                    value={`${advancedAnalytics.key_metrics.revenue_growth_percent >= 0 ? '+' : ''}${advancedAnalytics.key_metrics.revenue_growth_percent.toFixed(1)}%`}
                    icon={TrendingUp}
                    description="vs last period"
                    variant={advancedAnalytics.key_metrics.revenue_growth_percent >= 0 ? 'success' : 'danger'}
                  />

                  <MetricCard
                    title="Avg Daily Revenue"
                    value={<CurrencyDisplay amount={advancedAnalytics.key_metrics.avg_daily_revenue} currency={analytics.currency} /> as any}
                    icon={DollarSign}
                    description="per day average"
                  />

                  <MetricCard
                    title="Best Category"
                    value={advancedAnalytics.key_metrics.best_performing_category || 'N/A'}
                    icon={BarChart3}
                    description="top performer"
                  />

                  <MetricCard
                    title="Total Items Sold"
                    value={advancedAnalytics.key_metrics.total_items_sold}
                    icon={Package}
                    description="unique items"
                  />
                </div>

                {/* Top Performing Items */}
                <ProfessionalCard>
                  <CardHeader>
                    <CardTitle>Top Performing Items</CardTitle>
                    <p className="text-sm text-muted-foreground">Items with highest revenue in the selected period</p>
                  </CardHeader>
                  <CardContent>
                    <div className="space-y-4">
                      {advancedAnalytics.top_performing_items.slice(0, 10).map((item: any, index: number) => (
                        <div key={item.id} className="flex items-center justify-between px-4 py-3.5 border border-border/30 rounded-lg">
                          <div className="flex items-center gap-4">
                            <div className="flex items-center justify-center w-8 h-8 bg-primary/10 rounded-full">
                              <span className="text-sm font-medium">#{index + 1}</span>
                            </div>
                            <div>
                              <div className="font-medium">{item.name}</div>
                              <div className="text-sm text-muted-foreground">
                                {item.total_sold} sold • {item.invoice_count} invoices
                              </div>
                            </div>
                          </div>
                          <div className="text-right">
                            <div className="font-bold"><CurrencyDisplay amount={item.total_revenue} currency={analytics.currency} /></div>
                            <div className="text-sm text-muted-foreground">
                              <CurrencyDisplay amount={item.total_revenue / item.total_sold} currency={analytics.currency} /> avg
                            </div>
                          </div>
                        </div>
                      ))}
                    </div>
                  </CardContent>
                </ProfessionalCard>

                {/* Category Performance */}
                <ProfessionalCard>
                  <CardHeader>
                    <CardTitle>Category Performance</CardTitle>
                    <p className="text-sm text-muted-foreground">Revenue breakdown by category</p>
                  </CardHeader>
                  <CardContent>
                    <div className="space-y-4">
                      {advancedAnalytics.category_performance.map((category: any) => (
                        <div key={category.category} className="flex items-center justify-between px-4 py-3.5 border border-border/30 rounded-lg">
                          <div>
                            <div className="font-medium">{category.category}</div>
                            <div className="text-sm text-muted-foreground">
                              {category.item_count} items • {category.total_sold} sold
                            </div>
                          </div>
                          <div className="text-right">
                            <div className="font-bold"><CurrencyDisplay amount={category.total_revenue} currency={analytics.currency} /></div>
                            <div className="text-sm text-muted-foreground">
                              <CurrencyDisplay amount={category.total_revenue / category.total_sold} currency={analytics.currency} /> avg price
                            </div>
                          </div>
                        </div>
                      ))}
                    </div>
                  </CardContent>
                </ProfessionalCard>
              </>
            )}
          </TabsContent>

          <TabsContent value="forecasting" className="space-y-6">
            <div className="flex items-center justify-between bg-gradient-to-r from-primary/10 via-primary/5 to-transparent rounded-2xl border border-primary/20 p-8 backdrop-blur-sm">
              <div>
                <h2 className="text-4xl font-bold mb-2">Inventory Forecasting</h2>
                <p className="text-muted-foreground">AI-powered demand forecasting and stock optimization</p>
              </div>
              <ProfessionalButton onClick={fetchAdvancedAnalytics} disabled={analyticsLoading}>
                {analyticsLoading ? (
                  <Loader2 className="h-4 w-4 animate-spin mr-2" />
                ) : (
                  <Target className="h-4 w-4 mr-2" />
                )}
                Refresh Forecast
              </ProfessionalButton>
            </div>

            {forecasting && (
              <>
                {/* Forecast Summary Cards */}
                <div className="grid gap-4 md:grid-cols-2 lg:grid-cols-4">
                  <MetricCard
                    title="Items Forecasted"
                    value={forecasting.summary.total_items_forecasted}
                    icon={BarChart3}
                    description="with sufficient data"
                  />

                  <MetricCard
                    title="High Confidence"
                    value={forecasting.summary.high_confidence_forecasts}
                    icon={Target}
                    description=">80% accuracy"
                    variant="success"
                  />

                  <MetricCard
                    title="Total Demand"
                    value={forecasting.summary.total_forecasted_demand.toFixed(0)}
                    icon={Zap}
                    description="next 90 days"
                  />

                  <MetricCard
                    title="Seasonal Items"
                    value={forecasting.summary.seasonal_items}
                    icon={TrendingUp}
                    description="detected patterns"
                  />
                </div>

                {/* Forecast Items */}
                <ProfessionalCard>
                  <CardHeader>
                    <CardTitle>Demand Forecasts</CardTitle>
                    <p className="text-sm text-muted-foreground">AI-powered predictions for the next 90 days</p>
                  </CardHeader>
                  <CardContent>
                    <div className="space-y-4">
                      {forecasting.forecasts.slice(0, 10).map((item: any) => (
                        <div key={item.item_id} className="flex items-center justify-between p-4 border rounded-lg">
                          <div className="flex items-center gap-4">
                            <div className={`w-3 h-3 rounded-full ${item.forecast_confidence_percent > 80 ? 'bg-green-500' :
                              item.forecast_confidence_percent > 60 ? 'bg-yellow-500' : 'bg-red-500'
                              }`} />
                            <div>
                              <div className="font-medium">{item.item_name}</div>
                              <div className="text-sm text-muted-foreground">
                                {item.historical_days} days of data • {item.avg_daily_sales.toFixed(1)} avg daily
                              </div>
                            </div>
                          </div>
                          <div className="text-right">
                            <div className="font-bold">{item.forecast_total.toFixed(0)} units</div>
                            <div className="text-sm text-muted-foreground">
                              {item.forecast_confidence_percent.toFixed(0)}% confidence
                            </div>
                          </div>
                        </div>
                      ))}
                    </div>
                  </CardContent>
                </ProfessionalCard>
              </>
            )}
          </TabsContent>

          <TabsContent value="insights" className="space-y-6">
            <div className="flex items-center justify-between bg-gradient-to-r from-primary/10 via-primary/5 to-transparent rounded-2xl border border-primary/20 p-8 backdrop-blur-sm">
              <div>
                <h2 className="text-4xl font-bold mb-2">AI Insights</h2>
                <p className="text-muted-foreground">Automated analysis and recommendations</p>
              </div>
              <ProfessionalButton onClick={fetchAdvancedAnalytics} disabled={analyticsLoading}>
                {analyticsLoading ? (
                  <Loader2 className="h-4 w-4 animate-spin mr-2" />
                ) : (
                  <Lightbulb className="h-4 w-4 mr-2" />
                )}
                Generate Insights
              </ProfessionalButton>
            </div>

            {advancedAnalytics && advancedAnalytics.insights && (
              <div className="grid gap-4">
                {advancedAnalytics.insights.map((insight: any, index: number) => (
                  <ProfessionalCard key={index} className={`border-l-4 ${insight.type === 'positive' ? 'border-l-green-500' :
                    insight.type === 'warning' ? 'border-l-yellow-500' :
                      insight.type === 'info' ? 'border-l-blue-500' : 'border-l-gray-500'
                    }`}>
                    <CardContent className="pt-6">
                      <div className="flex items-start gap-4">
                        <div className={`p-2 rounded-full ${insight.type === 'positive' ? 'bg-success/10 text-success' :
                          insight.type === 'warning' ? 'bg-warning/10 text-warning' :
                            insight.type === 'info' ? 'bg-primary/10 text-primary' : 'bg-muted text-muted-foreground'
                          }`}>
                          {insight.type === 'positive' ? '📈' :
                            insight.type === 'warning' ? '⚠️' :
                              insight.type === 'info' ? 'ℹ️' : '💡'}
                        </div>
                        <div className="flex-1">
                          <h3 className="font-semibold mb-2">{insight.title}</h3>
                          <p className="text-muted-foreground">{insight.description}</p>
                        </div>
                      </div>
                    </CardContent>
                  </ProfessionalCard>
                ))}
              </div>
            )}

            {salesVelocity && (
              <>
                {/* Sales Velocity Summary */}
                <ProfessionalCard>
                  <CardHeader>
                    <CardTitle>Sales Velocity Overview</CardTitle>
                    <p className="text-sm text-muted-foreground">Stock movement analysis and recommendations</p>
                  </CardHeader>
                  <CardContent>
                    <div className="grid gap-4 md:grid-cols-2 lg:grid-cols-4">
                      <div className="text-center">
                        <div className="text-2xl font-bold text-success">
                          {salesVelocity.summary.high_velocity_items}
                        </div>
                        <div className="text-sm text-muted-foreground">High Velocity Items</div>
                      </div>
                      <div className="text-center">
                        <div className="text-2xl font-bold text-destructive">
                          {salesVelocity.summary.out_of_stock_risk}
                        </div>
                        <div className="text-sm text-muted-foreground">Out of Stock Risk</div>
                      </div>
                      <div className="text-center">
                        <div className="text-2xl font-bold text-warning">
                          {salesVelocity.summary.overstocked_items}
                        </div>
                        <div className="text-sm text-muted-foreground">Overstocked Items</div>
                      </div>
                      <div className="text-center">
                        <div className="text-2xl font-bold">
                          {salesVelocity.summary.avg_daily_sales_rate.toFixed(1)}
                        </div>
                        <div className="text-sm text-muted-foreground">Avg Daily Sales Rate</div>
                      </div>
                    </div>
                  </CardContent>
                </ProfessionalCard>

                {/* Stock Status Recommendations */}
                <ProfessionalCard>
                  <CardHeader>
                    <CardTitle>Stock Optimization Recommendations</CardTitle>
                    <p className="text-sm text-muted-foreground">Items requiring attention based on sales velocity</p>
                  </CardHeader>
                  <CardContent>
                    <div className="space-y-4">
                      {salesVelocity.items.filter((item: any) =>
                        item.stock_status === 'critical' || item.stock_status === 'overstocked'
                      ).slice(0, 5).map((item: any) => (
                        <div key={item.item_id} className="flex items-center justify-between p-4 border rounded-lg">
                          <div>
                            <div className="font-medium">{item.item_name}</div>
                            <div className="text-sm text-muted-foreground">
                              Current: {item.current_stock} • Recommended: {item.recommended_stock_level.toFixed(0)}
                            </div>
                          </div>
                          <div className="text-right">
                            <Badge className="whitespace-nowrap" variant={
                              item.stock_status === 'critical' ? 'destructive' :
                                item.stock_status === 'overstocked' ? 'secondary' : 'default'
                            }>
                              {item.stock_status}
                            </Badge>
                          </div>
                        </div>
                      ))}
                    </div>
                  </CardContent>
                </ProfessionalCard>
              </>
            )}
          </TabsContent>
        </Tabs>
      </div>

      <Dialog open={!!itemToDelete} onOpenChange={() => setItemToDelete(null)}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{t('inventory.delete_item')}</DialogTitle>
          </DialogHeader>
          <div className="py-4">
            <p>{t('inventory.delete_confirm', { name: itemToDelete?.name })}</p>
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setItemToDelete(null)}>
              {t('common.cancel')}
            </Button>
            <Button
              variant="destructive"
              onClick={handleDelete}
              disabled={deleting}
            >
              {deleting && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
              {t('common.delete')}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  );
};

export default Inventory;
