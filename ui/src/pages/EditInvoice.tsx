import { useState, useEffect, useRef } from "react";
import { Link, useParams, useNavigate } from "react-router-dom";
import { cn, parseDateOnly } from "@/lib/utils";
import { InvoiceFormWithApproval } from "@/components/invoices/InvoiceFormWithApproval";
import { InvoiceStockImpact } from "@/components/invoices/InvoiceStockImpact";
import { InvoiceSectionHeader } from "@/components/invoices/InvoiceSectionHeader";
import { InvoiceHistoryDetailsModal } from "@/components/invoices/InvoiceHistoryDetailsModal";
import { invoiceApi, Invoice, getErrorMessage, expenseApi, Expense, approvalApi, InvoiceHistory, clientApi } from "@/lib/api";
import { API_BASE_URL, getTenantId } from "@/lib/api/_base";
import { canEditInvoice, canEditInvoicePayment } from "@/utils/auth";
import { Badge } from "@/components/ui/badge";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Dialog, DialogContent, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { toast } from "sonner";
import { Trash, Loader2, Package, Plus, FileText, DollarSign, Calendar, History, Eye, File, ArrowLeft, RotateCcw } from "lucide-react";
import { useTranslation } from 'react-i18next';
import { CurrencyDisplay } from '@/components/ui/currency-display';
import { ProfessionalButton } from "@/components/ui/professional-button";
import { ProfessionalCard, MetricCard } from "@/components/ui/professional-card";

const EditInvoice = () => {
  const { t } = useTranslation();
  const { id } = useParams<{ id: string }>();
  const navigate = useNavigate();
  const [invoice, setInvoice] = useState<Invoice | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(false);
  const [linkedExpenses, setLinkedExpenses] = useState<Expense[]>([]);
  const [availableExpenses, setAvailableExpenses] = useState<Expense[]>([]);
  const [linkSelect, setLinkSelect] = useState<string | undefined>(undefined);
  const [existingApproval, setExistingApproval] = useState<{ approver_id: number } | undefined>(undefined);
  const [invoiceHistory, setInvoiceHistory] = useState<InvoiceHistory[]>([]);
  const [showHistoryModal, setShowHistoryModal] = useState(false);
  const [selectedHistoryEntry, setSelectedHistoryEntry] = useState<InvoiceHistory | null>(null);
  const [showAllHistoryModal, setShowAllHistoryModal] = useState(false);
  const [showLivePreviewModal, setShowLivePreviewModal] = useState(false);
  const [livePreviewHtml, setLivePreviewHtml] = useState<string>('');
  const [livePreviewLoading, setLivePreviewLoading] = useState(false);
  const [reviewStatus, setReviewStatus] = useState<string | undefined>(undefined);
  const previewRef = useRef<(() => Record<string, unknown>) | null>(null);

  // Calculate payment editing permissions when invoice changes
  const canEditPayment = invoice ? canEditInvoicePayment(invoice) : false;

  // Fetch invoice history when invoice changes
  useEffect(() => {
    if (invoice?.id) {
      const fetchHistory = async () => {
        try {
          const history = await invoiceApi.getHistory(invoice.id);
          setInvoiceHistory(history);
        } catch (error) {
          console.warn("Failed to fetch invoice history:", error);
          setInvoiceHistory([]);
        }
      };
      fetchHistory();
    } else {
      setInvoiceHistory([]);
    }
  }, [invoice?.id]);

  useEffect(() => {
    const fetchInvoice = async () => {
      if (!id) {
        navigate("/invoices");
        return;
      }

      setLoading(true);
      try {
        const data = await invoiceApi.getInvoice(parseInt(id));

        // Check if user can edit this invoice
        const canEdit = canEditInvoice(data);
        const canEditPayment = canEditInvoicePayment(data);

        if (!canEdit && !canEditPayment) {
          if (data.status === 'approved') {
            toast.error(t('invoices.payment_only_edit'));
          } else {
            toast.error(t('invoices.locked_in_approval'));
          }
          navigate('/invoices');
          return;
        }

        // Check if items exists and has content
        if (!data.items || !Array.isArray(data.items) || data.items.length === 0) {
          console.warn("Invoice items are missing or empty:", data.items);
          toast.warning(t('invoices.errors.invoiceItemsMissing'));
        }

        setInvoice(data);
        setReviewStatus(data.review_status);
        try {
          const expenses = await expenseApi.getExpensesFiltered({ invoiceId: data.id });
          setLinkedExpenses(Array.isArray(expenses) ? expenses : []);
          const unlinked = await expenseApi.getExpensesFiltered({ unlinkedOnly: true });
          setAvailableExpenses(Array.isArray(unlinked) ? unlinked : []);

          // Fetch previous approvals to check if this invoice is under approval or was rejected
          if (data.status === 'pending_approval' || data.status === 'rejected') {
            try {
              const historyResponse = await approvalApi.getInvoiceApprovalHistory(data.id);

              // Find the latest pending or completed approval
              const latestApproval = historyResponse.approval_history
                .filter((a: any) => data.status === 'pending_approval' ? a.status === 'pending' : (a.status === 'approved' || a.status === 'rejected'))
                .sort((a: any, b: any) => {
                  const dateA = new Date(a.decided_at || a.submitted_at || a.timestamp).getTime();
                  const dateB = new Date(b.decided_at || b.submitted_at || b.timestamp).getTime();
                  return dateB - dateA;
                })[0];

              if (latestApproval) {
                setExistingApproval({ approver_id: latestApproval.approver_id });
              }
            } catch (approvalError) {
              console.warn("Failed to fetch approval history:", approvalError);
            }
          }
        } catch { }
      } catch (error) {
        console.error("Failed to fetch invoice:", error);
        toast.error(getErrorMessage(error, t));
        setError(true);
      } finally {
        setLoading(false);
      }
    };

    fetchInvoice();
  }, [id, navigate, t]);

  if (loading) {
    return (
      <>
        <div className="h-full flex justify-center items-center">
          <Loader2 className="h-8 w-8 animate-spin mr-2" />
          <p>{t('editInvoice.loadingInvoiceData')}</p>
        </div>
      </>
    );
  }

  if (error || !invoice) {
    return (
      <>
        <div className="h-full space-y-6 fade-in">
          <div>
            <h1 className="text-3xl font-bold">{t('editInvoice.invoiceNotFound')}</h1>
            <p className="text-muted-foreground">{t('editInvoice.invoiceNotFoundDescription')}</p>
          </div>
        </div>
      </>
    );
  }

  // Make sure invoice has an items array even if API didn't return one
  if (!invoice.items) {
    invoice.items = [];
  }

  // Handle live preview functionality — POSTs form data to server; renders same template as View screen
  const handleLivePreview = async () => {
    const payload = previewRef.current?.();
    if (!payload) return;
    setLivePreviewLoading(true);
    setShowLivePreviewModal(true);

    try {
      const tenantId = getTenantId();
      const headers: Record<string, string> = { 'Content-Type': 'application/json' };
      if (tenantId) headers['X-Tenant-ID'] = tenantId;

      const res = await fetch(`${API_BASE_URL}/invoices/preview`, {
        method: 'POST',
        headers,
        credentials: 'include',
        body: JSON.stringify(payload),
      });
      if (!res.ok) throw new Error(`Preview fetch failed: ${res.status}`);
      const html = await res.text();
      setLivePreviewHtml(html);
    } catch (error) {
      console.error("Failed to generate live preview:", error);
      toast.error(t('invoices.live_preview_failed'));
      setShowLivePreviewModal(false);
    } finally {
      setLivePreviewLoading(false);
    }
  };
  // Handle trigger review functionality
  const handleTriggerReview = async () => {
    if (!invoice?.id) return;

    try {
      const addNotification = (window as any).addAINotification;
      addNotification?.('processing', t('invoices.trigger_review'), t('invoices.review_starting', { number: invoice.number }));

      await invoiceApi.reReview(invoice.id);

      addNotification?.('success', t('invoices.review_triggered_success'), `#${invoice.number}`);
      toast.success(t('invoices.review_triggered_success'));

      // Only the status: replacing the invoice would reset the form and lose unsaved edits.
      setReviewStatus((await invoiceApi.getInvoice(invoice.id)).review_status);
    } catch (error: any) {
      toast.error(error?.message || t('invoices.review.trigger_failed'));
    }
  };


  // Handle history entry click
  const handleHistoryEntryClick = async (entry: InvoiceHistory) => {
    // Fetch client data for resolving client_id in history
    let clients: Array<{ id: number; name: string; email?: string }> = [];
    try {
      const clientsResponse = await clientApi.getClients();
      clients = clientsResponse.items;
    } catch (error) {
      console.warn("Failed to fetch clients for history modal:", error);
    }

    setSelectedHistoryEntry({
      ...entry,
      // Add clients array for the modal to use
      clients: clients
    } as any);
    setShowHistoryModal(true);
  };



  return (
    <>
      <div className="h-full space-y-8 fade-in">
        {/* Hero Header */}
        <div className="bg-gradient-to-r from-primary/10 via-primary/5 to-transparent rounded-2xl border border-primary/20 p-4 sm:p-8 backdrop-blur-sm">
          <div className="flex flex-col gap-4 lg:flex-row lg:items-center lg:justify-between">
            <div className="space-y-2">
              <div className="flex flex-wrap items-center gap-3">
                {/* A link, so unsaved edits are asked about before leaving. */}
                <ProfessionalButton asChild variant="outline" size="icon-lg" className="rounded-full">
                  <Link to="/invoices" aria-label={t('common.back_to_invoices')}>
                    <ArrowLeft className="h-4 w-4" />
                  </Link>
                </ProfessionalButton>
                <div className="flex items-center gap-2">
                  <Badge
                    variant={
                      invoice.status === 'paid' ? 'default' :
                        invoice.status === 'overdue' ? 'destructive' :
                          invoice.status === 'pending' || invoice.status === 'pending_approval' ? 'secondary' :
                            invoice.status === 'sent' ? 'secondary' : 'outline'
                    }
                    className={cn(
                      "px-3 py-1 font-medium capitalize",
                      invoice.status === 'paid' && "bg-success/10 text-success hover:bg-success/10 border-success/30",
                      invoice.status === 'overdue' && "bg-destructive/10 text-destructive hover:bg-destructive/10 border-destructive/30",
                      (invoice.status === 'pending' || invoice.status === 'pending_approval') && "bg-warning/10 text-warning hover:bg-warning/10 border-warning/30",
                      invoice.status === 'sent' && "bg-primary/10 text-primary hover:bg-primary/10 border-primary/30"
                    )}
                  >
                    {t(`invoices.status.${invoice.status}`, invoice.status.replace('_', ' '))}
                  </Badge>
                  {invoice.number && (
                    <Badge variant="secondary" className="px-3 py-1 font-mono font-medium">
                      #{invoice.number}
                    </Badge>
                  )}
                </div>
              </div>
              <h1 className="break-words text-3xl sm:text-4xl font-bold tracking-tight">
                {t('editInvoice.editInvoice')}
              </h1>
              <p className="text-lg text-muted-foreground">
                {t('editInvoice.updateInvoiceDetails')}
              </p>
            </div>

            <div className="flex min-w-0 max-w-full flex-wrap gap-2 [&_button]:max-w-full [&_button]:whitespace-normal [&_button]:h-auto [&_button]:min-h-10">
              <ProfessionalButton
                variant="outline"
                onClick={handleLivePreview}
                leftIcon={<Eye className="h-4 w-4" />}
                loading={livePreviewLoading}
              >
                {t('editInvoice.livePreview')}
              </ProfessionalButton>
              {(!reviewStatus || ['not_started', 'failed', 'rejected'].includes(reviewStatus)) && (
                <ProfessionalButton
                  variant="outline"
                  onClick={handleTriggerReview}
                  leftIcon={<RotateCcw className="h-4 w-4" />}
                >
                  {t('invoices.trigger_review')}
                </ProfessionalButton>
              )}
              <ProfessionalButton
                variant="outline"
                onClick={() => setShowAllHistoryModal(true)}
                leftIcon={<History className="h-4 w-4" />}
              >
                {t('editInvoice.viewHistory')} ({invoiceHistory.length})
              </ProfessionalButton>
            </div>
          </div>
        </div>

        <div>
          <h2 className="sr-only">{t('invoices.saved_summary')}</h2>
          <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-6">
            <MetricCard
              title={t('editInvoice.totalAmount')}
              value={
                <CurrencyDisplay
                  amount={invoice.amount || 0}
                  currency={invoice.currency || 'USD'}
                />
              }
              variant="default"
              icon={DollarSign}
            />

            <MetricCard
              title={t('editInvoice.due_date')}
              value={invoice.due_date ? parseDateOnly(invoice.due_date).toLocaleDateString() : t('invoices.not_set')}
              variant="success"
              icon={Calendar}
            />

            <MetricCard
              title={t('editInvoice.items')}
              value={invoice.items?.length || 0}
              variant="warning"
              icon={FileText}
            />

            <MetricCard
              title={t('invoices.linked_expenses_header')}
              value={linkedExpenses.length}
              variant="default"
              icon={Package}
            />
          </div>
        </div>

        <InvoiceFormWithApproval
          invoice={invoice}
          isEdit={true}
          existingApproval={existingApproval}
          canEditPayment={canEditPayment}
          previewRef={previewRef}
          onInvoiceUpdate={setInvoice}
        >
          {/* Inside, so the save bar ends the page instead of stopping above these. */}
          <div className="mt-8 space-y-8">
            <ProfessionalCard variant="elevated">
              <InvoiceSectionHeader
                icon={Package}
                title={t('invoices.linked_expenses_header')}
                description={t('invoices.connect_expenses_to_invoice')}
              />
              <div className="space-y-6">
                {/* Action Bar */}
                <div className="flex flex-col lg:flex-row gap-4">
                  <div className="flex-1 space-y-2">
                    <label htmlFor="link-expense" className="text-sm font-medium">
                      {t('invoices.link_existing_expense')}
                    </label>
                    <Select value={linkSelect} onValueChange={setLinkSelect}>
                      <SelectTrigger id="link-expense">
                        <SelectValue placeholder={t('invoices.choose_unlinked_expense')} />
                      </SelectTrigger>
                      <SelectContent className="rounded-xl">
                        {availableExpenses.length === 0 ? (
                          <div className="p-4 text-center text-sm text-muted-foreground italic">
                            {t('invoices.no_unlinked_expenses')}
                          </div>
                        ) : (
                          availableExpenses.map(e => (
                            <SelectItem key={e.id} value={String(e.id)} className="rounded-lg">
                              <div className="flex items-center justify-between w-full py-1">
                                <span className="font-medium">#{e.id} · {e.category}</span>
                                <Badge variant="outline" className="ml-4 font-mono bg-muted/50">
                                  <CurrencyDisplay amount={e.amount || 0} currency={e.currency || 'USD'} />
                                </Badge>
                              </div>
                            </SelectItem>
                          ))
                        )}
                      </SelectContent>
                    </Select>
                  </div>
                  <div className="flex flex-col sm:flex-row gap-3 lg:self-end">
                    <ProfessionalButton
                      disabled={!linkSelect}
                      onClick={async () => {
                        try {
                          if (!linkSelect) return;
                          const expId = Number(linkSelect);
                          const updated = await expenseApi.updateExpense(expId, { invoice_id: invoice!.id } as any);
                          // Optimistic local update
                          setLinkedExpenses(prev => [updated, ...prev.filter(e => e.id !== updated.id)]);
                          setAvailableExpenses(prev => prev.filter(e => e.id !== updated.id));
                          // Then refresh from server
                          try {
                            const [linked, unlinked] = await Promise.all([
                              expenseApi.getExpensesFiltered({ invoiceId: invoice!.id }),
                              expenseApi.getExpensesFiltered({ unlinkedOnly: true })
                            ]);
                            setLinkedExpenses(Array.isArray(linked) ? linked : []);
                            setAvailableExpenses(Array.isArray(unlinked) ? unlinked : []);
                          } catch { }
                          setLinkSelect(undefined);
                          toast.success(t('invoices.expense_linked_success'));
                        } catch (e: any) {
                          toast.error(e?.message || t('invoices.failed_to_link_expense'));
                        }
                      }}
                      size="lg"
                      className="px-6"
                      leftIcon={<Plus className="h-4 w-4" />}
                    >
                      {t('invoices.link_expense')}
                    </ProfessionalButton>
                    <ProfessionalButton asChild variant="outline" size="lg" className="px-6">
                      <Link to={`/expenses/new?amount=${invoice.amount || 0}&currency=${invoice.currency || 'USD'}&invoiceId=${invoice.id}`}>
                        <Plus className="h-4 w-4" />
                        {t('invoices.create_expense')}
                      </Link>
                    </ProfessionalButton>
                  </div>
                </div>

                {/* Expenses List */}
                {linkedExpenses.length === 0 ? (
                  <div className="text-center py-10 px-6 rounded-xl border-2 border-dashed border-border/50">
                    <h3 className="text-lg font-semibold text-foreground mb-2">{t('invoices.no_expenses_linked_yet')}</h3>
                    <p className="text-muted-foreground max-w-prose mx-auto">
                      {t('invoices.link_existing_expenses_description')}
                    </p>
                  </div>
                ) : (
                  <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                    {linkedExpenses.map((e) => (
                      <div key={e.id} className="flex items-center justify-between gap-4 rounded-xl border border-border/50 bg-background p-4">
                        <div className="flex items-center gap-4 flex-1">
                          <div className="p-3 bg-primary/10 rounded-xl">
                            <DollarSign className="h-5 w-5 text-primary" />
                          </div>
                          <div className="flex-1">
                            <div className="flex items-center gap-2 mb-1">
                              <span className="font-bold text-foreground tracking-tight">#{e.id}</span>
                              <Badge variant="outline" className="text-xs">
                                {e.category}
                              </Badge>
                            </div>
                            <p className="text-sm font-medium text-muted-foreground truncate max-w-[200px]">
                              {e.vendor || t('invoices.no_vendor')}
                            </p>
                          </div>
                        </div>
                        <div className="flex items-center gap-6">
                          <div className="text-right">
                            <p className="text-lg font-bold text-foreground">
                              <CurrencyDisplay amount={e.amount || 0} currency={e.currency || 'USD'} />
                            </p>
                          </div>
                          <ProfessionalButton
                            variant="ghost"
                            size="icon-lg"
                            aria-label={t('invoices.unlink_expense_named', { id: e.id })}
                            onClick={async () => {
                              try {
                                // Use null to explicitly clear the link on the backend
                                const updated = await expenseApi.updateExpense(e.id, { invoice_id: null } as any);
                                // Optimistic local update
                                setLinkedExpenses(prev => prev.filter(x => x.id !== updated.id));
                                setAvailableExpenses(prev => [updated, ...prev.filter(x => x.id !== updated.id)]);
                                // Then refresh from server
                                try {
                                  const [linked, unlinked] = await Promise.all([
                                    expenseApi.getExpensesFiltered({ invoiceId: invoice!.id }),
                                    expenseApi.getExpensesFiltered({ unlinkedOnly: true })
                                  ]);
                                  setLinkedExpenses(Array.isArray(linked) ? linked : []);
                                  setAvailableExpenses(Array.isArray(unlinked) ? unlinked : []);
                                } catch { }
                                toast.success(t('invoices.expense_unlinked_success'));
                              } catch (err: any) {
                                toast.error(err?.message || t('invoices.failed_to_unlink_expense'));
                              }
                            }}
                            className="text-muted-foreground hover:text-destructive hover:bg-destructive/10 rounded-xl"
                          >
                            <Trash className="h-4 w-4" />
                          </ProfessionalButton>
                        </div>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </ProfessionalCard>
            <InvoiceStockImpact
              invoiceId={invoice.id}
              invoiceNumber={invoice.number || ''}
              invoiceStatus={invoice.status}
              invoice={invoice}
            />
          </div>
        </InvoiceFormWithApproval>

        {/* Invoice History Details Modal */}
        {selectedHistoryEntry && (
          <InvoiceHistoryDetailsModal
            open={showHistoryModal}
            onClose={() => {
              setShowHistoryModal(false);
              setSelectedHistoryEntry(null);
            }}
            historyEntry={selectedHistoryEntry}
            clients={[]}
          />
        )}

        {/* All History Modal */}
        <Dialog
          open={showAllHistoryModal}
          onOpenChange={(open) => {
            if (!open) {
              setShowAllHistoryModal(false);
            }
          }}
        >
          <DialogContent className="max-w-4xl max-h-[80vh]">
            <DialogHeader className="border-b pb-4">
              <DialogTitle className="flex items-center gap-2 text-2xl">
                <div className="p-2 bg-primary/10 rounded-lg">
                  <History className="h-5 w-5 text-primary" />
                </div>
                {t('invoices.update_history')}
              </DialogTitle>
            </DialogHeader>
            <div className="max-h-[70vh] overflow-auto">
              {invoiceHistory.length === 0 ? (
                <div className="flex items-center justify-center h-64 text-muted-foreground">
                  <div className="text-center">
                    <div className="inline-flex items-center justify-center w-16 h-16 rounded-full bg-muted mb-4">
                      <History className="h-8 w-8 text-muted-foreground" />
                    </div>
                    <p className="font-medium">{t('invoices.no_update_history_available')}</p>
                  </div>
                </div>
              ) : (
                <div className="space-y-3 pr-4">
                  {invoiceHistory.map((entry) => (
                    <div
                      key={entry.id}
                      className="flex items-center justify-between p-4 border rounded-lg hover:shadow-soft hover:border-ring/50 cursor-pointer transition-colors bg-card"
                      onClick={() => {
                        handleHistoryEntryClick(entry);
                        setShowAllHistoryModal(false);
                      }}
                    >
                      <div className="flex items-center gap-3 flex-1">
                        <div className="p-2 bg-primary/10 rounded-lg">
                          <FileText className="h-4 w-4 text-primary" />
                        </div>
                        <div className="flex-1">
                          <div className="flex items-center gap-2 mb-1 flex-wrap">
                            <span className="font-semibold text-foreground capitalize">
                              {entry.action.replace('_', ' ')}
                            </span>
                            <Badge variant="outline" className="text-xs font-medium">
                              {new Date(entry.created_at).toLocaleDateString()}
                            </Badge>
                            <Badge variant="outline" className="text-xs font-medium">
                              {new Date(entry.created_at).toLocaleTimeString()}
                            </Badge>
                          </div>
                          {entry.details && (
                            <p className="text-sm text-muted-foreground mb-1">{entry.details}</p>
                          )}
                          {entry.user_name && (
                            <p className="text-xs text-muted-foreground font-medium">{t('invoices.by', { user: entry.user_name })}</p>
                          )}
                        </div>
                      </div>
                      <ProfessionalButton variant="ghost" size="sm" className="ml-2">
                        {t('invoices.view_details')}
                      </ProfessionalButton>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </DialogContent>
        </Dialog>

        {/* Live Preview Modal */}
        <Dialog
          open={showLivePreviewModal}
          onOpenChange={(open) => {
            if (!open) {
              setShowLivePreviewModal(false);
              setLivePreviewHtml('');
              setLivePreviewLoading(false);
            }
          }}
        >
          <DialogContent className="max-w-4xl max-h-[90vh]">
            <DialogHeader>
              <DialogTitle className="flex items-center gap-2">
                <File className="h-5 w-5" />
                {t('editInvoice.livePreview')}
              </DialogTitle>
            </DialogHeader>
            <div className="max-h-[70vh] overflow-auto">
              {livePreviewLoading ? (
                <div className="flex items-center justify-center h-64">
                  <Loader2 className="h-8 w-8 animate-spin mr-2" />
                  <p>{t('invoices.loading_preview')}</p>
                </div>
              ) : livePreviewHtml ? (
                <iframe
                  title={t('editInvoice.livePreview')}
                  sandbox=""
                  srcDoc={livePreviewHtml}
                  className="w-full min-h-[1000px] border rounded"
                />
              ) : (
                <div className="flex items-center justify-center h-64 text-muted-foreground">
                  <div className="text-center">
                    <File className="h-12 w-12 mx-auto mb-4 opacity-50" />
                    <p>{t('invoices.live_preview_failed')}</p>
                  </div>
                </div>
              )}
            </div>
            {livePreviewHtml && (
              <div className="flex gap-2">
                <ProfessionalButton variant="outline" onClick={() => {
                  window.open(`${API_BASE_URL}/invoices/${invoice.id}/pdf`, '_blank');
                }}>
                  {t('invoices.download_saved_pdf')}
                </ProfessionalButton>
              </div>
            )}
          </DialogContent>
        </Dialog>


      </div>
    </>
  );
};

export default EditInvoice;
