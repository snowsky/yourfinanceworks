import { useCallback, useEffect, useRef, type MutableRefObject } from "react";
import { FileText, Loader2, Paperclip } from "lucide-react";
import { useNavigate } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { toast } from "sonner";
import { useQueryClient } from "@tanstack/react-query";

import { FormValues, useInvoiceForm } from "@/hooks/useInvoiceForm";
import { useClientManagement } from "@/hooks/useClientManagement";
import { useAttachmentManagement } from "@/hooks/useAttachmentManagement";

import { InvoiceClientSection } from "./InvoiceClientSection";
import { InvoiceItemsSection } from "./InvoiceItemsSection";
import { InvoiceDiscountSection } from "./InvoiceDiscountSection";
import { InvoiceLabelsSection } from "./InvoiceLabelsSection";
import { InvoiceNotesSection } from "./InvoiceNotesSection";
import { InvoiceTaxSection } from "./InvoiceTaxSection";
import { InvoiceAttachmentSection } from "./InvoiceAttachmentSection";
import { InvoicePaymentSection } from "./InvoicePaymentSection";
import { NewClientDialog } from "./NewClientDialog";

import { Form } from "@/components/ui/form";
import { Button } from "@/components/ui/button";
import { invoiceApi, Invoice, approvalApi, getErrorMessage } from "@/lib/api";
import { canEditInvoice } from "@/utils/auth";
import { useFeatures } from "@/contexts/FeatureContext";
import { todayDateString } from "@/lib/utils";
import { formatCurrencyAmount, roundMoney } from "@/lib/money";
import { paymentProblem, paymentChanges } from "@/lib/invoicePayment";
import { useConfirm } from "@/components/ui/confirm-dialog";

/** Submit buttons outside the form point at it with `form={INVOICE_FORM_ID}`. */
export const INVOICE_FORM_ID = "invoice-form";

export interface InvoiceFormState {
  /** Loaded, with at least one client to invoice. */
  ready: boolean;
  dirty: boolean;
  submitting: boolean;
  /** What the invoice comes to with the values now in the form. */
  total: number;
  currency: string;
}

interface InvoiceFormProps {
  invoice?: Invoice;
  isEdit?: boolean;
  onInvoiceUpdate?: (updatedInvoice: Invoice) => void;
  initialData?: any;
  attachment?: File | null;
  prefillNewClient?: { name?: string; email?: string; address?: string; phone?: string } | null;
  openNewClientOnInit?: boolean;
  submitForApproval?: boolean;
  approverIdForApproval?: number;
  onStateChange?: (state: InvoiceFormState) => void;
  /** Filled with a function that returns the current values for the preview endpoint. */
  previewRef?: MutableRefObject<(() => Record<string, unknown>) | null>;
  canEditPayment?: boolean;
}

export function InvoiceForm({
  invoice,
  isEdit = false,
  onInvoiceUpdate,
  initialData,
  attachment,
  prefillNewClient,
  openNewClientOnInit,
  submitForApproval = false,
  approverIdForApproval,
  onStateChange,
  previewRef,
  canEditPayment = false
}: InvoiceFormProps) {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { t } = useTranslation();
  const { isFeatureEnabled } = useFeatures();

  // Custom hooks
  const invoiceForm = useInvoiceForm({
    invoice,
    isEdit,
    initialData,
    prefillNewClient
  });

  // A paid invoice is locked until its status is changed.
  const isInvoicePaid = isEdit && invoiceForm.form.watch("status") === "paid";

  const clientManagement = useClientManagement({
    clients: invoiceForm.clients,
    setClients: (clients) => invoiceForm.setClients(clients),
    tenantInfo: invoiceForm.tenantInfo
  });

  // Select the new client straight away
  const createClient = async () => {
    const newClient = await clientManagement.handleCreateClient();
    if (newClient?.id) {
      invoiceForm.form.setValue('client', newClient.id.toString(), { shouldDirty: true, shouldValidate: true });
    }
  };

  const attachmentManagement = useAttachmentManagement({
    invoice,
    attachment,
    isEdit
  });

  const { form, loading, submitting } = invoiceForm;
  const ready = !loading && invoiceForm.clients.length > 0;
  const dirty = form.formState.isDirty || attachmentManagement.invoiceAttachments.length > 0;
  const total = invoiceForm.calculateTotal();
  const currency = form.watch("currency") || "USD";

  useEffect(() => {
    onStateChange?.({ ready, dirty, submitting, total, currency });
  }, [onStateChange, ready, dirty, submitting, total, currency]);

  // An imported PDF can name a client who isn't in the list yet: offer to add them.
  const { setNewClientForm, setShowNewClientDialog } = clientManagement;
  const offeredClient = useRef(false);
  useEffect(() => {
    if (loading || !openNewClientOnInit || !prefillNewClient || offeredClient.current) return;
    offeredClient.current = true;
    setNewClientForm({
      name: prefillNewClient.name || "",
      email: prefillNewClient.email || "",
      phone: prefillNewClient.phone || "",
      address: prefillNewClient.address || "",
      preferred_currency: "",
    });
    setShowNewClientDialog(true);
  }, [loading, openNewClientOnInit, prefillNewClient, setNewClientForm, setShowNewClientDialog]);

  const { confirm, confirmDialog } = useConfirm();

  // Everything create, update and preview have in common
  const buildPayload = (data: FormValues) => {
    const customFields: Record<string, unknown> = {};
    for (const { key, value } of data.customFields || []) {
      if (key?.trim()) customFields[key.trim()] = value;
    }
    if (data.taxAmount !== undefined && data.taxAmount !== null) customFields.tax_amount = Number(data.taxAmount);
    if (data.taxRate !== undefined && data.taxRate !== null) customFields.tax_rate = Number(data.taxRate);

    const items = data.items.map((item) => ({
      id: item.id,
      description: item.description || '',
      quantity: Number(item.quantity) || 1,
      price: Number(item.price) || 0,
      inventory_item_id: item.inventory_item_id,
      unit_of_measure: item.unit_of_measure,
    }));
    const rule = data.discountType === "rule" ? invoiceForm.appliedDiscountRule : null;

    return {
      amount: invoiceForm.calculateTotal(items),
      subtotal: invoiceForm.calculateSubtotal(items),
      discount_type: rule ? rule.discount_type : data.discountType,
      discount_value: rule ? rule.discount_value : (data.discountValue || 0),
      currency: data.currency,
      due_date: data.dueDate ? todayDateString(data.dueDate) : '',
      notes: data.notes || "",
      status: data.status,
      client_id: Number(data.client),
      paid_amount: data.paidAmount || 0,
      items,
      is_recurring: data.isRecurring,
      recurring_frequency: data.recurringFrequency,
      custom_fields: customFields,
      show_discount_in_pdf: data.showDiscountInPdf,
      payer: data.payer,
      labels: (data.labels || []).filter((label) => label.trim()).slice(0, 10),
    };
  };

  useEffect(() => {
    if (!previewRef) return;
    previewRef.current = () => {
      const data = form.getValues();
      const payload = buildPayload(data);
      return {
        ...payload,
        number: data.invoiceNumber || undefined,
        date: data.date ? todayDateString(data.date) : undefined,
        due_date: payload.due_date || undefined,
        client_id: payload.client_id || undefined,
        items: payload.items.map(({ id: _itemId, ...item }) => item),
      };
    };
    return () => { previewRef.current = null; };
  });

  const uploadPending = async (invoiceId: number) => {
    const files = attachmentManagement.invoiceAttachments.length;
    if (!files) return;
    // Files that fail are each named in their own message.
    const uploaded = await attachmentManagement.uploadAttachments(invoiceId);
    if (uploaded.length === files) toast.success(t('invoices.attachments_uploaded'));
  };

  const submitToApprover = async (invoiceId: number, notes: string) => {
    if (!submitForApproval || !approverIdForApproval) return;
    try {
      await approvalApi.submitInvoiceForApproval(invoiceId, { approver_id: approverIdForApproval, notes });
      toast.success(t('invoices.submitted_for_approval'));
    } catch (error) {
      console.error('Failed to submit invoice for approval:', error);
      toast.error(t('invoices.failed_to_submit_for_approval'));
    }
  };

  // handleSubmit has already validated the values and moved focus to the first problem.
  const onSubmit = async (data: FormValues) => {
    if (submitting) return;

    const next = { status: data.status, paid: data.paidAmount || 0 };
    const saved = { status: invoice?.status ?? data.status, paid: invoice?.paid_amount || 0 };
    if (isEdit) {
      const problem = paymentProblem(next, saved, roundMoney(invoiceForm.calculateTotal()));
      if (problem) {
        form.setError("paidAmount", { message: t(problem) }, { shouldFocus: true });
        toast.error(t('invoices.fix_errors'));
        return;
      }
      const removed = roundMoney(saved.paid - next.paid);
      if (removed > 0 && !await confirm({
        title: t('invoices.remove_payments_title'),
        description: t('invoices.remove_payments_description', { amount: formatCurrencyAmount(removed, data.currency) }),
        confirmText: t('invoices.remove_payments_confirm'),
        destructive: true,
      })) return;
    }

    invoiceForm.setSubmitting(true);

    try {
      if (isEdit && invoice) {
        const paymentOnly = canEditPayment && !canEditInvoice(invoice);
        const { savedDate } = invoiceForm;
        const { status: _status, paid_amount: _paid, ...payload } = buildPayload(data);

        await invoiceApi.updateInvoice(invoice.id, paymentOnly
          ? { paid_amount: next.paid, expected_paid_amount: saved.paid } as any
          : {
            ...payload,
            ...paymentChanges(next, saved),
            items: payload.items.map((item) => ({ ...item, amount: item.quantity * item.price })),
            // The server keeps the invoice date in created_at, so leave it alone unless it changed.
            ...(savedDate && todayDateString(savedDate) !== todayDateString(data.date) && { date: todayDateString(data.date) }),
          } as any);

        if (!paymentOnly) await uploadPending(invoice.id);
        toast.success(t(paymentOnly ? 'invoices.payment_updated' : 'invoices.invoice_updated'));

        if (onInvoiceUpdate) onInvoiceUpdate(await invoiceApi.getInvoice(invoice.id));
        if (!paymentOnly) await submitToApprover(invoice.id, t('invoices.auto_submitted_for_approval_after_edit'));
      } else {
        const payload = buildPayload(data);
        const newInvoice = await invoiceApi.createInvoice({
          ...payload,
          number: data.invoiceNumber || undefined,
          date: todayDateString(data.date),
          items: payload.items.map(({ id: _id, ...item }) => item),
        } as any);

        await uploadPending(newInvoice.id);
        toast.success(t('invoices.create_success'));
        await submitToApprover(newInvoice.id, t('invoices.auto_submitted_for_approval'));
      }

      await queryClient.invalidateQueries({ queryKey: ['invoices'] });
      navigate("/invoices");
    } catch (error) {
      console.error(`Failed to ${isEdit ? 'update' : 'create'} invoice:`, error);
      toast.error(getErrorMessage(error, t));
      invoiceForm.setSubmitting(false);
    }
  };

  const openNewClient = useCallback(() => setShowNewClientDialog(true), [setShowNewClientDialog]);

  const newClientDialog = (
    <NewClientDialog
      open={clientManagement.showNewClientDialog}
      onOpenChange={(open) => {
        setShowNewClientDialog(open);
        if (!open) clientManagement.resetNewClientForm();
      }}
      form={clientManagement.newClientForm}
      onFormChange={setNewClientForm}
      defaultCurrency={invoiceForm.tenantInfo?.default_currency}
      onCreate={createClient}
    />
  );

  if (loading) {
    return (
      <div role="status" className="flex h-[50vh] items-center justify-center">
        <Loader2 className="mr-2 h-8 w-8 animate-spin" />
        <p>{t('editInvoice.loadingInvoiceData')}</p>
      </div>
    );
  }

  if (!invoiceForm.clients.length) {
    return (
      <>
        <div className="flex h-[50vh] flex-col items-center justify-center space-y-4 text-center">
          <p className="text-lg">{t('invoices.no_clients_found')}</p>
          <Button type="button" onClick={openNewClient}>
            <FileText className="mr-2 h-4 w-4" />
            {t('invoices.add_new_client')}
          </Button>
        </div>
        {newClientDialog}
      </>
    );
  }

  return (
    <>
      {attachmentManagement.invoiceAttachments.length > 0 && !isEdit && (
        <div className="mb-6 flex items-center gap-3 rounded-xl border border-primary/20 bg-primary/5 p-4 text-sm text-foreground">
          <Paperclip className="h-5 w-5 shrink-0 text-primary" />
          <p className="min-w-0 break-words">
            {t('invoices.files_attached', { names: attachmentManagement.invoiceAttachments.map((file) => file.name).join(', ') })}
          </p>
        </div>
      )}

      <Form {...form}>
        {/* The scroll margins keep a field focused by validation clear of the header and the action bar. */}
        <form
          id={INVOICE_FORM_ID}
          noValidate
          onSubmit={form.handleSubmit(onSubmit, () => toast.error(t('invoices.fix_errors')))}
          className="space-y-8 [&_button]:scroll-my-32 [&_input]:scroll-my-32 [&_textarea]:scroll-my-32"
        >
          <InvoiceClientSection
            form={form}
            clients={invoiceForm.clients}
            isEdit={isEdit}
            isInvoicePaid={isInvoicePaid}
            onNewClient={openNewClient}
          />

          <InvoiceItemsSection form={form} isInvoicePaid={isInvoicePaid} submitting={submitting} />

          <InvoiceDiscountSection
            form={form}
            isInvoicePaid={isInvoicePaid}
            availableDiscountRules={invoiceForm.availableDiscountRules}
            appliedDiscountRule={invoiceForm.appliedDiscountRule}
            calculateSubtotal={invoiceForm.calculateSubtotal}
            calculateDiscount={invoiceForm.calculateDiscount}
            calculateTotal={invoiceForm.calculateTotal}
            applyDiscountRule={invoiceForm.applyDiscountRule}
          />

          <InvoiceNotesSection form={form} />
          <InvoiceTaxSection form={form} />

          <div className="grid grid-cols-1 gap-8 lg:grid-cols-2">
            <InvoiceLabelsSection form={form} />
            <InvoiceAttachmentSection
              invoiceAttachments={attachmentManagement.invoiceAttachments}
              existingAttachments={attachmentManagement.existingAttachments}
              attachmentPreview={attachmentManagement.attachmentPreview}
              attachmentPreviewLoading={attachmentManagement.attachmentPreviewLoading}
              onAddFiles={attachmentManagement.addFiles}
              onRemoveNewFile={attachmentManagement.removeNewFile}
              onPreviewExisting={attachmentManagement.previewExistingAttachment}
              onPreviewNew={attachmentManagement.previewNewAttachment}
              onDownload={attachmentManagement.downloadAttachment}
              onDelete={attachmentManagement.deleteAttachment}
              onClosePreview={attachmentManagement.closePreview}
            />
          </div>

          {/* Only for approved invoices, or when payment editing is allowed */}
          {isEdit && (invoice?.status === 'approved' || canEditPayment) && (
            <InvoicePaymentSection
              form={form}
              canEditPayment={canEditPayment}
              total={total}
              savedStatus={invoice?.status}
              savedPaid={invoice?.paid_amount || 0}
              invoiceNumber={invoice?.number}
              approvalSettings={isFeatureEnabled('approvals') ? invoiceForm.settings?.invoice_settings : undefined}
            />
          )}
        </form>
      </Form>
      {confirmDialog}
      {newClientDialog}
    </>
  );
}
