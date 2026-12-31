import type { ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { CurrencySelector } from '@/components/ui/currency-selector';
import { DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { ProfessionalButton } from '@/components/ui/professional-button';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import {
  ASSET_CLASSES, SECURITY_TYPES,
  type FieldErrors, type HoldingValues, type PortfolioType, type PortfolioValues,
} from '@/lib/investmentForm';
import { cn, todayDateString } from '@/lib/utils';

const CONTROL = 'h-12 rounded-xl text-base md:text-sm';

/** Scrolls inside the screen, so the buttons stay reachable on a phone. */
export const INVESTMENT_DIALOG =
  'max-h-[calc(100dvh-2rem)] w-[calc(100%-2rem)] gap-0 overflow-y-auto overscroll-contain rounded-2xl p-0';

export function InvestmentDialogHeader({ title, description }: { title: string; description: string }) {
  return (
    <DialogHeader className="border-b border-primary/10 bg-primary/5 p-5 pr-12 text-left sm:p-8 sm:pr-12">
      <DialogTitle className="text-2xl font-bold tracking-tight">{title}</DialogTitle>
      <DialogDescription>{description}</DialogDescription>
    </DialogHeader>
  );
}

interface FormButtonsProps {
  submitLabel: string;
  saving: boolean;
  onCancel: () => void;
}

export function InvestmentDialogButtons({ submitLabel, saving, onCancel }: FormButtonsProps) {
  const { t } = useTranslation('investments');
  return (
    <DialogFooter className="gap-3 border-t border-border/50 pt-6 sm:space-x-0">
      <ProfessionalButton type="button" variant="outline" className="h-12 shrink-0 rounded-xl sm:flex-1" onClick={onCancel}>
        {t('create_portfolio.cancel')}
      </ProfessionalButton>
      <ProfessionalButton type="submit" variant="gradient" className="h-12 shrink-0 rounded-xl sm:flex-1" loading={saving}>
        {submitLabel}
      </ProfessionalButton>
    </DialogFooter>
  );
}

interface FieldProps {
  id: string;
  label: string;
  required?: boolean;
  error?: string;
  hint?: string;
  children: (control: {
    id: string;
    'aria-invalid': true | undefined;
    'aria-describedby': string | undefined;
  }) => ReactNode;
}

export function Field({ id, label, required, error, hint, children }: FieldProps) {
  const note = error || hint;
  return (
    <div className="min-w-0 space-y-2">
      <Label htmlFor={id} className="text-xs font-bold uppercase tracking-wider text-muted-foreground">
        {label}
        {required && <span aria-hidden="true"> *</span>}
      </Label>
      {children({ id, 'aria-invalid': error ? true : undefined, 'aria-describedby': note ? `${id}-note` : undefined })}
      {note && (
        <p id={`${id}-note`} className={cn('text-xs', error ? 'text-destructive' : 'text-muted-foreground')}>
          {note}
        </p>
      )}
    </div>
  );
}

/** Moves to the first field with a problem. `order` lists the fields as shown. */
export function focusFirstError(prefix: string, errors: FieldErrors, order: string[]) {
  const first = order.find((name) => errors[name]);
  // After the next render: the fields are disabled while a save is running
  if (first) setTimeout(() => document.getElementById(`${prefix}-${first}`)?.focus());
}

interface FieldsProps<T> {
  /** Starts every field id; keeps ids unique on the page. */
  prefix: string;
  values: T;
  errors: FieldErrors;
  onChange: (changes: Partial<T>) => void;
  disabled?: boolean;
}

interface PortfolioFieldsProps extends FieldsProps<PortfolioValues> {
  currencyLocked?: boolean;
  className?: string;
}

export function PortfolioFields({
  prefix, values, errors, onChange, disabled, currencyLocked = false, className,
}: PortfolioFieldsProps) {
  const { t } = useTranslation('investments');
  const types: Record<PortfolioType, string> = {
    taxable: t('create_portfolio.taxable_brokerage'),
    retirement: t('create_portfolio.retirement_401k_ira'),
    business: t('create_portfolio.business_investment'),
  };

  return (
    <div className={cn('grid grid-cols-1 gap-6', className)}>
      <Field
        id={`${prefix}-name`} label={t('create_portfolio.portfolio_name')} required
        error={errors.name} hint={t('create_portfolio.descriptive_name')}
      >
        {(control) => (
          <Input
            {...control}
            value={values.name}
            onChange={(e) => onChange({ name: e.target.value })}
            placeholder={t('create_portfolio.eg_vanguard_retirement_account')}
            className={CONTROL}
            maxLength={100}
            autoComplete="off"
            aria-required="true"
            disabled={disabled}
          />
        )}
      </Field>

      <Field
        id={`${prefix}-portfolio_type`} label={t('create_portfolio.account_type')}
        error={errors.portfolio_type} hint={t('create_portfolio.affects_tax_reporting')}
      >
        {(control) => (
          <Select
            value={values.portfolio_type}
            onValueChange={(value: PortfolioType) => onChange({ portfolio_type: value })}
            disabled={disabled}
          >
            <SelectTrigger {...control} className={CONTROL}>
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {Object.entries(types).map(([value, label]) => (
                <SelectItem key={value} value={value}>{label}</SelectItem>
              ))}
            </SelectContent>
          </Select>
        )}
      </Field>

      <Field
        id={`${prefix}-currency`} label={t('create_portfolio.base_currency')}
        error={errors.currency} hint={t(currencyLocked ? 'form.currency_locked' : 'form.currency_hint')}
      >
        {(control) => (
          <CurrencySelector
            {...control}
            value={values.currency}
            placeholder={values.currency}
            onValueChange={(value) => onChange({ currency: value })}
            disabled={disabled || currencyLocked}
            className="[&>button]:h-12 [&>button]:rounded-xl [&>button]:text-base md:[&>button]:text-sm"
          />
        )}
      </Field>
    </div>
  );
}

interface HoldingFieldsProps extends FieldsProps<HoldingValues> {
  /** Lets a position with the wrong currency be corrected. */
  showCurrency?: boolean;
}

export const HOLDING_FIELDS = [
  'security_symbol', 'security_name', 'security_type', 'asset_class',
  'quantity', 'cost_basis', 'purchase_date', 'currency',
];

export function HoldingFields({ prefix, values, errors, onChange, disabled, showCurrency }: HoldingFieldsProps) {
  const { t } = useTranslation('investments');

  const choice = (name: 'security_type' | 'asset_class', options: readonly string[]) => (
    <Field id={`${prefix}-${name}`} label={t(`create_holding.${name}`)} error={errors[name]}>
      {(control) => (
        <Select value={values[name]} onValueChange={(value) => onChange({ [name]: value })} disabled={disabled}>
          <SelectTrigger {...control} className={CONTROL}>
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {options.map((value) => (
              <SelectItem key={value} value={value}>{t(`form.${name}_options.${value}`)}</SelectItem>
            ))}
          </SelectContent>
        </Select>
      )}
    </Field>
  );

  return (
    <div className="grid grid-cols-1 gap-6 sm:grid-cols-2">
      <Field
        id={`${prefix}-security_symbol`} label={t('create_holding.security_symbol')} required
        error={errors.security_symbol}
      >
        {(control) => (
          <Input
            {...control}
            value={values.security_symbol}
            onChange={(e) => onChange({ security_symbol: e.target.value.toUpperCase() })}
            placeholder={t('form.symbol_placeholder')}
            className={cn(CONTROL, 'font-semibold')}
            maxLength={20}
            autoComplete="off"
            aria-required="true"
            disabled={disabled}
          />
        )}
      </Field>

      <Field id={`${prefix}-security_name`} label={t('create_holding.security_name')} error={errors.security_name}>
        {(control) => (
          <Input
            {...control}
            value={values.security_name}
            onChange={(e) => onChange({ security_name: e.target.value })}
            placeholder={t('form.security_name_placeholder')}
            className={CONTROL}
            maxLength={200}
            autoComplete="off"
            disabled={disabled}
          />
        )}
      </Field>

      {choice('security_type', SECURITY_TYPES)}
      {choice('asset_class', ASSET_CLASSES)}

      <Field id={`${prefix}-quantity`} label={t('create_holding.quantity')} required error={errors.quantity}>
        {(control) => (
          <Input
            {...control}
            type="number"
            inputMode="decimal"
            step="any"
            min="0"
            value={values.quantity}
            onChange={(e) => onChange({ quantity: e.target.value })}
            className={cn(CONTROL, 'tabular-nums')}
            aria-required="true"
            disabled={disabled}
          />
        )}
      </Field>

      <Field
        id={`${prefix}-cost_basis`} label={`${t('form.total_cost')} (${values.currency})`} required
        error={errors.cost_basis} hint={t('form.total_cost_hint')}
      >
        {(control) => (
          <Input
            {...control}
            type="number"
            inputMode="decimal"
            step="any"
            min="0"
            value={values.cost_basis}
            onChange={(e) => onChange({ cost_basis: e.target.value })}
            className={cn(CONTROL, 'tabular-nums')}
            aria-required="true"
            disabled={disabled}
          />
        )}
      </Field>

      <Field
        id={`${prefix}-purchase_date`} label={t('create_holding.purchase_date')} required
        error={errors.purchase_date}
      >
        {(control) => (
          <Input
            {...control}
            type="date"
            max={todayDateString()}
            value={values.purchase_date}
            onChange={(e) => onChange({ purchase_date: e.target.value })}
            className={CONTROL}
            aria-required="true"
            disabled={disabled}
          />
        )}
      </Field>

      {showCurrency && (
        <Field
          id={`${prefix}-currency`} label={t('create_holding.currency')}
          error={errors.currency} hint={t('form.position_currency_hint')}
        >
          {(control) => (
            <CurrencySelector
              {...control}
              value={values.currency}
              placeholder={values.currency}
              onValueChange={(value) => onChange({ currency: value })}
              disabled={disabled}
              className="[&>button]:h-12 [&>button]:rounded-xl [&>button]:text-base md:[&>button]:text-sm"
            />
          )}
        </Field>
      )}
    </div>
  );
}
