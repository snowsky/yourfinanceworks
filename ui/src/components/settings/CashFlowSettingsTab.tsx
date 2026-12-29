import { useTranslation } from "react-i18next";
import React, { useEffect, useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useSettingsDraft } from "@/hooks/useSettingsDraft";
import { Activity, Database, FileText, Landmark, Save, ShieldAlert } from "lucide-react";
import { toast } from "sonner";

import {
  ProfessionalCard,
  ProfessionalCardContent,
  ProfessionalCardDescription,
  ProfessionalCardHeader,
  ProfessionalCardTitle,
} from "@/components/ui/professional-card";
import { ProfessionalInput } from "@/components/ui/professional-input";
import { ProfessionalButton } from "@/components/ui/professional-button";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import { Checkbox } from "@/components/ui/checkbox";
import { Badge } from "@/components/ui/badge";
import { cashflowApi, type CashFlowThresholdSettings } from "@/lib/api/cashflow";
import { getErrorMessage } from "@/lib/api";
import { FeatureGate } from "@/components/FeatureGate";
import { useFeatures } from "@/contexts/FeatureContext";

const defaultCashFlowSettings: CashFlowThresholdSettings = {
  safety_threshold: 10000,
  warning_threshold: 25000,
  currency: "USD",
  include_outstanding_invoices: true,
  include_recurring_invoices: true,
  include_upcoming_expenses: true,
  include_historical_averages: true,
  include_bank_statement_patterns: true,
  bank_statement_lookback_days: 120,
  bank_statement_min_occurrences: 2,
  bank_statement_intervals: [7, 14, 30, 90],
  bank_statement_inflow_categories: [],
  bank_statement_outflow_categories: [],
};

const intervalOptions = [
  { value: 7, labelKey: "settings.cashflow.weekly" },
  { value: 14, labelKey: "settings.cashflow.biweekly" },
  { value: 30, labelKey: "settings.cashflow.monthly" },
  { value: 90, labelKey: "settings.cashflow.quarterly" },
];

const normalizeSettings = (value: CashFlowThresholdSettings | undefined): CashFlowThresholdSettings => ({
  ...defaultCashFlowSettings,
  ...(value ?? {}),
  bank_statement_intervals:
    value?.bank_statement_intervals?.length ? value.bank_statement_intervals : defaultCashFlowSettings.bank_statement_intervals,
  bank_statement_inflow_categories: value?.bank_statement_inflow_categories ?? [],
  bank_statement_outflow_categories: value?.bank_statement_outflow_categories ?? [],
});

const parseCategoryList = (value: string): string[] =>
  value
    .split(",")
    .map((item) => item.trim())
    .filter(Boolean);

const formatCategoryList = (value: string[]): string => value.join(", ");

export const CashFlowSettingsTab: React.FC = () => {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const { isFeatureEnabled } = useFeatures();
  const cashflowEnabled = isFeatureEnabled("cash_flow");
  const [settings, setSettings] = useState<CashFlowThresholdSettings>(defaultCashFlowSettings);
  const [inflowCategories, setInflowCategories] = useState("");
  const [outflowCategories, setOutflowCategories] = useState("");
  const draft = { settings, inflowCategories, outflowCategories };
  const { load, markSaved } = useSettingsDraft(draft);

  const { data, isLoading, isError, refetch } = useQuery({
    queryKey: ["cashflow-settings"],
    queryFn: () => cashflowApi.getThresholds(),
    enabled: cashflowEnabled,
  });

  useEffect(() => {
    if (!data) return;
    const normalized = normalizeSettings(data);
    load({
      settings: normalized,
      inflowCategories: formatCategoryList(normalized.bank_statement_inflow_categories),
      outflowCategories: formatCategoryList(normalized.bank_statement_outflow_categories),
    }, (saved) => {
      setSettings(saved.settings);
      setInflowCategories(saved.inflowCategories);
      setOutflowCategories(saved.outflowCategories);
    });
  }, [data, load]);

  const enabledSources = useMemo(
    () =>
      [
        settings.include_outstanding_invoices,
        settings.include_recurring_invoices,
        settings.include_upcoming_expenses,
        settings.include_historical_averages,
        settings.include_bank_statement_patterns,
      ].filter(Boolean).length,
    [settings]
  );

  const saveMutation = useMutation({
    mutationFn: (next: typeof draft) =>
      cashflowApi.updateThresholds({
        ...next.settings,
        bank_statement_inflow_categories: parseCategoryList(next.inflowCategories),
        bank_statement_outflow_categories: parseCategoryList(next.outflowCategories),
      }),
    onSuccess: (_saved, submitted) => {
      markSaved(submitted);
      queryClient.invalidateQueries({ queryKey: ["cashflow-settings"] });
      queryClient.invalidateQueries({ queryKey: ["cashflow-forecast"] });
      queryClient.invalidateQueries({ queryKey: ["cashflow-runway"] });
      queryClient.invalidateQueries({ queryKey: ["cashflow-alerts"] });
      toast.success(t("settings.cashflow.saved"));
    },
    onError: (error) => {
      toast.error(getErrorMessage(error, (key: string) => t(key)));
    },
  });

  const updateSetting = <K extends keyof CashFlowThresholdSettings>(
    key: K,
    value: CashFlowThresholdSettings[K]
  ) => {
    setSettings((prev) => ({ ...prev, [key]: value }));
  };

  const toggleInterval = (interval: number, checked: boolean) => {
    const current = new Set(settings.bank_statement_intervals);
    if (checked) current.add(interval);
    if (!checked && current.size > 1) current.delete(interval);
    updateSetting("bank_statement_intervals", Array.from(current).sort((a, b) => a - b));
  };

  return (
    <FeatureGate
      feature="cash_flow"
      showUpgradePrompt={true}
      upgradeMessage={t("settings.cashflow.license_required")}
      showExpiredContent={false}
    >
      {isError ? (
        <div className="space-y-3 py-4">
          <p role="alert">{t("settings.cashflow.load_failed", "Could not load cash flow settings.")}</p>
          <ProfessionalButton variant="outline" onClick={() => refetch()}>{t("common.retry", "Try again")}</ProfessionalButton>
        </div>
      ) : (
      <div className="space-y-5">
      <ProfessionalCard variant="elevated">
        <ProfessionalCardHeader>
          <div className="flex flex-col gap-3 md:flex-row md:items-start md:justify-between">
            <div className="space-y-2">
              <ProfessionalCardTitle className="flex items-center gap-2">
                <Activity className="h-5 w-5 text-primary" />
                {t("settings.cashflow.projection_title")}
              </ProfessionalCardTitle>
              <ProfessionalCardDescription>
                {t("settings.cashflow.projection_hint")}
              </ProfessionalCardDescription>
            </div>
            <Badge variant="secondary">{t("settings.cashflow.sources_enabled", { total: enabledSources })}</Badge>
          </div>
        </ProfessionalCardHeader>
        <ProfessionalCardContent className="space-y-6">
          <div className="grid gap-4 md:grid-cols-2">
            <div className="space-y-2">
              <Label htmlFor="cashflow-safety">{t("settings.cashflow.safety")}</Label>
              <ProfessionalInput
                id="cashflow-safety"
                type="number"
                min={0}
                value={settings.safety_threshold}
                onChange={(event) => updateSetting("safety_threshold", Number(event.target.value))}
                disabled={isLoading || saveMutation.isPending}
              />
            </div>
            <div className="space-y-2">
              <Label htmlFor="cashflow-warning">{t("settings.cashflow.warning")}</Label>
              <ProfessionalInput
                id="cashflow-warning"
                type="number"
                min={0}
                value={settings.warning_threshold}
                onChange={(event) => updateSetting("warning_threshold", Number(event.target.value))}
                disabled={isLoading || saveMutation.isPending}
              />
            </div>
          </div>

          <div className="grid gap-3 md:grid-cols-2">
            <SourceToggle
              icon={<FileText className="h-4 w-4" />}
              title={t("settings.cashflow.outstanding")}
              description={t("settings.cashflow.outstanding_hint")}
              checked={settings.include_outstanding_invoices}
              onCheckedChange={(checked) => updateSetting("include_outstanding_invoices", checked)}
              disabled={isLoading || saveMutation.isPending}
            />
            <SourceToggle
              icon={<FileText className="h-4 w-4" />}
              title={t("settings.cashflow.recurring")}
              description={t("settings.cashflow.recurring_hint")}
              checked={settings.include_recurring_invoices}
              onCheckedChange={(checked) => updateSetting("include_recurring_invoices", checked)}
              disabled={isLoading || saveMutation.isPending}
            />
            <SourceToggle
              icon={<ShieldAlert className="h-4 w-4" />}
              title={t("settings.cashflow.upcoming")}
              description={t("settings.cashflow.upcoming_hint")}
              checked={settings.include_upcoming_expenses}
              onCheckedChange={(checked) => updateSetting("include_upcoming_expenses", checked)}
              disabled={isLoading || saveMutation.isPending}
            />
            <SourceToggle
              icon={<Database className="h-4 w-4" />}
              title={t("settings.cashflow.averages")}
              description={t("settings.cashflow.averages_hint")}
              checked={settings.include_historical_averages}
              onCheckedChange={(checked) => updateSetting("include_historical_averages", checked)}
              disabled={isLoading || saveMutation.isPending}
            />
            <SourceToggle
              icon={<Landmark className="h-4 w-4" />}
              title={t("settings.cashflow.patterns")}
              description={t("settings.cashflow.patterns_hint")}
              checked={settings.include_bank_statement_patterns}
              onCheckedChange={(checked) => updateSetting("include_bank_statement_patterns", checked)}
              disabled={isLoading || saveMutation.isPending}
            />
          </div>
        </ProfessionalCardContent>
      </ProfessionalCard>

      <ProfessionalCard>
        <ProfessionalCardHeader>
          <ProfessionalCardTitle className="flex items-center gap-2">
            <Landmark className="h-5 w-5 text-primary" />
            {t("settings.cashflow.rules_title")}
          </ProfessionalCardTitle>
          <ProfessionalCardDescription>
            {t("settings.cashflow.rules_hint")}
          </ProfessionalCardDescription>
        </ProfessionalCardHeader>
        <ProfessionalCardContent className="space-y-5">
          <div className="grid gap-4 md:grid-cols-2">
            <div className="space-y-2">
              <Label htmlFor="cashflow-min-occurrences">{t("settings.cashflow.min_matches")}</Label>
              <ProfessionalInput
                id="cashflow-min-occurrences"
                type="number"
                min={2}
                max={12}
                value={settings.bank_statement_min_occurrences}
                onChange={(event) => updateSetting("bank_statement_min_occurrences", Number(event.target.value))}
                disabled={isLoading || saveMutation.isPending || !settings.include_bank_statement_patterns}
              />
            </div>
          </div>

          <div className="space-y-2">
            <Label>{t("settings.cashflow.intervals")}</Label>
            <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
              {intervalOptions.map((option) => (
                <label key={option.value} className="flex items-center gap-2 rounded border p-3 text-sm">
                  <Checkbox
                    checked={settings.bank_statement_intervals.includes(option.value)}
                    onCheckedChange={(checked) => toggleInterval(option.value, checked === true)}
                    disabled={isLoading || saveMutation.isPending || !settings.include_bank_statement_patterns}
                  />
                  {t(option.labelKey)}
                </label>
              ))}
            </div>
          </div>

          <div className="grid gap-4 md:grid-cols-2">
            <div className="space-y-2">
              <Label htmlFor="cashflow-inflow-categories">{t("settings.cashflow.credit_categories")}</Label>
              <ProfessionalInput
                id="cashflow-inflow-categories"
                value={inflowCategories}
                onChange={(event) => setInflowCategories(event.target.value)}
                placeholder={t("settings.cashflow.credit_example")}
                disabled={isLoading || saveMutation.isPending || !settings.include_bank_statement_patterns}
              />
            </div>
            <div className="space-y-2">
              <Label htmlFor="cashflow-outflow-categories">{t("settings.cashflow.debit_categories")}</Label>
              <ProfessionalInput
                id="cashflow-outflow-categories"
                value={outflowCategories}
                onChange={(event) => setOutflowCategories(event.target.value)}
                placeholder={t("settings.cashflow.debit_example")}
                disabled={isLoading || saveMutation.isPending || !settings.include_bank_statement_patterns}
              />
            </div>
          </div>

          <div className="flex justify-end">
            <ProfessionalButton
              onClick={() => saveMutation.mutate(draft)}
              disabled={isLoading || saveMutation.isPending}
              className="gap-2"
            >
              <Save className="h-4 w-4" />
              {saveMutation.isPending ? t("common.saving") : t("settings.cashflow.save")}
            </ProfessionalButton>
          </div>
        </ProfessionalCardContent>
      </ProfessionalCard>
      </div>
      )}
    </FeatureGate>
  );
};

const SourceToggle: React.FC<{
  icon: React.ReactNode;
  title: string;
  description: string;
  checked: boolean;
  disabled?: boolean;
  onCheckedChange: (checked: boolean) => void;
}> = ({ icon, title, description, checked, disabled, onCheckedChange }) => (
  <div className="rounded-xl border border-border/50 bg-muted/20 p-4">
    <div className="flex items-start justify-between gap-4">
      <div className="flex gap-3">
        <div className="mt-0.5 text-primary">{icon}</div>
        <div className="space-y-1">
          <p className="font-medium text-foreground">{title}</p>
          <p className="text-sm text-muted-foreground">{description}</p>
        </div>
      </div>
      <Switch aria-label={title} checked={checked} onCheckedChange={onCheckedChange} disabled={disabled} />
    </div>
  </div>
);

export default CashFlowSettingsTab;
