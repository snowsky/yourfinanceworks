import { useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useNavigate, useParams } from 'react-router-dom';
import { AlertCircle, ArrowLeft, CheckCircle, Loader2, Upload } from 'lucide-react';
import { toast } from 'sonner';
import { ApprovalSubmissionDialog } from '@/components/expenses/ApprovalSubmissionDialog';
import { AnalysisStatusBadge, ExpenseAttachments } from '@/components/expenses/ExpenseAttachments';
import {
  ExpenseApprovalSection, ExpenseDetailsFields, ExpenseInventorySection, ExpenseNotice, ExpenseSection,
} from '@/components/expenses/ExpenseFormSections';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import { useConfirm } from '@/components/ui/confirm-dialog';
import { FileUpload, type FileData } from '@/components/ui/file-upload';
import { useFeatures } from '@/contexts/FeatureContext';
import { useExpenseFormOptions } from '@/hooks/useExpenseFormOptions';
import { useKeepFocus } from '@/hooks/useKeepFocus';
import { useUnsavedChanges } from '@/hooks/useUnsavedChanges';
import { approvalApi, expenseApi, type Expense, type ExpenseAttachmentMeta } from '@/lib/api';
import {
  expenseChanges, expenseFormErrors, focusExpenseError, MAX_EXPENSE_FILES, MAX_EXPENSE_LABELS, patchExpenseForm,
  toExpenseForm, type ExpenseForm, type ExpenseFormErrors,
} from '@/lib/expenseForm';
import { canEditExpense } from '@/utils/auth';

export default function ExpensesEdit() {
  const { id } = useParams();
  const { t } = useTranslation();
  const navigate = useNavigate();
  const [loaded, setLoaded] = useState<{ expense: Expense; attachments: ExpenseAttachmentMeta[] } | null>(null);
  const [failure, setFailure] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    let active = true;
    setLoaded(null);
    setFailure(null);
    Promise.all([expenseApi.getExpense(Number(id)), expenseApi.listAttachments(Number(id))])
      .then(([expense, attachments]) => {
        if (!active) return;
        if (!canEditExpense(expense)) {
          toast.error(t('expenses.locked_by_approval'));
          navigate(`/expenses/view/${id}`, { replace: true });
          return;
        }
        setLoaded({ expense, attachments });
      })
      .catch(e => {
        if (active) setFailure((e instanceof Error && e.message) || t('expenses.failed_to_load'));
      });
    return () => { active = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- reload only for another expense or a retry
  }, [id, attempt]);

  if (failure) {
    return (
      <div role="alert" className="mx-auto max-w-md space-y-4 py-16 text-center">
        <AlertCircle className="mx-auto h-8 w-8 text-destructive" aria-hidden="true" />
        <h1 className="text-xl font-semibold">{t('expenses.failed_to_load')}</h1>
        <p className="break-words text-muted-foreground">{failure}</p>
        <div className="flex flex-wrap justify-center gap-3">
          <Button variant="outline" onClick={() => navigate('/expenses')}>{t('expenses.back_to_expenses')}</Button>
          <Button onClick={() => setAttempt(n => n + 1)}>{t('common.retry')}</Button>
        </div>
      </div>
    );
  }

  if (!loaded) {
    return (
      <div role="status" className="flex items-center justify-center gap-2 py-16">
        <Loader2 className="h-6 w-6 animate-spin" aria-hidden="true" />
        {t('common.loading')}
      </div>
    );
  }

  // Keyed so nothing typed for one version of the expense carries over to another.
  return <ExpenseEditor key={`${id}-${attempt}`} {...loaded} onReload={() => setAttempt(n => n + 1)} />;
}

function ExpenseEditor({ expense, attachments: initialAttachments, onReload }: {
  expense: Expense; attachments: ExpenseAttachmentMeta[]; onReload: () => void;
}) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const { confirm, confirmDialog } = useConfirm();
  const { isFeatureEnabled } = useFeatures();
  const hasAIExpenseFeature = isFeatureEnabled('ai_expense');
  const isApprovalsEnabled = isFeatureEnabled('approvals');
  const options = useExpenseFormOptions();

  const [record, setRecord] = useState(expense);
  const [saved, setSaved] = useState<ExpenseForm>(() => toExpenseForm(expense));
  const [form, setForm] = useState(saved);
  const [newLabel, setNewLabel] = useState('');
  const [attachments, setAttachments] = useState(initialAttachments);
  const [toDelete, setToDelete] = useState<number[]>([]);
  const [files, setFiles] = useState<FileData[]>([]);
  const [errors, setErrors] = useState<ExpenseFormErrors>({});
  const [saving, setSaving] = useState(false);
  const savingRef = useRef(false);
  const [submitForApproval, setSubmitForApproval] = useState(false);
  const [approverId, setApproverId] = useState('');
  const [showApprovalDialog, setShowApprovalDialog] = useState(false);

  const { remember: rememberFocus, restore: restoreFocus } = useKeepFocus(saving);

  const dirty = Object.keys(expenseChanges(form, saved)).length > 0
    || files.length > 0 || toDelete.length > 0 || !!newLabel.trim();
  const { leave, unsavedDialog } = useUnsavedChanges(dirty, t('expenses.unsaved_description'));

  const keptCount = attachments.length - toDelete.length;
  const freeSlots = Math.max(0, MAX_EXPENSE_FILES - keptCount);
  const canSubmitForApproval = !['pending_approval', 'approved', 'resubmitted'].includes(saved.status);
  const saveDisabled = submitForApproval && (!approverId || !isApprovalsEnabled);
  const saveLabel = saving ? t('common.saving')
    : t(submitForApproval ? 'expenses.save_and_submit_for_approval' : 'expenses.buttons.save_changes');

  const update = (patch: Partial<ExpenseForm>) => {
    setForm(current => patchExpenseForm(current, patch));
    setErrors({});
  };

  const addFiles = (added: FileData[]) => {
    if (files.length + added.length > freeSlots) toast.error(t('expenses.too_many_files', { max: MAX_EXPENSE_FILES }));
    setFiles(current => [...current, ...added].slice(0, freeSlots));
    setErrors({});
  };

  /** Delete and upload files; returns the names that failed, which stay selected for another try. */
  const saveFiles = async () => {
    const failed: string[] = [];
    const stillToDelete: number[] = [];
    const stillToUpload: FileData[] = [];
    // Deletions first: they make room for the uploads.
    for (const attachmentId of toDelete) {
      try {
        await expenseApi.deleteAttachment(record.id, attachmentId);
      } catch (e) {
        console.error(e);
        stillToDelete.push(attachmentId);
        failed.push(attachments.find(a => a.id === attachmentId)?.filename ?? `#${attachmentId}`);
      }
    }
    for (const file of files) {
      try {
        await expenseApi.uploadReceipt(record.id, file.file);
      } catch (e) {
        console.error(e);
        stillToUpload.push(file);
        failed.push(file.name);
      }
    }
    setToDelete(stillToDelete);
    setFiles(stillToUpload);
    return failed;
  };

  const onSave = async () => {
    if (savingRef.current) return;

    // Saving stops receipts from being read, so the amount can't be left to one.
    const problems = expenseFormErrors(form);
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
      const next = { ...form, labels };
      // Sent even when no field changed: it marks the expense as edited by hand,
      // so reading a newly attached receipt won't replace these values.
      const updated = await expenseApi.updateExpense(record.id, expenseChanges(next, saved, record.tax_rate));
      const fresh = toExpenseForm({ ...record, ...next, ...updated });
      setRecord(current => ({ ...current, ...updated }));
      setSaved(fresh);
      setForm(fresh);
      setNewLabel('');

      if (toDelete.length > 0 || files.length > 0) {
        const failed = await saveFiles();
        await expenseApi.listAttachments(record.id).then(setAttachments).catch(console.error);
        if (failed.length > 0) {
          toast.error(t('expenses.saved_files_failed', { files: failed.join(', ') }), { duration: 12000 });
          return;
        }
      }

      if (submitForApproval) {
        setShowApprovalDialog(true);
      } else {
        toast.success(t('expenses.expense_updated'));
        navigate('/expenses');
      }
    } catch (e) {
      toast.error((e instanceof Error && e.message) || t('expenses.failed_to_update'));
    } finally {
      savingRef.current = false;
      setSaving(false);
    }
  };

  const submitApproval = async (notes?: string) => {
    try {
      await approvalApi.submitForApproval(record.id, Number(approverId), notes);
    } catch (e) {
      toast.error((e instanceof Error && e.message) || t('expenses.failed_to_submit_expense_for_approval'));
      throw e; // keeps the dialog open
    }
    toast.success(t('expenses.expense_submitted_for_approval_successfully'));
    navigate('/expenses');
  };

  const reprocess = async () => {
    if (dirty && !(await confirm({
      title: t('invoices.unsaved_title'),
      description: t('expenses.reprocess_discards'),
      confirmText: t('expenses.process_again'),
      cancelText: t('invoices.unsaved_stay'),
      destructive: true,
    }))) return;
    try {
      await expenseApi.reprocessExpense(record.id);
      toast.success(t('expenses.reprocessing_started'));
      onReload();
    } catch (e) {
      toast.error((e instanceof Error && e.message) || t('expenses.failed_to_reprocess'));
    }
  };

  const showAnalysis = !!record.analysis_status && record.analysis_status !== 'not_started';
  const analysisError = (record as Expense & { analysis_error?: string | null }).analysis_error;

  return (
    <div className="h-full space-y-8 fade-in">
      <div className="flex flex-col gap-4 rounded-2xl border border-primary/20 bg-gradient-to-r from-primary/10 via-primary/5 to-transparent p-4 sm:p-8 lg:flex-row lg:items-center lg:justify-between">
        <div className="flex min-w-0 items-start gap-3">
          <Button variant="outline" size="icon" className="shrink-0 rounded-full" onClick={() => leave('/expenses')} aria-label={t('expenses.back_to_expenses')}>
            <ArrowLeft className="h-4 w-4" aria-hidden="true" />
          </Button>
          <div className="min-w-0">
            <h1 className="break-words text-3xl font-bold tracking-tight sm:text-4xl">{t('expenses.edit_title')}</h1>
            <p className="mt-2 text-lg text-muted-foreground">{t('expenses.edit_description')}</p>
          </div>
        </div>
        <Button onClick={onSave} disabled={saving || saveDisabled} className="h-auto min-h-10 self-start whitespace-normal lg:self-auto">
          <CheckCircle className="mr-2 h-4 w-4" aria-hidden="true" />
          {saveLabel}
        </Button>
      </div>

      {/* Nothing may change while a save is running. */}
      <fieldset disabled={saving} className="min-w-0 space-y-8">
        <ExpenseSection title={t('expenses.details')}>
          <ExpenseDetailsFields
            form={form}
            onChange={update}
            errors={errors}
            options={options}
            saved={saved}
            savedTax={record.tax_amount}
            clientName={record.client_name}
            timeFromReceipt={record.analysis_status === 'done' && form.receipt_time_extracted && form.receipt_timestamp === saved.receipt_timestamp}
            newLabel={newLabel}
            onNewLabelChange={setNewLabel}
          />
        </ExpenseSection>

        <ExpenseInventorySection form={form} onChange={update} errors={errors} />

        <ExpenseSection
          title={t('expenses.receipt_attachments')}
          icon={<Upload className="h-5 w-5" aria-hidden="true" />}
          action={hasAIExpenseFeature && attachments.length > 0 && (
            <Button type="button" variant="outline" onClick={reprocess}>{t('expenses.process_again')}</Button>
          )}
        >
          {!hasAIExpenseFeature && (
            <ExpenseNotice title={t('expenses.ai_license_reminder.title')}>{t('expenses.ai_license_reminder.message')}</ExpenseNotice>
          )}
          {showAnalysis && (
            <p className="flex flex-wrap items-center gap-2 text-sm font-medium">
              {t('expenses.analysis_status')}: <AnalysisStatusBadge status={record.analysis_status} />
            </p>
          )}
          {record.analysis_status === 'failed' && analysisError && (
            <Alert className="border-destructive/30 bg-destructive/10">
              <AlertCircle className="h-4 w-4 text-destructive" />
              <AlertDescription className="text-destructive">
                <details>
                  <summary className="cursor-pointer font-medium">{t('expenses.analysis_failed_click_details')}</summary>
                  <p className="mt-2 break-words text-xs">{analysisError}</p>
                </details>
              </AlertDescription>
            </Alert>
          )}
          {attachments.length > 0 && (
            <div className="space-y-2">
              <h3 className="text-lg font-medium">{t('expenses.existing_attachments')}</h3>
              <ExpenseAttachments
                expenseId={record.id}
                attachments={attachments}
                toDelete={toDelete}
                onToDeleteChange={setToDelete}
                analyzed={record.analysis_status === 'done'}
                currency={form.currency}
              />
            </div>
          )}
          <FileUpload
            title={t('expenses.max_attachments')}
            maxFiles={freeSlots}
            allowedTypes={['application/pdf', 'image/jpeg', 'image/png']}
            selectedFiles={files}
            onFilesSelected={addFiles}
            onRemoveFile={index => setFiles(current => current.filter((_, i) => i !== index))}
            uploading={saving}
          />
        </ExpenseSection>

        {canSubmitForApproval && (
          <ExpenseApprovalSection
            label={t('expenses.submit_this_expense_for_approval_after_saving_changes')}
            enabled={isApprovalsEnabled}
            options={options}
            checked={submitForApproval}
            onCheckedChange={setSubmitForApproval}
            approverId={approverId}
            onApproverChange={setApproverId}
          />
        )}

        <div className="flex flex-wrap gap-3">
          <Button type="button" variant="outline" onClick={() => leave('/expenses')}>{t('common.cancel')}</Button>
          <Button type="button" onClick={onSave} disabled={saveDisabled}>{saveLabel}</Button>
        </div>
      </fieldset>

      <ApprovalSubmissionDialog
        open={showApprovalDialog}
        onOpenChange={open => {
          setShowApprovalDialog(open);
          if (!open) toast.info(t('expenses.saved_not_submitted'));
        }}
        onClosed={restoreFocus}
        onConfirm={submitApproval}
        expenseAmount={form.amount ?? 0}
        currency={form.currency}
        category={form.category}
        selectedApproverName={options.approvers.find(a => String(a.id) === approverId)?.name}
      />
      {confirmDialog}
      {unsavedDialog}
    </div>
  );
}
