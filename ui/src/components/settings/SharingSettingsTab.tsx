import React, { useEffect, useState } from "react";
import { Loader2, Share2 } from "lucide-react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useSettingsDraft } from "@/hooks/useSettingsDraft";
import { useTranslation } from "react-i18next";
import { toast } from "sonner";
import {
  ProfessionalCard,
  ProfessionalCardContent,
  ProfessionalCardHeader,
  ProfessionalCardTitle,
} from "@/components/ui/professional-card";
import { SettingsLoadError } from "./SettingsLoadError";
import { ProfessionalButton } from "@/components/ui/professional-button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Switch } from "@/components/ui/switch";
import { settingsApi, type ShareAccessType, type SharingSettings } from "@/lib/api";

interface SharingSettingsTabProps {
  isAdmin: boolean;
}

const DEFAULT_SHARING_SETTINGS: SharingSettings = {
  default_access_type: "public",
  default_expiration_hours: 24,
  allow_public_links: true,
  allow_password_links: true,
  allow_question_links: true,
  default_one_time: false,
  require_expiration: true,
};

export const SharingSettingsTab: React.FC<SharingSettingsTabProps> = ({ isAdmin }) => {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const [sharingSettings, setSharingSettings] = useState<SharingSettings>(DEFAULT_SHARING_SETTINGS);
  const { load, markSaved } = useSettingsDraft(sharingSettings);

  const { data: settings, isLoading, isError, refetch } = useQuery({
    queryKey: ["settings"],
    queryFn: () => settingsApi.getSettings(),
    enabled: isAdmin,
  });

  useEffect(() => {
    if (settings) {
      load({ ...DEFAULT_SHARING_SETTINGS, ...settings.sharing_settings }, setSharingSettings);
    }
  }, [settings, load]);

  const updateSettingsMutation = useMutation({
    mutationFn: (data: SharingSettings) => settingsApi.updateSettings({ sharing_settings: data }),
    onSuccess: (_result, submitted) => {
      toast.success(t('settings.sharing.saved'));
      markSaved(submitted);
      queryClient.invalidateQueries({ queryKey: ["settings"] });
    },
    onError: (error) => {
      console.error("Failed to save sharing settings:", error);
      toast.error(t('settings.sharing.save_failed'));
    },
  });

  const setValue = <K extends keyof SharingSettings>(key: K, value: SharingSettings[K]) => {
    setSharingSettings((prev) => ({ ...prev, [key]: value }));
  };

  const accessOptions = [
    { value: "public" as const, label: t('settings.sharing.access_public'), enabled: sharingSettings.allow_public_links },
    { value: "password" as const, label: t('settings.sharing.password'), enabled: sharingSettings.allow_password_links },
    { value: "question" as const, label: t('settings.sharing.question'), enabled: sharingSettings.allow_question_links },
  ];

  const handleMethodToggle = (key: keyof Pick<SharingSettings, "allow_public_links" | "allow_password_links" | "allow_question_links">, checked: boolean) => {
    const next = { ...sharingSettings, [key]: checked };
    const defaultStillAllowed =
      (next.default_access_type === "public" && next.allow_public_links) ||
      (next.default_access_type === "password" && next.allow_password_links) ||
      (next.default_access_type === "question" && next.allow_question_links);

    if (!defaultStillAllowed) {
      const fallback = accessOptions.find((option) => {
        if (option.value === "public") return key === "allow_public_links" ? checked : sharingSettings.allow_public_links;
        if (option.value === "password") return key === "allow_password_links" ? checked : sharingSettings.allow_password_links;
        return key === "allow_question_links" ? checked : sharingSettings.allow_question_links;
      });
      next.default_access_type = fallback?.value ?? "public";
      if (!fallback) {
        next.allow_public_links = true;
      }
    }
    setSharingSettings(next);
  };

  const handleSave = () => {
    if (!isAdmin) return;
    if (sharingSettings.require_expiration && sharingSettings.default_expiration_hours === 0) {
      toast.error(t('settings.sharing.expiration_required'));
      return;
    }
    updateSettingsMutation.mutate(sharingSettings);
  };

  if (isError && !settings) return <SettingsLoadError onRetry={() => void refetch()} />;

  if (isLoading) {
    return (
      <div className="flex justify-center py-12">
        <Loader2 className="h-10 w-10 animate-spin text-primary" />
      </div>
    );
  }

  return (
    <div className="space-y-6">
      <ProfessionalCard variant="elevated">
        <ProfessionalCardHeader>
          <ProfessionalCardTitle className="text-base font-semibold flex items-center gap-2">
            <Share2 className="w-4 h-4 text-primary" />
            {t('settings.sharing.defaults_title')}
          </ProfessionalCardTitle>
        </ProfessionalCardHeader>
        <ProfessionalCardContent className="space-y-6">
          <div className="grid grid-cols-1 gap-6 md:grid-cols-2">
            <div className="space-y-2">
              <Label htmlFor="default-access">{t('settings.sharing.default_access')}</Label>
              <Select
                value={sharingSettings.default_access_type}
                onValueChange={(value) => setValue("default_access_type", value as ShareAccessType)}
              >
                <SelectTrigger id="default-access">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {accessOptions.filter((option) => option.enabled).map((option) => (
                    <SelectItem key={option.value} value={option.value}>{option.label}</SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            <div className="space-y-2">
              <Label htmlFor="default-expiration">{t('settings.sharing.expiration_hours')}</Label>
              <Input
                id="default-expiration"
                type="number"
                min={sharingSettings.require_expiration ? 1 : 0}
                max={8760}
                value={sharingSettings.default_expiration_hours}
                onChange={(event) => setValue("default_expiration_hours", Number(event.target.value))}
              />
            </div>
          </div>

          <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
            <div className="flex items-center justify-between rounded-md border p-3">
              <div>
                <Label htmlFor="default-one-time">{t('settings.sharing.one_time')}</Label>
                <p className="text-xs text-muted-foreground">{t('settings.sharing.one_time_hint')}</p>
              </div>
              <Switch id="default-one-time" checked={sharingSettings.default_one_time} onCheckedChange={(checked) => setValue("default_one_time", checked)} />
            </div>
            <div className="flex items-center justify-between rounded-md border p-3">
              <div>
                <Label htmlFor="require-expiration">{t('settings.sharing.require_expiration')}</Label>
                <p className="text-xs text-muted-foreground">{t('settings.sharing.require_expiration_hint')}</p>
              </div>
              <Switch id="require-expiration" checked={sharingSettings.require_expiration} onCheckedChange={(checked) => setValue("require_expiration", checked)} />
            </div>
          </div>
        </ProfessionalCardContent>
      </ProfessionalCard>

      <ProfessionalCard variant="elevated">
        <ProfessionalCardHeader>
          <ProfessionalCardTitle className="text-base font-semibold">{t('settings.sharing.methods_title')}</ProfessionalCardTitle>
        </ProfessionalCardHeader>
        <ProfessionalCardContent className="grid grid-cols-1 gap-4 md:grid-cols-3">
          <div className="flex items-center justify-between rounded-md border p-3">
            <Label htmlFor="allow-public">{t('settings.sharing.public_link')}</Label>
            <Switch id="allow-public" checked={sharingSettings.allow_public_links} onCheckedChange={(checked) => handleMethodToggle("allow_public_links", checked)} />
          </div>
          <div className="flex items-center justify-between rounded-md border p-3">
            <Label htmlFor="allow-password">{t('settings.sharing.password')}</Label>
            <Switch id="allow-password" checked={sharingSettings.allow_password_links} onCheckedChange={(checked) => handleMethodToggle("allow_password_links", checked)} />
          </div>
          <div className="flex items-center justify-between rounded-md border p-3">
            <Label htmlFor="allow-question">{t('settings.sharing.question')}</Label>
            <Switch id="allow-question" checked={sharingSettings.allow_question_links} onCheckedChange={(checked) => handleMethodToggle("allow_question_links", checked)} />
          </div>
        </ProfessionalCardContent>
      </ProfessionalCard>

      <div className="flex justify-end">
        <ProfessionalButton onClick={handleSave} loading={updateSettingsMutation.isPending} variant="gradient" size="lg">
          {t('settings.save_changes')}
        </ProfessionalButton>
      </div>
    </div>
  );
};
