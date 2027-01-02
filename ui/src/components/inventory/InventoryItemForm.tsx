import { useState, type FormEvent, type ReactNode } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { ArrowLeft, Loader2, Save } from "lucide-react";
import { toast } from "sonner";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Switch } from "@/components/ui/switch";
import { CurrencySelector } from "@/components/ui/currency-selector";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { ProfessionalButton } from "@/components/ui/professional-button";
import { ProfessionalCard } from "@/components/ui/professional-card";
import { PageHeader } from "@/components/ui/professional-layout";
import { useUnsavedChanges } from "@/hooks/useUnsavedChanges";
import { apiRequest, getErrorMessage, inventoryApi, tenantApi, type InventoryItem } from "@/lib/api";
import {
  changedStock, EMPTY_ITEM, ITEM_FIELDS, ITEM_TYPES, itemServerErrors, toCreatePayload,
  toItemValues, toUpdatePayload, UNITS, validateItem, withItemType,
  type ItemErrors, type ItemValues,
} from "@/lib/inventoryItem";
import { cn } from "@/lib/utils";
import { AttachmentUpload } from "./AttachmentUpload";
import { AttachmentGallery, type Attachment } from "./AttachmentGallery";
import { InventoryItemActivity } from "./InventoryItemActivity";

const CONTROL = "h-11 sm:h-10";
const TAB = "data-[state=active]:bg-background data-[state=active]:shadow-sm";

interface FieldProps {
  id: string;
  label: string;
  required?: boolean;
  error?: string;
  hint?: string;
  children: (control: {
    id: string;
    "aria-invalid": true | undefined;
    "aria-describedby": string | undefined;
  }) => ReactNode;
}

function Field({ id, label, required, error, hint, children }: FieldProps) {
  const note = error || hint;
  return (
    <div className="min-w-0 space-y-2">
      <Label htmlFor={id}>
        {label}
        {required && <span aria-hidden="true"> *</span>}
      </Label>
      {children({ id, "aria-invalid": error ? true : undefined, "aria-describedby": note ? `${id}-note` : undefined })}
      {note && (
        <p id={`${id}-note`} className={cn("text-sm", error ? "text-destructive" : "text-muted-foreground")}>{note}</p>
      )}
    </div>
  );
}

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <ProfessionalCard className="space-y-4 p-4 sm:p-6">
      <h2 className="text-lg font-semibold tracking-tight">{title}</h2>
      {children}
    </ProfessionalCard>
  );
}

/** Loads the item first: an edit form is never shown without the item it edits. */
const InventoryItemForm = ({ isEdit = false }: { isEdit?: boolean }) => {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const { id } = useParams();
  const itemId = Number(id);
  const validId = Number.isInteger(itemId) && itemId > 0;

  const { data: item, isLoading, isFetching, error, refetch } = useQuery<InventoryItem, Error & { status?: number }>({
    queryKey: ["inventory-item", itemId],
    queryFn: () => inventoryApi.getItem(itemId),
    enabled: isEdit && validId,
    gcTime: 0, // always start from what is stored now
    retry: (failures, err) => err.status !== 404 && failures < 1,
  });

  if (!isEdit) return <ItemEditor key="new" />;
  if (item) return <ItemEditor key={item.id} item={item} />;

  if (isLoading) {
    return (
      <div role="status" className="flex h-64 items-center justify-center gap-2">
        <Loader2 className="h-6 w-6 animate-spin" aria-hidden="true" />
        <span>{t("common.loading")}</span>
      </div>
    );
  }

  const notFound = !validId || error?.status === 404;
  return (
    <PageHeader
      title={notFound ? t("inventory.item_not_found") : t("inventory.form.load_failed")}
      description={notFound ? t("inventory.form.not_found_hint") : t("inventory.form.load_failed_hint")}
      actions={
        <>
          <ProfessionalButton variant="outline" onClick={() => navigate("/inventory")} leftIcon={<ArrowLeft className="h-4 w-4" />}>
            {t("inventory.form.back")}
          </ProfessionalButton>
          {!notFound && (
            <ProfessionalButton onClick={() => refetch()} loading={isFetching}>{t("common.retry")}</ProfessionalButton>
          )}
        </>
      }
    />
  );
};

function ItemEditor({ item }: { item?: InventoryItem }) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const [saved, setSaved] = useState<ItemValues>(() => (item ? toItemValues(item) : EMPTY_ITEM));
  const [values, setValues] = useState(saved);
  const [errors, setErrors] = useState<ItemErrors>({});
  const [saving, setSaving] = useState(false);

  const { data: categories = [], isError: categoriesFailed } = useQuery({
    queryKey: ["inventory-categories"],
    queryFn: () => inventoryApi.getCategories(),
    staleTime: 1000 * 60 * 30,
  });
  const { data: tenant, isLoading: tenantLoading } = useQuery({
    queryKey: ["tenant-info"],
    queryFn: () => tenantApi.getTenantInfo(),
    enabled: !item,
  });
  const attachmentsQuery = useQuery({
    queryKey: ["inventory-attachments", item?.id],
    queryFn: () => apiRequest<Attachment[]>(`/inventory/${item!.id}/attachments`),
    enabled: Boolean(item),
  });
  const attachments = attachmentsQuery.data ?? [];

  const currency = values.currency || tenant?.default_currency || "USD";
  const dirty = (Object.keys(values) as (keyof ItemValues)[]).some((key) => values[key] !== saved[key]);
  const { leave, unsavedDialog } = useUnsavedChanges(dirty, t("inventory.form.unsaved"));

  const change = (changes: Partial<ItemValues>) => {
    setValues((current) => ({ ...current, ...changes }));
    setErrors((current) => {
      const rest = { ...current };
      for (const key of Object.keys(changes)) delete rest[key as keyof ItemValues];
      return rest;
    });
  };

  const fail = (found: ItemErrors) => {
    setErrors(found);
    const first = ITEM_FIELDS.find((field) => found[field]);
    // After the next render: a field may only appear then
    if (first) setTimeout(() => document.getElementById(first)?.focus());
  };

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    if (saving) return;
    const found = validateItem(values, t, item && saved);
    if (Object.keys(found).length) {
      fail(found);
      return;
    }

    setSaving(true);
    try {
      if (item) {
        const update = toUpdatePayload(values, saved);
        if (Object.keys(update).length) await inventoryApi.updateItem(item.id, update);
        toast.success(t("inventory.item_updated"));
      } else {
        await inventoryApi.createItem(toCreatePayload({ ...values, currency }));
        toast.success(t("inventory.item_created"));
      }
      navigate("/inventory");
    } catch (error) {
      const stock = changedStock(error);
      if (stock !== undefined) {
        // Saving again is then a decision made with the new number in view
        setSaved((current) => ({ ...current, current_stock: String(stock) }));
        const message = t("inventory.form.stock_changed", { stock });
        if (values.track_stock) fail({ current_stock: message });
        else toast.error(message);
      } else {
        const fields = itemServerErrors(error, t);
        if (Object.keys(fields).length) fail(fields);
        else toast.error(getErrorMessage(error, t));
      }
    } finally {
      setSaving(false);
    }
  };

  const text = (name: "name" | "sku", required = false) => (
    <Field id={name} label={t(`inventory.${name}`)} required={required} error={errors[name]}>
      {(control) => (
        <Input
          {...control}
          value={values[name]}
          onChange={(e) => change({ [name]: e.target.value })}
          placeholder={t(`inventory.${name}_placeholder`)}
          className={CONTROL}
          autoComplete="off"
          aria-required={required || undefined}
        />
      )}
    </Field>
  );

  const number = (
    name: "unit_price" | "cost_price" | "current_stock" | "minimum_stock",
    placeholder: string, required = false,
  ) => (
    <Field id={name} label={t(`inventory.${name}`)} required={required} error={errors[name]}>
      {(control) => (
        <Input
          {...control}
          type="number"
          inputMode="decimal"
          step="any"
          min="0"
          value={values[name]}
          onChange={(e) => change({ [name]: e.target.value })}
          placeholder={placeholder}
          className={cn(CONTROL, "tabular-nums")}
          aria-required={required || undefined}
        />
      )}
    </Field>
  );

  // A saved unit or category that is no longer offered still has to show
  const units: string[] = [...UNITS];
  const ownUnit = saved.unit_of_measure;
  if (!units.includes(ownUnit)) units.unshift(ownUnit);
  const unitLabel = (unit: string) => ((UNITS as readonly string[]).includes(unit) ? t(`inventory.${unit}`) : unit);
  const categoryOptions = categories.map(({ id, name }) => ({ id: String(id), name }));
  if (saved.category_id && !categoryOptions.some(({ id }) => id === saved.category_id)) {
    categoryOptions.unshift({ id: saved.category_id, name: item?.category?.name ?? `#${saved.category_id}` });
  }

  const clearsStock = saved.track_stock && Number(saved.current_stock) > 0;
  const trackHint = values.track_stock
    ? t("inventory.product_stock_help")
    : clearsStock
      ? t("inventory.form.tracking_off_clears", { stock: saved.current_stock, unit: unitLabel(saved.unit_of_measure) })
      : t("inventory.form.tracking_off");

  return (
    <div className="h-full space-y-6 fade-in">
      <PageHeader
        title={item ? t("inventory.edit_item") : t("inventory.new_item")}
        description={item ? t("inventory.edit_description") : t("inventory.new_description")}
        breadcrumbs={[
          { label: t("inventory.title"), href: "/inventory" },
          { label: item ? t("common.edit") : t("common.new") },
        ]}
      />

      <Tabs defaultValue="details" className="w-full">
        <TabsList className="flex w-full justify-start overflow-x-auto scrollbar-hide *:flex-1">
          <TabsTrigger value="details" className={TAB}>{t("inventory.item_details")}</TabsTrigger>
          <TabsTrigger value="attachments" className={TAB}>
            {t("inventory.attachments")}
            {attachments.length > 0 && (
              <span className="ml-2 rounded-full bg-primary px-2 py-0.5 text-xs tabular-nums text-primary-foreground">
                {attachments.length}
              </span>
            )}
          </TabsTrigger>
          {item && <TabsTrigger value="activity" className={TAB}>{t("inventory.activity")}</TabsTrigger>}
        </TabsList>

        <TabsContent value="details">
          {/* noValidate: our own translated messages replace the browser's */}
          <form noValidate onSubmit={handleSubmit} className="space-y-6">
            <Section title={t("inventory.basic_info")}>
              <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
                {text("name", true)}
                {text("sku")}
              </div>

              <Field id="description" label={t("inventory.description")} error={errors.description}>
                {(control) => (
                  <Textarea
                    {...control}
                    value={values.description}
                    onChange={(e) => change({ description: e.target.value })}
                    placeholder={t("inventory.description_placeholder")}
                    rows={3}
                  />
                )}
              </Field>

              <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
                <Field
                  id="category_id" label={t("inventory.category")} error={errors.category_id}
                  hint={categoriesFailed ? t("inventory.form.categories_failed") : undefined}
                >
                  {(control) => (
                    <Select
                      value={values.category_id || "none"}
                      onValueChange={(value) => change({ category_id: value === "none" ? "" : value })}
                    >
                      <SelectTrigger {...control} className={CONTROL}><SelectValue /></SelectTrigger>
                      <SelectContent>
                        <SelectItem value="none">{t("inventory.no_category")}</SelectItem>
                        {categoryOptions.map(({ id, name }) => <SelectItem key={id} value={id}>{name}</SelectItem>)}
                      </SelectContent>
                    </Select>
                  )}
                </Field>

                <Field id="item_type" label={t("inventory.item_type")} error={errors.item_type}>
                  {(control) => (
                    <Select
                      value={values.item_type}
                      onValueChange={(type) => (item ? change({ item_type: type }) : change(withItemType(values, type)))}
                    >
                      <SelectTrigger {...control} className={CONTROL}><SelectValue /></SelectTrigger>
                      <SelectContent>
                        {ITEM_TYPES.map((type) => <SelectItem key={type} value={type}>{t(`inventory.${type}`)}</SelectItem>)}
                      </SelectContent>
                    </Select>
                  )}
                </Field>
              </div>

              <div className="flex items-center gap-3">
                <Switch id="is_active" checked={values.is_active} onCheckedChange={(is_active) => change({ is_active })} />
                <Label htmlFor="is_active">{t("inventory.is_active")}</Label>
              </div>
            </Section>

            <Section title={t("inventory.pricing")}>
              <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
                {number("unit_price", "0.00", true)}
                {number("cost_price", "0.00")}
                <Field id="currency" label={t("inventory.currency")} error={errors.currency}>
                  {(control) => (
                    <CurrencySelector
                      {...control}
                      value={currency}
                      onValueChange={(value) => change({ currency: value })}
                      placeholder={currency}
                      className="[&>button]:h-11 sm:[&>button]:h-10"
                    />
                  )}
                </Field>
                <Field id="unit_of_measure" label={t("inventory.unit_of_measure")} error={errors.unit_of_measure}>
                  {(control) => (
                    <Select value={values.unit_of_measure} onValueChange={(unit) => change({ unit_of_measure: unit })}>
                      <SelectTrigger {...control} className={CONTROL}><SelectValue /></SelectTrigger>
                      <SelectContent>
                        {units.map((unit) => <SelectItem key={unit} value={unit}>{unitLabel(unit)}</SelectItem>)}
                      </SelectContent>
                    </Select>
                  )}
                </Field>
              </div>
            </Section>

            <Section title={t("inventory.stock_management")}>
              <div className="flex items-start gap-3">
                <Switch
                  id="track_stock"
                  checked={values.track_stock}
                  onCheckedChange={(track_stock) => change({ track_stock })}
                  aria-describedby="track_stock-note"
                />
                <div className="min-w-0 space-y-1 pt-1">
                  <Label htmlFor="track_stock">{t("inventory.track_stock")}</Label>
                  <p
                    id="track_stock-note"
                    aria-live="polite"
                    className={cn("max-w-prose text-sm", !values.track_stock && clearsStock ? "text-warning" : "text-muted-foreground")}
                  >
                    {trackHint}
                  </p>
                </div>
              </div>

              {values.track_stock && (
                <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
                  {number("current_stock", "0")}
                  {number("minimum_stock", "0")}
                </div>
              )}
            </Section>

            <div className="flex items-center justify-end gap-3">
              <ProfessionalButton
                type="button" variant="outline" className={CONTROL}
                onClick={() => leave("/inventory")} disabled={saving}
              >
                {t("common.cancel")}
              </ProfessionalButton>
              <ProfessionalButton
                type="submit" className={CONTROL} loading={saving} disabled={tenantLoading}
                leftIcon={<Save className="h-4 w-4" />}
              >
                {saving ? t("common.saving") : t("common.save")}
              </ProfessionalButton>
            </div>
          </form>
        </TabsContent>

        <TabsContent value="attachments" className="space-y-6">
          {item ? (
            <>
              {attachmentsQuery.isError && (
                <div role="alert" className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-destructive/30 bg-destructive/5 p-4">
                  <p className="text-sm">{t("inventory.files.load_failed")}</p>
                  <ProfessionalButton variant="outline" onClick={() => attachmentsQuery.refetch()} loading={attachmentsQuery.isFetching}>
                    {t("common.retry")}
                  </ProfessionalButton>
                </div>
              )}
              {attachments.length > 0 && (
                <AttachmentGallery itemId={item.id} attachments={attachments} onAttachmentUpdate={() => attachmentsQuery.refetch()} />
              )}
              <AttachmentUpload
                itemId={item.id}
                onUploadComplete={(uploaded) => {
                  attachmentsQuery.refetch();
                  toast.success(t("inventory.files.uploaded", { count: uploaded.length }));
                }}
                onUploadError={(message) => toast.error(message)}
              />
            </>
          ) : (
            <ProfessionalCard className="p-8 text-center">
              <p className="mb-2 text-lg font-medium">{t("inventory.files.save_first")}</p>
              <p className="text-muted-foreground">{t("inventory.files.save_first_hint")}</p>
            </ProfessionalCard>
          )}
        </TabsContent>

        {item && (
          <TabsContent value="activity">
            <InventoryItemActivity itemId={item.id} unit={unitLabel(item.unit_of_measure)} />
          </TabsContent>
        )}
      </Tabs>

      {unsavedDialog}
    </div>
  );
}

export default InventoryItemForm;
