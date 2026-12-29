import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { formatCurrencyAmount } from '@/lib/money';
import { EXPENSE_CATEGORY_OPTIONS } from '@/constants/expenses';
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogFooter } from '@/components/ui/dialog';
import { Button } from '@/components/ui/button';
import { Textarea } from '@/components/ui/textarea';
import { Label } from '@/components/ui/label';
import { AlertCircle, CheckCircle2 } from 'lucide-react';
import { Alert, AlertDescription } from '@/components/ui/alert';

interface ApprovalSubmissionDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** Puts keyboard focus back; without it, focus returns to what opened the dialog. */
  onClosed?: () => void;
  onConfirm: (notes?: string) => Promise<void>;
  expenseAmount: number;
  currency: string;
  category: string;
  selectedApproverName?: string;
  loading?: boolean;
}

export function ApprovalSubmissionDialog({
  open,
  onOpenChange,
  onClosed,
  onConfirm,
  expenseAmount,
  currency,
  category,
  selectedApproverName,
  loading: parentLoading = false
}: ApprovalSubmissionDialogProps) {
  const { t } = useTranslation();
  const [notes, setNotes] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const loading = parentLoading || submitting;

  const handleConfirm = async () => {
    setSubmitting(true);
    try {
      await onConfirm(notes.trim() || undefined);
      setNotes(''); // Clear notes after successful submission
    } catch (error) {
      // Error handling is done in the parent component
    } finally {
      setSubmitting(false);
    }
  };

  const handleCancel = () => {
    setNotes('');
    onOpenChange(false);
  };

  return (
    <Dialog open={open} onOpenChange={next => { if (!loading) onOpenChange(next); }}>
      <DialogContent
        className="sm:max-w-md"
        onCloseAutoFocus={onClosed && (e => { e.preventDefault(); onClosed(); })}
      >
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <CheckCircle2 className="h-5 w-5 text-success" />
            {t('expenses.approval_dialog.title')}
          </DialogTitle>
        </DialogHeader>
        
        <div className="space-y-4">
          <Alert>
            <AlertCircle className="h-4 w-4" />
            <AlertDescription>
              {t('expenses.approval_dialog.description')}
            </AlertDescription>
          </Alert>

          <div className="space-y-2">
            <div className="text-sm">
              <span className="font-medium">{t('expenses.labels.amount')}:</span> {formatCurrencyAmount(expenseAmount, currency)}
            </div>
            <div className="text-sm">
              <span className="font-medium">{t('expenses.labels.category')}:</span> {EXPENSE_CATEGORY_OPTIONS.includes(category) ? t(`expenses.categories.${category}`) : category}
            </div>
            {selectedApproverName && (
              <div className="text-sm">
                <span className="font-medium">{t('expenses.approval_dialog.approver')}:</span> {selectedApproverName}
              </div>
            )}
          </div>

          <div className="space-y-2">
            <Label htmlFor="approval-notes">{t('expenses.approval_dialog.notes')}</Label>
            <Textarea
              id="approval-notes"
              placeholder={t('expenses.approval_dialog.notes_placeholder')}
              value={notes}
              onChange={(e) => setNotes(e.target.value)}
              rows={3}
              disabled={loading}
            />
          </div>
        </div>

        <DialogFooter>
          <Button variant="outline" onClick={handleCancel} disabled={loading}>
            {t('common.cancel')}
          </Button>
          <Button onClick={handleConfirm} disabled={loading}>
            {loading ? t('expenses.approval_dialog.submitting') : t('expenses.approval_dialog.title')}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
