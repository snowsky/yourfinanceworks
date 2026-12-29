import { useRef, useState } from 'react';
import { Download, Eye, Loader2, Undo2, X } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { toast } from 'sonner';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { useConfirm } from '@/components/ui/confirm-dialog';
import { Dialog, DialogContent, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { expenseApi, type ExpenseAttachmentMeta } from '@/lib/api';
import { formatCurrencyAmount } from '@/lib/money';

const STATUS_VARIANT: Record<string, 'default' | 'destructive' | 'secondary'> = {
  done: 'default',
  failed: 'destructive',
  pending: 'secondary',
  queued: 'secondary',
  processing: 'secondary',
};

/** How far reading the receipt got. Shows nothing before it has started. */
export function AnalysisStatusBadge({ status }: { status?: string | null }) {
  const { t } = useTranslation();
  if (!status || status === 'not_started') return null;
  return <Badge variant={STATUS_VARIANT[status] ?? 'outline'}>{t(`expenses.status_${status}`)}</Badge>;
}

interface PreviewState { filename: string; url?: string; contentType: string }

interface ExpenseAttachmentsProps {
  expenseId: number;
  attachments: ExpenseAttachmentMeta[];
  /** Ids that will be deleted on save. */
  toDelete: number[];
  onToDeleteChange: (ids: number[]) => void;
  /** Ask first: values were already read from these files. */
  analyzed: boolean;
  currency: string;
}

export function ExpenseAttachments({ expenseId, attachments, toDelete, onToDeleteChange, analyzed, currency }: ExpenseAttachmentsProps) {
  const { t } = useTranslation();
  const { confirm, confirmDialog } = useConfirm();
  const [preview, setPreview] = useState<PreviewState | null>(null);
  const requestRef = useRef(0);

  const closePreview = () => {
    requestRef.current++;
    if (preview?.url) URL.revokeObjectURL(preview.url);
    setPreview(null);
  };

  const openPreview = async (att: ExpenseAttachmentMeta) => {
    const request = ++requestRef.current;
    setPreview({ filename: att.filename, contentType: att.content_type ?? '' });
    try {
      const { blob, contentType } = await expenseApi.downloadAttachmentBlob(expenseId, att.id);
      if (request !== requestRef.current) return;
      setPreview({ filename: att.filename, contentType: contentType || att.content_type || '', url: URL.createObjectURL(blob) });
    } catch (e) {
      if (request !== requestRef.current) return;
      toast.error((e instanceof Error && e.message) || t('expenses.failed_to_download_attachment'));
      setPreview(null);
    }
  };

  const toggleDelete = async (att: ExpenseAttachmentMeta) => {
    if (toDelete.includes(att.id)) return onToDeleteChange(toDelete.filter(id => id !== att.id));
    if (analyzed && !(await confirm({
      title: t('expenses.delete_analyzed_attachment_title'),
      description: t('expenses.confirm_delete_analyzed_attachment'),
      confirmText: t('common.continue'),
      destructive: true,
    }))) return;
    onToDeleteChange([...toDelete, att.id]);
  };

  return (
    <>
      <ul className="divide-y rounded-lg border">
        {attachments.map(att => {
          const deleting = toDelete.includes(att.id);
          return (
            <li key={att.id} className="space-y-2 p-3">
              <div className="flex items-center gap-1">
                <p className={`min-w-0 flex-1 truncate text-sm font-medium ${deleting ? 'text-muted-foreground line-through' : ''}`}>
                  {att.filename}
                </p>
                {deleting && <Badge variant="destructive">{t('expenses.will_delete_on_save')}</Badge>}
                <Button type="button" variant="ghost" size="icon" onClick={() => openPreview(att)} aria-label={t('fileUpload.previewNamed', { name: att.filename })}>
                  <Eye className="h-4 w-4" aria-hidden="true" />
                </Button>
                <Button
                  type="button"
                  variant="ghost"
                  size="icon"
                  onClick={() => toggleDelete(att)}
                  aria-label={t(deleting ? 'expenses.keep_named' : 'fileUpload.removeNamed', { name: att.filename })}
                >
                  {deleting ? <Undo2 className="h-4 w-4" aria-hidden="true" /> : <X className="h-4 w-4 text-destructive" aria-hidden="true" />}
                </Button>
              </div>
              <div className="flex flex-wrap items-center gap-3 text-xs text-muted-foreground">
                <AnalysisStatusBadge status={att.analysis_status} />
                {att.extracted_amount != null && (
                  <span>{t('expenses.labels.amount')}: {formatCurrencyAmount(att.extracted_amount, currency)}</span>
                )}
                {!!att.file_size && <span>{(att.file_size / 1024).toFixed(1)} KB</span>}
              </div>
              {att.analysis_status === 'failed' && att.analysis_error && (
                <p className="break-words text-xs text-destructive">{att.analysis_error}</p>
              )}
            </li>
          );
        })}
      </ul>

      <Dialog open={!!preview} onOpenChange={open => { if (!open) closePreview(); }}>
        <DialogContent className="max-w-4xl">
          <DialogHeader>
            <DialogTitle className="break-all pr-8">{preview?.filename}</DialogTitle>
          </DialogHeader>
          <div className="max-h-[70dvh] overflow-auto">
            {!preview?.url ? (
              <p role="status" className="flex min-h-60 flex-col items-center justify-center gap-3 text-sm text-muted-foreground">
                <Loader2 className="h-8 w-8 animate-spin" aria-hidden="true" />
                {t('expenses.loading_attachment')}
              </p>
            ) : preview.contentType.startsWith('image/') ? (
              <img src={preview.url} alt={preview.filename} className="h-auto max-w-full" />
            ) : preview.contentType.startsWith('application/pdf') ? (
              <iframe src={preview.url} className="h-[70dvh] w-full" title={t('expenses.pdf_preview')} />
            ) : (
              <p className="text-sm text-muted-foreground">{t('expenses.cannot_preview')}</p>
            )}
          </div>
          {preview?.url && (
            <div>
              <Button asChild variant="outline">
                <a href={preview.url} download={preview.filename}>
                  <Download className="mr-2 h-4 w-4" aria-hidden="true" />
                  {t('expenses.download')}
                </a>
              </Button>
            </div>
          )}
        </DialogContent>
      </Dialog>
      {confirmDialog}
    </>
  );
}
