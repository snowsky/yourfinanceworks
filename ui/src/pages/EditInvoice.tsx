import { useCallback, useState, useEffect, useRef } from "react";
import { Link, useParams, useNavigate } from "react-router-dom";
import { cn } from "@/lib/utils";
import { InvoiceFormWithApproval } from "@/components/invoices/InvoiceFormWithApproval";
import { InvoiceStockImpact } from "@/components/invoices/InvoiceStockImpact";
import { InvoiceLinkedExpenses } from "@/components/invoices/InvoiceLinkedExpenses";
import { InvoiceHistoryDetailsModal } from "@/components/invoices/InvoiceHistoryDetailsModal";
import { invoiceApi, Invoice, getErrorMessage, approvalApi, InvoiceHistory, clientApi } from "@/lib/api";
import { API_BASE_URL, getTenantId } from "@/lib/api/_base";
import { canEditInvoice, canEditInvoicePayment } from "@/utils/auth";
import { Badge } from "@/components/ui/badge";
import { Dialog, DialogContent, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { toast } from "sonner";
import { Loader2, FileText, History, Eye, File, ArrowLeft, RotateCcw } from "lucide-react";
import { useTranslation } from 'react-i18next';
import { ProfessionalButton } from "@/components/ui/professional-button";

const EditInvoice = () => {
  const { t } = useTranslation();
  const { id } = useParams<{ id: string }>();
  const navigate = useNavigate();
  const [invoice, setInvoice] = useState<Invoice | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<"missing" | "failed" | null>(null);
  const [attempt, setAttempt] = useState(0);
  const [existingApproval, setExistingApproval] = useState<{ approver_id: number } | undefined>(undefined);
  const [invoiceHistory, setInvoiceHistory] = useState<InvoiceHistory[]>([]);
  const [historyFailed, setHistoryFailed] = useState(false);
  const [showHistoryModal, setShowHistoryModal] = useState(false);
  const [selectedHistoryEntry, setSelectedHistoryEntry] = useState<InvoiceHistory | null>(null);
  const [showAllHistoryModal, setShowAllHistoryModal] = useState(false);
  const [showLivePreviewModal, setShowLivePreviewModal] = useState(false);
  const [livePreviewHtml, setLivePreviewHtml] = useState<string>('');
  const [livePreviewLoading, setLivePreviewLoading] = useState(false);
  const [reviewStatus, setReviewStatus] = useState<string | undefined>(undefined);
  const [startingReview, setStartingReview] = useState(false);
  const previewRef = useRef<(() => Record<string, unknown>) | null>(null);

  // Calculate payment editing permissions when invoice changes
  const canEditPayment = invoice ? canEditInvoicePayment(invoice) : false;

  const invoiceId = invoice?.id;
  const loadHistory = useCallback(async () => {
    if (!invoiceId) return;
    try {
      setInvoiceHistory(await invoiceApi.getHistory(invoiceId));
      setHistoryFailed(false);
    } catch (error) {
      console.warn("Failed to fetch invoice history:", error);
      setHistoryFailed(true);
    }
  }, [invoiceId]);

  useEffect(() => { loadHistory(); }, [loadHistory]);

  // The approver of an invoice that is waiting for approval or was rejected. The form does not wait for it.
  const loadApproval = async (invoiceId: number, status: string) => {
    if (status !== 'pending_approval' && status !== 'rejected') return;
    try {
      const historyResponse = await approvalApi.getInvoiceApprovalHistory(invoiceId);
      const latestApproval = historyResponse.approval_history
        .filter((a: any) => status === 'pending_approval' ? a.status === 'pending' : (a.status === 'approved' || a.status === 'rejected'))
        .sort((a: any, b: any) => {
          const dateA = new Date(a.decided_at || a.submitted_at || a.timestamp).getTime();
          const dateB = new Date(b.decided_at || b.submitted_at || b.timestamp).getTime();
          return dateB - dateA;
        })[0];
      if (latestApproval) setExistingApproval({ approver_id: latestApproval.approver_id });
    } catch (error) {
      console.warn("Failed to fetch approval history:", error);
    }
  };

  useEffect(() => {
    const fetchInvoice = async () => {
      if (!id) {
        navigate("/invoices");
        return;
      }

      setLoading(true);
      setError(null);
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
        loadApproval(data.id, data.status);
      } catch (error: any) {
        console.error("Failed to fetch invoice:", error);
        toast.error(getErrorMessage(error, t));
        setError(error?.status === 404 ? "missing" : "failed");
      } finally {
        setLoading(false);
      }
    };

    fetchInvoice();
  }, [id, navigate, t, attempt]);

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
    const missing = error === "missing";
    return (
      <div className="h-full space-y-6 fade-in">
        <div>
          <h1 className="text-3xl font-bold">{t(missing ? 'editInvoice.invoiceNotFound' : 'editInvoice.loadFailed')}</h1>
          <p className="text-muted-foreground">
            {t(missing ? 'editInvoice.invoiceNotFoundDescription' : 'editInvoice.loadFailedDescription')}
          </p>
        </div>
        <div className="flex flex-wrap gap-3">
          {!missing && (
            <ProfessionalButton type="button" size="lg" onClick={() => setAttempt((n) => n + 1)}>
              {t('common.retry')}
            </ProfessionalButton>
          )}
          <ProfessionalButton asChild variant="outline" size="lg">
            <Link to="/invoices">{t('common.back_to_invoices')}</Link>
          </ProfessionalButton>
        </div>
      </div>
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
    if (!invoice?.id || startingReview) return;

    setStartingReview(true);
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
    } finally {
      setStartingReview(false);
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
                    // Not "secondary": its dark-theme colours would replace the status colours below.
                    // The solid background keeps them readable on the tinted header.
                    variant="outline"
                    className={cn(
                      "px-3 py-1 bg-background font-medium capitalize",
                      invoice.status === 'paid' && "text-success border-success/50",
                      invoice.status === 'overdue' && "text-destructive border-destructive/50",
                      (invoice.status === 'pending' || invoice.status === 'pending_approval') && "text-warning border-warning/50",
                      invoice.status === 'sent' && "text-primary border-primary/50"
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
                  loading={startingReview}
                >
                  {t('invoices.trigger_review')}
                </ProfessionalButton>
              )}
              <ProfessionalButton
                variant="outline"
                onClick={() => setShowAllHistoryModal(true)}
                leftIcon={<History className="h-4 w-4" />}
              >
                {t('editInvoice.viewHistory')}{!historyFailed && ` (${invoiceHistory.length})`}
              </ProfessionalButton>
            </div>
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
            <InvoiceLinkedExpenses invoice={invoice} />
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
              {historyFailed ? (
                <div role="alert" className="flex h-64 flex-col items-center justify-center gap-4 text-center">
                  <p className="font-medium">{t('editInvoice.historyFailed')}</p>
                  <ProfessionalButton type="button" variant="outline" size="lg" onClick={loadHistory}>
                    {t('common.retry')}
                  </ProfessionalButton>
                </div>
              ) : invoiceHistory.length === 0 ? (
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
