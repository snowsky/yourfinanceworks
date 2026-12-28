import { useTranslation } from "react-i18next";
import { AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter, AlertDialogHeader, AlertDialogTitle, AlertDialogTrigger } from "@/components/ui/alert-dialog";
import { Dialog, DialogContent, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { ProfessionalCard } from "@/components/ui/professional-card";
import { ProfessionalButton } from "@/components/ui/professional-button";
import { Paperclip, Download, CloudUpload, AlertCircle, FileText, Eye, Trash } from "lucide-react";
import { InvoiceAttachmentMeta } from "@/lib/api";
import { ATTACHMENT_ACCEPT } from "@/lib/invoiceAttachments";
import { InvoiceSectionHeader } from "./InvoiceSectionHeader";

interface InvoiceAttachmentSectionProps {
  invoiceAttachments: File[];
  existingAttachments: InvoiceAttachmentMeta[];
  attachmentPreview: {
    open: boolean;
    url: string | null;
    contentType: string | null;
    filename: string | null;
  };
  attachmentPreviewLoading: {
    id: number | string | null;
    loading: boolean;
  };
  onAddFiles: (files: FileList | null) => void;
  onRemoveNewFile: (index: number) => void;
  onPreviewExisting: (id: number) => Promise<void>;
  onPreviewNew: (index: number) => Promise<void>;
  onDownload: (id: number) => Promise<void>;
  onDelete: (id: number) => Promise<void>;
  onClosePreview: () => void;
}

export function InvoiceAttachmentSection({
  invoiceAttachments,
  existingAttachments,
  attachmentPreview,
  attachmentPreviewLoading,
  onAddFiles,
  onRemoveNewFile,
  onPreviewExisting,
  onPreviewNew,
  onDownload,
  onDelete,
  onClosePreview,
}: InvoiceAttachmentSectionProps) {
  const { t } = useTranslation();

  return (
    <ProfessionalCard variant="elevated">
      <InvoiceSectionHeader
        icon={Paperclip}
        title={t('invoices.attachments')}
        description={t('invoices.attachment_section_description')}
      />

      <div className="space-y-8">
        <div
          className="group rounded-xl border-2 border-dashed border-border text-center transition-colors focus-within:ring-2 focus-within:ring-ring focus-within:ring-offset-2 hover:border-primary/40 hover:bg-muted/10"
          onDragOver={(e) => e.preventDefault()}
          onDrop={(e) => {
            e.preventDefault();
            onAddFiles(e.dataTransfer.files);
          }}
        >
          {/* sr-only, not hidden: a hidden input can't be reached with the keyboard. */}
          <input
            id="attachment"
            type="file"
            multiple
            accept={ATTACHMENT_ACCEPT}
            aria-describedby="attachment-formats"
            onChange={(e) => {
              onAddFiles(e.target.files);
              e.target.value = ""; // so the same file can be picked again after removing it
            }}
            className="sr-only"
          />
          <label htmlFor="attachment" className="flex cursor-pointer flex-col items-center gap-3 p-8">
            <CloudUpload className="h-8 w-8 text-primary" />
            <span className="font-medium text-foreground">{t('invoices.click_or_drag_to_upload')}</span>
          </label>
          <p id="attachment-formats" className="px-4 pb-6 text-sm text-muted-foreground">
            {t('invoices.supported_formats_limit')}
          </p>
        </div>

        {/* Selected Files (New) */}
        {invoiceAttachments.length > 0 && (
          <div className="space-y-3">
            <h3 className="text-sm font-medium text-muted-foreground">
              {t('invoices.new_attachments')}
            </h3>
            {invoiceAttachments.map((file, index) => (
              <div key={`new-${index}`} className="rounded-xl border border-primary/20 bg-primary/5 p-4">
                <div className="flex items-center gap-4">
                  <div className="p-3 bg-primary/10 rounded-xl">
                    <FileText className="h-6 w-6 text-primary" />
                  </div>
                  <div className="flex-1 min-w-0">
                    <p className="text-sm font-bold text-foreground truncate">{file.name}</p>
                    <div className="flex items-center gap-2 mt-1">
                      <span className="text-xs bg-primary/10 text-primary px-2 py-0.5 rounded-full font-medium">
                        {t('invoices.ready_to_upload')}
                      </span>
                      <span className="text-xs text-muted-foreground">
                        {(file.size / 1024 / 1024).toFixed(2)} MB
                      </span>
                    </div>
                  </div>
                  <div className="flex items-center gap-2">
                    <ProfessionalButton
                      type="button"
                      variant="ghost"
                      size="icon-lg"
                      aria-label={t('invoices.preview_file', { name: file.name })}
                      onClick={() => onPreviewNew(index)}
                      loading={attachmentPreviewLoading.id === `new-${index}` && attachmentPreviewLoading.loading}
                      className="text-muted-foreground hover:text-primary hover:bg-primary/10 rounded-xl"
                    >
                      <Eye className="h-4 w-4" />
                    </ProfessionalButton>
                    <ProfessionalButton
                      type="button"
                      variant="ghost"
                      size="icon-lg"
                      aria-label={t('invoices.remove_file', { name: file.name })}
                      onClick={() => onRemoveNewFile(index)}
                      className="text-muted-foreground hover:text-destructive hover:bg-destructive/10 rounded-xl"
                    >
                      <Trash className="h-4 w-4" />
                    </ProfessionalButton>
                  </div>
                </div>
              </div>
            ))}
          </div>
        )}

        {/* Existing Attachments */}
        {existingAttachments.length > 0 && (
          <div className="space-y-4">
            <h3 className="text-sm font-medium text-muted-foreground">
              {t('invoices.existing_attachments')}
            </h3>
            <div className="grid grid-cols-1 gap-4">
              {existingAttachments.map((att) => (
                <div key={att.id} className="rounded-xl border border-border/50 p-4">
                  <div className="flex flex-col items-center gap-4">
                    <div className="p-3 bg-primary/10 rounded-xl">
                      <FileText className="h-6 w-6 text-primary" />
                    </div>

                    <div className="w-full min-w-0 text-center">
                      <h4 className="font-semibold text-foreground truncate">
                        {att.filename}
                      </h4>
                      <div className="flex items-center justify-center gap-4 mt-1 text-sm text-muted-foreground">
                        <span className="flex items-center gap-1">
                          {t('invoices.attachment_uploaded')}
                        </span>
                        <span>
                          {(att.file_size / 1024 / 1024).toFixed(2)} MB
                        </span>
                      </div>
                    </div>

                    <div className="flex flex-wrap justify-center gap-2">
                      <ProfessionalButton
                        type="button"
                        variant="outline"
                        onClick={() => onPreviewExisting(att.id)}
                        loading={attachmentPreviewLoading.id === att.id && attachmentPreviewLoading.loading}
                        leftIcon={<Eye className="w-4 h-4" />}
                      >
                        {t('common.preview')}
                      </ProfessionalButton>

                      <ProfessionalButton
                        type="button"
                        variant="outline"
                        onClick={() => onDownload(att.id)}
                        leftIcon={<Download className="w-4 h-4" />}
                      >
                        {t('invoices.download')}
                      </ProfessionalButton>

                      <AlertDialog>
                        <AlertDialogTrigger asChild>
                          <ProfessionalButton
                            type="button"
                            variant="ghost"
                            className="text-destructive hover:bg-destructive/10"
                            leftIcon={<Trash className="h-4 w-4" />}
                          >
                            {t('common.delete')}
                          </ProfessionalButton>
                        </AlertDialogTrigger>
                        <AlertDialogContent className="rounded-xl">
                          <AlertDialogHeader>
                            <AlertDialogTitle className="text-2xl font-semibold">
                              {t('invoices.delete_attachment_confirm_title')}
                            </AlertDialogTitle>
                            <AlertDialogDescription className="text-base">
                              {t('invoices.delete_attachment_confirm_desc')}
                            </AlertDialogDescription>
                          </AlertDialogHeader>
                          <AlertDialogFooter className="mt-4 gap-3">
                            <AlertDialogCancel className="rounded-xl">{t('common.cancel')}</AlertDialogCancel>
                            <AlertDialogAction
                              onClick={() => onDelete(att.id)}
                              className="bg-destructive hover:bg-destructive/90 rounded-xl px-6"
                            >
                              {t('common.delete')}
                            </AlertDialogAction>
                          </AlertDialogFooter>
                        </AlertDialogContent>
                      </AlertDialog>
                    </div>
                  </div>
                </div>
              ))}
            </div>
          </div>
        )}
      </div>

      {/* Attachment Preview Modal */}
      <Dialog open={attachmentPreview.open} onOpenChange={(open) => {
        if (!open) onClosePreview();
      }}>
        <DialogContent className="max-w-4xl rounded-xl overflow-hidden border-0 shadow-2xl p-0">
          <DialogHeader className="p-6 bg-muted/30 border-b border-border/50">
            <DialogTitle className="flex items-center gap-3 text-xl font-semibold">
              <div className="p-2 bg-primary/10 rounded-lg">
                <FileText className="h-5 w-5 text-primary" />
              </div>
              {attachmentPreview.filename || t('invoices.preview')}
            </DialogTitle>
          </DialogHeader>

          <div className="bg-background/50 backdrop-blur-xl p-4 min-h-[50vh] flex items-center justify-center">
            {attachmentPreview.url && (attachmentPreview.contentType || '').startsWith('image/') && (
              <img
                loading="lazy"
                decoding="async"
                src={attachmentPreview.url}
                alt={attachmentPreview.filename || 'attachment'}
                className="max-w-full max-h-[70vh] rounded-xl shadow-lg border border-border/50 object-contain"
              />
            )}
            {attachmentPreview.url && attachmentPreview.contentType === 'application/pdf' && (
              <iframe
                src={attachmentPreview.url}
                className="w-full h-[70vh] rounded-xl border border-border/50 shadow-inner"
                title={t('invoices.preview')}
              />
            )}
            {attachmentPreview.url && attachmentPreview.contentType && !((attachmentPreview.contentType || '').startsWith('image/') || attachmentPreview.contentType === 'application/pdf') && (
              <div className="text-center p-8 bg-muted/20 rounded-2xl border border-dashed border-border/50">
                <AlertCircle className="h-12 w-12 text-muted-foreground/40 mx-auto mb-4" />
                <h3 className="text-lg font-bold text-foreground mb-1">{t('invoices.preview_not_available')}</h3>
                <p className="text-sm text-muted-foreground">
                  {t('invoices.preview_not_supported_desc')}
                </p>
              </div>
            )}
          </div>

          {attachmentPreview.url && (
            <div className="p-6 bg-muted/30 border-t border-border/50 flex justify-end">
              <ProfessionalButton
                variant="default"
                onClick={() => {
                  const a = document.createElement('a');
                  a.href = attachmentPreview.url!;
                  a.download = attachmentPreview.filename || 'attachment';
                  document.body.appendChild(a);
                  a.click();
                  document.body.removeChild(a);
                }}
                leftIcon={<Download className="h-4 w-4" />}
              >
                {t('invoices.download')}
              </ProfessionalButton>
            </div>
          )}
        </DialogContent>
      </Dialog>
    </ProfessionalCard>
  );
}
