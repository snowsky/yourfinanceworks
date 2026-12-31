import React, { useEffect, useState } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { toast } from 'sonner';
import { Dialog, DialogContent } from '@/components/ui/dialog';
import {
  focusFirstError, INVESTMENT_DIALOG, InvestmentDialogButtons, InvestmentDialogHeader, PortfolioFields,
} from '@/components/investments/InvestmentFields';
import { useDialogGuard } from '@/hooks/useDialogGuard';
import { getErrorMessage, investmentApi, InvestmentPortfolio } from '@/lib/api';
import {
  isChanged, refreshPortfolio, serverFieldErrors, validatePortfolio,
  type FieldErrors, type PortfolioType, type PortfolioValues,
} from '@/lib/investmentForm';

interface EditPortfolioDialogProps {
  portfolio: InvestmentPortfolio;
  open: boolean;
  onOpenChange: (open: boolean) => void;
}

const PREFIX = 'edit-portfolio';
const FIELDS = ['name', 'portfolio_type', 'currency'];

const toValues = (portfolio: InvestmentPortfolio): PortfolioValues => ({
  name: portfolio.name,
  portfolio_type: portfolio.portfolio_type as PortfolioType,
  currency: portfolio.currency || 'USD',
});

const EditPortfolioDialog: React.FC<EditPortfolioDialogProps> = ({ portfolio, open, onOpenChange }) => {
  const queryClient = useQueryClient();
  const { t } = useTranslation('investments');
  const { t: tc } = useTranslation();
  const [initial, setInitial] = useState(() => toValues(portfolio));
  const [values, setValues] = useState(initial);
  const [errors, setErrors] = useState<FieldErrors>({});

  useEffect(() => {
    if (!open) return;
    setInitial(toValues(portfolio));
    setValues(toValues(portfolio));
    setErrors({});
    // Only when it opens: a background refresh must not undo typing.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  const { requestClose, unsavedDialog } = useDialogGuard(
    open && isChanged(values, initial), t('form.unsaved_portfolio'), () => onOpenChange(false),
  );

  const fail = (found: FieldErrors) => {
    setErrors(found);
    focusFirstError(PREFIX, found, FIELDS);
  };

  const updatePortfolio = useMutation({
    mutationFn: () => investmentApi.update(portfolio.id, { ...values, name: values.name.trim() }),
    onSuccess: () => {
      toast.success(t('portfolio.portfolio_updated_successfully'));
      refreshPortfolio(queryClient, portfolio.id);
      onOpenChange(false);
    },
    onError: (error) => {
      toast.error(getErrorMessage(error, tc));
      fail(serverFieldErrors(error, FIELDS));
    },
  });

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    if (updatePortfolio.isPending) return;
    const found = validatePortfolio(values, t);
    if (Object.keys(found).length) fail(found);
    else updatePortfolio.mutate();
  };

  return (
    <>
      <Dialog open={open} onOpenChange={(next) => { if (!next) requestClose(); }}>
        <DialogContent className={`${INVESTMENT_DIALOG} sm:max-w-[480px]`}>
          <InvestmentDialogHeader title={t('portfolio.edit_portfolio')} description={t('form.edit_portfolio_description')} />
          <form noValidate onSubmit={handleSubmit} className="space-y-6 p-5 sm:p-8">
            <PortfolioFields
              prefix={PREFIX}
              values={values}
              errors={errors}
              onChange={(changes) => { setValues((current) => ({ ...current, ...changes })); setErrors({}); }}
              currencyLocked={portfolio.currency_locked ?? (portfolio.holdings_count ?? 0) > 0}
              disabled={updatePortfolio.isPending}
            />
            <InvestmentDialogButtons
              submitLabel={t('form.save_changes')} saving={updatePortfolio.isPending} onCancel={requestClose}
            />
          </form>
        </DialogContent>
      </Dialog>
      {unsavedDialog}
    </>
  );
};

export default EditPortfolioDialog;
