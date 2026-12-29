import { useState, useEffect } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Search, Filter, Loader2, CreditCard, ChevronLeft, ChevronRight, MoreHorizontal, Share2, Settings, Sparkles, ExternalLink, DollarSign, Activity } from "lucide-react";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle, DialogTrigger } from "@/components/ui/dialog";
import { Table, TableBody, TableCell, TableEmptyState, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Badge } from "@/components/ui/badge";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { paymentApi, Payment, settingsApi, type PaymentSettings } from "@/lib/api";
import type { StripeCharge } from "@/lib/api/payments";
import { ShareButton } from "@/components/sharing/ShareButton";
import { CurrencyDisplay } from "@/components/ui/currency-display";
import { useTranslation } from 'react-i18next';
import { ProfessionalCard, ProfessionalCardContent, ProfessionalCardDescription, ProfessionalCardHeader, ProfessionalCardTitle } from "@/components/ui/professional-card";
import { useColumnVisibility, type ColumnDef } from "@/hooks/useColumnVisibility";
import { ColumnPicker } from "@/components/ui/column-picker";
import { getCurrentUser } from "@/utils/auth";
import { ContentSection } from "@/components/ui/professional-layout";

const PAYMENT_COLUMNS: ColumnDef[] = [
  { key: 'id', label: 'ID' },
  { key: 'invoice', label: 'Invoice', essential: true },
  { key: 'client', label: 'Client', essential: true },
  { key: 'date', label: 'Date', essential: true },
  { key: 'amount', label: 'Amount', essential: true },
  { key: 'currency', label: 'Currency' },
  { key: 'method', label: 'Method' },
  { key: 'reference', label: 'Reference' },
  { key: 'notes', label: 'Notes' },
  { key: 'status', label: 'Status', essential: true },
  { key: 'actions', label: 'Actions', essential: true },
];

const PAYMENT_SETTINGS_KEY = "payment_settings";

const defaultPaymentSettings: PaymentSettings = {
  provider: "stripe",
  stripe: {
    enabled: false,
    accountLabel: "",
    publishableKey: "",
    secretKey: "",
    webhookSecret: "",
  },
};

const normalizePaymentSettings = (value: unknown): PaymentSettings => {
  if (!value || typeof value !== "object") {
    return defaultPaymentSettings;
  }

  const raw = value as Partial<PaymentSettings>;

  return {
    provider: "stripe",
    stripe: {
      ...defaultPaymentSettings.stripe,
      ...(raw.stripe ?? {}),
    },
  };
};

const formatBadgeLabel = (value?: string) => {
  if (!value) {
    return "N/A";
  }
  return value.replace(/_/g, " ");
};

const methodBadgeClass = (method?: string) => {
  switch ((method || "").toLowerCase()) {
    case "stripe":
      return "bg-violet-500/10 text-violet-700 border-violet-500/20";
    case "credit_card":
      return "bg-blue-500/10 text-blue-700 border-blue-500/20";
    case "bank_transfer":
      return "bg-cyan-500/10 text-cyan-700 border-cyan-500/20";
    case "cash":
      return "bg-emerald-500/10 text-emerald-700 border-emerald-500/20";
    default:
      return "bg-muted/40 text-foreground border-border/50";
  }
};

const statusBadgeClass = (status?: string) => {
  switch ((status || "").toLowerCase()) {
    case "completed":
      return "bg-success/10 text-success border-success/20";
    case "pending":
      return "bg-warning/10 text-warning border-warning/20";
    case "failed":
      return "bg-destructive/10 text-destructive border-destructive/20";
    default:
      return "bg-muted/40 text-foreground border-border/50";
  }
};

const Payments = () => {
  const { t } = useTranslation();
  const currentUser = getCurrentUser();
  const isAdmin = currentUser?.role === "admin";
  const { isVisible, toggle, reset, hiddenCount } = useColumnVisibility('payments', PAYMENT_COLUMNS);
  const [sharePaymentId, setSharePaymentId] = useState<number | null>(null);
  const [payments, setPayments] = useState<Payment[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState(false);
  const [sidebarError, setSidebarError] = useState(false);
  const [historyError, setHistoryError] = useState(false);
  const [retryList, setRetryList] = useState(0);
  const [retrySidebar, setRetrySidebar] = useState(0);
  const [totals, setTotals] = useState<{ currency: string | null; amount: number }[]>([]);
  const [stripeSettings, setStripeSettings] = useState<PaymentSettings>(defaultPaymentSettings);
  const [stripeConfigured, setStripeConfigured] = useState(false);
  const [stripeSettingsLoading, setStripeSettingsLoading] = useState(isAdmin);
  const [recentStripePayments, setRecentStripePayments] = useState<Payment[]>([]);
  const [recentStripePaymentLoading, setRecentStripePaymentLoading] = useState(true);
  const [searchParams] = useSearchParams();
  const [searchQuery, setSearchQuery] = useState(searchParams.get("search") ?? "");
  const [methodFilter, setMethodFilter] = useState("all");
  const [currentTenantId, setCurrentTenantId] = useState<string | null>(null);

  const [isStripeHistoryOpen, setIsStripeHistoryOpen] = useState(false);
  const [stripeHistory, setStripeHistory] = useState<StripeCharge[]>([]);
  const [stripeHistoryLoading, setStripeHistoryLoading] = useState(false);

  const fetchStripeHistory = async () => {
    setStripeHistoryLoading(true);
    setHistoryError(false);
    try {
      const res = await paymentApi.getStripeHistory(30);
      if (res.success && res.data) {
        setStripeHistory(res.data);
      } else {
        throw new Error('Stripe history request failed');
      }
    } catch (e) {
      console.error(e);
      setHistoryError(true);
    } finally {
      setStripeHistoryLoading(false);
    }
  };

  useEffect(() => {
    if (isStripeHistoryOpen) {
      fetchStripeHistory();
    }
  }, [isStripeHistoryOpen]);

  // Pagination state
  const [currentPage, setCurrentPage] = useState(1);
  const [totalCount, setTotalCount] = useState(0);
  const pageSize = 10;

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
        return user?.tenant_id?.toString();
      }
    } catch (e) {
      console.error('Error getting tenant ID:', e);
    }
    return null;
  };

  // Update tenant ID when it changes
  useEffect(() => {
    const updateTenantId = () => {
      const tenantId = getCurrentTenantId();
      if (tenantId !== currentTenantId) {
        console.log(`🔄 Payments: Tenant ID changed from ${currentTenantId} to ${tenantId}`);
        setCurrentTenantId(tenantId);
        setCurrentPage(1); // Reset to first page on tenant change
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

  useEffect(() => {
    let active = true;
    const fetchPayments = async () => {
      setLoading(true);
      setLoadError(false);
      setPayments([]);
      setTotalCount(0);
      setTotals([]);
      try {
        const response = await paymentApi.getPayments({
          limit: pageSize,
          offset: (currentPage - 1) * pageSize,
          search: searchQuery,
          paymentMethod: methodFilter === 'all' ? undefined : methodFilter,
        });
        if (!active) return;
        setPayments(response.data || []);
        setTotalCount(response.count || 0);
        setTotals(response.totals_by_currency || []);
      } catch (error) {
        if (!active) return;
        console.error("Failed to fetch payments:", error);
        setLoadError(true);
      } finally {
        if (active) setLoading(false);
      }
    };

    fetchPayments();
    return () => { active = false; };
  }, [currentTenantId, currentPage, searchQuery, methodFilter, retryList]);

  useEffect(() => {
    let active = true;
    const fetchStripeSidebarData = async () => {
      if (!currentTenantId) {
        return;
      }

      setRecentStripePaymentLoading(true);
      setStripeSettingsLoading(isAdmin);
      setSidebarError(false);
      setRecentStripePayments([]);
      setStripeConfigured(false);

      try {
        const [recentStripeResponse, stripeSettingResponse] = await Promise.all([
          paymentApi.getPayments({ limit: 10, paymentMethod: "stripe" }),
          isAdmin ? settingsApi.getSetting(PAYMENT_SETTINGS_KEY) : Promise.resolve(null),
        ]);

        if (!active) return;
        setRecentStripePayments(recentStripeResponse.data || []);

        if (stripeSettingResponse) {
          const nextSettings = normalizePaymentSettings(stripeSettingResponse.value);
          const configured = Boolean(
            nextSettings.stripe.enabled &&
              nextSettings.stripe.publishableKey.trim() &&
              nextSettings.stripe.secretKey.trim()
          );
          setStripeSettings(nextSettings);
          setStripeConfigured(configured);
        } else {
          setStripeConfigured(false);
        }
      } catch (error) {
        if (!active) return;
        console.error("Failed to fetch Stripe sidebar data:", error);
        setSidebarError(true);
      } finally {
        if (active) { setRecentStripePaymentLoading(false); setStripeSettingsLoading(false); }
      }
    };

    fetchStripeSidebarData();
    return () => { active = false; };
  }, [currentTenantId, isAdmin, retrySidebar]);

  const filteredPayments = payments;

  const totalPages = Math.ceil(totalCount / pageSize);
  const canShowStripePaymentCard = isAdmin ? stripeConfigured && recentStripePayments.length > 0 : recentStripePayments.length > 0;

  return (
    <div className="h-full space-y-8 fade-in dashboard-highlight-mode dashboard-shell">
      {/* Hero Header */}
      <div className="dashboard-highlight-block dashboard-highlight-block-primary dashboard-hero bg-gradient-to-r from-primary/10 via-primary/5 to-transparent rounded-2xl border border-primary/20 p-6 md:p-7 backdrop-blur-sm">
        <div className="flex flex-col gap-5 xl:flex-row xl:items-center xl:justify-between">
          <div className="space-y-2 flex-1">
            <h1 className="text-3xl md:text-4xl font-bold tracking-tight leading-tight">{t('payments.title')}</h1>
            <p className="text-muted-foreground text-sm md:text-base max-w-2xl">{t('payments.description')}</p>
            {!loading && !loadError && <div className="flex flex-wrap items-center gap-2 pt-1">
              <Badge variant="secondary" className="bg-primary/10 text-primary border-primary/25">
                <Activity className="h-3 w-3 mr-1" />
                {t('common.total')}: {totalCount}
              </Badge>
              {totals.map(({ currency, amount }) => <Badge key={currency || 'unknown'} variant="secondary" className="bg-emerald-500/10 text-emerald-700 dark:text-emerald-300 border-emerald-500/20">
                <DollarSign className="h-3 w-3 mr-1" />
                {t('payments.matching_amount', { defaultValue: 'Matching amount' })}: {currency ? <CurrencyDisplay amount={amount} currency={currency} /> : `${amount} (${t('payments.unknown_currency', { defaultValue: 'unknown currency' })})`}
              </Badge>)}
            </div>}
          </div>
        </div>
      </div>

      <div className="grid grid-cols-1 gap-6 xl:grid-cols-[minmax(0,1fr)_320px]">
        <ProfessionalCard className="slide-in dashboard-highlight-block dashboard-highlight-block-primary" variant="elevated">
          <ContentSection
            title={t('payments.payment_list')}
            description={t('payments.manage_payments_description')}
            className="space-y-6 dashboard-section rounded-2xl p-5 md:p-6"
            headerClassName="dashboard-section-header"
            titleClassName="dashboard-section-title"
            descriptionClassName="dashboard-section-description"
          >
            <div className="flex flex-col xl:flex-row xl:items-center xl:justify-between gap-4 pb-6 border-b border-border/50">
              <div className="flex flex-col sm:flex-row gap-3 items-start sm:items-center">
                <div className="relative w-full sm:w-auto">
                  <Search className="absolute left-3 top-1/2 -translate-y-1/2 h-4 w-4 text-muted-foreground" />
                  <Input
                    aria-label={t('payments.search_placeholder')}
                    placeholder={t('payments.search_placeholder')}
                    className="pl-9 w-full sm:w-[240px] h-10 rounded-lg border-border/50 bg-muted/30 focus:bg-background transition-colors"
                    value={searchQuery}
                    onChange={(e) => { setCurrentPage(1); setSearchQuery(e.target.value); }}
                  />
                </div>

                <div className="flex items-center gap-2">
                  <Filter className="h-4 w-4 text-muted-foreground" />
                  <Select value={methodFilter} onValueChange={(value) => { setCurrentPage(1); setMethodFilter(value); }}>
                    <SelectTrigger aria-label={t('payments.filter_by_method')} className="w-full sm:w-[170px] h-10 rounded-lg border-border/50 bg-muted/30">
                      <SelectValue placeholder={t('payments.filter_by_method')} />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="all">{t('payments.all_methods')}</SelectItem>
                      <SelectItem value="credit_card">{t('payments.payment_methods.credit_card')}</SelectItem>
                      <SelectItem value="bank_transfer">{t('payments.payment_methods.bank_transfer')}</SelectItem>
                      <SelectItem value="cash">{t('payments.payment_methods.cash')}</SelectItem>
                      <SelectItem value="stripe">{t('payments.payment_methods.stripe')}</SelectItem>
                      <SelectItem value="system">{t('payments.payment_methods.system')}</SelectItem>
                    </SelectContent>
                  </Select>
                </div>
              </div>

              <ColumnPicker
                columns={PAYMENT_COLUMNS}
                isVisible={isVisible}
                onToggle={toggle}
                onReset={reset}
                hiddenCount={hiddenCount}
              />
            </div>

            {loading ? (
              <div className="flex justify-center items-center h-40">
                <div className="flex flex-col items-center gap-4">
                  <div className="relative w-12 h-12">
                    <Loader2 className="h-12 w-12 animate-spin text-primary/60" />
                  </div>
                  <p className="text-muted-foreground font-medium">{t('payments.loading')}</p>
                </div>
              </div>
            ) : loadError ? (
              <div role="alert" className="space-y-3 py-6"><p>{t('payments.errors.load_failed')}</p><Button variant="outline" onClick={() => setRetryList(value => value + 1)}>{t('payments.try_again', { defaultValue: 'Try again' })}</Button></div>
            ) : (
              <div className="space-y-4">
                <div className="rounded-xl border border-border/50 overflow-hidden shadow-sm">
                  <Table>
                    <TableHeader>
                      <TableRow className="bg-gradient-to-r from-muted/50 to-muted/30 hover:bg-gradient-to-r hover:from-muted/50 hover:to-muted/30 border-b border-border/50">
                        {isVisible('id') && <TableHead className="font-bold text-foreground">{t('common.id')}</TableHead>}
                        <TableHead className="font-bold text-foreground">{t('payments.table.invoice')}</TableHead>
                        <TableHead className="font-bold text-foreground">{t('payments.table.client')}</TableHead>
                        <TableHead className="font-bold text-foreground">{t('payments.table.date')}</TableHead>
                        <TableHead className="font-bold text-foreground">{t('payments.table.amount')}</TableHead>
                        {isVisible('currency') && <TableHead className="font-bold text-foreground">{t('payments.table.currency')}</TableHead>}
                        {isVisible('method') && <TableHead className="font-bold text-foreground">{t('payments.table.method')}</TableHead>}
                        {isVisible('reference') && <TableHead className="font-bold text-foreground">{t('payments.table.reference')}</TableHead>}
                        {isVisible('notes') && <TableHead className="font-bold text-foreground">{t('payments.table.notes')}</TableHead>}
                        <TableHead className="font-bold text-foreground">{t('payments.table.status')}</TableHead>
                        <TableHead className="text-right font-bold text-foreground">{t('payments.table.actions')}</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {filteredPayments.length > 0 ? (
                        filteredPayments.map((payment) => (
                          <TableRow key={payment.id} className="hover:bg-muted/50 transition-all duration-200 border-b border-border/30">
                            {isVisible('id') && <TableCell className="font-mono text-sm text-muted-foreground">#{payment.id}</TableCell>}
                            <TableCell className="font-semibold text-foreground">
                              <Link to={`/invoices/view/${payment.invoice_id}`} className="text-primary hover:underline transition-all">
                                {payment.invoice_number || 'N/A'}
                              </Link>
                            </TableCell>
                            <TableCell className="text-foreground">{payment.client_name || 'N/A'}</TableCell>
                            <TableCell className="text-muted-foreground text-sm">
                              {payment.payment_date ? new Date(payment.payment_date).toLocaleDateString('en-US', { timeZone: 'UTC' }) : 'N/A'} UTC
                            </TableCell>
                            <TableCell className="font-semibold text-foreground">
                              <CurrencyDisplay amount={payment.amount || 0} currency={payment.currency || 'USD'} />
                            </TableCell>
                            {isVisible('currency') && <TableCell className="text-muted-foreground text-sm">{payment.currency || 'N/A'}</TableCell>}
                            {isVisible('method') && (
                              <TableCell>
                                <Badge variant="outline" className={`capitalize font-medium ${methodBadgeClass(payment.payment_method)}`}>
                                  {formatBadgeLabel(payment.payment_method)}
                                </Badge>
                              </TableCell>
                            )}
                            {isVisible('reference') && <TableCell className="text-muted-foreground text-sm font-mono">{payment.reference_number || '—'}</TableCell>}
                            {isVisible('notes') && <TableCell className="text-muted-foreground text-sm max-w-[200px] truncate">{payment.notes || '—'}</TableCell>}
                            <TableCell>
                              <Badge variant="outline" className={`capitalize font-medium ${statusBadgeClass(payment.status)}`}>
                                {formatBadgeLabel(payment.status)}
                              </Badge>
                            </TableCell>
                            <TableCell className="text-right">
                              <DropdownMenu>
                                <DropdownMenuTrigger asChild>
                                  <Button variant="ghost" size="icon" className="h-11 w-11" aria-label={t('payments.actions_for', { defaultValue: 'Actions for payment {{id}}', id: payment.id })}>
                                    <MoreHorizontal className="h-4 w-4" />
                                  </Button>
                                </DropdownMenuTrigger>
                                <DropdownMenuContent align="end">
                                  <DropdownMenuItem onClick={() => setSharePaymentId(payment.id)}>
                                    <Share2 className="mr-2 h-4 w-4" /> {t('payments.share', { defaultValue: 'Share' })}
                                  </DropdownMenuItem>
                                </DropdownMenuContent>
                              </DropdownMenu>
                              <ShareButton
                                recordType="payment"
                                recordId={payment.id}
                                open={sharePaymentId === payment.id}
                                onOpenChange={(isOpen: boolean) => { if (!isOpen) setSharePaymentId(null); }}
                              />
                            </TableCell>
                          </TableRow>
                        ))
                      ) : (
                        <TableRow>
                          <TableCell colSpan={6 + (isVisible('id') ? 1 : 0) + (isVisible('currency') ? 1 : 0) + (isVisible('method') ? 1 : 0) + (isVisible('reference') ? 1 : 0) + (isVisible('notes') ? 1 : 0)} className="h-auto p-0 border-none">
                            <TableEmptyState
                              icon={<CreditCard />}
                              title={searchQuery || methodFilter !== 'all' ? t('payments.no_matches', { defaultValue: 'No matching payments' }) : t('payments.no_payments')}
                              description={searchQuery || methodFilter !== 'all' ? t('payments.adjust_filters', { defaultValue: 'Try a different search or payment method.' }) : t('payments.no_payments_description')}
                            />
                          </TableCell>
                        </TableRow>
                      )}
                    </TableBody>
                  </Table>
                </div>

                {totalCount > pageSize && (
                  <div className="flex flex-col sm:flex-row items-center justify-between gap-4 px-2 py-2">
                    <div className="text-sm text-muted-foreground order-2 sm:order-1">
                      {t('common.showing_of', {
                        count: filteredPayments.length,
                        total: totalCount,
                        defaultValue: `Showing ${filteredPayments.length} of ${totalCount} payments`
                      })}
                    </div>
                    <div className="flex items-center gap-2 order-1 sm:order-2">
                      <Button
                        variant="outline"
                        size="sm"
                        onClick={() => setCurrentPage(prev => Math.max(prev - 1, 1))}
                        disabled={currentPage === 1 || loading}
                        aria-label={t('payments.previous_page', { defaultValue: 'Previous page' })}
                        className="h-11 w-11 p-0"
                      >
                        <ChevronLeft className="h-4 w-4" />
                      </Button>
                      <div className="flex items-center px-4 text-sm font-medium bg-muted/30 h-9 rounded-lg border border-border/50">
                        {t('common.page_of', {
                          current: currentPage,
                          total: totalPages,
                          defaultValue: `Page ${currentPage} of ${totalPages}`
                        })}
                      </div>
                      <Button
                        variant="outline"
                        size="sm"
                        onClick={() => setCurrentPage(prev => Math.min(prev + 1, totalPages))}
                        disabled={currentPage === totalPages || loading}
                        aria-label={t('payments.next_page', { defaultValue: 'Next page' })}
                        className="h-11 w-11 p-0"
                      >
                        <ChevronRight className="h-4 w-4" />
                      </Button>
                    </div>
                  </div>
                )}
              </div>
            )}
          </ContentSection>
        </ProfessionalCard>

        <div className="space-y-6 xl:sticky xl:top-[calc(var(--app-header-h,65px)_+_1.5rem)] self-start">
          <ProfessionalCard variant="elevated" className="dashboard-highlight-block dashboard-highlight-block-secondary">
            <ProfessionalCardHeader>
              <div className="flex items-start justify-between gap-3">
                <div className="space-y-1">
                  <ProfessionalCardTitle className="flex items-center gap-2 text-xl">
                    <Sparkles className="h-5 w-5 text-primary" />
                    {t("payments.stripe_sidebar.title", "Stripe")}
                  </ProfessionalCardTitle>
                  <ProfessionalCardDescription>
                    {t(
                      "payments.stripe_sidebar.description",
                      "A quick view of your Stripe setup and latest Stripe payments."
                    )}
                  </ProfessionalCardDescription>
                </div>
              </div>
            </ProfessionalCardHeader>

            <ProfessionalCardContent className="space-y-4">
              {(stripeSettingsLoading || recentStripePaymentLoading) ? (
                <div className="flex items-center gap-3 rounded-xl border border-border/50 bg-muted/20 p-4 text-sm text-muted-foreground">
                  <Loader2 className="h-4 w-4 animate-spin" />
                  <span>{t("payments.stripe_sidebar.loading", "Loading Stripe details...")}</span>
                </div>
              ) : sidebarError ? (
                <div role="alert" className="space-y-3"><p>{t('payments.stripe_load_failed', { defaultValue: 'Unable to load Stripe details.' })}</p><Button variant="outline" onClick={() => setRetrySidebar(value => value + 1)}>{t('payments.try_again', { defaultValue: 'Try again' })}</Button></div>
              ) : (
                <>
                  {canShowStripePaymentCard && recentStripePayments.length > 0 ? (
                    <div className="space-y-4 max-h-[600px] overflow-y-auto pr-2">
                      {recentStripePayments.map(payment => (
                        <div key={payment.id} className="space-y-4 rounded-xl border border-border/50 bg-muted/20 p-4">
                         <div className="flex items-center justify-between gap-2">
                           <p className="font-medium text-foreground">
                             {stripeSettings.stripe.accountLabel || t("payments.payment_methods.stripe")}
                           </p>
                           <Badge>
                             {stripeConfigured
                               ? t("settings.payment_settings.configured", "Configured")
                               : t("payments.payment_methods.stripe")}
                           </Badge>
                         </div>
     
                         <div className="space-y-2 text-sm">
                           <div className="flex items-center justify-between gap-3">
                             <span className="text-muted-foreground">{t("payments.table.amount")}</span>
                             <span className="font-semibold text-foreground">
                               <CurrencyDisplay
                                 amount={payment.amount || 0}
                                 currency={payment.currency || "USD"}
                               />
                             </span>
                           </div>
                           <div className="flex items-center justify-between gap-3">
                             <span className="text-muted-foreground">{t("payments.table.client")}</span>
                             <span className="font-medium text-foreground">{payment.client_name || "N/A"}</span>
                           </div>
                           <div className="flex items-center justify-between gap-3">
                             <span className="text-muted-foreground">{t("payments.table.invoice")}</span>
                             <span className="font-medium text-foreground">{payment.invoice_number || "N/A"}</span>
                           </div>
                           <div className="flex items-center justify-between gap-3">
                             <span className="text-muted-foreground">{t("payments.table.date")}</span>
                             <span className="font-medium text-foreground">
                               {payment.payment_date
                                 ? new Date(payment.payment_date).toLocaleDateString(undefined, { timeZone: "UTC" })
                                 : "N/A"}
                             </span>
                           </div>
                         </div>
     
                         <Button asChild variant="outline" className="w-full">
                           <Link to={`/invoices/view/${payment.invoice_id}`}>
                             <ExternalLink className="mr-2 h-4 w-4" />
                             {t("payments.stripe_sidebar.open_invoice", "Open invoice")}
                           </Link>
                         </Button>
                        </div>
                      ))}
                    </div>
                  ) : stripeConfigured ? (
                    <div className="space-y-3 rounded-xl border border-dashed border-border/60 bg-muted/10 p-4">
                      <Badge>{t("settings.payment_settings.configured", "Configured")}</Badge>
                      <p className="text-sm text-muted-foreground">
                        {t(
                          "payments.stripe_sidebar.no_recent_payment",
                          "Stripe is configured. Your latest Stripe payments will appear here once recorded."
                        )}
                      </p>
                    </div>
                  ) : (
                    <div className="space-y-4 rounded-xl border border-dashed border-primary/30 bg-primary/5 p-4">
                      <div className="space-y-2">
                        <p className="font-medium text-foreground">
                          {t("payments.stripe_sidebar.not_configured_title", "Stripe is not configured")}
                        </p>
                        <p className="text-sm text-muted-foreground">
                          {t(
                            "payments.stripe_sidebar.not_configured_description",
                            "Configure Stripe in Payment Settings to surface your latest Stripe activity here."
                          )}
                        </p>
                      </div>
                      {isAdmin ? (
                        <Button asChild className="w-full">
                          <Link to="/settings?tab=payments">
                            <Settings className="mr-2 h-4 w-4" />
                            {t("payments.stripe_sidebar.configure", "Configure Stripe")}
                          </Link>
                        </Button>
                      ) : (
                        <p className="text-sm text-muted-foreground">
                          {t(
                            "payments.stripe_sidebar.ask_admin",
                            "Ask an administrator to configure Stripe in Settings."
                          )}
                        </p>
                      )}
                    </div>
                  )}

                  {stripeConfigured && (
                    <Dialog open={isStripeHistoryOpen} onOpenChange={setIsStripeHistoryOpen}>
                      <DialogTrigger asChild>
                        <Button variant="outline" className="w-full">
                          {t('payments.stripe_history.open', { defaultValue: 'View Stripe Account History' })}
                        </Button>
                      </DialogTrigger>
                      <DialogContent className="max-w-4xl max-h-[80vh] flex flex-col">
                        <DialogHeader>
                          <DialogTitle>{t('payments.stripe_history.title', { defaultValue: 'Stripe Account History' })}</DialogTitle>
                          <DialogDescription>{t('payments.stripe_history.description', { defaultValue: 'Your latest 30 charges synced directly from Stripe.' })}</DialogDescription>
                        </DialogHeader>
                        <div className="flex-1 overflow-auto mt-4 px-1">
                          {stripeHistoryLoading ? (
                            <div className="flex justify-center p-8"><Loader2 className="h-8 w-8 animate-spin" /></div>
                          ) : historyError ? (
                            <div role="alert" className="space-y-3 p-8"><p>{t('payments.stripe_history.load_failed', { defaultValue: 'Unable to load Stripe history.' })}</p><Button variant="outline" onClick={fetchStripeHistory}>{t('payments.try_again', { defaultValue: 'Try again' })}</Button></div>
                          ) : stripeHistory.length === 0 ? (
                            <div className="text-center p-8 text-muted-foreground">{t('payments.stripe_history.empty', { defaultValue: 'No recent charges found on Stripe.' })}</div>
                          ) : (
                            <Table>
                              <TableHeader>
                                <TableRow>
                                  <TableHead>{t('payments.table.date')}</TableHead>
                                  <TableHead>{t('payments.stripe_history.charge_description', { defaultValue: 'Description' })}</TableHead>
                                  <TableHead>{t('payments.stripe_history.customer', { defaultValue: 'Customer' })}</TableHead>
                                  <TableHead>{t('payments.table.amount')}</TableHead>
                                  <TableHead>{t('payments.table.status')}</TableHead>
                                  <TableHead><span className="sr-only">{t('payments.stripe_history.receipt', { defaultValue: 'Receipt' })}</span></TableHead>
                                </TableRow>
                              </TableHeader>
                              <TableBody>
                                {stripeHistory.map(charge => (
                                  <TableRow key={charge.id}>
                                    <TableCell>{new Date(charge.payment_date).toLocaleDateString()}</TableCell>
                                    <TableCell>{charge.description || "—"}</TableCell>
                                    <TableCell>{charge.client_name || "—"}</TableCell>
                                    <TableCell>
                                      <CurrencyDisplay amount={charge.amount} currency={charge.currency} />
                                    </TableCell>
                                    <TableCell>
                                      <Badge variant="outline">{charge.status}</Badge>
                                    </TableCell>
                                    <TableCell className="text-right">
                                      {charge.receipt_url && (
                                        <Button asChild variant="ghost" size="sm"><a href={charge.receipt_url} target="_blank" rel="noopener noreferrer">{t('payments.stripe_history.receipt', { defaultValue: 'Receipt' })} <ExternalLink className="ml-2 h-4 w-4" /></a></Button>
                                      )}
                                    </TableCell>
                                  </TableRow>
                                ))}
                              </TableBody>
                            </Table>
                          )}
                        </div>
                      </DialogContent>
                    </Dialog>
                  )}
                </>
              )}
            </ProfessionalCardContent>
          </ProfessionalCard>
        </div>
      </div>
    </div>
  );
};

export default Payments;
