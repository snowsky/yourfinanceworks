import { useCallback, useEffect } from 'react';
import { useTranslation } from 'react-i18next';
import { useConfirm } from '@/components/ui/confirm-dialog';

/**
 * Asks before a dialog with unsaved edits is closed (Escape, the close button, Cancel,
 * a click outside) and before the tab is closed. Render `unsavedDialog` once.
 */
export function useDialogGuard(dirty: boolean, description: string, close: () => void) {
  const { t } = useTranslation();
  const { confirm, confirmDialog } = useConfirm();

  const requestClose = useCallback(async () => {
    if (dirty && !(await confirm({
      title: t('invoices.unsaved_title'),
      description,
      confirmText: t('invoices.unsaved_leave'),
      cancelText: t('invoices.unsaved_stay'),
      destructive: true,
    }))) return;
    close();
  }, [dirty, description, confirm, close, t]);

  useEffect(() => {
    if (!dirty) return;
    const onBeforeUnload = (e: BeforeUnloadEvent) => e.preventDefault();
    window.addEventListener('beforeunload', onBeforeUnload);
    return () => window.removeEventListener('beforeunload', onBeforeUnload);
  }, [dirty]);

  return { requestClose, unsavedDialog: confirmDialog };
}
