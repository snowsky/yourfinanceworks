import { useState, useEffect, type MutableRefObject, type ReactNode } from 'react';
import { INVOICE_FORM_ID, InvoiceForm, InvoiceFormState } from './InvoiceForm';
import { InvoiceSectionHeader } from './InvoiceSectionHeader';
import { Invoice, approvalApi } from '@/lib/api';
import { Loader2, AlertCircle, CheckCircle, ShieldCheck, XCircle } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { Button } from '@/components/ui/button';
import { ProfessionalCard } from '@/components/ui/professional-card';
import { useUnsavedChanges } from '@/hooks/useUnsavedChanges';
import { Checkbox } from '@/components/ui/checkbox';
import { Label } from '@/components/ui/label';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { ApprovalHistoryEntry } from '@/types';
import { useFeatures } from '@/contexts/FeatureContext';
import { formatCurrencyAmount } from '@/lib/money';

interface InvoiceFormWithApprovalProps {
  invoice?: Invoice;
  isEdit?: boolean;
  onInvoiceUpdate?: (updatedInvoice: Invoice) => void;
  initialData?: any;
  attachment?: File | null;
  prefillNewClient?: { name?: string; email?: string; address?: string; phone?: string } | null;
  openNewClientOnInit?: boolean;
  existingApproval?: { approver_id: number };
  canEditPayment?: boolean;
  previewRef?: MutableRefObject<(() => Record<string, unknown>) | null>;
  /** More of the page, shown between the form and the save bar. */
  children?: ReactNode;
}

export function InvoiceFormWithApproval({
  invoice,
  isEdit = false,
  onInvoiceUpdate,
  initialData,
  attachment,
  prefillNewClient,
  openNewClientOnInit,
  existingApproval,
  canEditPayment = false,
  previewRef,
  children
}: InvoiceFormWithApprovalProps) {
  const { t } = useTranslation();
  const { isFeatureEnabled } = useFeatures();
  const isApprovalsEnabled = isFeatureEnabled('approvals');
  const [{ ready, dirty, submitting, total, currency }, setFormState] = useState<InvoiceFormState>({ ready: false, dirty: false, submitting: false, total: 0, currency: 'USD' });
  // Once a save is under way there is nothing left to warn about.
  const { leave, unsavedDialog } = useUnsavedChanges(dirty && !submitting);
  const [submitForApproval, setSubmitForApproval] = useState(false);
  const [selectedApproverId, setSelectedApproverId] = useState<string>('');
  const [availableApprovers, setAvailableApprovers] = useState<Array<{ id: number; name: string; email: string }>>([]);
  const [approvalsNotLicensed, setApprovalsNotLicensed] = useState(false);
  const [approvalHistory, setApprovalHistory] = useState<ApprovalHistoryEntry | null>(null);
  const [loadingApprovalHistory, setLoadingApprovalHistory] = useState(false);

  useEffect(() => {
    const fetchApprovers = async () => {
      try {
        const response = await approvalApi.getApprovers();
        setAvailableApprovers(response);
        setApprovalsNotLicensed(false);

        // Pre-populate approval state if existingApproval is provided
        if (existingApproval && existingApproval.approver_id) {
          setSubmitForApproval(true);
          setSelectedApproverId(existingApproval.approver_id.toString());
        }
      } catch (error) {
        const errorMessage = error instanceof Error ? error.message : String(error);
        // Check if it's a license error (402 Payment Required)
        if (errorMessage.includes('not included in your current license') || errorMessage.includes('requires a valid license')) {
          setApprovalsNotLicensed(true);
          setAvailableApprovers([]);
        } else {
          console.error('Failed to fetch approvers:', error);
          setAvailableApprovers([]);
        }
      }
    };
    fetchApprovers();
  }, [existingApproval]);

  // Fetch approval history if invoice exists and has been processed
  useEffect(() => {
    const fetchApprovalHistory = async () => {
      if (!invoice?.id || !isEdit) return;

      // Only fetch if invoice status indicates it has been through approval workflow
      if (!['approved', 'rejected', 'pending_approval'].includes(invoice.status)) return;

      try {
        setLoadingApprovalHistory(true);
        const historyResponse = await approvalApi.getInvoiceApprovalHistory(invoice.id);

        if (invoice.status === 'pending_approval') {
          // Get pending approval
          const pendingApproval = historyResponse.approval_history
            .filter((a: any) => a.status === 'pending')
            .sort((a: any, b: any) => new Date(b.submitted_at || b.timestamp).getTime() - new Date(a.submitted_at || a.timestamp).getTime())[0];

          if (pendingApproval) {
            setApprovalHistory(pendingApproval);
          }
        } else {
          // Get most recent completed approval (approved or rejected)
          const completedApproval = historyResponse.approval_history
            ?.filter((a: any) => a.status === 'approved' || a.status === 'rejected')
            .sort((a: any, b: any) => new Date(b.decided_at || b.timestamp).getTime() - new Date(a.decided_at || a.timestamp).getTime())[0];

          if (completedApproval) {
            setApprovalHistory(completedApproval);
          }
        }
      } catch (error) {
        console.error('Error fetching approval history:', error);
        setApprovalHistory(null);
      } finally {
        setLoadingApprovalHistory(false);
      }
    };

    fetchApprovalHistory();
  }, [invoice?.id, invoice?.status, isEdit]);

  const approvalIncomplete = submitForApproval && !approvalsNotLicensed && (!selectedApproverId || !isApprovalsEnabled);

  return (
    <div>
      <InvoiceForm
        invoice={invoice}
        isEdit={isEdit}
        onInvoiceUpdate={onInvoiceUpdate}
        initialData={initialData}
        attachment={attachment}
        prefillNewClient={prefillNewClient}
        openNewClientOnInit={openNewClientOnInit}
        submitForApproval={submitForApproval && !approvalsNotLicensed}
        approverIdForApproval={selectedApproverId ? parseInt(selectedApproverId) : undefined}
        onStateChange={setFormState}
        previewRef={previewRef}
        canEditPayment={canEditPayment}
      />

      {/* Approval Workflow Section */}
      {ready && (
        <ProfessionalCard variant="elevated" className="mt-8">
          <InvoiceSectionHeader icon={ShieldCheck} title={t('invoices.approval_workflow')} />
              {loadingApprovalHistory ? (
                <div className="flex items-center gap-2">
                  <Loader2 className="h-4 w-4 animate-spin" />
                  <span className="text-sm text-muted-foreground">{t('invoices.loading_approval_status')}</span>
                </div>
              ) : invoice?.status === 'approved' && approvalHistory ? (
                // Show approval information for approved invoices
                <div className="space-y-3">
                  <div className="flex items-center gap-2 p-3 bg-success/10 border border-success/30 rounded-lg">
                    <CheckCircle className="h-5 w-5 text-success" />
                    <div className="flex-1">
                      <p className="text-sm font-medium text-success">
                        {t('invoices.invoice_approved')}
                      </p>
                      <p className="text-sm text-success">
                        {t('invoices.approved_by')}: {' '}
                        {approvalHistory.approved_by_username ||
                          approvalHistory.approver?.name ||
                          approvalHistory.approver?.email ||
                          t('common.unknown')}
                      </p>
                      {approvalHistory.decided_at && (
                        <p className="text-xs text-success mt-1">
                          {new Date(approvalHistory.decided_at).toLocaleString()}
                        </p>
                      )}
                    </div>
                  </div>
                  {approvalHistory.notes && (
                    <div className="p-3 bg-muted/50 border border-border rounded-lg">
                      <p className="text-sm font-medium text-foreground mb-1">
                        {t('invoices.approval_notes')}:
                      </p>
                      <p className="text-sm text-muted-foreground">{approvalHistory.notes}</p>
                    </div>
                  )}
                </div>
              ) : invoice?.status === 'rejected' && approvalHistory ? (
                // Show rejection information for rejected invoices
                <div className="space-y-3">
                  <div className="flex items-center gap-2 p-3 bg-destructive/10 border border-destructive/30 rounded-lg">
                    <XCircle className="h-5 w-5 text-destructive" />
                    <div className="flex-1">
                      <p className="text-sm font-medium text-destructive">
                        {t('invoices.invoice_rejected')}
                      </p>
                      <p className="text-sm text-destructive">
                        {t('invoices.rejected_by')}: {' '}
                        {approvalHistory.rejected_by_username ||
                          approvalHistory.approver?.name ||
                          approvalHistory.approver?.email ||
                          t('common.unknown')}
                      </p>
                      {approvalHistory.decided_at && (
                        <p className="text-xs text-destructive mt-1">
                          {new Date(approvalHistory.decided_at).toLocaleString()}
                        </p>
                      )}
                    </div>
                  </div>
                  {approvalHistory.rejection_reason && (
                    <div className="p-3 bg-destructive/10 border border-destructive/30 rounded-lg">
                      <p className="text-sm font-medium text-destructive mb-1">
                        {t('invoices.rejection_reason')}:
                      </p>
                      <p className="text-sm text-destructive">{approvalHistory.rejection_reason}</p>
                    </div>
                  )}
                  {approvalHistory.notes && (
                    <div className="p-3 bg-muted/50 border border-border rounded-lg">
                      <p className="text-sm font-medium text-foreground mb-1">
                        {t('invoices.rejection_notes')}:
                      </p>
                      <p className="text-sm text-muted-foreground">{approvalHistory.notes}</p>
                    </div>
                  )}
                </div>
              ) : invoice?.status === 'pending_approval' && approvalHistory ? (
                // Show pending approval information
                <div className="space-y-3">
                  <div className="flex items-center gap-2 p-3 bg-warning/10 border border-warning/30 rounded-lg">
                    <AlertCircle className="h-5 w-5 text-warning" />
                    <div className="flex-1">
                      <p className="text-sm font-medium text-warning">
                        {t('invoices.invoice_pending_approval')}
                      </p>
                      <p className="text-sm text-warning">
                        {t('invoices.waiting_for_approval_from')}: {' '}
                        {approvalHistory.approver?.name || approvalHistory.approver?.email || t('common.unknown')}
                      </p>
                      {approvalHistory.submitted_at && (
                        <p className="text-xs text-warning mt-1">
                          {t('invoices.submitted_at')}: {new Date(approvalHistory.submitted_at).toLocaleString()}
                        </p>
                      )}
                    </div>
                  </div>
                  {approvalHistory.notes && (
                    <div className="p-3 bg-muted/50 border border-border rounded-lg">
                      <p className="text-sm font-medium text-foreground mb-1">
                        {t('invoices.submission_notes')}:
                      </p>
                      <p className="text-sm text-muted-foreground">{approvalHistory.notes}</p>
                    </div>
                  )}
                </div>
              ) : (
                // Show approval submission form for new/draft invoices
                <>
                  {!isApprovalsEnabled && (
                    <Alert className="mb-4 border-warning/30 bg-warning/10">
                      <AlertCircle className="h-4 w-4 text-warning" />
                      <AlertDescription className="text-warning">
                        {t('invoices.approvals_not_in_plan')}
                      </AlertDescription>
                    </Alert>
                  )}
                  <div className={`flex items-center space-x-2 ${!isApprovalsEnabled ? 'opacity-50 pointer-events-none' : ''}`}>
                    <Checkbox
                      id="submit-for-approval"
                      checked={submitForApproval}
                      onCheckedChange={(checked) => setSubmitForApproval(checked as boolean)}
                      disabled={!isApprovalsEnabled}
                    />
                    <label
                      htmlFor="submit-for-approval"
                      className="text-sm font-medium leading-none peer-disabled:cursor-not-allowed peer-disabled:opacity-70"
                    >
                      {isEdit
                        ? t('invoices.submit_this_invoice_for_approval')
                        : t('invoices.submit_this_invoice_for_approval_after_creation')}
                    </label>
                  </div>
                  {submitForApproval && (
                    <div className="mt-3 space-y-3">
                      {approvalsNotLicensed ? (
                        <Alert className="border-warning/30 bg-warning/10">
                          <AlertCircle className="h-4 w-4 text-warning" />
                          <AlertDescription className="text-warning">
                            {t('common.feature_not_licensed')}
                          </AlertDescription>
                        </Alert>
                      ) : (
                        <>
                          <div className="p-3 bg-primary/10 border border-primary/30 rounded-lg">
                            <p className="text-sm text-primary">
                              {t('invoices.this_invoice_will_be_submitted_for_approval')}
                            </p>
                          </div>

                          <div className="space-y-2">
                            <Label htmlFor="approver-select" >
                              {t('invoices.select_approver')}
                            </Label>
                            <Select value={selectedApproverId} onValueChange={setSelectedApproverId}>
                              <SelectTrigger id="approver-select">
                                <SelectValue placeholder={t('invoices.choose_an_approver')} />
                              </SelectTrigger>
                              <SelectContent>
                                {availableApprovers.map((approver) => (
                                  <SelectItem key={approver.id} value={approver.id.toString()}>
                                    {approver.name} ({approver.email})
                                  </SelectItem>
                                ))}
                              </SelectContent>
                            </Select>
                          </div>
                        </>
                      )}
                    </div>
                  )}
                </>
              )}
        </ProfessionalCard>
      )}

      {children}

      {/* Stays in reach on a long form. Actions sit on the left: the assistant button owns the right corner.
          The negative margins cancel the page padding, so it also sits flush at the very end. */}
      {ready && (
        <div className="sticky bottom-0 z-20 -mx-4 -mb-4 mt-8 flex flex-wrap items-center gap-3 border-t border-border bg-background px-4 py-3 md:-mx-8 md:-mb-8 md:px-8">
          <Button type="submit" form={INVOICE_FORM_ID} disabled={submitting || approvalIncomplete}>
            {submitting && <Loader2 className="h-4 w-4 animate-spin" />}
            {isEdit ? t('editInvoice.saveChanges') : t('invoices.create_invoice')}
          </Button>
          <Button type="button" variant="outline" onClick={() => leave('/invoices')} disabled={submitting}>
            {t('invoices.cancel')}
          </Button>
          <p data-testid="invoice-live-total" className="text-sm text-muted-foreground">
            {t('invoices.total')}{' '}
            <span className="font-semibold tabular-nums text-foreground">{formatCurrencyAmount(total, currency)}</span>
          </p>
          <p role="status" className="text-sm text-muted-foreground">
            {approvalIncomplete ? t('invoices.choose_approver_to_continue') : dirty ? t('invoices.unsaved_status') : ''}
          </p>
        </div>
      )}
      {unsavedDialog}
    </div>
  );
}
