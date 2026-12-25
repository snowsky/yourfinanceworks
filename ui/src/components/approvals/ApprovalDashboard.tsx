import React, { useState, useEffect, useRef } from 'react';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import { StatCard } from '@/components/dashboard/StatCard';
import { CurrencyDisplay } from '@/components/ui/currency-display';
import { PendingApprovalsList } from './PendingApprovalsList';
import { ProcessedExpensesList } from './ProcessedExpensesList';
import { ProcessedInvoicesList } from './ProcessedInvoicesList';
import { approvalApi } from '@/lib/api';
import { ApprovalDashboardStats, PendingInvoiceApproval } from '@/types';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs';
import {
  Clock,
  CheckCircle,
  XCircle,
  AlertTriangle,
  Timer,
  History,
  FileText,
  Lock,
  Search
} from 'lucide-react';
import { toast } from 'sonner';
import { canPerformActions } from '@/utils/auth';
import ApprovalHelpTooltips, { HelpTooltip, QuickHelp } from '@/components/help/ApprovalHelpTooltips';
import { useTranslation } from 'react-i18next';
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table';
import { Button } from '@/components/ui/button';
import { Loader2 } from 'lucide-react';
import { Link } from 'react-router-dom';
import { formatDate } from '@/lib/utils';
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogDescription } from '@/components/ui/dialog';
import { Textarea } from '@/components/ui/textarea';
import { Label } from '@/components/ui/label';


export function ApprovalDashboard() {
  const { t } = useTranslation();
  const [stats, setStats] = useState<ApprovalDashboardStats | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshKey, setRefreshKey] = useState(0);
  const [invoiceApprovals, setInvoiceApprovals] = useState<PendingInvoiceApproval[]>([]);
  const [invoiceApprovalsLoading, setInvoiceApprovalsLoading] = useState(false);
  const [approving, setApproving] = useState<number | null>(null);
  const [rejecting, setRejecting] = useState<number | null>(null);
  const [licenseError, setLicenseError] = useState(false);
  const [invoiceSearchQuery, setInvoiceSearchQuery] = useState('');
  const [invoicePage, setInvoicePage] = useState(0);
  const [invoiceTotal, setInvoiceTotal] = useState(0);
  const [invoiceError, setInvoiceError] = useState(false);
  const [statsError, setStatsError] = useState(false);
  const [rejectTarget, setRejectTarget] = useState<PendingInvoiceApproval | null>(null);
  const [rejectReason, setRejectReason] = useState('');
  const invoiceRequestId = useRef(0);

  useEffect(() => {
    const fetchStats = async () => {
      try {
        setLoading(true);
        setLicenseError(false);
        setStatsError(false);
        const data = await approvalApi.getDashboardStats();
        setStats(data);
      } catch (error: any) {
        console.error('Failed to fetch approval stats:', error);
        // Check if it's a license/feature error (403 or specific error message)
        if (error?.response?.status === 403 || error?.message?.includes('license') || error?.message?.includes('feature')) {
          setLicenseError(true);
        } else {
          setStatsError(true);
        }
      } finally {
        setLoading(false);
      }
    };

    fetchStats();
  }, [refreshKey, t]);

  useEffect(() => {
    const fetchInvoiceApprovals = async () => {
      const currentRequest = ++invoiceRequestId.current;
      try {
        setInvoiceApprovalsLoading(true);
        setInvoiceError(false);
        const response = await approvalApi.getPendingInvoiceApprovals({ limit: 10, offset: invoicePage * 10, search: invoiceSearchQuery });
        if (currentRequest !== invoiceRequestId.current) return;
        setInvoiceApprovals(response.approvals || []);
        setInvoiceTotal(response.total);
      } catch (error) {
        if (currentRequest !== invoiceRequestId.current) return;
        console.error('Failed to fetch pending invoice approvals:', error);
        setInvoiceError(true);
      } finally {
        if (currentRequest === invoiceRequestId.current) setInvoiceApprovalsLoading(false);
      }
    };

    fetchInvoiceApprovals();
  }, [refreshKey, invoicePage, invoiceSearchQuery]);

  const handleApprovalAction = () => {
    // Refresh stats when an approval action is completed
    setRefreshKey(prev => prev + 1);
  };

  const handleApproveInvoice = async (approvalId: number) => {
    try {
      setApproving(approvalId);
      await approvalApi.approveInvoice(approvalId, '');
      toast.success(t('approvalDashboard.invoice_approved', 'Invoice approved successfully'));
      setInvoiceApprovals(prev => prev.filter(a => a.id !== approvalId));
      if (invoiceApprovals.length === 1 && invoicePage > 0) setInvoicePage(p => p - 1);
      handleApprovalAction();
    } catch (error) {
      console.error('Failed to approve invoice:', error);
      toast.error(t('approvalDashboard.invoice_approve_error', 'Failed to approve invoice'));
    } finally {
      setApproving(null);
    }
  };

  const handleRejectInvoice = async (approvalId: number) => {
    try {
      setRejecting(approvalId);
      await approvalApi.rejectInvoice(approvalId, rejectReason.trim(), '');
      setRejectTarget(null);
      setRejectReason('');
      toast.success(t('approvalDashboard.invoice_rejected', 'Invoice rejected successfully'));
      setInvoiceApprovals(prev => prev.filter(a => a.id !== approvalId));
      if (invoiceApprovals.length === 1 && invoicePage > 0) setInvoicePage(p => p - 1);
      handleApprovalAction();
    } catch (error) {
      console.error('Failed to reject invoice:', error);
      toast.error(t('approvalDashboard.invoice_reject_error', 'Failed to reject invoice'));
    } finally {
      setRejecting(null);
    }
  };

  if (licenseError) {
    return (
      <div className="h-full space-y-8 fade-in dashboard-highlight-mode dashboard-shell p-0">
        <div className="dashboard-highlight-block dashboard-highlight-block-primary dashboard-hero bg-gradient-to-r from-primary/10 via-primary/5 to-transparent rounded-2xl border border-primary/20 p-6 md:p-7 backdrop-blur-sm">
          <div className="space-y-2">
            <h1 className="text-3xl md:text-4xl font-bold tracking-tight leading-tight">{t('approvalDashboard.title')}</h1>
            <p className="text-muted-foreground text-sm md:text-base">{t('approvalDashboard.description')}</p>
          </div>
        </div>

        <div className="bg-warning/10 border border-warning/30 rounded-lg p-6">
          <div className="flex items-start gap-4">
            <div className="flex-shrink-0">
              <Lock className="h-8 w-8 text-warning" />
            </div>
            <div className="flex-1">
              <h2 className="text-xl font-semibold text-warning mb-2">
                Approval Workflows Require a Business License
              </h2>
              <p className="text-warning mb-4">
                The approval workflows feature is part of our Business Edition. Upgrade your license to access:
              </p>
              <ul className="list-disc list-inside text-warning mb-4 space-y-1">
                <li>Multi-level approval workflows for expenses and invoices</li>
                <li>Customizable approval rules based on amount thresholds</li>
                <li>Approval delegation and escalation</li>
                <li>Comprehensive approval analytics and reporting</li>
              </ul>
              <div>
                <Button asChild variant="default">
                  <Link to="/settings?tab=license">Manage License</Link>
                </Button>
              </div>
            </div>
          </div>
        </div>
      </div>
    );
  }

  return (
    <ApprovalHelpTooltips context="dashboard">
      <div className="h-full space-y-8 fade-in dashboard-highlight-mode dashboard-shell">
        {/* Dashboard Header with Professional Styling */}
        <div className="dashboard-highlight-block dashboard-highlight-block-primary dashboard-hero bg-gradient-to-r from-primary/10 via-primary/5 to-transparent rounded-2xl border border-primary/20 p-6 md:p-7 backdrop-blur-sm">
          <div className="flex flex-col gap-5 xl:flex-row xl:items-center xl:justify-between">
            <div className="space-y-2 flex-1">
              <h1 className="text-3xl md:text-4xl font-bold tracking-tight leading-tight">{t('approvalDashboard.title')}</h1>
              <p className="text-muted-foreground text-sm md:text-base">{t('approvalDashboard.description')}</p>
            </div>
            <div className="flex flex-shrink-0 flex-wrap items-center gap-4">
              {canPerformActions() && (
                <>
                  <Button asChild variant="outline">
                    <Link to="/approvals/delegations">{t('approvalDelegation.title')}</Link>
                  </Button>
                  <Button asChild variant="outline">
                    <Link to="/approvals/reports">{t('approvalReports.title')}</Link>
                  </Button>
                </>
              )}
              <QuickHelp context="dashboard" />
            </div>
          </div>
        </div>

        {/* Dashboard Stats */}
        {statsError ? <div role="alert" className="rounded-lg border p-4 flex flex-wrap items-center gap-3"><span>{t('approvalDashboard.stats_load_error', 'Could not load approval statistics.')}</span><Button variant="outline" onClick={handleApprovalAction}>{t('approvalDashboard.retry', 'Retry')}</Button></div> : <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-5 gap-4">
          <HelpTooltip id="pending_count" context="dashboard" className="grid">
            <StatCard
              title={t('approvalDashboard.pending_approvals')}
              value={stats?.pending_count?.toString() || '0'}
              icon={Clock}
              description={t('approvalDashboard.awaiting_review')}
              loading={loading}
              variant={stats && stats.pending_count > 0 ? 'warning' : 'default'}
            />
          </HelpTooltip>

          <StatCard
            title={t('approvalDashboard.approved_today')}
            value={stats?.approved_today?.toString() || '0'}
            icon={CheckCircle}
            description={t('approvalDashboard.items_approved_today')}
            loading={loading}
            variant="success"
          />

          <StatCard
            title={t('approvalDashboard.rejected_today')}
            value={stats?.rejected_today?.toString() || '0'}
            icon={XCircle}
            description={t('approvalDashboard.items_rejected_today')}
            loading={loading}
            variant="destructive"
          />

          <StatCard
            title={t('approvalDashboard.overdue')}
            value={stats?.overdue_count?.toString() || '0'}
            icon={AlertTriangle}
            description={t('approvalDashboard.pending_days')}
            loading={loading}
            variant={stats && stats.overdue_count > 0 ? 'destructive' : 'default'}
          />

          <StatCard
            title={t('approvalDashboard.avg_approval_time')}
            value={stats ? `${Math.round(stats.average_approval_time_hours)}h` : '0h'}
            icon={Timer}
            description={t('approvalDashboard.avg_time_to_approve')}
            loading={loading}
          />
        </div>

        }
        {/* Pending Approvals List with Tabs */}
        <Card className="dashboard-highlight-block dashboard-highlight-block-primary border-border/50 shadow-sm">
          <CardHeader>
            <CardTitle className="flex items-center justify-between">
              <div className="flex items-center gap-2">
                <Clock className="h-5 w-5" />
                {t('approvalDashboard.pending_approvals')}
              </div>
              <HelpTooltip id="filter_options" context="dashboard">
                <div className="text-sm text-muted-foreground cursor-help">
                  {t('approvalDashboard.filter_sort_options')}
                </div>
              </HelpTooltip>
            </CardTitle>
          </CardHeader>
          <CardContent>
            <Tabs defaultValue="expenses" className="w-full tabs-professional">
              <TabsList className="grid w-full grid-cols-2 bg-gradient-to-r from-muted/50 to-muted/30 border border-border/50 rounded-lg p-1">
                <TabsTrigger value="expenses" className="data-[state=active]:bg-background data-[state=active]:shadow-sm transition-all duration-200">{t('approvalDashboard.expenses', 'Expenses')}</TabsTrigger>
                <TabsTrigger value="invoices" className="data-[state=active]:bg-background data-[state=active]:shadow-sm transition-all duration-200">{t('approvalDashboard.invoices', 'Invoices')}</TabsTrigger>
              </TabsList>

              <TabsContent value="expenses" className="mt-4">
                <PendingApprovalsList onApprovalAction={handleApprovalAction} />
              </TabsContent>

              <TabsContent value="invoices" className="mt-4 space-y-4">
                      <div className="relative">
                        <Search className="absolute left-3 top-1/2 transform -translate-y-1/2 text-muted-foreground h-4 w-4" />
                        <Input
                          aria-label={t('approvalDashboard.search_invoices', 'Search invoices')}
                          placeholder={t('approvalDashboard.search_invoices_placeholder')}
                          value={invoiceSearchQuery}
                          onChange={(e) => { setInvoicePage(0); setInvoiceSearchQuery(e.target.value); }}
                          className="pl-10"
                        />
                      </div>
                {invoiceApprovalsLoading ? (
                  <div className="flex justify-center items-center py-8">
                    <Loader2 className="h-6 w-6 animate-spin" />
                  </div>
                ) : invoiceError ? (
                  <div role="alert" className="space-y-3"><p>{t('approvalDashboard.invoices_load_error', 'Could not load pending invoices.')}</p><Button variant="outline" onClick={handleApprovalAction}>{t('approvalDashboard.retry', 'Retry')}</Button></div>
                ) : (
                  <>


                    {invoiceApprovals.length === 0 ? (
                      <div className="flex flex-col items-center justify-center py-12 text-center animate-in fade-in zoom-in duration-300">
                        <div className="bg-primary/5 p-6 rounded-full mb-6 ring-8 ring-primary/2">
                          <FileText className="h-12 w-12 text-primary/40" />
                        </div>
                        <h3 className="text-xl font-semibold mb-2">
                          {invoiceSearchQuery
                            ? t('approvalDashboard.no_approvals_match_your_search_criteria')
                            : t('approvalDashboard.no_pending_invoice_approvals_title')}
                        </h3>
                        <p className="text-muted-foreground max-w-sm mx-auto mb-8">
                          {invoiceSearchQuery
                            ? t('approvalDashboard.try_adjusting_filters')
                            : t('approvalDashboard.no_pending_invoice_approvals_description')}
                        </p>
                      </div>
                    ) : (
                      <div className="overflow-x-auto">
                        <Table>
                          <TableHeader>
                            <TableRow>
                              <TableHead>{t('approvalDashboard.invoice_number', 'Invoice number')}</TableHead>
                              <TableHead>{t('approvalDashboard.client', 'Client')}</TableHead>
                              <TableHead>{t('approvalDashboard.amount', 'Amount')}</TableHead>
                              <TableHead>{t('approvalDashboard.submitted', 'Submitted')}</TableHead>
                              <TableHead>{t('approvalDashboard.actions', 'Actions')}</TableHead>
                            </TableRow>
                          </TableHeader>
                          <TableBody>
                            {invoiceApprovals
                              .map((approval) => (
                                <TableRow key={approval.id}>
                                  <TableCell>
                                    <Link
                                      to={`/invoices/view/${approval.invoice_id}`}
                                      className="text-primary hover:underline font-medium"
                                    >
                                      {approval.invoice_number}
                                    </Link>
                                    {approval.on_behalf_of && (
                                      <p className="text-xs text-muted-foreground">
                                        {t('approvalDelegation.on_behalf_of', { defaultValue: 'For {{name}}', name: approval.on_behalf_of })}
                                      </p>
                                    )}
                                  </TableCell>
                                  <TableCell>{approval.client_name}</TableCell>
                                  <TableCell>
                                    <CurrencyDisplay
                                      amount={approval.amount}
                                      currency={approval.currency || 'USD'}
                                    />
                                  </TableCell>
                                  <TableCell>{formatDate(approval.submitted_at)}</TableCell>
                                  <TableCell>
                                    <div className="flex gap-2">
                                      <Button
                                        size="sm"
                                        variant="outline"
                                        onClick={() => handleApproveInvoice(approval.id)}
                                        disabled={approving === approval.id || rejecting === approval.id}
                                        className="text-success hover:text-success"
                                      >
                                        {approving === approval.id ? (
                                          <Loader2 className="h-4 w-4 animate-spin" />
                                        ) : (
                                          <CheckCircle className="h-4 w-4" />
                                        )}
                                        {t('approvalDashboard.approve', 'Approve')}
                                      </Button>
                                      <Button
                                        size="sm"
                                        variant="outline"
                                        onClick={() => setRejectTarget(approval)}
                                        disabled={approving === approval.id || rejecting === approval.id}
                                        className="text-destructive hover:text-destructive"
                                      >
                                        {rejecting === approval.id ? (
                                          <Loader2 className="h-4 w-4 animate-spin" />
                                        ) : (
                                          <XCircle className="h-4 w-4" />
                                        )}
                                        {t('approvalDashboard.reject', 'Reject')}
                                      </Button>
                                    </div>
                                  </TableCell>
                                </TableRow>
                              ))}
                          </TableBody>
                        </Table>
                      </div>
                    )}
                    {invoiceTotal > 10 && <div className="flex flex-wrap items-center justify-between gap-2"><span>{t('approvalDashboard.invoice_page_count', { defaultValue: 'Showing {{start}}–{{end}} of {{total}} invoices', start: invoicePage * 10 + 1, end: Math.min((invoicePage + 1) * 10, invoiceTotal), total: invoiceTotal })}</span><div className="flex gap-2"><Button variant="outline" disabled={invoicePage === 0} onClick={() => setInvoicePage(p => p - 1)}>{t('approvalDashboard.previous', 'Previous')}</Button><Button variant="outline" disabled={(invoicePage + 1) * 10 >= invoiceTotal} onClick={() => setInvoicePage(p => p + 1)}>{t('approvalDashboard.next', 'Next')}</Button></div></div>}
                  </>
                )}
              </TabsContent>
            </Tabs>
          </CardContent>
        </Card>

        {/* Processed Items List */}
        <Card className="dashboard-highlight-block dashboard-highlight-block-primary border-border/50 shadow-sm">
          <CardHeader>
            <CardTitle className="flex items-center justify-between">
              <div className="flex items-center gap-2">
                <History className="h-5 w-5" />
                {t('approvalDashboard.processed_items')}
              </div>
              <HelpTooltip id="processed_items" context="dashboard">
                <div className="text-sm text-muted-foreground cursor-help">
                  {t('approvalDashboard.items_approved_rejected')}
                </div>
              </HelpTooltip>
            </CardTitle>
          </CardHeader>
          <CardContent>
            <Tabs defaultValue="expenses" className="w-full tabs-professional">
              <TabsList className="grid w-full grid-cols-2 bg-gradient-to-r from-muted/50 to-muted/30 border border-border/50 rounded-lg p-1">
                <TabsTrigger value="expenses" className="data-[state=active]:bg-background data-[state=active]:shadow-sm transition-all duration-200">{t('approvalDashboard.expenses', 'Expenses')}</TabsTrigger>
                <TabsTrigger value="invoices" className="data-[state=active]:bg-background data-[state=active]:shadow-sm transition-all duration-200">{t('approvalDashboard.invoices', 'Invoices')}</TabsTrigger>
              </TabsList>

              <TabsContent value="expenses" className="mt-4">
                <ProcessedExpensesList />
              </TabsContent>

              <TabsContent value="invoices" className="mt-4">
                <ProcessedInvoicesList />
              </TabsContent>
            </Tabs>
          </CardContent>
        </Card>
        <Dialog open={!!rejectTarget} onOpenChange={(open) => { if (!open && rejecting === null) { setRejectTarget(null); setRejectReason(''); } }}>
          <DialogContent><DialogHeader><DialogTitle>{t('approvalDashboard.reject_invoice', 'Reject invoice')}</DialogTitle><DialogDescription>{t('approvalDashboard.reject_invoice_description', { defaultValue: 'Explain why invoice {{number}} is being rejected.', number: rejectTarget?.invoice_number })}</DialogDescription></DialogHeader><Label htmlFor="invoice-rejection-reason">{t('approvalDashboard.rejection_reason', 'Rejection reason')}</Label><Textarea id="invoice-rejection-reason" value={rejectReason} onChange={e => setRejectReason(e.target.value)} required /><div className="flex flex-wrap justify-end gap-2"><Button variant="outline" disabled={rejecting !== null} onClick={() => { setRejectTarget(null); setRejectReason(''); }}>{t('approvalDashboard.cancel', 'Cancel')}</Button><Button variant="destructive" disabled={!rejectReason.trim() || rejecting !== null} onClick={() => rejectTarget && handleRejectInvoice(rejectTarget.id)}>{t('approvalDashboard.reject_invoice', 'Reject invoice')}</Button></div></DialogContent>
        </Dialog>
      </div>
    </ApprovalHelpTooltips>
  );
}
