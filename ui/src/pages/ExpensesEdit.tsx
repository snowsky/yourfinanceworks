import { useEffect, useRef, useState } from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import { useTranslation } from 'react-i18next';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import { MarkdownEditor } from '@/components/markdown/MarkdownEditor';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import { CurrencySelector } from '@/components/ui/currency-selector';
import { Calendar } from '@/components/ui/calendar';
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover';
import { CalendarIcon, Upload, X, Package, Eye, AlertCircle, ArrowLeft, CheckCircle, Loader2 } from 'lucide-react';
import { format } from 'date-fns';
import { toast } from 'sonner';
import { useConfirm } from '@/components/ui/confirm-dialog';
import { expenseApi, approvalApi, Expense, ExpenseAttachmentMeta, linkApi, clientApi } from '@/lib/api';
import { EXPENSE_CATEGORY_OPTIONS, expenseStatusOptionsFor, isInvalidExpenseAmount } from '@/constants/expenses';
import { canEditExpense } from '@/utils/auth';
import { Dialog, DialogContent, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { Badge } from '@/components/ui/badge';
import { Checkbox } from '@/components/ui/checkbox';
import { Label } from '@/components/ui/label';
import { Users } from 'lucide-react';
import { InventoryConsumptionForm } from '@/components/inventory/InventoryConsumptionForm';
import { ApprovalSubmissionDialog } from '@/components/expenses/ApprovalSubmissionDialog';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { useFeatures } from '@/contexts/FeatureContext';
import { ProfessionalButton } from '@/components/ui/professional-button';

/**
 * Older expenses keep their tag in the single legacy `label` field. Seed the
 * label list from it, so saving the form (which always sends `labels`) keeps it.
 */
function withLegacyLabel<T extends { label?: string | null; labels?: string[] | null }>(exp: T): T {
  const labels = Array.isArray(exp.labels) ? exp.labels : [];
  return labels.length === 0 && exp.label ? { ...exp, labels: [exp.label] } : exp;
}

export default function ExpensesEdit() {
  const { t } = useTranslation();
  const { confirm, confirmDialog } = useConfirm();
  const { id } = useParams();
  const navigate = useNavigate();
  const categoryOptions = EXPENSE_CATEGORY_OPTIONS;
  const { isFeatureEnabled } = useFeatures();
  const hasAIExpenseFeature = isFeatureEnabled('ai_expense');
  const isApprovalsEnabled = isFeatureEnabled('approvals');
  const [form, setForm] = useState<Partial<Expense>>({ currency: 'USD' });
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [newFiles, setNewFiles] = useState<File[]>([]);
  const [attachments, setAttachments] = useState<ExpenseAttachmentMeta[]>([]);
  const [pendingDelete, setPendingDelete] = useState<Set<number>>(new Set());
  const [preview, setPreview] = useState<{ open: boolean; url: string | null; contentType: string | null; filename: string | null; loading: boolean }>({ open: false, url: null, contentType: null, filename: null, loading: false });
  const [previewLoading, setPreviewLoading] = useState<number | null>(null);
  const previewRequestRef = useRef(0);
  const [invoiceOptions, setInvoiceOptions] = useState<Array<{ id: number; number: string; client_id: number; client_name: string }>>([]);
  const [clientOptions, setClientOptions] = useState<Array<{ id: number; name: string }>>([]);
  const [newLabel, setNewLabel] = useState<string>('');

  // Inventory consumption state
  const [isInventoryConsumption, setIsInventoryConsumption] = useState(false);
  const [consumptionItems, setConsumptionItems] = useState<any[]>([]);

  // Approval submission state
  const [submitForApproval, setSubmitForApproval] = useState(false);
  const [showApprovalDialog, setShowApprovalDialog] = useState(false);
  const [selectedApproverId, setSelectedApproverId] = useState<string>('');
  const [availableApprovers, setAvailableApprovers] = useState<Array<{ id: number; name: string; email: string }>>([]);
  const [approvalsNotLicensed, setApprovalsNotLicensed] = useState(false);
  const [initialStatus, setInitialStatus] = useState<string | null>(null);

  useEffect(() => {
    const load = async () => {
      try {
        setLoading(true);
        if (!id) return;
        const exp = await expenseApi.getExpense(Number(id));

        // Check if user can edit this expense
        if (!canEditExpense(exp)) {
          toast.error('This expense cannot be edited while it is in the approval workflow');
          navigate('/expenses');
          return;
        }

        setInitialStatus(exp.status ?? null);
        // Ensure currency has a value
        setForm({
          ...withLegacyLabel(exp),
          currency: exp.currency || 'USD'
        });

        // Initialize consumption state from existing expense data
        const isConsumption = !!(exp as any).is_inventory_consumption;
        const consumptionItemsData = (exp as any).consumption_items || [];
        setIsInventoryConsumption(isConsumption);
        setConsumptionItems(consumptionItemsData);
        const list = await expenseApi.listAttachments(Number(id));
        setAttachments(list);
        try { const invs = await linkApi.getInvoicesBasic(); setInvoiceOptions(invs); } catch { }
        try {
          const res = await clientApi.getClients(0, 500);
          setClientOptions(res.items.map(c => ({ id: c.id, name: c.name })));
        } catch { }
      } catch (e: any) {
        toast.error(e?.message || t('expenses.failed_to_load'));
      } finally {
        setLoading(false);
      }
    };
    load();
  }, [id]);

  useEffect(() => {
    const fetchApprovers = async () => {
      try {
        const response = await approvalApi.getApprovers();
        setAvailableApprovers(response);
        setApprovalsNotLicensed(false);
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
  }, []);

  // Calculate amount from consumption items
  useEffect(() => {
    if (isInventoryConsumption && consumptionItems.length > 0) {
      const total = consumptionItems.reduce((sum, item) => sum + (item.quantity * (item.unit_cost || 0)), 0);
      setForm(prev => ({ ...prev, amount: total }));
    }
  }, [consumptionItems, isInventoryConsumption]);

  const validateExpenseForm = () => {
    // Allow deletion of attachments even from analyzed expenses (user already confirmed via dialog)
    // Allow amount 0 if there will be at least one attachment after this save
    const existingCount = (attachments?.length || 0);
    const toDeleteCount = Array.from(pendingDelete).length;
    const effectiveExistingAfterSave = Math.max(0, existingCount - toDeleteCount);
    const hasNewFiles = newFiles.length > 0;
    const willHaveAnyAttachments = effectiveExistingAfterSave > 0 || hasNewFiles;
    if (isInvalidExpenseAmount(form.amount)) {
      toast.error(t('expenses.amount_invalid'));
      return false;
    }
    if ((!form.amount || Number(form.amount) === 0) && !willHaveAnyAttachments) {
      toast.error(t('expenses.amount_required_with_attachment'));
      return false;
    }
    if (!form.category) {
      toast.error(t('expenses.category_required'));
      return false;
    }
    if (isInventoryConsumption && (!consumptionItems || consumptionItems.length === 0)) {
      toast.error('Inventory consumption must include at least one item');
      return false;
    }
    if (isInventoryConsumption && consumptionItems && consumptionItems.length > 0) {
      // Validate that all consumption items have valid quantities
      const invalidItems = consumptionItems.filter(item => !item.quantity || item.quantity <= 0);
      if (invalidItems.length > 0) {
        toast.error('All inventory consumption items must have a quantity greater than 0');
        return false;
      }
    }
    return true;
  };

  const updateExpense = async () => {
    // Ensure pending input label is included if user didn't press Enter
    let labelsFromForm: string[] = Array.isArray((form as any).labels) ? ((form as any).labels as string[]) : [];
    const pending = (newLabel || '').trim();
    if (pending) {
      const set = new Set(labelsFromForm);
      if (!set.has(pending) && set.size < 10) {
        set.add(pending);
      }
      labelsFromForm = Array.from(set).slice(0, 10);
    }

    const payload = {
      amount: Number(form.amount ?? 0),
      currency: form.currency || 'USD',
      expense_date: form.expense_date,
      category: form.category,
      vendor: form.vendor,
      tax_rate: form.tax_rate,
      tax_amount: form.tax_amount,
      total_amount: form.total_amount,
      payment_method: form.payment_method,
      reference_number: form.reference_number,
      status: form.status || 'recorded',
      notes: form.notes,
      labels: labelsFromForm,
      invoice_id: form.invoice_id ?? null,
      client_id: form.client_id ?? null,
      is_inventory_consumption: isInventoryConsumption,
      consumption_items: isInventoryConsumption ? consumptionItems : null,
      receipt_timestamp: (form as any).receipt_timestamp || null,
      receipt_time_extracted: (form as any).receipt_time_extracted || false,
    } as any;

    await expenseApi.updateExpense(Number(id), payload);

    // First apply pending deletions (to satisfy max 5 rule before uploads)
    if (pendingDelete.size > 0) {
      const deleteResults = await Promise.allSettled(
        Array.from(pendingDelete.values()).map(attId => expenseApi.deleteAttachment(Number(id), attId))
      );
      const failed = deleteResults.filter(r => r.status === 'rejected');
      if (failed.length > 0) {
        console.error('Failed to delete some attachments:', failed);
        toast.error(`Failed to delete ${failed.length} attachment(s)`);
      }
    }

    // Refresh attachments and compute how many new files can be uploaded (cap 10)
    let currentList: ExpenseAttachmentMeta[] = [];
    try { currentList = await expenseApi.listAttachments(Number(id)); } catch { }
    const remainingSlots = Math.max(0, 10 - (currentList?.length || 0));

    const addNotification = (window as any).addAINotification;
    if (newFiles.length > 0) {
      addNotification?.('processing', 'Processing Expense Receipts', `Analyzing ${Math.min(newFiles.length, remainingSlots)} receipt files with AI...`);
    }

    let uploadedCount = 0;
    for (let i = 0; i < Math.min(newFiles.length, remainingSlots); i++) {
      try {
        await expenseApi.uploadReceipt(Number(id), newFiles[i]);
        uploadedCount++;
      } catch (e) {
        console.error(e);
      }
    }

    if (newFiles.length > 0) {
      if (uploadedCount === Math.min(newFiles.length, remainingSlots)) {
        addNotification?.('success', 'Expense Receipts Processed', `Successfully uploaded ${uploadedCount} receipt files. AI analysis in progress.`);
      } else {
        addNotification?.('error', 'Expense Upload Partial', `Uploaded ${uploadedCount} of ${Math.min(newFiles.length, remainingSlots)} receipt files.`);
      }
    }
  };

  const handleApprovalSubmission = async (notes?: string) => {
    try {
      if (!id) return;

      const approverId = parseInt(selectedApproverId);
      await approvalApi.submitForApproval(Number(id), approverId, notes);

      toast.success('Expense submitted for approval successfully');
      setShowApprovalDialog(false);
      navigate('/expenses');
    } catch (e: any) {
      toast.error(e?.message || 'Failed to submit expense for approval');
      throw e; // Re-throw to prevent dialog from closing
    }
  };

  const openAttachmentPreview = async (attachment: ExpenseAttachmentMeta) => {
    if (!id) return;

    const requestId = ++previewRequestRef.current;
    setPreview(prev => {
      if (prev.url) URL.revokeObjectURL(prev.url);
      return {
        open: true,
        url: null,
        contentType: attachment.content_type || null,
        filename: attachment.filename || null,
        loading: true,
      };
    });
    setPreviewLoading(attachment.id);

    try {
      const { blob, contentType } = await expenseApi.downloadAttachmentBlob(Number(id), attachment.id);
      const url = URL.createObjectURL(blob);

      if (previewRequestRef.current !== requestId) {
        URL.revokeObjectURL(url);
        return;
      }

      setPreview(prev => {
        if (prev.url) URL.revokeObjectURL(prev.url);
        return {
          open: true,
          url,
          contentType: contentType || attachment.content_type || null,
          filename: attachment.filename || null,
          loading: false,
        };
      });
    } catch (e: unknown) {
      if (previewRequestRef.current === requestId) {
        const message = e instanceof Error ? e.message : null;
        toast.error(message || t('expenses.failed_to_download_attachment'));
        setPreview(prev => ({ ...prev, loading: false }));
      }
    } finally {
      if (previewRequestRef.current === requestId) {
        setPreviewLoading(null);
      }
    }
  };

  const onSave = async () => {
    try {
      if (!id) return;
      setSaving(true);

      if (!validateExpenseForm()) {
        return;
      }

      await updateExpense();

      if (submitForApproval) {
        // Show approval dialog
        setShowApprovalDialog(true);
      } else {
        toast.success(t('expenses.expense_updated'));
        setNewLabel('');
        navigate('/expenses');
      }
    } catch (e: any) {
      toast.error(e?.message || t('expenses.failed_to_update'));
    } finally {
      setSaving(false);
    }
  };

  if (loading) {
    return (
      <>
        <div className="p-6">{t('common.loading')}</div>
      </>
    );
  }

  return (
    <>
      <div className="h-full space-y-8 fade-in">
        {/* Hero Header */}
        <div className="bg-gradient-to-r from-primary/10 via-primary/5 to-transparent rounded-2xl border border-primary/20 p-4 sm:p-8 backdrop-blur-sm">
          <div className="flex flex-col gap-4 lg:flex-row lg:items-center lg:justify-between">
            <div className="space-y-2">
              <div className="flex flex-wrap items-center gap-3">
                <ProfessionalButton
                  variant="outline"
                  size="icon-sm"
                  onClick={() => navigate('/expenses')}
                  className="rounded-full"
                >
                  <ArrowLeft className="h-4 w-4" />
                </ProfessionalButton>
              </div>
              <h1 className="break-words text-3xl sm:text-4xl font-bold tracking-tight">{t('expenses.edit_title')}</h1>
              <p className="text-lg text-muted-foreground">{t('expenses.edit_description')}</p>
            </div>
            <div className="flex min-w-0 max-w-full flex-wrap gap-2 [&_button]:max-w-full [&_button]:whitespace-normal [&_button]:h-auto [&_button]:min-h-10">
              <ProfessionalButton
                variant="default"
                size="lg"
                onClick={onSave}
                disabled={saving || (submitForApproval && !selectedApproverId)}
                className="shadow-lg"
                leftIcon={<CheckCircle className="h-4 w-4" />}
              >
                {saving ? t('common.saving') :
                  (submitForApproval ? t('expenses.save_and_submit_for_approval') : t('expenses.buttons.save_changes'))}
              </ProfessionalButton>
            </div>
          </div>
        </div>

        <Card className="slide-in">
          <CardHeader>
            <div className="flex flex-wrap gap-2 items-center justify-between">
              <CardTitle>{t('expenses.details')}</CardTitle>
              {((form as any)?.analysis_status || (attachments && attachments.length > 0)) && 
              form.status !== 'pending_approval' && form.status !== 'approved' && (
                <Button
                  variant="outline"
                  size="sm"
                  onClick={async () => {
                    try {
                      const addNotification = (window as any).addAINotification;
                      addNotification?.('processing', 'Reprocessing Expense', `Re-analyzing expense receipts with AI...`);

                      await expenseApi.reprocessExpense(Number(id));

                      addNotification?.('success', 'Expense Reprocessed', `Successfully reprocessed expense receipts.`);
                      toast.success(t('expenses.reprocessing_started'));
                      // Refresh the expense data
                      const exp = await expenseApi.getExpense(Number(id));
                      setForm(withLegacyLabel(exp));
                    } catch (e: any) {
                      const addNotification = (window as any).addAINotification;
                      addNotification?.('error', 'Expense Reprocessing Failed', `Failed to reprocess expense: ${e?.message || 'Unknown error'}`);
                      toast.error(e?.message || t('expenses.failed_to_reprocess'));
                    }
                  }}
                >
                  {t('expenses.process_again')}
                </Button>
              )}
            </div>
            {(form as any)?.analysis_status && (
              <div className="mt-3 space-y-2">
                <div className="flex items-center gap-2">
                  <span className="text-sm font-medium">{t('expenses.analysis_status')}:</span>
                  <Badge
                    variant={
                      (form as any).analysis_status === 'done' ? 'default' :
                        (form as any).analysis_status === 'failed' ? 'destructive' :
                          (form as any).analysis_status === 'pending' || (form as any).analysis_status === 'queued' ? 'secondary' :
                            'outline'
                    }
                    className="capitalize"
                  >
                    {(form as any).analysis_status === 'done' && '✓ '}
                    {(form as any).analysis_status === 'failed' && '✗ '}
                    {(form as any).analysis_status === 'pending' && '⏳ '}
                    {(form as any).analysis_status === 'queued' && '⏳ '}
                    {(form as any).analysis_status}
                  </Badge>
                </div>
                {(form as any)?.analysis_error && (form as any)?.analysis_status === 'failed' && (
                  <Alert className="border-destructive/30 bg-destructive/10">
                    <AlertCircle className="h-4 w-4 text-destructive" />
                    <AlertDescription className="text-destructive">
                      <details className="cursor-pointer">
                        <summary className="font-medium mb-1">{t('expenses.analysis_failed_click_details')}</summary>
                        <div className="mt-2 text-xs font-mono bg-destructive/10 p-2 rounded border border-destructive/30 overflow-x-auto">
                          {(form as any).analysis_error}
                        </div>
                      </details>
                    </AlertDescription>
                  </Alert>
                )}
              </div>
            )}
          </CardHeader>
          <CardContent className="grid grid-cols-1 sm:grid-cols-2 gap-4">
            <div>
              <label htmlFor="expense-amount" className="text-sm">{t('expenses.labels.amount')}</label>
              <Input id="expense-amount"
                type="number"
                min="0"
                step="any"
                value={form.amount ?? ''}
                onChange={e => setForm({ ...form, amount: e.target.value === '' || Number.isNaN(e.target.valueAsNumber) ? undefined : e.target.valueAsNumber })}
                disabled={isInventoryConsumption}
                placeholder={isInventoryConsumption ? "Calculated from items" : ""}
              />
            </div>
            <div>
              <label htmlFor="expense-client" className="text-sm">Client</label>
              <Select
                value={form.client_id ? String(form.client_id) : undefined}
                disabled={form.invoice_id != null}
                onValueChange={v => setForm({ ...form, client_id: v === 'none' ? undefined : Number(v), invoice_id: undefined })}
              >
                <SelectTrigger id="expense-client" className="w-full">
                  <SelectValue placeholder="Select client (optional)" />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="none">None</SelectItem>
                  {clientOptions.map(c => (
                    <SelectItem key={c.id} value={String(c.id)}>{c.name}</SelectItem>
                  ))}
                </SelectContent>
              </Select>
              {form.invoice_id != null && (
                <p className="text-xs text-muted-foreground mt-1">Client is set by the linked invoice.</p>
              )}
            </div>
            <div>
              <label htmlFor="expense-link-to-invoice" className="text-sm">{t('expenses.link_to_invoice')}</label>
              <Select
                value={form.invoice_id ? String(form.invoice_id) : undefined}
                onValueChange={v => {
                  if (v === 'none') {
                    setForm({ ...form, invoice_id: undefined });
                  } else {
                    const inv = invoiceOptions.find(i => i.id === Number(v));
                    setForm({ ...form, invoice_id: Number(v), client_id: inv?.client_id });
                  }
                }}
              >
                <SelectTrigger id="expense-link-to-invoice" className="w-full">
                  <SelectValue placeholder={t('expenses.select_invoice')} />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="none">{t('expenses.none')}</SelectItem>
                  {invoiceOptions
                    .filter(inv => form.client_id == null || inv.client_id === form.client_id)
                    .map(inv => (
                      <SelectItem key={inv.id} value={String(inv.id)}>{inv.number} — {inv.client_name}</SelectItem>
                    ))}
                </SelectContent>
              </Select>
            </div>
            <div>
              <label htmlFor="expense-currency" className="text-sm">{t('expenses.labels.currency')}</label>
              <CurrencySelector id="expense-currency"
                value={form.currency || 'USD'}
                onValueChange={v => setForm({ ...form, currency: v })}
              />
            </div>
            <div>
              <label htmlFor="expense-date" className="text-sm">{t('expenses.labels.date')}</label>
              <Popover>
                <PopoverTrigger asChild>
                  <Button id="expense-date" variant="outline" className="w-full justify-start text-left font-normal">
                    <CalendarIcon className="mr-2 h-4 w-4" />
                    {form.expense_date ? format(new Date(form.expense_date + 'T00:00:00'), 'PPP') : t('expenses.labels.pick_date')}
                  </Button>
                </PopoverTrigger>
                <PopoverContent className="w-auto p-0" align="start">
                  <Calendar
                    mode="single"
                    selected={form.expense_date ? new Date(form.expense_date + 'T00:00:00') : undefined}
                    onSelect={(d) => {
                      if (d) {
                        const year = d.getFullYear();
                        const month = String(d.getMonth() + 1).padStart(2, '0');
                        const day = String(d.getDate()).padStart(2, '0');
                        const iso = `${year}-${month}-${day}`;
                        setForm({ ...form, expense_date: iso });
                      }
                    }}
                    initialFocus
                  />
                </PopoverContent>
              </Popover>
            </div>
            <div>
              <label htmlFor="expense-time" className="text-sm">Receipt Time (HH:MM)</label>
              <Input id="expense-time"
                type="time"
                value={(form as any).receipt_timestamp ? new Date((form as any).receipt_timestamp as string).toISOString().substring(11, 16) : ''}
                onChange={(e) => {
                  if (e.target.value && form.expense_date) {
                    // Combine date with time
                    const timestamp = `${form.expense_date}T${e.target.value}:00Z`;
                    setForm({
                      ...form,
                      receipt_timestamp: timestamp,
                      receipt_time_extracted: true
                    } as any);
                  } else {
                    setForm({
                      ...form,
                      receipt_timestamp: null,
                      receipt_time_extracted: false
                    } as any);
                  }
                }}
                placeholder="14:30"
              />
              {(form as any).receipt_time_extracted && (
                <p className="text-xs text-muted-foreground mt-1">
                  🕐 Extracted from receipt
                </p>
              )}
            </div>
            <div>
              <label htmlFor="expense-category" className="text-sm">{t('expenses.labels.category')}</label>
              <Select value={(form.category as string) || 'General'} onValueChange={v => setForm({ ...form, category: v })}>
                <SelectTrigger id="expense-category" className="w-full">
                  <SelectValue placeholder={t('common.select_category')} />
                </SelectTrigger>
                <SelectContent>
                  {categoryOptions.map(c => (<SelectItem key={c} value={c}>{t(`expenses.categories.${c}`)}</SelectItem>))}
                </SelectContent>
              </Select>
            </div>
            <div>
              <label htmlFor="expense-vendor" className="text-sm">{t('expenses.labels.vendor')}</label>
              <Input id="expense-vendor" value={form.vendor || ''} onChange={e => setForm({ ...form, vendor: e.target.value })} />
            </div>
            <div>
              <label htmlFor="expense-payment-method" className="text-sm">{t('expenses.labels.payment_method')}</label>
              <Input id="expense-payment-method" value={form.payment_method || ''} onChange={e => setForm({ ...form, payment_method: e.target.value })} />
            </div>
            <div>
              <label htmlFor="expense-status-filter-label" className="text-sm">{t('expenses.status_filter_label')}</label>
              <Select value={form.status || 'recorded'} onValueChange={v => setForm({ ...form, status: v })}>
                <SelectTrigger id="expense-status-filter-label">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {expenseStatusOptionsFor(initialStatus).map(opt => (
                    <SelectItem key={opt.value} value={opt.value}>{t(opt.labelKey)}</SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            <div>
              <label htmlFor="expense-reference-number" className="text-sm">{t('expenses.labels.reference_number')}</label>
              <Input id="expense-reference-number" value={form.reference_number || ''} onChange={e => setForm({ ...form, reference_number: e.target.value })} />
            </div>
            <div className="sm:col-span-2">
              <label htmlFor="expense-labels" className="text-sm">{t('common.labels')}</label>
              <div className="flex flex-wrap items-center gap-2 mt-1">
                {((form as any).labels || []).slice(0, 10).map((lab: string, idx: number) => (
                  <Badge key={`lab-${idx}`} variant="secondary" className="text-xs">
                    {lab}
                    <button
                      className="ml-1 text-muted-foreground hover:text-foreground"
                      aria-label={t('common.remove')}
                      onClick={() => {
                        try {
                          const next = ((form as any).labels || []).filter((l: string) => l !== lab);
                          setForm({ ...form, labels: next } as any);
                        } catch { }
                      }}
                    >
                      <X className="w-3 h-3" />
                    </button>
                  </Badge>
                ))}
                <Input id="expense-labels"
                  placeholder={t('expenses.labels.label_placeholder')}
                  value={newLabel}
                  className="w-[160px] h-8"
                  onChange={(e) => setNewLabel(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter') {
                      const raw = (newLabel || '').trim();
                      if (!raw) return;
                      const existing: string[] = ((form as any).labels || []);
                      if (existing.includes(raw)) { setNewLabel(''); return; }
                      if (existing.length >= 10) { toast.error(t('expenses.max_labels_reached')); return; }
                      setForm({ ...form, labels: [...existing, raw] } as any);
                      setNewLabel('');
                    }
                  }}
                />
              </div>
            </div>

            {/* Inventory Consumption Section */}
            <div className="sm:col-span-2">
              <div className="space-y-3 p-4 border rounded-lg bg-muted">
                <div className="flex items-center gap-2">
                  <Package className="h-4 w-4" />
                  <span className="text-sm font-medium">{t('expenses.inventory_integration')}</span>
                </div>

                <div className="flex items-center space-x-2">
                  <Checkbox
                    id="is-inventory-consumption"
                    checked={isInventoryConsumption}
                    onCheckedChange={(checked) => setIsInventoryConsumption(checked as boolean)}
                  />
                  <label
                    htmlFor="is-inventory-consumption"
                    className="text-sm font-medium leading-none peer-disabled:cursor-not-allowed peer-disabled:opacity-70"
                  >
                    {t('expenses.this_expense_is_for_consuming_inventory_items')}
                  </label>
                </div>

                {isInventoryConsumption && (
                  <div className="space-y-4">
                    <div className="bg-warning/10 border border-warning/30 rounded-lg p-4">
                      <div className="flex items-center gap-2 text-warning mb-3">
                        <Package className="h-4 w-4" />
                        <span className="text-sm font-medium">{t('expenses.inventory_consumption_details')}</span>
                      </div>
                      <p className="text-sm text-warning mb-4">
                        {t('expenses.select_the_inventory_items_you_consumed')}
                      </p>

                      <InventoryConsumptionForm
                        onConsumptionItemsChange={setConsumptionItems}
                        currency={form.currency || 'USD'}
                        initialConsumptionItems={consumptionItems}
                      />
                    </div>

                    {consumptionItems.length > 0 && (
                      <div className="bg-success/10 border border-success/30 rounded-lg p-3">
                        <div className="flex items-center gap-2 text-success">
                          <Package className="h-4 w-4" />
                          <span className="text-sm font-medium">
                            {t('expenses.ready_to_process', { count: consumptionItems.length })}
                          </span>
                        </div>
                      </div>
                    )}
                  </div>
                )}
              </div>
            </div>

            <div className="sm:col-span-2">
              <label htmlFor="expense-notes" className="text-sm">{t('expenses.labels.notes')}</label>
              <MarkdownEditor id="expense-notes"
                value={form.notes || ''}
                onChange={(v) => setForm({ ...form, notes: v })}
                rows={4}
              />
            </div>
            <div className="sm:col-span-2">
              <p className="text-sm">{t('expenses.max_attachments')}</p>
              {(form as any)?.analysis_status === 'done' && (
                <div className="text-xs text-muted-foreground mt-1">{t('expenses.attachments_cannot_delete')}</div>
              )}
              {!hasAIExpenseFeature && (
                <Alert className="my-3 border-warning/30 bg-warning/10">
                  <AlertCircle className="h-4 w-4 text-warning" />
                  <AlertDescription className="text-warning">
                    <strong>Note:</strong> AI-powered receipt analysis is not available in your current plan.
                    Files will be uploaded as attachments only, without automatic data extraction.
                  </AlertDescription>
                </Alert>
              )}
              <div className="flex items-center gap-3">
                <label className="inline-flex items-center gap-2 cursor-pointer rounded focus-within:ring-2 focus-within:ring-ring">
                  <Upload className="w-4 h-4" />
                  <input multiple type="file" accept="application/pdf,image/jpeg,image/png" className="sr-only" onChange={(e) => {
                    const selected = Array.from(e.target.files || []);
                    const combined = [...newFiles, ...selected].slice(0, 10);
                    setNewFiles(combined);
                  }} />
                  {t('expenses.upload')}
                </label>
                <div className="text-sm text-muted-foreground">{newFiles.length} {t('expenses.new_files')}</div>
              </div>
              <div className="mt-3">
                <div className="text-sm font-medium mb-2">{t('expenses.existing_attachments')}</div>
                {attachments.length === 0 ? (
                  <div className="text-sm text-muted-foreground">{t('expenses.none')}</div>
                ) : (
                  <ul className="space-y-3">
                    {attachments.map(att => (
                      <li key={att.id} className="flex flex-col gap-2 border rounded-lg p-3 bg-card hover:shadow-sm transition-shadow">
                        <div className="flex items-center justify-between gap-3">
                          <div className={`truncate text-sm font-medium flex items-center gap-2 ${pendingDelete.has(att.id) ? 'line-through text-muted-foreground' : ''}`}>
                            {att.filename}
                            {pendingDelete.has(att.id) && (
                              <Badge variant="destructive" className="text-[10px] h-4 px-1">{t('expenses.to_delete')}</Badge>
                            )}
                          </div>
                          <div className="flex items-center gap-2">
                            <Button
                              variant="ghost"
                              size="sm"
                              className="h-8 px-2"
                              onClick={() => openAttachmentPreview(att)}
                              title={t('common.view')}
                              aria-label={t('common.view')}
                            >
                              {previewLoading === att.id ? (
                                <Loader2 className="w-4 h-4 animate-spin" />
                              ) : (
                                <Eye className="w-4 h-4" />
                              )}
                            </Button>
                            <Button
                              variant="ghost"
                              size="sm"
                              className={`h-8 px-2 ${pendingDelete.has(att.id) ? 'text-primary' : 'text-destructive hover:bg-destructive/10'}`}
                              onClick={async () => {
                                if ((form as any)?.analysis_status === 'done' && !pendingDelete.has(att.id)) {
                                  if (!(await confirm({ title: t('expenses.delete_analyzed_attachment_title'), description: t('expenses.confirm_delete_analyzed_attachment'), confirmText: t('common.continue'), destructive: true }))) {
                                    return;
                                  }
                                }
                                setPendingDelete(prev => {
                                  const next = new Set(prev);
                                  if (next.has(att.id)) next.delete(att.id); else next.add(att.id);
                                  return next;
                                });
                              }}
                            >
                              {pendingDelete.has(att.id) ? <CheckCircle className="w-4 h-4" /> : <X className="w-4 h-4" />}
                            </Button>
                          </div>
                        </div>

                        <div className="flex items-center justify-between text-xs text-muted-foreground border-t pt-2 mt-1">
                          <div className="flex items-center gap-3">
                            <div className="flex items-center gap-1">
                              <span className="font-semibold uppercase text-[10px] text-muted-foreground/70 tracking-wider">Status:</span>
                              <Badge
                                variant={
                                  att.analysis_status === 'done' ? 'default' :
                                    att.analysis_status === 'failed' ? 'destructive' :
                                      'outline'
                                }
                                className="h-4 text-[9px] px-1 font-bold tracking-tight"
                              >
                                {att.analysis_status || 'not_started'}
                              </Badge>
                            </div>
                            {att.extracted_amount !== undefined && att.extracted_amount !== null && (
                              <div className="flex items-center gap-1">
                                <span className="font-semibold uppercase text-[10px] text-muted-foreground/70 tracking-wider">Amount:</span>
                                <span className="font-bold text-foreground">
                                  {new Intl.NumberFormat(undefined, { style: 'currency', currency: form.currency || 'USD' }).format(att.extracted_amount)}
                                </span>
                              </div>
                            )}
                          </div>
                          {att.file_size && (
                            <span>{(att.file_size / 1024).toFixed(1)} KB</span>
                          )}
                        </div>

                        {att.analysis_error && att.analysis_status === 'failed' && (
                          <div className="text-[10px] text-destructive bg-destructive/5 p-1.5 rounded border border-destructive/10 mt-1 max-h-12 overflow-y-auto font-mono leading-tight">
                            {att.analysis_error}
                          </div>
                        )}
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            </div>
          </CardContent>
        </Card>

        {/* Approval Submission Section - Only show if expense is not already in approval workflow (allow rejected to be resubmitted) */}
        {form.status !== 'pending_approval' && form.status !== 'approved' && form.status !== 'resubmitted' && (
          <Card>
            <CardHeader>
              <CardTitle>{t('expenses.approval_workflow')}</CardTitle>
            </CardHeader>
            <CardContent>
              <div className={`space-y-3 ${!isApprovalsEnabled ? 'opacity-50 pointer-events-none' : ''}`}>
                {!isApprovalsEnabled && (
                  <Alert className="border-warning/30 bg-warning/10">
                    <AlertCircle className="h-4 w-4 text-warning" />
                    <AlertDescription className="text-warning">
                      <strong>Note:</strong> Approval workflows are not available in your current plan. Please submit expenses directly.
                    </AlertDescription>
                  </Alert>
                )}
                <div className="flex items-center space-x-2">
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
                    {t('expenses.submit_this_expense_for_approval_after_saving_changes')}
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
                            {t('expenses.this_expense_will_be_submitted_for_approval')}
                          </p>
                        </div>

                        <div className="space-y-2">
                          <Label htmlFor="approver-select" className="flex items-center gap-2 text-sm font-medium">
                            <Users className="h-4 w-4" />
                            {t('expenses.select_approver')} *
                          </Label>
                          <Select value={selectedApproverId} onValueChange={setSelectedApproverId}>
                            <SelectTrigger id="approver-select">
                              <SelectValue placeholder={t('expenses.choose_an_approver')} />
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
              </div>
            </CardContent>
          </Card>
        )}

        <div className="flex gap-2">
          <Button variant="outline" onClick={() => navigate('/expenses')}>{t('common.cancel')}</Button>
          <Button onClick={onSave} disabled={saving || (submitForApproval && (!selectedApproverId || !isApprovalsEnabled))}>
            {saving ? t('common.saving') :
              (submitForApproval ? t('expenses.save_and_submit_for_approval') : t('expenses.buttons.save_changes'))}
          </Button>
        </div>

        <ApprovalSubmissionDialog
          open={showApprovalDialog}
          onOpenChange={setShowApprovalDialog}
          onConfirm={handleApprovalSubmission}
          expenseAmount={Number(form.amount || 0)}
          currency={form.currency || 'USD'}
          category={form.category || 'General'}
          selectedApproverName={availableApprovers.find(a => a.id.toString() === selectedApproverId)?.name}
          loading={saving}
        />

        {/* File inline preview dialog */}
        <Dialog open={preview.open} onOpenChange={(o) => {
          if (!o) previewRequestRef.current++;
          if (!o && preview.url) URL.revokeObjectURL(preview.url);
          setPreview(prev => ({ open: o, url: o ? prev.url : null, contentType: o ? prev.contentType : null, filename: o ? prev.filename : null, loading: o ? prev.loading : false }));
        }}>
          <DialogContent className="max-w-4xl">
            <DialogHeader>
              <DialogTitle>{preview.filename || t('expenses.preview')}</DialogTitle>
            </DialogHeader>
            <div className="max-h-[70vh] overflow-auto">
              {preview.loading && (
                <div className="flex min-h-[240px] flex-col items-center justify-center gap-3 text-sm text-muted-foreground">
                  <Loader2 className="h-8 w-8 animate-spin" />
                  <span>{t('expenses.loading_attachment')}</span>
                </div>
              )}
              {preview.url && (preview.contentType || '').startsWith('image/') && (
                <img loading="lazy" decoding="async" src={preview.url} alt={preview.filename || t('expenses.attachment')} className="max-w-full h-auto" />
              )}
              {preview.url && (preview.contentType || '').startsWith('application/pdf') && (
                <iframe src={preview.url} className="w-full h-[70vh]" title={t('expenses.pdf_preview')} />
              )}
              {preview.url && preview.contentType && !((preview.contentType || '').startsWith('image/') || (preview.contentType || '').startsWith('application/pdf')) && (
                <div className="text-sm text-muted-foreground">{t('expenses.cannot_preview')}</div>
              )}
            </div>
            <div className="flex gap-2">
              {preview.url && (
                <Button variant="outline" onClick={() => {
                  if (!preview.url) return;
                  const a = document.createElement('a');
                  a.href = preview.url;
                  a.download = preview.filename || 'attachment';
                  document.body.appendChild(a);
                  a.click();
                  document.body.removeChild(a);
                }}>{t('expenses.download')}</Button>
              )}
            </div>
          </DialogContent>
        </Dialog>
      </div>
      {confirmDialog}
    </>
  );
}
