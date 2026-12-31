import React, { useEffect, useState } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { toast } from 'sonner';
import { Dialog, DialogContent } from '@/components/ui/dialog';
import {
  focusFirstError, HOLDING_FIELDS, HoldingFields, INVESTMENT_DIALOG, InvestmentDialogButtons, InvestmentDialogHeader,
} from '@/components/investments/InvestmentFields';
import { useDialogGuard } from '@/hooks/useDialogGuard';
import { api, getErrorMessage } from '@/lib/api';
import {
  emptyHolding, isChanged, refreshPortfolio, serverFieldErrors, toHoldingPayload, validateHolding,
  type FieldErrors, type HoldingValues,
} from '@/lib/investmentForm';

interface CreateHoldingDialogProps {
  portfolioId: number;
  /** The portfolio's base currency; the position is recorded in it. */
  currency: string;
  open: boolean;
  onOpenChange: (open: boolean) => void;
}

const PREFIX = 'new-holding';

const CreateHoldingDialog: React.FC<CreateHoldingDialogProps> = ({ portfolioId, currency, open, onOpenChange }) => {
  const queryClient = useQueryClient();
  const { t } = useTranslation('investments');
  const { t: tc } = useTranslation();
  const [initial, setInitial] = useState(() => emptyHolding(currency));
  const [values, setValues] = useState(initial);
  const [errors, setErrors] = useState<FieldErrors>({});

  useEffect(() => {
    if (!open) return;
    const blank = emptyHolding(currency);
    setInitial(blank);
    setValues(blank);
    setErrors({});
  }, [open, currency]);

  const { requestClose, unsavedDialog } = useDialogGuard(
    open && isChanged(values, initial), t('form.unsaved_position'), () => onOpenChange(false),
  );

  const change = (changes: Partial<HoldingValues>) => {
    setValues((current) => ({ ...current, ...changes }));
    setErrors((current) => Object.fromEntries(Object.entries(current).filter(([name]) => !(name in changes))));
  };

  const fail = (found: FieldErrors) => {
    setErrors(found);
    focusFirstError(PREFIX, found, HOLDING_FIELDS);
  };

  const createHolding = useMutation({
    mutationFn: () => api.post(`/investments/portfolios/${portfolioId}/holdings`, toHoldingPayload(values)),
    onSuccess: () => {
      toast.success(t('create_holding.holding_added_successfully'));
      refreshPortfolio(queryClient, portfolioId);
      onOpenChange(false);
    },
    onError: (error) => {
      toast.error(getErrorMessage(error, tc));
      fail(serverFieldErrors(error, HOLDING_FIELDS));
    },
  });

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    if (createHolding.isPending) return;
    const found = validateHolding(values, t);
    if (Object.keys(found).length) fail(found);
    else createHolding.mutate();
  };

  return (
    <>
      <Dialog open={open} onOpenChange={(next) => { if (!next) requestClose(); }}>
        <DialogContent className={`${INVESTMENT_DIALOG} sm:max-w-[600px]`}>
          <InvestmentDialogHeader title={t('holdings.add_position')} description={t('form.add_position_description')} />
          <form noValidate onSubmit={handleSubmit} className="space-y-6 p-5 sm:p-8">
            <HoldingFields
              prefix={PREFIX} values={values} errors={errors} onChange={change} disabled={createHolding.isPending}
            />
            <InvestmentDialogButtons
              submitLabel={t('holdings.add_position')} saving={createHolding.isPending} onCancel={requestClose}
            />
          </form>
        </DialogContent>
      </Dialog>
      {unsavedDialog}
    </>
  );
};

export default CreateHoldingDialog;
