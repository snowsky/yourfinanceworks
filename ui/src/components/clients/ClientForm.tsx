import { useEffect, useMemo, useState } from "react";
import { z } from "zod";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";
import { Loader2, Save, X } from "lucide-react";
import { useTranslation } from 'react-i18next';

import { Form, FormControl, FormField, FormItem, FormLabel, FormMessage } from "@/components/ui/form";
import { ProfessionalInput } from "@/components/ui/professional-input";
import { ProfessionalTextarea } from "@/components/ui/professional-textarea";
import { ProfessionalButton } from "@/components/ui/professional-button";
import { ProfessionalCard, ProfessionalCardContent } from "@/components/ui/professional-card";
import { toast } from "sonner";
import { clientApi, Client, getErrorMessage, tenantApi } from "@/lib/api";
import { CurrencySelector } from "@/components/ui/currency-selector";

const createFormSchema = (t: (key: string) => string) => z.object({
  name: z.string().trim().min(1, t('clientForm.validation.nameRequired')),
  email: z.string().trim().email(t('clientForm.validation.invalidEmail')).optional().or(z.literal('')),
  phone: z.string().optional(),
  address: z.string().optional(),
  company: z.string().optional(),
  preferred_currency: z.string().optional(),
});

type FormValues = z.infer<ReturnType<typeof createFormSchema>>;

const toFormValues = (client?: Client): FormValues => ({
  name: client?.name || "",
  email: client?.email || "",
  phone: client?.phone || "",
  address: client?.address || "",
  company: client?.company || "",
  // Empty means "not chosen": the server then applies the organization's default.
  preferred_currency: client?.preferred_currency || "",
});

interface ClientFormProps {
  client?: Client;
  isEdit?: boolean;
  onDirtyChange?: (dirty: boolean) => void;
  onCancel?: () => void;
  /** Runs after a successful save. By default the form returns to the client list. */
  onSaved?: () => void;
}

export function ClientForm({ client, isEdit = false, onDirtyChange, onCancel, onSaved }: ClientFormProps) {
  const { t } = useTranslation();
  const [submitting, setSubmitting] = useState(false);
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const formSchema = useMemo(() => createFormSchema(t), [t]);

  const { data: tenant } = useQuery({
    queryKey: ['tenant-info'],
    queryFn: () => tenantApi.getTenantInfo(),
    enabled: !isEdit,
  });

  const form = useForm<FormValues>({
    resolver: zodResolver(formSchema),
    defaultValues: toFormValues(client),
  });
  const { isDirty } = form.formState;

  useEffect(() => {
    onDirtyChange?.(isDirty);
  }, [isDirty, onDirtyChange]);

  // Take in newer client data without overwriting what is being typed.
  useEffect(() => {
    if (isEdit && client) {
      form.reset(toFormValues(client), { keepDirtyValues: true });
    }
  }, [client, form, isEdit]);

  const onSubmit = async (data: FormValues) => {
    setSubmitting(true);
    const submitted = { ...form.getValues() };
    let typedSince = false;
    try {
      const payload = { ...data, preferred_currency: data.preferred_currency || undefined };
      if (isEdit && client) {
        await clientApi.updateClient(client.id, payload);
        // Keep anything typed while the save was running, and stay on the page for it.
        const latest = { ...form.getValues() };
        form.reset(data);
        for (const name of Object.keys(latest) as (keyof FormValues)[]) {
          if (latest[name] !== submitted[name]) {
            typedSince = true;
            form.setValue(name, latest[name], { shouldDirty: true });
          }
        }
        queryClient.invalidateQueries({ queryKey: ['client-record', client.id] });
        toast.success(t('clientForm.updateSuccess'));
      } else {
        await clientApi.createClient(payload);
        toast.success(t('clientForm.createSuccess'));
      }
      queryClient.invalidateQueries({ queryKey: ['clients'] });
      if (typedSince) return;
      if (onSaved) onSaved();
      else navigate("/clients");
    } catch (error) {
      console.error("Failed to save client:", error);
      toast.error(getErrorMessage(error, t));
    } finally {
      setSubmitting(false);
    }
  };

  const textField = (
    name: "name" | "email" | "phone" | "company",
    type: "text" | "email" | "tel" = "text",
    required = false,
  ) => (
    <FormField
      control={form.control}
      name={name}
      render={({ field }) => (
        <FormItem>
          <FormControl>
            <ProfessionalInput
              {...field}
              type={type}
              autoComplete="off"
              aria-required={required || undefined}
              label={t(`clientForm.${name}`)}
              placeholder={t(`clientForm.${name}Placeholder`)}
            />
          </FormControl>
          <FormMessage />
        </FormItem>
      )}
    />
  );

  return (
    <ProfessionalCard className="w-full max-w-4xl mx-auto p-0 sm:p-6 backdrop-blur-sm bg-card/95 shadow-xl border-primary/10">
      {/* No card title: the page header above already names the form */}
      <ProfessionalCardContent className="pt-6 sm:pt-2">
        <Form {...form}>
          {/* noValidate: our own translated messages replace the browser's */}
          <form noValidate onSubmit={form.handleSubmit(onSubmit)} className="space-y-8">
            <div className="grid grid-cols-1 md:grid-cols-2 gap-x-8 gap-y-6">
              {textField("name", "text", true)}
              {textField("email", "email")}
              {textField("phone", "tel")}
              {textField("company")}

              <div className="md:col-span-2">
                <FormField
                  control={form.control}
                  name="address"
                  render={({ field }) => (
                    <FormItem>
                      <FormControl>
                        <ProfessionalTextarea
                          {...field}
                          rows={3}
                          autoComplete="off"
                          label={t('clientForm.address')}
                          placeholder={t('clientForm.addressPlaceholder')}
                        />
                      </FormControl>
                      <FormMessage />
                    </FormItem>
                  )}
                />
              </div>

              <div className="md:col-span-2">
                <FormField
                  control={form.control}
                  name="preferred_currency"
                  render={({ field }) => (
                    <FormItem>
                      <FormLabel>{t('clientForm.preferredCurrency')}</FormLabel>
                      <FormControl>
                        <CurrencySelector
                          allowEmpty
                          value={field.value || tenant?.default_currency || ''}
                          onValueChange={field.onChange}
                          placeholder={t('clientForm.selectPreferredCurrency')}
                        />
                      </FormControl>
                      <FormMessage />
                    </FormItem>
                  )}
                />
              </div>
            </div>

            <div className="flex justify-end gap-3 pt-4 border-t border-border/50">
              <ProfessionalButton
                variant="outline"
                type="button"
                onClick={onCancel ?? (() => navigate("/clients"))}
                leftIcon={<X className="h-4 w-4" />}
              >
                {t('common.cancel')}
              </ProfessionalButton>
              <ProfessionalButton
                type="submit"
                disabled={submitting}
                variant="gradient"
                leftIcon={submitting ? <Loader2 className="h-4 w-4 animate-spin" /> : <Save className="h-4 w-4" />}
              >
                {isEdit ? t('clientForm.updateClient') : t('clientForm.createClient')}
              </ProfessionalButton>
            </div>
          </form>
        </Form>
      </ProfessionalCardContent>
    </ProfessionalCard>
  );
}
