import { useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useLocation, useNavigate, useSearchParams } from 'react-router-dom';
import { Upload } from 'lucide-react';
import { toast } from 'sonner';
import { ApprovalSubmissionDialog } from '@/components/expenses/ApprovalSubmissionDialog';
import {
  ExpenseApprovalSection, ExpenseDetailsFields, ExpenseInventorySection, ExpenseNotice, ExpenseSection,
} from '@/components/expenses/ExpenseFormSections';
import { Button } from '@/components/ui/button';
import { FileUpload, type FileData } from '@/components/ui/file-upload';
import { useFeatures } from '@/contexts/FeatureContext';
import { useExpenseFormOptions } from '@/hooks/useExpenseFormOptions';
import { useKeepFocus } from '@/hooks/useKeepFocus';
import { useUnsavedChanges } from '@/hooks/useUnsavedChanges';
import { approvalApi, expenseApi } from '@/lib/api';
import {
  expenseFormErrors, focusExpenseError, MAX_EXPENSE_FILES, MAX_EXPENSE_LABELS, patchExpenseForm, toExpenseForm,
  toNewExpense, typedFields, type ExpenseForm, type ExpenseFormErrors,
} from '@/lib/expenseForm';
import { todayDateString } from '@/lib/utils';

export default function ExpensesNew() {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const location = useLocation();
  const [searchParams] = useSearchParams();
  const { isFeatureEnabled } = useFeatures();
  const hasAIExpenseFeature = isFeatureEnabled('ai_expense');
  const isApprovalsEnabled = isFeatureEnabled('approvals');
  const options = useExpenseFormOptions();

  const [initial] = useState<ExpenseForm>(() => toExpenseForm({
    amount: Number(searchParams.get('amount')) || undefined,
    currency: searchParams.get('currency') || undefined,
    invoice_id: Number(searchParams.get('invoiceId')) || null,
    expense_date: todayDateString(),
  }));
  const [form, setForm] = useState(initial);
  const [newLabel, setNewLabel] = useState('');
  const [files, setFiles] = useState<FileData[]>([]);
  const [errors, setErrors] = useState<ExpenseFormErrors>({});
  const [saving, setSaving] = useState(false);
  const savingRef = useRef(false);
  const [submitForApproval, setSubmitForApproval] = useState(false);
  const [approverId, setApproverId] = useState('');
  // Set once the expense exists; from then on this page must not create it again.
  const [createdId, setCreatedId] = useState<number | null>(null);

  const { remember: rememberFocus } = useKeepFocus(saving);
  // An approver needs an amount, so it can't wait for the receipt then.
  const amountOptional = hasAIExpenseFeature && !submitForApproval;

  const dirty = createdId === null && (form !== initial || files.length > 0 || !!newLabel.trim());
  const { leave, unsavedDialog } = useUnsavedChanges(dirty, t('expenses.unsaved_description'));

  // Opened from a link or a new tab, there is no page of ours to go back to.
  const previous = location.key === 'default' ? '/expenses' : -1;
  const goBack = () => (previous === -1 ? navigate(-1) : navigate(previous));
  const continueInEdit = (id: number) => navigate(`/expenses/edit/${id}`, { replace: true });

  const update = (patch: Partial<ExpenseForm>) => {
    setForm(current => patchExpenseForm(current, patch));
    setErrors({});
  };

  const addFiles = (added: FileData[]) => {
    if (files.length + added.length > MAX_EXPENSE_FILES) toast.error(t('expenses.too_many_files', { max: MAX_EXPENSE_FILES }));
    setFiles(current => [...current, ...added].slice(0, MAX_EXPENSE_FILES));
    setErrors({});
  };

  const uploadFiles = async (id: number) => {
    const failed: string[] = [];
    for (const { file, name } of files) {
      try {
        await expenseApi.uploadReceipt(id, file);
      } catch (e) {
        console.error(e);
        failed.push(name);
      }
    }
    return failed;
  };

  const warnAboutDuplicate = (duplicateId?: number | null) => {
    if (!duplicateId) return;
    toast.warning(t('expenses.possible_duplicate', { id: duplicateId }), {
      duration: 12000,
      action: { label: t('common.view'), onClick: () => navigate(`/expenses/view/${duplicateId}`) },
    });
  };

  const onSubmit = async () => {
    if (savingRef.current || createdId !== null) return;

    const problems = expenseFormErrors(form, amountOptional && files.length > 0);
    setErrors(problems);
    const problem = problems.amount ?? problems.inventory;
    if (problem) {
      toast.error(t(problem));
      focusExpenseError(problems);
      return;
    }

    rememberFocus();
    savingRef.current = true;
    setSaving(true);
    try {
      const labels = [...new Set([...form.labels, newLabel.trim()].filter(Boolean))].slice(0, MAX_EXPENSE_LABELS);
      const created = await expenseApi.createExpense({
        ...toNewExpense({ ...form, labels }),
        typed_fields: typedFields(form, initial),
        imported_from_attachment: files.length > 0,
        analysis_status: files.length > 0 ? 'queued' : 'not_started',
      });
      setCreatedId(created.id);

      const failed = await uploadFiles(created.id);
      const uploaded = files.length - failed.length;
      if (hasAIExpenseFeature && uploaded > 0) {
        // The bell: reading the receipts goes on after this page is left.
        const app = window as Window & {
          addAINotification?: (type: string, title: string, message: string) => void;
          startExpensePolling?: (id: number) => void;
        };
        app.startExpensePolling?.(created.id); // tells the user how the reading went
        app.addAINotification?.(
          'success',
          t('expenses.import_notifications.files_uploaded'),
          t('expenses.import_notifications.files_uploaded_success', { count: uploaded }),
        );
      }
      warnAboutDuplicate(created.potential_duplicate_id);
      if (failed.length > 0) {
        toast.error(t('expenses.created_files_failed', { files: failed.join(', ') }), { duration: 12000 });
        if (submitForApproval) toast.info(t('expenses.saved_not_submitted'));
        continueInEdit(created.id);
      } else if (!submitForApproval) {
        toast.success(t(form.is_inventory_consumption
          ? 'expenses.consumption_expense_created_successfully'
          : 'expenses.expense_created'));
        goBack();
      }
    } catch (e) {
      toast.error((e instanceof Error && e.message) || t('expenses.failed_to_create'));
    } finally {
      savingRef.current = false;
      setSaving(false);
    }
  };

  const submitApproval = async (notes?: string) => {
    if (createdId === null) return;
    try {
      await approvalApi.submitForApproval(createdId, Number(approverId), notes);
    } catch (e) {
      toast.error((e instanceof Error && e.message) || t('expenses.failed_to_submit_expense_for_approval'));
      throw e; // keeps the dialog open
    }
    toast.success(t('expenses.expense_submitted_for_approval_successfully'));
    goBack();
  };

  return (
    <div className="h-full space-y-8 fade-in">
      <div className="rounded-2xl border border-primary/20 bg-gradient-to-r from-primary/10 via-primary/5 to-transparent p-4 sm:p-8">
        <h1 className="text-3xl font-bold tracking-tight sm:text-4xl">{t('expenses.new_title')}</h1>
        <p className="mt-2 text-lg text-muted-foreground">{t('expenses.new_description')}</p>
      </div>

      {/* Nothing may change while a save is running, or once the expense exists. */}
      <fieldset disabled={saving || createdId !== null} className="min-w-0 space-y-8">
        <ExpenseSection title={t('expenses.details')}>
          <ExpenseDetailsFields
            form={form}
            onChange={update}
            errors={errors}
            options={options}
            amountOptional={amountOptional}
            newLabel={newLabel}
            onNewLabelChange={setNewLabel}
          />
        </ExpenseSection>

        <ExpenseInventorySection form={form} onChange={update} errors={errors} />

        <ExpenseSection
          title={t('expenses.receipt_attachments')}
          icon={<Upload className="h-5 w-5" aria-hidden="true" />}
        >
          {!hasAIExpenseFeature && (
            <ExpenseNotice title={t('expenses.ai_license_reminder.title')}>{t('expenses.ai_license_reminder.message')}</ExpenseNotice>
          )}
          <FileUpload
            title={t('expenses.max_attachments')}
            maxFiles={MAX_EXPENSE_FILES}
            allowedTypes={['application/pdf', 'image/jpeg', 'image/png']}
            selectedFiles={files}
            onFilesSelected={addFiles}
            onRemoveFile={index => setFiles(current => current.filter((_, i) => i !== index))}
            uploading={saving}
          />
        </ExpenseSection>

        <ExpenseApprovalSection
          label={t('expenses.submit_this_expense_for_approval_after_creation')}
          enabled={isApprovalsEnabled}
          options={options}
          checked={submitForApproval}
          onCheckedChange={setSubmitForApproval}
          approverId={approverId}
          onApproverChange={setApproverId}
        />

        <div className="flex flex-wrap gap-3">
          <Button type="button" variant="outline" onClick={() => leave(previous)}>{t('common.cancel')}</Button>
          <Button type="button" onClick={onSubmit} disabled={submitForApproval && (!approverId || !isApprovalsEnabled)}>
            {saving ? t('common.saving') : t(submitForApproval ? 'expenses.create_and_submit_for_approval' : 'expenses.create_expense')}
          </Button>
        </div>
      </fieldset>

      <ApprovalSubmissionDialog
        open={createdId !== null && submitForApproval && !saving}
        onOpenChange={open => {
          if (open || createdId === null) return;
          toast.info(t('expenses.saved_not_submitted'));
          continueInEdit(createdId);
        }}
        onConfirm={submitApproval}
        expenseAmount={form.amount ?? 0}
        currency={form.currency}
        category={form.category}
        selectedApproverName={options.approvers.find(a => String(a.id) === approverId)?.name}
      />
      {unsavedDialog}
    </div>
  );
}
