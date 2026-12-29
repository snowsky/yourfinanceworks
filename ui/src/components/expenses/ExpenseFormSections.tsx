import { useState, type ReactNode } from 'react';
import { AlertCircle, CalendarIcon, Package, Users, X } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { toast } from 'sonner';
import { InventoryItemsField } from '@/components/inventory/InventoryItemsField';
import { MarkdownEditor } from '@/components/markdown/MarkdownEditor';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Calendar } from '@/components/ui/calendar';
import { Checkbox } from '@/components/ui/checkbox';
import { CurrencySelector } from '@/components/ui/currency-selector';
import { Input } from '@/components/ui/input';
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover';
import { ProfessionalCard } from '@/components/ui/professional-card';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import { EXPENSE_CATEGORY_OPTIONS, expenseCategoryOptionsFor, expenseStatusOptionsFor } from '@/constants/expenses';
import type { ExpenseFormOptions } from '@/hooks/useExpenseFormOptions';
import { MAX_EXPENSE_LABELS, receiptTime, type ExpenseForm, type ExpenseFormErrors } from '@/lib/expenseForm';
import { formatCurrencyAmount } from '@/lib/money';
import { cn } from '@/lib/utils';

interface FormProps {
  form: ExpenseForm;
  onChange: (patch: Partial<ExpenseForm>) => void;
  errors: ExpenseFormErrors;
}

export function ExpenseSection({ title, description, icon, action, children }: {
  title: string; description?: string; icon?: ReactNode; action?: ReactNode; children: ReactNode;
}) {
  return (
    <ProfessionalCard variant="elevated" className="space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-3 border-b border-border/50 pb-4">
        <div>
          <h2 className="flex items-center gap-2 text-2xl font-bold">{icon}{title}</h2>
          {description && <p className="mt-1 text-muted-foreground">{description}</p>}
        </div>
        {action}
      </div>
      {children}
    </ProfessionalCard>
  );
}

export function ExpenseNotice({ title, children }: { title?: string; children: ReactNode }) {
  return (
    <Alert className="border-warning/30 bg-warning/10">
      <AlertCircle className="h-4 w-4 text-warning" />
      <AlertDescription className="text-warning">
        {title && <strong>{title} </strong>}
        {children}
      </AlertDescription>
    </Alert>
  );
}

function Field({ id, label, hint, error, className, children }: {
  id: string; label: string; hint?: ReactNode; error?: string; className?: string; children: ReactNode;
}) {
  return (
    <div className={cn('min-w-0 space-y-2', className)}>
      <label htmlFor={id} className="text-sm font-medium">{label}</label>
      {children}
      {error && <p id={`${id}-error`} className="text-sm text-destructive">{error}</p>}
      {hint && <div id={`${id}-hint`} className="text-xs text-muted-foreground">{hint}</div>}
    </div>
  );
}

const describedBy = (id: string, error?: unknown, hint?: unknown) =>
  [error && `${id}-error`, hint && `${id}-hint`].filter(Boolean).join(' ') || undefined;

const toIsoDate = (d: Date) =>
  `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;

interface DetailsProps extends FormProps {
  options: ExpenseFormOptions;
  /** The expense as last saved; leave out for a new one. */
  saved?: ExpenseForm;
  /** Tax amount stored with the saved expense. */
  savedTax?: number | null;
  clientName?: string | null;
  /** The time shown was read from the receipt. */
  timeFromReceipt?: boolean;
  /** An attached receipt will be read, so the amount may be left empty. */
  amountOptional?: boolean;
  newLabel: string;
  onNewLabelChange: (label: string) => void;
}

export function ExpenseDetailsFields({
  form, onChange, errors, options, saved, savedTax, clientName, timeFromReceipt, amountOptional, newLabel, onNewLabelChange,
}: DetailsProps) {
  const { t, i18n } = useTranslation();
  const [dateOpen, setDateOpen] = useState(false);
  const { clients, invoices } = options;

  const linkedInvoice = invoices.find(i => i.id === form.invoice_id);
  const clientId = form.client_id ?? linkedInvoice?.client_id ?? null;
  // Keep the current choice visible while the lists load, or when it is not in them.
  const clientChoices = clientId === null || clients.some(c => c.id === clientId)
    ? clients
    : [...clients, { id: clientId, name: clientName || linkedInvoice?.client_name || `#${clientId}` }];
  const invoiceChoices = invoices.filter(i => clientId === null || i.client_id === clientId);

  const date = form.expense_date ? new Date(`${form.expense_date}T00:00:00`) : undefined;

  // The stored total only matters when it differs from the amount.
  const total = saved?.total_amount ?? null;
  const showTotal = saved && total !== null && saved.amount !== undefined && Math.abs(total - saved.amount) >= 0.01;
  const totalAddsUp = showTotal && Math.abs(total - saved.amount! - (savedTax ?? 0)) < 0.01;
  const totalWillChange = showTotal && (form.amount !== saved.amount || form.total_amount === null);

  let amountHint: ReactNode = amountOptional ? t('expenses.amount_hint') : undefined;
  if (form.is_inventory_consumption) amountHint = t('expenses.amount_calculated_from_selected_inventory_items');
  else if (totalWillChange) amountHint = t('expenses.total_updates_on_save');
  else if (showTotal) {
    amountHint = (
      <span className="flex flex-wrap items-center gap-x-2">
        {t('expenses.stored_total', { total: formatCurrencyAmount(total, form.currency) })}
        {!totalAddsUp && (
          <button
            type="button"
            className="min-h-6 rounded font-medium text-primary underline-offset-2 hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
            onClick={() => onChange({ total_amount: null })}
          >
            {t('expenses.recalculate_total')}
          </button>
        )}
      </span>
    );
  }

  const addLabel = () => {
    const label = newLabel.trim();
    if (!label) return;
    if (form.labels.includes(label)) return onNewLabelChange('');
    if (form.labels.length >= MAX_EXPENSE_LABELS) {
      toast.error(t('expenses.max_labels_reached'));
      return;
    }
    onChange({ labels: [...form.labels, label] });
    onNewLabelChange('');
  };

  return (
    <div className="grid grid-cols-1 gap-6 sm:grid-cols-2">
      <Field id="expense-amount" label={t('expenses.labels.amount')} hint={amountHint} error={errors.amount && t(errors.amount)}>
        <Input
          id="expense-amount"
          type="number"
          inputMode="decimal"
          min="0"
          step="any"
          placeholder="0.00"
          value={form.amount ?? ''}
          onChange={e => onChange({ amount: Number.isNaN(e.target.valueAsNumber) ? undefined : e.target.valueAsNumber })}
          disabled={form.is_inventory_consumption}
          aria-invalid={!!errors.amount}
          aria-describedby={describedBy('expense-amount', errors.amount, amountHint)}
          className={cn(errors.amount && 'border-destructive')}
        />
      </Field>

      <Field id="expense-currency" label={t('expenses.labels.currency')}>
        <CurrencySelector id="expense-currency" value={form.currency} onValueChange={currency => onChange({ currency })} />
      </Field>

      <Field id="expense-date" label={t('expenses.labels.date')}>
        <Popover open={dateOpen} onOpenChange={setDateOpen}>
          <PopoverTrigger asChild>
            <Button id="expense-date" type="button" variant="outline" className="w-full justify-start text-left font-normal">
              <CalendarIcon className="mr-2 h-4 w-4" aria-hidden="true" />
              {date
                ? new Intl.DateTimeFormat(i18n.language || undefined, { dateStyle: 'long' }).format(date)
                : t('expenses.labels.pick_date')}
            </Button>
          </PopoverTrigger>
          <PopoverContent className="w-auto p-0" align="start">
            <Calendar
              mode="single"
              selected={date}
              defaultMonth={date}
              onSelect={d => {
                if (d) onChange({ expense_date: toIsoDate(d) });
                setDateOpen(false);
              }}
              initialFocus
            />
          </PopoverContent>
        </Popover>
      </Field>

      <Field
        id="expense-time"
        label={t('expenses.receipt_time')}
        hint={timeFromReceipt && form.receipt_timestamp ? t('expenses.time_from_receipt') : undefined}
      >
        <Input
          id="expense-time"
          type="time"
          value={receiptTime(form.receipt_timestamp)}
          aria-describedby={describedBy('expense-time', null, timeFromReceipt && form.receipt_timestamp)}
          onChange={e => {
            const time = e.target.value;
            onChange({
              receipt_timestamp: time && form.expense_date ? `${form.expense_date}T${time}:00Z` : null,
              receipt_time_extracted: !!time,
            });
          }}
        />
      </Field>

      <Field
        id="expense-client"
        label={t('expenses.labels.client')}
        hint={form.invoice_id !== null ? t('expenses.client_set_by_invoice') : undefined}
      >
        <Select
          value={clientId === null ? '' : String(clientId)}
          disabled={form.invoice_id !== null}
          onValueChange={v => onChange({ client_id: v === 'none' ? null : Number(v), invoice_id: null })}
        >
          <SelectTrigger id="expense-client" aria-describedby={describedBy('expense-client', null, form.invoice_id !== null)}>
            <SelectValue placeholder={t('expenses.select_client')} />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="none">{t('expenses.none')}</SelectItem>
            {clientChoices.map(c => <SelectItem key={c.id} value={String(c.id)}>{c.name}</SelectItem>)}
          </SelectContent>
        </Select>
      </Field>

      <Field id="expense-link-to-invoice" label={t('expenses.link_to_invoice')}>
        <Select
          value={form.invoice_id === null ? '' : String(form.invoice_id)}
          onValueChange={v => {
            const invoice = invoices.find(i => i.id === Number(v));
            onChange(v === 'none'
              ? { invoice_id: null, client_id: clientId }
              : { invoice_id: Number(v), client_id: invoice?.client_id ?? form.client_id });
          }}
        >
          <SelectTrigger id="expense-link-to-invoice">
            <SelectValue placeholder={t('expenses.select_invoice')} />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="none">{t('expenses.none')}</SelectItem>
            {form.invoice_id !== null && !linkedInvoice && (
              <SelectItem value={String(form.invoice_id)}>#{form.invoice_id}</SelectItem>
            )}
            {invoiceChoices.map(i => (
              <SelectItem key={i.id} value={String(i.id)}>{i.number} – {i.client_name}</SelectItem>
            ))}
          </SelectContent>
        </Select>
      </Field>

      <Field id="expense-category" label={t('expenses.labels.category')}>
        <Select value={form.category} onValueChange={category => onChange({ category })}>
          <SelectTrigger id="expense-category">
            <SelectValue placeholder={t('expenses.select_category')} />
          </SelectTrigger>
          <SelectContent>
            {expenseCategoryOptionsFor(saved?.category).map(c => (
              <SelectItem key={c} value={c}>
                {EXPENSE_CATEGORY_OPTIONS.includes(c) ? t(`expenses.categories.${c}`) : c}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      </Field>

      <Field id="expense-vendor" label={t('expenses.labels.vendor')}>
        <Input id="expense-vendor" value={form.vendor} onChange={e => onChange({ vendor: e.target.value })} />
      </Field>

      <Field id="expense-payment-method" label={t('expenses.labels.payment_method')}>
        <Input id="expense-payment-method" value={form.payment_method} onChange={e => onChange({ payment_method: e.target.value })} />
      </Field>

      <Field id="expense-reference-number" label={t('expenses.labels.reference_number')}>
        <Input id="expense-reference-number" value={form.reference_number} onChange={e => onChange({ reference_number: e.target.value })} />
      </Field>

      <Field
        id="expense-status"
        label={t('expenses.status_filter_label')}
        hint={form.status === 'reimbursed' && saved?.status !== 'reimbursed' ? t('expenses.reimbursed_is_final') : undefined}
      >
        <Select value={form.status} onValueChange={status => onChange({ status })}>
          <SelectTrigger id="expense-status" aria-describedby={describedBy('expense-status', null, form.status === 'reimbursed' && saved?.status !== 'reimbursed')}>
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {expenseStatusOptionsFor(saved?.status).map(o => (
              <SelectItem key={o.value} value={o.value}>{t(o.labelKey)}</SelectItem>
            ))}
          </SelectContent>
        </Select>
      </Field>

      <Field id="expense-labels" label={t('common.labels')}>
        <Input
          id="expense-labels"
          placeholder={t('expenses.labels.label_placeholder')}
          value={newLabel}
          onChange={e => onNewLabelChange(e.target.value)}
          onKeyDown={e => {
            if (e.key !== 'Enter' || e.nativeEvent.isComposing) return;
            e.preventDefault();
            addLabel();
          }}
        />
        {form.labels.length > 0 && (
          <ul className="flex flex-wrap gap-2">
            {form.labels.map(label => (
              <li key={label} className="min-w-0">
                <Badge variant="secondary" className="max-w-full gap-1 pr-1">
                  <span className="truncate">{label}</span>
                  <button
                    type="button"
                    className="inline-flex size-6 shrink-0 items-center justify-center rounded text-muted-foreground hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                    aria-label={t('inventory.remove_named', { name: label })}
                    onClick={() => {
                      onChange({ labels: form.labels.filter(l => l !== label) });
                      document.getElementById('expense-labels')?.focus();
                    }}
                  >
                    <X className="h-3 w-3" aria-hidden="true" />
                  </button>
                </Badge>
              </li>
            ))}
          </ul>
        )}
      </Field>

      <Field id="expense-notes" label={t('expenses.labels.notes')} className="sm:col-span-2">
        <MarkdownEditor id="expense-notes" value={form.notes} onChange={notes => onChange({ notes })} rows={4} />
      </Field>
    </div>
  );
}

function CheckboxRow({ id, label, checked, onChange, disabled }: {
  id: string; label: string; checked: boolean; onChange: (checked: boolean) => void; disabled?: boolean;
}) {
  return (
    <div className="flex min-h-10 items-center gap-3">
      <Checkbox id={id} checked={checked} onCheckedChange={v => onChange(v === true)} disabled={disabled} />
      <label htmlFor={id} className="text-sm font-medium peer-disabled:cursor-not-allowed peer-disabled:opacity-70">{label}</label>
    </div>
  );
}

export function ExpenseInventorySection({ form, onChange, errors }: FormProps) {
  const { t } = useTranslation();
  const error = errors.inventory && t(errors.inventory);

  return (
    <ExpenseSection
      title={t('expenses.inventory_integration')}
      description={t('expenses.inventory_description')}
      icon={<Package className="h-5 w-5" aria-hidden="true" />}
    >
      <div>
        <CheckboxRow
          id="is-inventory-purchase"
          label={t('expenses.this_expense_is_for_purchasing_inventory_items')}
          checked={form.is_inventory_purchase}
          onChange={on => onChange({ is_inventory_purchase: on, ...(on && { is_inventory_consumption: false }) })}
        />
        <CheckboxRow
          id="is-inventory-consumption"
          label={t('expenses.this_expense_is_for_consuming_inventory_items')}
          checked={form.is_inventory_consumption}
          onChange={on => onChange({ is_inventory_consumption: on, ...(on && { is_inventory_purchase: false }) })}
        />
      </div>
      {form.is_inventory_purchase && (
        <InventoryItemsField
          key="purchase"
          id="expense-inventory-items"
          mode="purchase"
          items={form.inventory_items}
          onChange={inventory_items => onChange({ inventory_items })}
          currency={form.currency}
          expenseAmount={form.amount}
          error={error}
        />
      )}
      {form.is_inventory_consumption && (
        <InventoryItemsField
          key="consumption"
          id="expense-inventory-items"
          mode="consumption"
          items={form.consumption_items}
          onChange={consumption_items => onChange({ consumption_items })}
          currency={form.currency}
          error={error}
        />
      )}
    </ExpenseSection>
  );
}

export function ExpenseApprovalSection({ label, enabled, options, checked, onCheckedChange, approverId, onApproverChange }: {
  label: string;
  enabled: boolean;
  options: ExpenseFormOptions;
  checked: boolean;
  onCheckedChange: (checked: boolean) => void;
  approverId: string;
  onApproverChange: (id: string) => void;
}) {
  const { t } = useTranslation();
  return (
    <ExpenseSection title={t('expenses.approval_workflow')} description={t('expenses.approval_description')}>
      {!enabled && (
        <ExpenseNotice title={t('expenses.ai_license_reminder.title')}>{t('expenses.approvals_not_in_plan')}</ExpenseNotice>
      )}
      <CheckboxRow id="submit-for-approval" label={label} checked={checked} onChange={onCheckedChange} disabled={!enabled} />
      {checked && (options.approvalsNotLicensed ? (
        <ExpenseNotice>{t('common.feature_not_licensed')}</ExpenseNotice>
      ) : (
        <div className="space-y-2">
          <label htmlFor="approver-select" className="flex items-center gap-2 text-sm font-medium">
            <Users className="h-4 w-4" aria-hidden="true" />
            {t('expenses.select_approver')} *
          </label>
          <Select value={approverId} onValueChange={onApproverChange}>
            <SelectTrigger id="approver-select" aria-required="true" className="sm:max-w-md">
              <SelectValue placeholder={t('expenses.choose_an_approver')} />
            </SelectTrigger>
            <SelectContent>
              {options.approvers.map(a => (
                <SelectItem key={a.id} value={String(a.id)}>{a.name} ({a.email})</SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
      ))}
    </ExpenseSection>
  );
}
