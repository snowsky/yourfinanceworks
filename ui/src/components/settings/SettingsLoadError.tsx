import React from "react";
import { useTranslation } from "react-i18next";
import { ProfessionalButton } from "@/components/ui/professional-button";

/** Shown instead of a form whose saved values failed to load, so blanks or defaults can't be saved over them. */
export const SettingsLoadError: React.FC<{ onRetry: () => void }> = ({ onRetry }) => {
  const { t } = useTranslation();
  return (
    <div className="space-y-3 py-4">
      <p role="alert">{t("settings.load_failed")}</p>
      <ProfessionalButton variant="outline" onClick={onRetry}>{t("common.retry")}</ProfessionalButton>
    </div>
  );
};
