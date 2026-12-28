import { useState, useEffect } from "react";
import { PageHeader } from '@/components/ui/professional-layout';
import { InvoiceFormWithApproval } from "@/components/invoices/InvoiceFormWithApproval";
import { InvoiceCreationChoice } from "@/components/invoices/InvoiceCreationChoice";
import { useTranslation } from "react-i18next";
import { useSearchParams, useNavigate } from "react-router-dom";
import { toast } from "sonner";
import { parseDateOnly } from "@/lib/utils";

// The extracted date may be missing or unreadable.
const importedDate = (value?: string | null) => {
  const date = value ? parseDateOnly(value) : undefined;
  return date && !Number.isNaN(date.getTime()) ? date : undefined;
};

const NewInvoice = () => {
  const { t } = useTranslation();
  const [searchParams] = useSearchParams();
  const navigate = useNavigate();
  const [showForm, setShowForm] = useState(false);
  const [initialData, setInitialData] = useState<any>(null);
  const [attachment, setAttachment] = useState<File | null>(null);
  const [prefillNewClient, setPrefillNewClient] = useState<{ name?: string; email?: string; address?: string; phone?: string } | null>(null);
  const [openNewClientOnInit, setOpenNewClientOnInit] = useState(false);

  // Handle bank statement pre-population
  useEffect(() => {
    const fromBankStatement = searchParams.get('from_bank_statement');
    if (fromBankStatement === 'true') {
      const date = searchParams.get('date');
      const dueDate = searchParams.get('due_date');
      const amount = searchParams.get('amount');
      const paidAmount = searchParams.get('paid_amount');
      const status = searchParams.get('status');
      const description = searchParams.get('description');
      const notes = searchParams.get('notes');

      setInitialData({
        date: date ? parseDateOnly(date) : new Date(),
        dueDate: dueDate ? parseDateOnly(dueDate) : new Date(),
        status: status || 'paid',
        paidAmount: paidAmount ? parseFloat(paidAmount) : 0,
        notes: notes || '',
        items: [{
          description: description || '',
          quantity: 1,
          price: amount ? parseFloat(amount) : 0,
        }],
        client: '' // Initialize client field
      });
      setShowForm(true);
      toast.success(t('invoices.invoice_prepopulated_from_bank_statement'));
    }
  }, [searchParams]);

  const handleManualCreate = (attachmentFile?: File) => {
    setAttachment(attachmentFile || null);
    setShowForm(true);
  };

  const handleInventoryCreate = () => {
    navigate('/inventory/new-inventory');
  };

  const handlePdfImport = async (pdfData: any, pdfFile: File) => {
    try {
      let clientId = null;

      // Check if client exists or create new one
      if (pdfData.client_exists && pdfData.existing_client) {
        // Use existing client
        clientId = pdfData.existing_client.id;
        toast.success(t('invoices.using_existing_client', { clientName: pdfData.existing_client.name }));
      } else if (!pdfData.client_exists && pdfData.suggested_client) {
        // Prefill and open create client modal in the form
        const suggested = pdfData.suggested_client || {};
        setPrefillNewClient({
          name: suggested.name || '',
          email: suggested.email || '',
          address: suggested.address || '',
          phone: ''
        });
        setOpenNewClientOnInit(true);
        toast.success(t('invoices.suggested_client_detected'));
      }

      // Prepare initial data from PDF extraction
      const invoiceData = pdfData.invoice_data || pdfData;
      const formattedItems = invoiceData?.items?.map((item: any) => ({
        description: item.description || '',
        quantity: item.quantity || 1,
        price: item.price || 0,
      })) || [{ description: '', quantity: 1, price: 0 }];

      setInitialData({
        client: clientId?.toString() || '',
        items: formattedItems,
        notes: t('invoices.imported_from_pdf', { fileName: pdfFile.name }),
        date: importedDate(invoiceData?.date) ?? new Date(),
        dueDate: importedDate(invoiceData?.due_date),
        currency: /^[A-Z]{3}$/.test(invoiceData?.currency ?? '') ? invoiceData.currency : undefined,
      });

      setAttachment(pdfFile);
      setShowForm(true);

    } catch (error) {
      console.error('Error processing PDF import:', error);
      toast.error(t('invoices.failed_to_process_pdf_import'));
    }
  };

  if (showForm) {
    const fromBankStatement = searchParams.get('from_bank_statement') === 'true';
    return (
      <>
        <div className="h-full space-y-6 fade-in">
          <PageHeader
            title={t("invoices.new_invoice")}
            description={fromBankStatement ? t('invoices.create_invoice_from_bank_statement') : t('invoices.enter_invoice_details_manually')}
          />

          <div className="slide-in">
            <InvoiceFormWithApproval
              initialData={initialData}
              attachment={attachment}
              prefillNewClient={prefillNewClient}
              openNewClientOnInit={openNewClientOnInit}
            />
          </div>
        </div>
      </>
    );
  }

  return (
    <>
      <div className="h-full space-y-6 fade-in">
        <PageHeader title={t("invoices.new_invoice")} description={t('invoices.choose_creation_method')} />

        <div className="slide-in">
          <InvoiceCreationChoice
            onManualCreate={handleManualCreate}
            onPdfImport={handlePdfImport}
            onInventoryCreate={handleInventoryCreate}
          />
        </div>
      </div>
    </>
  );
};

export default NewInvoice;
