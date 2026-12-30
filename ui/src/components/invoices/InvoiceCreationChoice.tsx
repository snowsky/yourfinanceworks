import { ReactNode, useState } from "react";
import { Link } from "react-router-dom";
import { Upload, FileText, Loader2, Lock, LucideIcon, Package, Paperclip } from "lucide-react";
import { Button, buttonVariants } from "@/components/ui/button";
import { ProfessionalCard } from "@/components/ui/professional-card";
import { toast } from "sonner";
import { useTranslation } from "react-i18next";
import { apiRequest } from "@/lib/api";
import { ATTACHMENT_ACCEPT, attachmentProblem } from "@/lib/invoiceAttachments";
import { cn } from "@/lib/utils";
import { FeatureGate } from "@/components/FeatureGate";
import { useFeatures } from "@/contexts/FeatureContext";

interface InvoiceCreationChoiceProps {
  onManualCreate: (attachment?: File) => void;
  onPdfImport: (pdfData: any, pdfFile: File) => void;
  onInventoryCreate?: () => void;
}

const POLL_INTERVAL_MS = 3000;
const MAX_POLLS = 60; // three minutes

interface FilePickerProps {
  id: string;
  accept: string;
  prompt: string;
  icon: LucideIcon;
  file: File | null;
  onFile: (file: File) => void;
  disabled?: boolean;
}

/** One file, picked with the mouse or keyboard, or dropped on it. */
function FilePicker({ id, accept, prompt, icon: Icon, file, onFile, disabled }: FilePickerProps) {
  const { t } = useTranslation();

  const take = (files: FileList | null) => {
    const picked = files?.[0];
    if (!picked || disabled) return;
    const problem = attachmentProblem(picked, accept);
    if (problem) toast.error(t(problem, { name: picked.name }));
    else onFile(picked);
  };

  return (
    <div
      className={cn(
        "rounded-lg border border-dashed border-border text-sm transition-colors focus-within:ring-2 focus-within:ring-ring focus-within:ring-offset-2 hover:border-primary/40",
        file && "border-solid border-primary/30 bg-primary/5",
        disabled && "opacity-50",
      )}
      onDragOver={(e) => e.preventDefault()}
      onDrop={(e) => {
        e.preventDefault();
        take(e.dataTransfer.files);
      }}
    >
      {/* sr-only, not hidden: a hidden input can't be reached with the keyboard. */}
      <input
        id={id}
        type="file"
        accept={accept}
        disabled={disabled}
        className="sr-only"
        onChange={(e) => {
          take(e.target.files);
          e.target.value = "";
        }}
      />
      <label htmlFor={id} className={cn("flex min-h-11 items-center justify-center gap-2 px-3 py-2", !disabled && "cursor-pointer")}>
        <Icon className="h-4 w-4 shrink-0" />
        <span className="min-w-0 break-words">{file?.name ?? prompt}</span>
      </label>
    </div>
  );
}

function Choice({ icon: Icon, title, description, children }: { icon: LucideIcon; title: string; description: string; children: ReactNode }) {
  return (
    <ProfessionalCard variant="elevated" className="flex h-full flex-col gap-6">
      <div className="flex-1 space-y-2">
        <h2 className="flex items-center gap-3 text-xl font-semibold text-foreground">
          <Icon className="h-6 w-6 shrink-0 text-primary" />
          {title}
        </h2>
        <p className="text-sm text-muted-foreground">{description}</p>
      </div>
      <div className="space-y-3">{children}</div>
    </ProfessionalCard>
  );
}

export function InvoiceCreationChoice({ onManualCreate, onPdfImport, onInventoryCreate }: InvoiceCreationChoiceProps) {
  const { t } = useTranslation();
  const { refetch: refetchFeatures } = useFeatures();
  const [pdf, setPdf] = useState<File | null>(null);
  const [attachment, setAttachment] = useState<File | null>(null);
  const [processing, setProcessing] = useState(false);

  const waitForResult = async (taskId: string) => {
    for (let attempt = 0; attempt < MAX_POLLS; attempt++) {
      await new Promise((resolve) => setTimeout(resolve, POLL_INTERVAL_MS));
      let result: any;
      try {
        result = await apiRequest<any>(`/invoices/process-status/${taskId}`);
      } catch (error) {
        console.error('Error polling status:', error); // a single failed poll is not the end of it
        continue;
      }
      if (result.status === 'completed') return result.data;
      if (result.status === 'failed') throw new Error(result.error || t('invoices.pdf_processing_failed'));
    }
    throw new Error(t('invoices.pdf_processing_timeout'));
  };

  const processPdfImport = async () => {
    if (!pdf) return;
    setProcessing(true);

    const fileName = pdf.name;
    const addNotification = (window as any).addAINotification;
    addNotification?.('processing', t('invoices.processing_invoice_pdf'), t('invoices.analyzing_with_ai', { fileName }));

    try {
      const formData = new FormData();
      formData.append('pdf_file', pdf);
      const upload = await apiRequest<any>('/invoices/process-pdf', { method: 'POST', body: formData });
      if (!upload.success || !upload.task_id) throw new Error(upload.message || t('invoices.pdf_processing_failed'));

      const result = await waitForResult(upload.task_id);
      addNotification?.('success', t('invoices.invoice_pdf_processed'), t('invoices.successfully_extracted_data', { fileName }));
      toast.success(t('invoices.pdf_processed_successfully'));
      // The whole result: the matched or suggested client sits beside invoice_data.
      onPdfImport(result, pdf);
    } catch (error) {
      console.error('PDF processing error:', error);
      // The license ran out after the page loaded: say so, and let the card lock itself.
      if ((error as { status?: number })?.status === 402) {
        const message = t('invoices.import_license_required');
        addNotification?.('error', t('invoices.pdf_processing_failed'), message);
        toast.error(message);
        void refetchFeatures();
        return;
      }
      addNotification?.('error', t('invoices.pdf_processing_failed'), t('invoices.failed_to_process_file', {
        fileName, error: error instanceof Error ? error.message : t('common.unknown_error'),
      }));
      toast.error(t('invoices.failed_to_process_pdf_proceeding_manual'));
      onManualCreate(pdf);
    } finally {
      setProcessing(false);
    }
  };

  return (
    <div className="mx-auto w-full max-w-5xl">
      {/* Flex, not a fixed 3-column grid: one option is licence-gated and another is optional, and whatever shows should sit centred */}
      <div className="flex flex-wrap items-stretch justify-center gap-6 [&>*]:!h-auto [&>*]:w-full [&>*]:max-w-xs">
        <FeatureGate
          feature="ai_invoice"
          expiredFallback={
            <Choice icon={Lock} title={t('invoices.import_from_pdf')} description={t('invoices.import_license_expired')}>
              <Link to="/settings?tab=license" className={cn(buttonVariants({ variant: "outline" }), "min-h-11 w-full")}>
                {t('settings.license.renew')}
              </Link>
            </Choice>
          }
        >
          <Choice icon={Upload} title={t('invoices.import_from_pdf')} description={t('invoices.upload_pdf_to_extract_invoice_details')}>
            <FilePicker
              id="pdf-upload"
              accept=".pdf"
              prompt={t('invoices.choose_or_drop_pdf')}
              icon={FileText}
              file={pdf}
              onFile={setPdf}
              disabled={processing}
            />
            <Button type="button" onClick={processPdfImport} disabled={!pdf || processing} className="min-h-11 w-full">
              {processing && <Loader2 className="h-4 w-4 animate-spin" />}
              {processing ? t('invoices.processing_pdf') : t('invoices.import_from_pdf')}
            </Button>
          </Choice>
        </FeatureGate>

        <Choice icon={FileText} title={t('invoices.create_manually')} description={t('invoices.create_manually_description')}>
          <FilePicker
            id="manual-attachment"
            accept={ATTACHMENT_ACCEPT}
            prompt={t('invoices.optional_attachment')}
            icon={Paperclip}
            file={attachment}
            onFile={setAttachment}
          />
          <Button type="button" onClick={() => onManualCreate(attachment ?? undefined)} className="min-h-11 w-full">
            {t('invoices.create_manually')}
          </Button>
        </Choice>

        {onInventoryCreate && (
          <Choice icon={Package} title={t('invoices.create_with_inventory')} description={t('invoices.inventory_catalog_description')}>
            <Button type="button" onClick={onInventoryCreate} className="min-h-11 w-full">
              {t('invoices.create_with_inventory')}
            </Button>
          </Choice>
        )}
      </div>
    </div>
  );
}
