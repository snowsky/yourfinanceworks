import { useState, useEffect, useCallback, useMemo } from "react";
import { z } from "zod";
import { useForm, type Resolver } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { addMonths, isValid } from "date-fns";
import { toast } from "sonner";
import { useTranslation } from "react-i18next";
import { Invoice, Client, Settings, DiscountRule } from "@/lib/api";
import { clientApi, settingsApi, discountRulesApi, tenantApi } from "@/lib/api";
import { parseDateOnly } from "@/lib/utils";
import { isAdmin } from "@/utils/auth";

const toNumber = (val: unknown) => {
  if (val === "" || val === null || val === undefined) return undefined;
  const num = Number(val);
  return Number.isNaN(num) ? undefined : num;
};

const buildFormSchema = (t: (key: string) => string) => {
  const required = (error: string) => z.string({ error }).min(1, error);
  const positive = (error: string) => z.preprocess(toNumber, z.number({ error }).min(0.01, error));
  const optionalNumber = (error: string) => z.preprocess(toNumber, z.number().min(0, error).optional());
  const date = z.date({ error: t("invoices.validation.date") }).min(new Date(1900, 0, 1), t("invoices.validation.date"));

  return z.object({
    client: required(t("invoices.validation.client")),
    invoiceNumber: z.string().optional(),
    currency: required(t("invoices.validation.currency")),
    date,
    dueDate: date,
    status: z.enum(["draft", "pending", "paid", "partially_paid", "overdue", "cancelled", "pending_approval", "approved", "rejected", "sent"] as const),
    paidAmount: z.number().min(0, t("invoices.validation.paid_amount")).optional(),
    items: z.array(z.object({
      description: required(t("invoices.validation.item_description")),
      quantity: positive(t("invoices.validation.item_quantity")),
      price: positive(t("invoices.validation.item_price")),
      id: z.number().optional(),
      inventory_item_id: z.number().optional().nullable(),
      unit_of_measure: z.string().optional().nullable(),
    })).min(1, t("invoices.validation.items")),
    notes: z.string().optional(),
    isRecurring: z.boolean().optional(),
    recurringFrequency: z.string().optional(),
    discountType: z.enum(["percentage", "fixed", "rule"] as const).default("percentage"),
    discountValue: z.number().min(0, t("invoices.validation.discount")).default(0),
    taxAmount: optionalNumber(t("invoices.validation.tax_amount")),
    taxRate: optionalNumber(t("invoices.validation.tax_rate")),
    customFields: z.array(z.object({
      key: required(t("invoices.validation.custom_field")),
      value: z.string().optional(),
    })).default([]),
    showDiscountInPdf: z.boolean().optional().default(false),
    payer: z.enum(["You", "Client"] as const).default("Client"),
    labels: z.array(z.string()).default([]),
  });
};

export type FormValues = z.infer<ReturnType<typeof buildFormSchema>>;

const defaultItem = {
  id: undefined,
  description: "",
  quantity: 1,
  price: 0,
  amount: 0,
  inventory_item_id: undefined,
  unit_of_measure: undefined
};

const defaultDueDate = () => addMonths(new Date(), 1);

const TAX_AMOUNT_KEYS = ["tax_amount", "output_tax", "vat_amount"];
const TAX_RATE_KEYS = ["tax_rate", "output_tax_rate", "vat_rate"];
const RESERVED_TAX_KEYS = new Set([...TAX_AMOUNT_KEYS, ...TAX_RATE_KEYS]);

function extractTaxValuesFromCustomFields(customFields?: Record<string, any>) {
  if (!customFields || typeof customFields !== "object") {
    return { taxAmount: undefined as number | undefined, taxRate: undefined as number | undefined };
  }

  const readNumeric = (keys: string[]) => {
    for (const key of keys) {
      const value = customFields[key];
      if (value === null || value === undefined || value === "") continue;
      const parsed = Number(value);
      if (!Number.isNaN(parsed)) return parsed;
    }
    return undefined;
  };

  return {
    taxAmount: readNumeric(TAX_AMOUNT_KEYS),
    taxRate: readNumeric(TAX_RATE_KEYS),
  };
}

function mapEditableCustomFields(customFields?: Record<string, any>) {
  if (!customFields || typeof customFields !== "object") {
    return [];
  }
  return Object.entries(customFields)
    .filter(([key]) => !RESERVED_TAX_KEYS.has(key))
    .map(([key, value]) => ({
      key,
      value: value === null || value === undefined ? "" : String(value),
    }));
}

interface UseInvoiceFormProps {
  invoice?: Invoice;
  isEdit?: boolean;
  initialData?: any;
  prefillNewClient?: { name?: string; email?: string; address?: string; phone?: string } | null;
}

export function useInvoiceForm({
  invoice,
  isEdit = false,
  initialData: prefill,
  prefillNewClient
}: UseInvoiceFormProps) {
  const { t } = useTranslation();

  // Core state
  const [clients, setClients] = useState<Client[]>([]);
  const [loading, setLoading] = useState(true);
  const [submitting, setSubmitting] = useState(false);
  const [settings, setSettings] = useState<Settings | null>(null);
  const [tenantInfo, setTenantInfo] = useState<{ default_currency: string } | null>(null);
  const [availableDiscountRules, setAvailableDiscountRules] = useState<DiscountRule[]>([]);
  const [appliedDiscountRule, setAppliedDiscountRule] = useState<{
    id: number;
    name: string;
    min_amount: number;
    discount_type: 'percentage' | 'fixed';
    discount_value: number;
  } | null>(null);

  // Form initialization
  const parseDate = (value?: string): Date => {
    const date = value ? parseDateOnly(value) : new Date();
    return isValid(date) ? date : new Date();
  };

  const safeItems = useMemo(() => {
    if (invoice && Array.isArray(invoice.items) && invoice.items.length > 0) {
      return invoice.items.map(item => ({
        id: item.id,
        description: item.description || '',
        quantity: Number(item.quantity) || 1,
        price: Number(item.price) || 0,
        amount: (Number(item.quantity) || 1) * (Number(item.price) || 0),
        inventory_item_id: item.inventory_item_id,
        unit_of_measure: item.unit_of_measure,
        inventory_item: item.inventory_item
      }));
    }
    return [{ ...defaultItem }];
  }, [invoice]);

  const invoiceTaxValues = useMemo(
    () => extractTaxValuesFromCustomFields(invoice?.custom_fields),
    [invoice?.custom_fields]
  );

  const formDefaultValues = {
    client: prefill?.client || (invoice ? invoice.client_id.toString() : ""),
    invoiceNumber: prefill?.invoiceNumber || (invoice ? invoice.number : ""),
    currency: prefill?.currency || invoice?.currency || tenantInfo?.default_currency || "USD",
    date: prefill?.date || (invoice ? parseDate(invoice.date || invoice.created_at) : new Date()),
    dueDate: prefill?.dueDate || (invoice ? parseDate(invoice.due_date) : defaultDueDate()),
    status: prefill?.status || (invoice ? (invoice.status as any) : "pending"),
    paidAmount: prefill?.paidAmount ?? (invoice?.paid_amount || 0),
    items: prefill?.items || safeItems,
    notes: prefill?.notes || invoice?.notes || "",
    isRecurring: prefill?.isRecurring ?? (invoice?.is_recurring || false),
    recurringFrequency: prefill?.recurringFrequency || invoice?.recurring_frequency || "monthly",
    discountType: prefill?.discountType || "percentage" as const,
    discountValue: prefill?.discountValue ?? (invoice?.discount_value || 0),
    taxAmount: prefill?.taxAmount ?? invoiceTaxValues.taxAmount,
    taxRate: prefill?.taxRate ?? invoiceTaxValues.taxRate,
    customFields: prefill?.customFields || mapEditableCustomFields(invoice?.custom_fields),
    showDiscountInPdf: prefill?.showDiscountInPdf ?? (invoice?.show_discount_in_pdf || false),
    payer: prefill?.payer || (invoice as any)?.payer || "Client",
    labels: prefill?.labels || invoice?.labels || [],
  };

  const formSchema = useMemo(() => buildFormSchema(t), [t]);

  const form = useForm<FormValues>({
    // Form state uses populated values; the schema also accepts omitted defaults.
    resolver: zodResolver(formSchema) as Resolver<FormValues>,
    defaultValues: formDefaultValues,
    mode: "onChange"
  });

  // A new invoice starts from the prefilled values, in the organization's currency
  useEffect(() => {
    if (!invoice && (prefill || tenantInfo)) {
      const initialData = prefill ?? {};
      const mergedValues = {
        client: initialData.client || "",
        invoiceNumber: initialData.invoiceNumber || "",
        currency: initialData.currency || tenantInfo?.default_currency || "USD",
        date: initialData.date || new Date(),
        dueDate: initialData.dueDate || defaultDueDate(),
        status: initialData.status || "pending",
        paidAmount: initialData.paidAmount ?? 0,
        items: initialData.items || [{ ...defaultItem }],
        notes: initialData.notes || "",
        isRecurring: initialData.isRecurring ?? false,
        recurringFrequency: initialData.recurringFrequency || "monthly",
        discountType: initialData.discountType || "percentage" as const,
        discountValue: initialData.discountValue ?? 0,
        taxAmount: initialData.taxAmount,
        taxRate: initialData.taxRate,
        customFields: initialData.customFields || [],
        showDiscountInPdf: initialData.showDiscountInPdf ?? false,
        payer: initialData.payer || "Client",
        labels: initialData.labels || [],
      };
      form.reset(mergedValues);
    }
  }, [prefill, invoice, form, tenantInfo]);

  // Data fetching
  useEffect(() => {
    const fetchData = async () => {
      setLoading(true);
      try {
        const isAdminUser = isAdmin();

        const [clientsData, discountRulesData, tenantData] = await Promise.all([
          clientApi.getClients(),
          discountRulesApi.getDiscountRules(),
          tenantApi.getTenantInfo()
        ]);

        setClients(clientsData.items || []);
        setAvailableDiscountRules(discountRulesData);
        setTenantInfo(tenantData);
        

        if (isAdminUser) {
          try {
            const settingsData = await settingsApi.getSettings();
            setSettings(settingsData);
          } catch (error) {
            setSettings({
              company_info: { name: 'InvoiceApp', email: '', phone: '', address: '', tax_id: '', logo: '' },
              invoice_settings: { prefix: 'INV-', next_number: '0001', terms: 'Net 30 days', notes: 'Thank you for your business!', send_copy: true, auto_reminders: true },
              enable_ai_assistant: false
            });
          }
        } else {
          setSettings({
            company_info: { name: 'InvoiceApp', email: '', phone: '', address: '', tax_id: '', logo: '' },
            invoice_settings: { prefix: 'INV-', next_number: '0001', terms: 'Net 30 days', notes: 'Thank you for your business!', send_copy: true, auto_reminders: true },
            enable_ai_assistant: false
          });
        }
      } catch (error) {
        console.error("Failed to fetch data:", error);
        toast.error(t("invoices.form_load_failed"));
      } finally {
        setLoading(false);
      }
    };

    fetchData();
  }, []);

  // Form reset for editing
  useEffect(() => {
    if (invoice && isEdit) {
      const discountValue = invoice.discount_value || 0;
      let discountType: "percentage" | "fixed" | "rule" = "percentage";
      let matchingRule = null;

      if (discountValue > 0 && availableDiscountRules.length > 0) {
        const invoiceSubtotal = invoice.subtotal || calculateSubtotal();
        matchingRule = availableDiscountRules.find(rule => {
          const typeMatches = rule.discount_type === invoice.discount_type;
          const valueMatches = rule.discount_value === discountValue;
          const isActive = rule.is_active;
          return isActive && typeMatches && valueMatches;
        });

        if (matchingRule) {
          discountType = "rule";
          setAppliedDiscountRule({
            id: matchingRule.id,
            name: matchingRule.name,
            min_amount: matchingRule.min_amount,
            discount_type: matchingRule.discount_type,
            discount_value: matchingRule.discount_value
          });
        } else {
          // Use the actual discount type from the invoice
          discountType = (invoice.discount_type === "percentage" || invoice.discount_type === "fixed")
            ? (invoice.discount_type as "percentage" | "fixed")
            : "percentage";
          setAppliedDiscountRule(null);
        }
      } else if (invoice.discount_type) {
        // Handle case where there's a discount type but no discount value or rules
        discountType = (invoice.discount_type === "percentage" || invoice.discount_type === "fixed")
          ? (invoice.discount_type as "percentage" | "fixed")
          : "percentage";
        setAppliedDiscountRule(null);
      }

      const formData = {
        client: invoice.client_id.toString(),
        invoiceNumber: invoice.number,
        currency: invoice.currency || "USD",
        date: parseDate(invoice.date || invoice.created_at),
        dueDate: parseDate(invoice.due_date),
        status: invoice.status as any,
        paidAmount: invoice.paid_amount || 0,
        items: safeItems,
        notes: invoice.notes || "",
        isRecurring: invoice.is_recurring || false,
        recurringFrequency: invoice.recurring_frequency || "monthly",
        discountType: discountType,
        discountValue: discountValue,
        taxAmount: invoiceTaxValues.taxAmount,
        taxRate: invoiceTaxValues.taxRate,
        customFields: mapEditableCustomFields(invoice.custom_fields),
        showDiscountInPdf: invoice.show_discount_in_pdf || false,
        payer: (invoice as any)?.payer || "Client",
        labels: invoice.labels || [],
      };

      form.reset(formData);
    }
  }, [invoice, isEdit, form, safeItems, availableDiscountRules, invoiceTaxValues]);

  // Calculations
  const calculateSubtotal = useCallback((itemsToUse?: any[]) => {
    const currentItems = itemsToUse || form.watch("items");
    const subtotal = currentItems.reduce((sum, item) => {
      const quantity = Number(item.quantity) || 0;
      const price = Number(item.price) || 0;
      return sum + quantity * price;
    }, 0);
    return subtotal;
  }, [form]);

  const calculateDiscount = useCallback((itemsToUse?: any[]) => {
    const subtotal = calculateSubtotal(itemsToUse);
    const discountType = form.watch("discountType");
    const discountValue = form.watch("discountValue") || 0;

    if (discountType === "rule" && appliedDiscountRule) {
      if (subtotal < appliedDiscountRule.min_amount) return 0;
      return appliedDiscountRule.discount_type === "percentage"
        ? (subtotal * appliedDiscountRule.discount_value) / 100
        : Math.min(appliedDiscountRule.discount_value, subtotal);
    }

    return discountType === "percentage"
      ? (subtotal * discountValue) / 100
      : Math.min(discountValue, subtotal);
  }, [form, calculateSubtotal, appliedDiscountRule]);

  const calculateTotal = useCallback((itemsToUse?: any[]) => {
    const subtotal = calculateSubtotal(itemsToUse);
    const discount = calculateDiscount(itemsToUse);
    return Math.max(0, subtotal - discount);
  }, [calculateSubtotal, calculateDiscount]);

  // Discount rule application
  const applyDiscountRule = useCallback((rule: DiscountRule) => {
    setAppliedDiscountRule({
      id: rule.id,
      name: rule.name,
      min_amount: rule.min_amount,
      discount_type: rule.discount_type,
      discount_value: rule.discount_value
    });
    form.setValue("discountType", "rule", { shouldDirty: true });
    form.setValue("discountValue", rule.discount_value, { shouldDirty: true });
    toast.success(t("invoices.discount_rule_applied", { name: rule.name }));
  }, [form, t]);

  return {
    // State
    clients,
    setClients,
    loading,
    submitting,
    settings,
    tenantInfo,
    availableDiscountRules,
    appliedDiscountRule,

    // Form
    form,
    isEdit,

    // Calculations
    calculateSubtotal,
    calculateDiscount,
    calculateTotal,

    // Actions
    applyDiscountRule,
    setSubmitting,
    setAppliedDiscountRule,

    // Initial data
    initialData: prefill,
    prefillNewClient,
    /** The invoice date as stored, to tell whether the user changed it. */
    savedDate: invoice ? parseDate(invoice.date || invoice.created_at) : undefined,
  };
}
