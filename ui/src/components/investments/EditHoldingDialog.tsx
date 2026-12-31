import React, { useState } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { toast } from 'sonner';
import { Dialog, DialogContent } from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs';
import {
  Field, focusFirstError, HOLDING_FIELDS, HoldingFields, INVESTMENT_DIALOG, InvestmentDialogButtons,
  InvestmentDialogHeader,
} from '@/components/investments/InvestmentFields';
import { useDialogGuard } from '@/hooks/useDialogGuard';
import { useLocaleFormatter } from '@/i18n/formatters';
import { api, getErrorMessage } from '@/lib/api';
import {
  formatPrice, isChanged, refreshPortfolio, serverFieldErrors, toHoldingPayload, toHoldingValues,
  validateHolding, validatePrice, type FieldErrors, type Holding, type HoldingValues,
} from '@/lib/investmentForm';

interface EditHoldingDialogProps {
  holding: Holding;
  portfolioId: number;
  open: boolean;
  onOpenChange: (open: boolean) => void;
}

const PREFIX = 'edit-holding';
const priceText = (holding: Holding) => (holding.current_price == null ? '' : String(holding.current_price));

const EditHoldingDialog: React.FC<EditHoldingDialogProps> = ({ holding, portfolioId, open, onOpenChange }) => {
  const queryClient = useQueryClient();
  const { t, i18n } = useTranslation('investments');
  const { t: tc } = useTranslation();
  const formatter = useLocaleFormatter();

  // What the server holds; each save answers with the new state.
  const [saved, setSaved] = useState(holding);
  const [values, setValues] = useState(() => toHoldingValues(holding));
  const [price, setPrice] = useState(() => priceText(holding));
  const [errors, setErrors] = useState<FieldErrors>({});

  const detailsChanged = isChanged(values, toHoldingValues(saved));
  const priceChanged = price !== priceText(saved);
  const close = () => onOpenChange(false);
  const { requestClose, unsavedDialog } = useDialogGuard(
    detailsChanged || priceChanged, t('form.unsaved_position'), close,
  );

  const change = (changes: Partial<HoldingValues>) => {
    setValues((current) => ({ ...current, ...changes }));
    setErrors((current) => Object.fromEntries(Object.entries(current).filter(([name]) => !(name in changes))));
  };

  const fail = (found: FieldErrors) => {
    setErrors(found);
    focusFirstError(PREFIX, found, [...HOLDING_FIELDS, 'current_price']);
  };

  const onError = (error: unknown) => {
    toast.error(getErrorMessage(error, tc));
    fail(serverFieldErrors(error, [...HOLDING_FIELDS, 'current_price']));
  };

  const updateHolding = useMutation({
    mutationFn: () => api.put<Holding>(`/investments/holdings/${holding.id}`, toHoldingPayload(values)),
    onSuccess: (updated) => {
      toast.success(t('edit_holding.holding_updated_successfully'));
      refreshPortfolio(queryClient, portfolioId);
      // A price typed in the other tab is not saved yet: stay open for it.
      if (!priceChanged) return close();
      setSaved(updated);
      setValues(toHoldingValues(updated));
    },
    onError,
  });

  const updatePrice = useMutation({
    mutationFn: () => api.put<Holding>(`/investments/holdings/${holding.id}/price`, { current_price: price }),
    onSuccess: (updated) => {
      toast.success(t('form.price_saved'));
      refreshPortfolio(queryClient, portfolioId);
      if (!detailsChanged) return close();
      setSaved(updated);
      setPrice(priceText(updated));
    },
    onError,
  });

  const saving = updateHolding.isPending || updatePrice.isPending;

  const submit = (validate: () => FieldErrors, save: () => void) => (e: React.FormEvent) => {
    e.preventDefault();
    if (saving) return;
    const found = validate();
    if (Object.keys(found).length) fail(found);
    else save();
  };

  const currency = saved.currency || 'USD';
  const quantity = Number(values.quantity);
  const averageCost = quantity > 0 && Number(values.cost_basis) > 0 ? Number(values.cost_basis) / quantity : null;
  const gain = Number(saved.unrealized_gain_loss);

  return (
    <>
      <Dialog open={open} onOpenChange={(next) => { if (!next) requestClose(); }}>
        <DialogContent className={`${INVESTMENT_DIALOG} sm:max-w-[600px]`}>
          <InvestmentDialogHeader
            title={t('holdings.edit_position')}
            description={[saved.security_symbol, saved.security_name].filter(Boolean).join(' · ')}
          />

          <Tabs defaultValue="details" className="p-5 sm:p-8">
            <TabsList className="mb-6 grid w-full grid-cols-2">
              <TabsTrigger value="details">{t('form.details_tab')}</TabsTrigger>
              <TabsTrigger value="price">{t('form.price_tab')}</TabsTrigger>
            </TabsList>

            <TabsContent value="details" className="mt-0">
              <form noValidate onSubmit={submit(() => validateHolding(values, t), updateHolding.mutate)} className="space-y-6">
                <HoldingFields
                  prefix={PREFIX} values={values} errors={errors} onChange={change} disabled={saving} showCurrency
                />
                {averageCost !== null && (
                  <p className="rounded-xl bg-muted p-3 text-sm">
                    {t('form.average_cost')}:{' '}
                    <span className="font-medium tabular-nums">{formatPrice(averageCost, values.currency, i18n.language)}</span>
                  </p>
                )}
                <InvestmentDialogButtons
                  submitLabel={t('form.save_changes')} saving={updateHolding.isPending} onCancel={requestClose}
                />
              </form>
            </TabsContent>

            <TabsContent value="price" className="mt-0">
              <form noValidate onSubmit={submit(() => validatePrice(price, t), updatePrice.mutate)} className="space-y-6">
                <Field
                  id={`${PREFIX}-current_price`} label={`${t('form.current_price')} (${currency})`} required
                  error={errors.current_price} hint={t('form.current_price_hint')}
                >
                  {(control) => (
                    <Input
                      {...control}
                      type="number"
                      inputMode="decimal"
                      step="any"
                      min="0"
                      value={price}
                      onChange={(e) => { setPrice(e.target.value); setErrors({}); }}
                      className="h-12 rounded-xl text-base tabular-nums md:text-sm"
                      aria-required="true"
                      disabled={saving}
                    />
                  )}
                </Field>
                <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-2 rounded-xl bg-muted p-3 text-sm [&>dd]:text-right [&>dd]:tabular-nums">
                  <dt>{t('form.current_value')}</dt>
                  <dd className="font-medium">{formatter.formatCurrency(Number(saved.current_value), currency)}</dd>
                  <dt>{t('form.unrealized_gain')}</dt>
                  <dd className="font-medium">{formatter.formatCurrency(gain, currency)}</dd>
                  {saved.price_updated_at && (
                    <>
                      <dt>{t('portfolio.last_updated')}</dt>
                      <dd>{new Date(saved.price_updated_at).toLocaleString(i18n.language)}</dd>
                    </>
                  )}
                </dl>
                <InvestmentDialogButtons
                  submitLabel={t('form.save_price')} saving={updatePrice.isPending} onCancel={requestClose}
                />
              </form>
            </TabsContent>
          </Tabs>
        </DialogContent>
      </Dialog>
      {unsavedDialog}
    </>
  );
};

export default EditHoldingDialog;
