import React, { useState } from 'react';
import { useNavigate, Link } from 'react-router-dom';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { ArrowLeft, Wallet, Info, CheckCircle2 } from 'lucide-react';
import { toast } from 'sonner';
import { PageHeader, ContentSection } from '@/components/ui/professional-layout';
import { ProfessionalCard } from '@/components/ui/professional-card';
import { ProfessionalButton } from '@/components/ui/professional-button';
import { focusFirstError, PortfolioFields } from '@/components/investments/InvestmentFields';
import { useUnsavedChanges } from '@/hooks/useUnsavedChanges';
import { getErrorMessage, investmentApi } from '@/lib/api';
import {
  isChanged, serverFieldErrors, validatePortfolio, type FieldErrors, type PortfolioValues,
} from '@/lib/investmentForm';

const PREFIX = 'new-portfolio';
const FIELDS = ['name', 'portfolio_type', 'currency'];
const EMPTY: PortfolioValues = { name: '', portfolio_type: 'taxable', currency: 'USD' };
const TIPS = ['use_specific_names', 'portfolios_can_be_archived', 'multi_currency_support'];

const CreatePortfolio: React.FC = () => {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { t } = useTranslation('investments');
  const { t: tc } = useTranslation();
  const [values, setValues] = useState(EMPTY);
  const [errors, setErrors] = useState<FieldErrors>({});

  const fail = (found: FieldErrors) => {
    setErrors(found);
    focusFirstError(PREFIX, found, FIELDS);
  };

  const createPortfolio = useMutation({
    mutationFn: () => investmentApi.create({ ...values, name: values.name.trim() }),
    onSuccess: ({ portfolio }) => {
      toast.success(t('portfolio.portfolio_created_successfully'));
      queryClient.invalidateQueries({ queryKey: ['portfolios'] });
      navigate(`/investments/portfolio/${portfolio.id}`, { replace: true });
    },
    onError: (error) => {
      toast.error(getErrorMessage(error, tc));
      fail(serverFieldErrors(error, FIELDS));
    },
  });

  const { leave, unsavedDialog } = useUnsavedChanges(
    isChanged(values, EMPTY) && !createPortfolio.isSuccess, t('form.unsaved_portfolio'),
  );

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    if (createPortfolio.isPending) return;
    const found = validatePortfolio(values, t);
    if (Object.keys(found).length) fail(found);
    else createPortfolio.mutate();
  };

  return (
    <div className="space-y-8 animate-in fade-in duration-300 pb-20">
      <div className="flex items-center gap-4 mb-2">
        <ProfessionalButton asChild variant="ghost" size="sm" className="rounded-full h-10 w-10 p-0">
          <Link aria-label={tc('common.back', 'Back')} to="/investments">
            <ArrowLeft className="w-5 h-5" />
          </Link>
        </ProfessionalButton>
        <div className="flex items-center gap-2">
          <span className="text-muted-foreground font-medium">{t('create_portfolio.investments')}</span>
          <span aria-hidden="true" className="text-muted-foreground px-1">/</span>
          <span className="text-foreground font-semibold">{t('create_portfolio.new_portfolio')}</span>
        </div>
      </div>

      <PageHeader title={t('create_portfolio.title')} description={t('create_portfolio.description')} />

      <div className="grid grid-cols-1 lg:grid-cols-3 gap-8">
        <div className="lg:col-span-2">
          <ContentSection>
            <ProfessionalCard variant="elevated" className="overflow-hidden p-0">
              <div className="flex items-center gap-4 border-b border-primary/10 bg-primary/5 p-5 sm:p-6">
                <div className="p-3 rounded-2xl bg-primary text-primary-foreground">
                  <Wallet className="w-6 h-6" />
                </div>
                <div>
                  <h2 className="font-bold text-lg">{t('create_portfolio.portfolio_details')}</h2>
                  <p className="text-sm text-muted-foreground">{t('create_portfolio.enter_basic_information')}</p>
                </div>
              </div>

              <form noValidate onSubmit={handleSubmit} className="space-y-8 p-5 sm:p-8">
                <PortfolioFields
                  prefix={PREFIX}
                  values={values}
                  errors={errors}
                  onChange={(changes) => { setValues((current) => ({ ...current, ...changes })); setErrors({}); }}
                  disabled={createPortfolio.isPending}
                  className="md:grid-cols-2 md:gap-8"
                />

                <div className="flex flex-col-reverse gap-4 border-t border-border/50 pt-6 sm:flex-row">
                  <ProfessionalButton
                    type="button"
                    variant="outline"
                    className="h-12 shrink-0 rounded-xl px-8 sm:flex-1"
                    onClick={() => leave('/investments')}
                    disabled={createPortfolio.isPending}
                  >
                    {t('create_portfolio.cancel')}
                  </ProfessionalButton>
                  <ProfessionalButton
                    type="submit"
                    variant="gradient"
                    className="h-12 shrink-0 rounded-xl px-8 sm:flex-1"
                    loading={createPortfolio.isPending}
                  >
                    {t('create_portfolio.create_portfolio')}
                  </ProfessionalButton>
                </div>
              </form>
            </ProfessionalCard>
          </ContentSection>
        </div>

        <ProfessionalCard className="self-start border-border/40 bg-muted/20">
          <h2 className="text-base font-bold mb-4 flex items-center gap-2">
            <Info className="w-4 h-4 text-primary" />
            {t('create_portfolio.tips')}
          </h2>
          <ul className="space-y-4">
            {TIPS.map((tip) => (
              <li key={tip} className="flex gap-3">
                <CheckCircle2 className="w-5 h-5 text-success flex-shrink-0" />
                <p className="text-sm text-muted-foreground">{t(`create_portfolio.${tip}`)}</p>
              </li>
            ))}
          </ul>
          <h2 className="mt-8 mb-2 text-base font-bold">{t('create_portfolio.why_separate_portfolios')}</h2>
          <p className="text-sm text-muted-foreground leading-relaxed">{t('create_portfolio.separating_investments')}</p>
        </ProfessionalCard>
      </div>
      {unsavedDialog}
    </div>
  );
};

export default CreatePortfolio;
