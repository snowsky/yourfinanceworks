import React, { useState, useEffect } from 'react';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from "react-i18next";
import {
  ProfessionalCard,
  ProfessionalCardContent,
  ProfessionalCardHeader,
  ProfessionalCardTitle,
} from '@/components/ui/professional-card';
import { ProfessionalButton } from '@/components/ui/professional-button';
import { Label } from '@/components/ui/label';
import { Badge } from '@/components/ui/badge';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
  AlertDialogTrigger,
} from '@/components/ui/alert-dialog';
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select';
import { Loader2, CheckCircle2, XCircle, AlertTriangle, Key, Calendar, Shield, ExternalLink, Activity, Info, Lock, User, List, Clock, Plus, Building2, Globe, RefreshCcw, Copy } from 'lucide-react';
import { toast } from 'sonner';
import { api } from '@/lib/api';
import { useFeatures } from '@/contexts/FeatureContext';
import { cn } from '@/lib/utils';

interface LicenseInfo {
  installation_id: string;
  license_status: string;
  usage_type: string;
  usage_type_selected: boolean;
  is_licensed: boolean;
  is_personal: boolean;
  is_trial: boolean;
  license_type: string | null;
  license_scope: string | null;
  trial_info: {
    is_trial: boolean;
    trial_active: boolean;
    trial_start_date: string | null;
    trial_end_date: string | null;
    days_remaining: number;
    in_grace_period: boolean;
    grace_period_end: string | null;
  };
  license_info: {
    activated_at: string | null;
    expires_at: string | null;
    customer_email: string | null;
    customer_name: string | null;
    organization_name: string | null;
    max_tenants: number | null;
  } | null;
  global_license_info: {
    activated_at: string | null;
    expires_at: string | null;
    customer_email: string | null;
    customer_name: string | null;
    organization_name: string | null;
    max_tenants: number | null;
  } | null;
  effective_source: 'local' | 'global' | 'none';
  enabled_features: string[];
  has_all_features: boolean;
  is_exempt_from_global_license: boolean;
  custom_installation_id: string | null;
  original_installation_id: string | null;
}

interface FeatureInfo {
  id: string;
  name: string;
  description: string;
  category: string;
  enabled: boolean;
}

export const LicenseManagementTab: React.FC = () => {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const [showDeactivateDialog, setShowDeactivateDialog] = useState(false);
  const [showCreateConfirmDialog, setShowCreateConfirmDialog] = useState(false);
  const [showRegenerateDialog, setShowRegenerateDialog] = useState(false);
  const [licenseKey, setLicenseKey] = useState('');
  const [isEditingInstallationId, setIsEditingInstallationId] = useState(false);
  const [tempInstallationId, setTempInstallationId] = useState('');
  const { refetch: refetchFeaturesContext } = useFeatures();

  // Queries
  const { data: licenseStatus = null, isLoading: loadingStatus } = useQuery<LicenseInfo>({
    queryKey: ['license-status'],
    queryFn: () => api.get<LicenseInfo>('/license/status'),
  });

  const { data: featuresData = { features: [] }, isLoading: loadingFeatures } = useQuery<{ features: FeatureInfo[] }>({
    queryKey: ['license-features'],
    queryFn: () => api.get<{ features: FeatureInfo[] }>('/license/features'),
  });

  const features = (featuresData.features || [])
    .filter(feature => !feature.id.includes('tax') && !feature.name.toLowerCase().includes('tax service integration'))
    .map(feature => {
      const enabledFeatureIds = licenseStatus?.enabled_features || [];
      const hasAllFeatures = licenseStatus?.has_all_features || enabledFeatureIds.includes('all');
      let featureEnabled = enabledFeatureIds.includes(feature.id);
      return {
        ...feature,
        enabled: hasAllFeatures || featureEnabled
      };
    });

  // Mutations
  const activateMutation = useMutation({
    mutationFn: (key: string) => api.post<{ success: boolean; message: string }>('/license/activate', { license_key: key }),
    onSuccess: (response) => {
      if (response.success) {
        toast.success(t('settings.license.activate.success'));
        setLicenseKey('');
        queryClient.invalidateQueries({ queryKey: ['license-status'] });
        queryClient.invalidateQueries({ queryKey: ['license-features'] });
        refetchFeaturesContext();
      } else {
        toast.error(response.message || t('settings.license.activate.error'));
      }
    },
    onError: (error: any) => {
      console.error('Failed to activate license:', error);
      toast.error(error.message || t('settings.license.activate.error'));
    }
  });

  const deactivateMutation = useMutation({
    mutationFn: () => api.post<{ success: boolean; message: string }>('/license/deactivate'),
    onSuccess: (response) => {
      if (response.success) {
        toast.success(t('settings.license.status.deactivateSuccess'));
        queryClient.invalidateQueries({ queryKey: ['license-status'] });
        queryClient.invalidateQueries({ queryKey: ['license-features'] });
        refetchFeaturesContext();
        setShowDeactivateDialog(false);
      } else {
        toast.error(response.message || t('settings.license.status.deactivateError'));
      }
    },
    onError: (error: any) => {
      console.error('Failed to deactivate license:', error);
      toast.error(error.message || t('settings.license.status.deactivateError'));
    }
  });

  const regenerateIdMutation = useMutation({
    mutationFn: () => api.post<{ success: boolean; message: string; installation_id: string }>('/license/regenerate-id'),
    onSuccess: (response) => {
      if (response.success) {
        toast.success(t('settings.license.ui.id_regenerated'));
        queryClient.invalidateQueries({ queryKey: ['license-status'] });
        setShowRegenerateDialog(false);
      } else {
        toast.error(response.message || t('settings.license.ui.regenerate_failed'));
      }
    },
    onError: (error: any) => {
      console.error('Failed to regenerate ID:', error);
      toast.error(error.message || t('settings.license.ui.regenerate_failed'));
    }
  });

  const switchModeMutation = useMutation({
    mutationFn: (mode: string) => api.post<{ success: boolean; message: string }>('/license/switch-mode', { mode }),
    onSuccess: (response) => {
      if (response.success) {
        toast.success(response.message);
        queryClient.invalidateQueries({ queryKey: ['license-status'] });
      } else {
        toast.error(response.message || t('settings.license.ui.switch_failed'));
      }
    },
    onError: (error: any) => {
      console.error('Failed to switch mode:', error);
      toast.error(error.message || t('settings.license.ui.switch_failed'));
    }
  });

  const updateInstallationIdMutation = useMutation({
    mutationFn: (newId: string) => api.post<{ success: boolean; message: string }>('/license/update-installation-id', { installation_id: newId }),
    onSuccess: (response) => {
      if (response.success) {
        toast.success(t('settings.license.ui.id_updated'));
        queryClient.invalidateQueries({ queryKey: ['license-status'] });
        setIsEditingInstallationId(false);
        setTempInstallationId('');
      } else {
        toast.error(response.message || t('settings.license.ui.update_failed'));
      }
    },
    onError: (error: any) => {
      console.error('Failed to update Installation ID:', error);
      toast.error(error.message || t('settings.license.ui.update_failed'));
    }
  });

  const handleActivateLicense = () => {
    if (!licenseKey.trim()) {
      toast.error(t('settings.license.activate.enterKey'));
      return;
    }
    activateMutation.mutate(licenseKey.trim());
  };

  const handleDeactivateLicense = () => {
    setShowDeactivateDialog(true);
  };

  const confirmDeactivateLicense = () => {
    deactivateMutation.mutate();
  };

  const handleCreateNewLicense = async () => {
    try {
      console.log('=== Creating New License Session ===');

      // Get public key content, installation ID, and license request URL from API
      const licenseRequestData = await api.get<{
        public_key: string;
        installation_id: string;
        license_request_url: string;
      }>('/license/license-request-data');

      const publicKey = licenseRequestData.public_key;
      const installationId = licenseRequestData.installation_id;
      const baseUrl = licenseRequestData.license_request_url || 'https://www.yourfinanceworks.com';

      // Base64 encode the public key for URL safety
      const encodedPublicKey = btoa(publicKey);

      // Create URL with encoded public key and installation ID
      const landingUrl = `${baseUrl}/license-keys?transfer=true&key=${encodeURIComponent(encodedPublicKey)}&installation_id=${encodeURIComponent(installationId)}`;

      window.open(landingUrl, '_blank');

      toast.success(t('settings.license.opening_site'));

    } catch (error: any) {
      console.error('Failed to fetch license request data:', error);
      const errorMessage = error.response?.data?.detail || error.message ||
        t('settings.license.public_key_error');
      toast.error(errorMessage);
    }
  };

  const handleCopyPublicKey = async () => {
    try {
      const licenseRequestData = await api.get<{
        public_key: string;
      }>('/license/license-request-data');

      const publicKey = licenseRequestData.public_key;

      if (!publicKey) {
        toast.error(t('settings.license.public_key_not_found'));
        return;
      }

      await navigator.clipboard.writeText(publicKey);
      toast.success(t('settings.license.public_key_copied'));
    } catch (error: any) {
      console.error('Failed to copy public key:', error);
      const errorMessage = error.response?.data?.detail || error.message ||
        t('settings.license.public_key_error');
      toast.error(errorMessage);
    }
  };

  const loading = loadingStatus || loadingFeatures;
  const activating = activateMutation.isPending;
  const deactivating = deactivateMutation.isPending;
  const regenerating = regenerateIdMutation.isPending;
  const switchModePending = switchModeMutation.isPending;
  const updatingInstallationId = updateInstallationIdMutation.isPending;
  const licenseInfo = licenseStatus;

  const handleModeChange = (value: string) => {
    switchModeMutation.mutate(value);
  };

  const handleRegenerateId = () => {
    regenerateIdMutation.mutate();
  };

  const handleEditInstallationId = () => {
    const uuid = crypto.randomUUID();
    setTempInstallationId(uuid);
    setIsEditingInstallationId(true);
  };

  const handleSaveInstallationId = () => {
    if (!tempInstallationId.trim()) {
      toast.error(t('settings.license.ui.id_empty'));
      return;
    }
    
    // Basic UUID validation (optional but recommended)
    const uuidRegex = /^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;
    if (!uuidRegex.test(tempInstallationId.trim())) {
      toast.error(t('settings.license.ui.id_invalid'));
      return;
    }

    updateInstallationIdMutation.mutate(tempInstallationId.trim());
  };

  const handleCancelEditInstallationId = () => {
    setIsEditingInstallationId(false);
    setTempInstallationId('');
  };

  const getLicenseStatusBadge = () => {
    if (!licenseInfo) return null;

    if (licenseInfo.license_status === 'expired') {
      return <Badge variant="destructive" className="ml-2 shadow-sm">{t('settings.license.badges.expired')}</Badge>;
    }

    if (licenseInfo.is_licensed) {
      const daysRemaining = getLicenseDaysRemaining();
      if (daysRemaining <= 0) {
        return <Badge variant="destructive" className="ml-2 shadow-sm">{t('settings.license.badges.expired')}</Badge>;
      }
      if (daysRemaining <= 30) {
        return <Badge variant="outline" className="ml-2 border-warning/30 text-warning bg-warning/10 shadow-sm">{t('settings.license.badges.expiringSoon')}</Badge>;
      }
      return <Badge variant="default" className="ml-2 bg-success hover:bg-success/90 shadow-sm">{t('settings.license.badges.active')}</Badge>;
    }

    if (licenseInfo.trial_info.trial_active) {
      const daysRemaining = licenseInfo.trial_info.days_remaining;
      if (daysRemaining <= 0) {
        return <Badge variant="destructive" className="ml-2 shadow-sm">{t('settings.license.badges.trialExpired')}</Badge>;
      }
      if (daysRemaining <= 7) {
        return <Badge variant="outline" className="ml-2 border-warning/30 text-warning bg-warning/10 shadow-sm">{t('settings.license.badges.trialEndingSoon')}</Badge>;
      }
      return <Badge variant="secondary" className="ml-2 bg-primary/10 text-primary hover:bg-primary/20 shadow-sm">{t('settings.license.badges.trialActive')}</Badge>;
    }

    if (licenseInfo.is_personal) {
      return <Badge variant="default" className="ml-2 bg-primary hover:bg-primary/90 shadow-sm">{t('settings.license.badges.personalUse')}</Badge>;
    }

    return <Badge variant="outline" className="ml-2 bg-muted/50">{t('settings.license.badges.noLicense')}</Badge>;
  };

  const formatDate = (dateString?: string) => {
    if (!dateString) return 'N/A';
    return new Date(dateString).toLocaleDateString('en-US', {
      year: 'numeric',
      month: 'long',
      day: 'numeric',
    });
  };

  const getLicenseDaysRemaining = (): number => {
    if (!licenseInfo?.is_licensed) {
      return 0;
    }

    // Use effective source for expiration date
    const activeInfo = (licenseInfo as any).effective_source === 'global'
      ? licenseInfo.global_license_info
      : licenseInfo.license_info;

    if (!activeInfo || !activeInfo.expires_at) {
      return 9999;
    }
    const expiresAt = new Date(activeInfo.expires_at);
    const now = new Date();
    const daysRemaining = Math.ceil((expiresAt.getTime() - now.getTime()) / (1000 * 60 * 60 * 24));
    return Math.max(0, daysRemaining);
  };

  const groupFeaturesByCategory = () => {
    const grouped: Record<string, FeatureInfo[]> = {};
    features.forEach(feature => {
      if (!grouped[feature.category]) {
        grouped[feature.category] = [];
      }
      grouped[feature.category].push(feature);
    });
    return grouped;
  };

  if (loading) {
    return (
      <div className="flex items-center justify-center p-12">
        <Loader2 className="h-8 w-8 animate-spin text-primary" />
      </div>
    );
  }

  const groupedFeatures = groupFeaturesByCategory();
  const licenseDaysRemaining = getLicenseDaysRemaining();
  const showWarning = licenseInfo && (
    (licenseInfo.trial_info.trial_active && licenseInfo.trial_info.days_remaining <= 7) ||
    (licenseInfo.is_licensed && licenseDaysRemaining <= 30) ||
    licenseInfo.trial_info.in_grace_period
  );

  return (
    <div className="space-y-8 animate-in fade-in slide-in-from-bottom-4 duration-500">
      {/* Warning Banner */}
      {showWarning && (
        <Alert variant={licenseInfo.trial_info.in_grace_period || (licenseInfo.trial_info.trial_active && licenseInfo.trial_info.days_remaining <= 0) || (licenseInfo.is_licensed && licenseDaysRemaining <= 0) ? 'destructive' : 'default'} className="border-warning/30 bg-warning/10 shadow-md">
          <AlertTriangle className="h-4 w-4 text-warning" />
          <AlertTitle className="text-warning font-semibold">{t('settings.license.warnings.actionRequired')}</AlertTitle>
          <AlertDescription className="text-warning">
            {licenseInfo.trial_info.in_grace_period && (
              <p>{t('settings.license.warnings.gracePeriod')}</p>
            )}
            {licenseInfo.trial_info.trial_active && licenseInfo.trial_info.days_remaining <= 0 && (
              <p>{t('settings.license.warnings.trialEnded')}</p>
            )}
            {licenseInfo.trial_info.trial_active && licenseInfo.trial_info.days_remaining > 0 && licenseInfo.trial_info.days_remaining <= 7 && (
              <p>{t('settings.license.warnings.trialEnding', { days: licenseInfo.trial_info.days_remaining })}</p>
            )}
            {licenseInfo.is_licensed && !licenseInfo.trial_info.in_grace_period && licenseDaysRemaining <= 30 && licenseDaysRemaining > 0 && (
              <p>{t('settings.license.warnings.expiring', { days: licenseDaysRemaining })}</p>
            )}
            {licenseInfo.is_licensed && licenseDaysRemaining <= 0 && (
              <p>{t('settings.license.warnings.expired')}</p>
            )}
          </AlertDescription>
        </Alert>
      )}

      {/* License Status Card */}
      <ProfessionalCard variant="elevated">
        <ProfessionalCardHeader>
          <div className="flex flex-col md:flex-row md:items-center justify-between gap-4">
            <div>
              <ProfessionalCardTitle className="flex items-center text-xl">
                <Shield className="h-6 w-6 mr-3 text-primary" />
                {t('settings.license.status.title')}
                <div className="ml-2 transform scale-90 origin-left">
                  {getLicenseStatusBadge()}
                </div>
              </ProfessionalCardTitle>
              <p className="text-muted-foreground mt-1 ml-9">
                {t('settings.license.status.description')}
              </p>
            </div>
            {licenseInfo?.is_licensed && (
              <div className="flex flex-wrap gap-2">
                {licenseInfo.effective_source === 'local' && (
                  <AlertDialog open={showDeactivateDialog} onOpenChange={setShowDeactivateDialog}>
                    <AlertDialogTrigger asChild>
                      <ProfessionalButton variant="outline" size="sm" onClick={handleDeactivateLicense}>
                        <Lock className="h-3.5 w-3.5 mr-2 text-muted-foreground" />
                        {t('settings.license.status.deactivate')}
                      </ProfessionalButton>
                    </AlertDialogTrigger>
                    <AlertDialogContent>
                      <AlertDialogHeader>
                        <AlertDialogTitle>{t('settings.license.deactivateDialog.title')}</AlertDialogTitle>
                        <AlertDialogDescription>
                          {t('settings.license.deactivateDialog.description')}
                        </AlertDialogDescription>
                      </AlertDialogHeader>
                      <div className="bg-muted p-4 rounded-md my-3 border border-border/50">
                        <ul className="list-disc space-y-1 ml-4 text-sm">
                          <li>{t('settings.license.deactivateDialog.featureList.promptManagement')}</li>
                          <li>{t('settings.license.deactivateDialog.featureList.aiInvoiceProcessing')}</li>
                          <li>{t('settings.license.deactivateDialog.featureList.aiExpenseProcessing')}</li>
                          <li>{t('settings.license.deactivateDialog.featureList.advancedReporting')}</li>
                          <li>{t('settings.license.deactivateDialog.featureList.approvalWorkflows')}</li>
                          <li>{t('settings.license.deactivateDialog.featureList.allPremiumFeatures')}</li>
                        </ul>
                      </div>
                      <p className="font-medium text-foreground">{t('settings.license.deactivateDialog.reactivateNote')}</p>
                      <AlertDialogFooter>
                        <AlertDialogCancel>{t('settings.license.deactivateDialog.cancel')}</AlertDialogCancel>
                        <AlertDialogAction onClick={confirmDeactivateLicense} disabled={deactivating} className="bg-destructive text-destructive-foreground hover:bg-destructive/90">
                          {deactivating ? (
                            <>
                              <Loader2 className="mr-2 h-4 w-4 animate-spin" />
                              {t('settings.license.deactivateDialog.deactivating')}
                            </>
                          ) : (
                            t('settings.license.deactivateDialog.confirmButton')
                          )}
                        </AlertDialogAction>
                      </AlertDialogFooter>
                    </AlertDialogContent>
                  </AlertDialog>
                )}
                <AlertDialog open={showCreateConfirmDialog} onOpenChange={setShowCreateConfirmDialog}>
                  <div className="flex flex-wrap gap-2">
                    <ProfessionalButton
                      variant="outline"
                      size="sm"
                      onClick={handleCopyPublicKey}
                    >
                      <Copy className="h-4 w-4 mr-2" />
                      {t('settings.license.copy_public_key')}
                    </ProfessionalButton>
                    <AlertDialogTrigger asChild>
                      <ProfessionalButton
                        variant="gradient"
                        size="sm"
                      >
                        <Plus className="h-4 w-4 mr-2" />
                        {t('settings.license.create_new')}
                      </ProfessionalButton>
                    </AlertDialogTrigger>
                  </div>
                  <AlertDialogContent>
                    <AlertDialogHeader>
                      <AlertDialogTitle>{t('settings.license.confirm_title')}</AlertDialogTitle>
                      <AlertDialogDescription>
                        {t('settings.license.confirm_description')}
                      </AlertDialogDescription>
                    </AlertDialogHeader>
                    <AlertDialogFooter>
                      <AlertDialogCancel>{t('settings.license.cancel')}</AlertDialogCancel>
                      <AlertDialogAction onClick={handleCreateNewLicense} className="bg-primary text-primary-foreground">
                        {t('settings.license.confirm_action')}
                      </AlertDialogAction>
                    </AlertDialogFooter>
                  </AlertDialogContent>
                </AlertDialog>
              </div>
            )}
            {!licenseInfo?.is_licensed && (
              <div className="flex flex-wrap items-center gap-2">
                <ProfessionalButton
                  variant="outline"
                  size="sm"
                  onClick={handleCopyPublicKey}
                >
                  <Copy className="h-4 w-4 mr-2" />
                  {t('settings.license.copy_public_key')}
                </ProfessionalButton>
                <AlertDialog open={showCreateConfirmDialog} onOpenChange={setShowCreateConfirmDialog}>
                  <AlertDialogTrigger asChild>
                    <ProfessionalButton
                      variant="gradient"
                      size="sm"
                    >
                      <Plus className="h-4 w-4 mr-2" />
                      {t('settings.license.create_new')}
                    </ProfessionalButton>
                  </AlertDialogTrigger>
                  <AlertDialogContent>
                    <AlertDialogHeader>
                      <AlertDialogTitle>{t('settings.license.confirm_title')}</AlertDialogTitle>
                      <AlertDialogDescription>
                        {t('settings.license.confirm_description')}
                      </AlertDialogDescription>
                    </AlertDialogHeader>
                    <AlertDialogFooter>
                      <AlertDialogCancel>{t('settings.license.cancel')}</AlertDialogCancel>
                      <AlertDialogAction onClick={handleCreateNewLicense} className="bg-primary text-primary-foreground">
                        {t('settings.license.confirm_action')}
                      </AlertDialogAction>
                    </AlertDialogFooter>
                  </AlertDialogContent>
                </AlertDialog>
              </div>
            )}
          </div>
        </ProfessionalCardHeader>
        <ProfessionalCardContent className="space-y-6">
          <div className="grid grid-cols-1 md:grid-cols-2 gap-6 bg-muted/20 p-6 rounded-xl border border-border/50">
            <div className="space-y-2">
              <Label className="text-xs uppercase tracking-wider text-muted-foreground font-semibold flex items-center gap-1.5">
                <Key className="h-3.5 w-3.5" />
                {t('settings.license.status.installationId')}
              </Label>
              <div className="flex flex-wrap items-center gap-2">
                {isEditingInstallationId ? (
                  <div className="flex flex-wrap items-center gap-2 flex-1">
                    <input
                      type="text"
                      value={tempInstallationId}
                      onChange={(e) => setTempInstallationId(e.target.value)}
                      placeholder={t('settings.license.ui.uuid_placeholder')}
                      className="font-mono text-sm flex-1 min-w-[300px] px-3 py-1.5 border border-input bg-background rounded-md shadow-sm focus:outline-none focus:ring-2 focus:ring-ring focus:border-ring"
                      disabled={updatingInstallationId}
                    />
                    <ProfessionalButton
                      variant="default"
                      size="sm"
                      className="h-8"
                      onClick={handleSaveInstallationId}
                      disabled={updatingInstallationId}
                      loading={updatingInstallationId}
                    >
                      {t('common.save')}
                    </ProfessionalButton>
                    <ProfessionalButton
                      variant="outline"
                      size="sm"
                      className="h-8"
                      onClick={handleCancelEditInstallationId}
                      disabled={updatingInstallationId}
                    >
                      {t('common.cancel')}
                    </ProfessionalButton>
                  </div>
                ) : (
                  <>
                    <code className="text-sm font-mono bg-background border border-border px-3 py-1.5 rounded-md shadow-sm select-all">
                      {licenseInfo?.installation_id || 'N/A'}
                    </code>
                    <ProfessionalButton
                      variant="ghost"
                      size="sm"
                      className="h-8 px-2 hover:bg-muted"
                      onClick={() => {
                        if (licenseInfo?.installation_id) {
                          navigator.clipboard.writeText(licenseInfo.installation_id);
                          toast.success(t('settings.license.ui.id_copied'));
                        }
                      }}
                      title={t('settings.license.ui.copy_id')}
                    >
                      <Copy className="h-3.5 w-3.5" />
                    </ProfessionalButton>
                    <ProfessionalButton
                      variant="outline"
                      size="sm"
                      className="h-8 shadow-sm border-primary/30 bg-primary/10 text-primary hover:bg-primary/20"
                      onClick={handleEditInstallationId}
                      title={t('settings.license.ui.generate_uuid_hint')}
                    >
                      <Plus className="h-3.5 w-3.5 mr-2" />
                      {t('settings.license.ui.generate_uuid')}
                    </ProfessionalButton>
                  </>
                )}
                {licenseInfo?.is_exempt_from_global_license && (
                  <div className="flex items-center gap-2">
                    {/* Only show Dropdown if we have a Custom ID created */}
                    {licenseInfo?.custom_installation_id ? (
                      <Select
                        value={(licenseInfo as any)?.effective_source === 'global' ? 'global' : 'local'}
                        onValueChange={handleModeChange}
                        disabled={switchModePending}
                      >
                        <SelectTrigger className="w-[180px] h-8 text-xs">
                          <SelectValue placeholder={t('settings.license.ui.mode')} />
                        </SelectTrigger>
                        <SelectContent>
                          <SelectItem value="global">{t('settings.license.ui.mode_global')}</SelectItem>
                          <SelectItem value="local">{t('settings.license.ui.mode_local')}</SelectItem>
                        </SelectContent>
                      </Select>
                    ) : null}

                    {/* Regenerate ID Button - Show if no custom ID exists yet */}
                    {!licenseInfo?.custom_installation_id && (
                      <AlertDialog open={showRegenerateDialog} onOpenChange={setShowRegenerateDialog}>
                        <AlertDialogTrigger asChild>
                          <ProfessionalButton variant="outline" size="sm" className="h-8 shadow-sm border-primary/20 bg-primary/5 text-primary hover:bg-primary/10">
                            <RefreshCcw className="h-3.5 w-3.5 mr-2" />
                            {t('settings.license.ui.regenerate')}
                          </ProfessionalButton>
                        </AlertDialogTrigger>
                        <AlertDialogContent>
                          <AlertDialogHeader>
                            <AlertDialogTitle>{t('settings.license.ui.regenerate_title')}</AlertDialogTitle>
                            <AlertDialogDescription className="space-y-2">
                              <p>{t('settings.license.ui.exempt')}</p>
                              <p className="font-medium text-destructive">{t('settings.license.ui.once')}</p>
                              <p>{t('settings.license.ui.switch_trial')}</p>
                            </AlertDialogDescription>
                          </AlertDialogHeader>
                          <AlertDialogFooter>
                            <AlertDialogCancel>{t('common.cancel')}</AlertDialogCancel>
                            <AlertDialogAction onClick={handleRegenerateId} disabled={regenerating} className="bg-destructive text-destructive-foreground hover:bg-destructive/90">
                              {regenerating ? (
                                <>
                                  <Loader2 className="mr-2 h-4 w-4 animate-spin" />
                                  {t('settings.license.ui.generating')}
                                </>
                              ) : (
                                t('settings.license.ui.generate_switch')
                              )}
                            </AlertDialogAction>
                          </AlertDialogFooter>
                        </AlertDialogContent>
                      </AlertDialog>
                    )}
                    {(licenseInfo as any)?.effective_source === 'local' && licenseInfo?.custom_installation_id && (
                      <span className="text-xs text-muted-foreground italic ml-1">{t('settings.license.ui.custom_id')}</span>
                    )}
                  </div>
                )}
              </div>
            </div>

            <div className="space-y-2">
              <Label className="text-xs uppercase tracking-wider text-muted-foreground font-semibold flex items-center gap-1.5">
                <Activity className="h-3.5 w-3.5" />
                {t('settings.license.status.usageType')}
              </Label>
              <div className="text-sm font-medium px-3 py-1.5 bg-background border border-border rounded-md shadow-sm inline-block min-w-[120px]">
                {licenseInfo?.is_personal ? t('settings.license.ui.type_core') :
                  licenseInfo?.license_type === 'trial' ? t('settings.license.ui.type_trial') :
                    licenseInfo?.license_type === 'commercial' ? t('settings.license.ui.type_commercial') :
                      licenseInfo?.is_trial ? t('settings.license.ui.type_trial') :
                        licenseInfo?.is_licensed ? t('settings.license.ui.type_commercial') :
                          t('settings.license.ui.type_none')}
              </div>
            </div>

            <div className="space-y-2">
              <Label className="text-xs uppercase tracking-wider text-muted-foreground font-semibold flex items-center gap-1.5">
                <Shield className="h-3.5 w-3.5" />
                {t('settings.license.ui.source')}
              </Label>
              <div className="text-sm font-medium px-3 py-1.5 bg-background border border-border rounded-md shadow-sm inline-block">
                {(licenseInfo as any)?.effective_source === 'global' ? (
                  <span className="flex items-center text-primary">
                    <Building2 className="h-3 w-3 mr-1.5" />
                    {t('settings.license.ui.source_global')}
                  </span>
                ) : (
                  <span className="flex items-center">
                    <Globe className="h-3 w-3 mr-1.5" />
                    {licenseInfo?.license_scope === 'global' ? t('settings.license.ui.source_global') : t('settings.license.ui.source_local')}
                  </span>
                )}
              </div>
            </div>


            {licenseInfo?.trial_info.trial_active && (
              <>
                <div className="space-y-2">
                  <Label className="text-xs uppercase tracking-wider text-muted-foreground font-semibold flex items-center gap-1.5">
                    <Calendar className="h-3.5 w-3.5" />
                    {t('settings.license.status.trialPeriod')}
                  </Label>
                  <div className="text-sm font-medium px-3 py-1.5 bg-background border border-border rounded-md shadow-sm">
                    {formatDate(licenseInfo.trial_info.trial_start_date || undefined)} - {formatDate(licenseInfo.trial_info.trial_end_date || undefined)}
                  </div>
                </div>
                <div className="space-y-2">
                  <Label className="text-xs uppercase tracking-wider text-muted-foreground font-semibold flex items-center gap-1.5">
                    <Clock className="h-3.5 w-3.5" />
                    {t('settings.license.status.daysRemaining')}
                  </Label>
                  <div className="text-sm font-bold text-primary px-3 py-1.5 bg-primary/5 border border-primary/10 rounded-md">
                    {licenseInfo.trial_info.days_remaining} {t('settings.license.recurrence.days')}
                  </div>
                </div>
              </>
            )}

            {licenseInfo?.is_licensed && (
              <>
                {/* Dynamically get license data based on effective source */}
                {(() => {
                  const activeInfo = (licenseInfo as any).effective_source === 'global'
                    ? licenseInfo.global_license_info
                    : licenseInfo.license_info;

                  if (!activeInfo || !activeInfo.expires_at) return null;

                  return (
                    <>
                      <div className="space-y-2">
                        <Label className="text-xs uppercase tracking-wider text-muted-foreground font-semibold flex items-center gap-1.5">
                          <Calendar className="h-3.5 w-3.5" />
                          {t('settings.license.status.expiration')}
                        </Label>
                        <div className="text-sm font-medium flex items-center gap-2 px-3 py-1.5 bg-background border border-border rounded-md shadow-sm">
                          {formatDate(activeInfo.expires_at)}
                        </div>
                      </div>
                      {activeInfo.customer_name && (
                        <div className="space-y-2">
                          <Label className="text-xs uppercase tracking-wider text-muted-foreground font-semibold flex items-center gap-1.5">
                            <User className="h-3.5 w-3.5" />
                            {t('settings.license.status.licensedTo')}
                          </Label>
                          <div className="text-sm font-medium px-3 py-1.5 bg-background border border-border rounded-md shadow-sm text-ellipsis overflow-hidden whitespace-nowrap">
                            {activeInfo.customer_name}
                            {activeInfo.organization_name && ` (${activeInfo.organization_name})`}
                          </div>
                        </div>
                      )}
                      {activeInfo.max_tenants !== undefined && (
                        <div className="space-y-2">
                          <Label className="text-xs uppercase tracking-wider text-muted-foreground font-semibold flex items-center gap-1.5">
                            <Building2 className="h-3.5 w-3.5" />
                            {t('settings.license.status.maxTenants')}
                          </Label>
                          <div className="text-sm font-medium px-3 py-1.5 bg-background border border-border rounded-md shadow-sm">
                            {activeInfo.max_tenants || t('settings.license.ui.unlimited')}
                          </div>
                        </div>
                      )}
                    </>
                  );
                })()}
              </>
            )}
          </div>
        </ProfessionalCardContent>
      </ProfessionalCard>

      {/* License Activation Card */}
      {/* License Activation Card - Show if no local license, even if global is active */}
      {(!licenseInfo?.license_info || licenseInfo?.trial_info?.in_grace_period || (licenseInfo?.license_info?.expires_at && new Date(licenseInfo.license_info.expires_at) < new Date())) && (
        <ProfessionalCard variant="elevated" className="border-primary/20 shadow-lg shadow-primary/5">
          <ProfessionalCardHeader>
            <ProfessionalCardTitle className="flex items-center text-xl text-primary">
              <Key className="h-6 w-6 mr-3" />
              {t('settings.license.activate.title')}
            </ProfessionalCardTitle>
            <p className="text-muted-foreground mt-1 ml-9">
              {t('settings.license.activate.description')}
            </p>
          </ProfessionalCardHeader>
          <ProfessionalCardContent className="space-y-6">
            <Label htmlFor="license-key" className="ml-9">{t('settings.license.activate.key_label')}</Label>
            <div className="!mt-2 flex flex-wrap gap-3 items-start max-w-xl ml-9">
              <textarea
                id="license-key"
                placeholder={t('settings.license.activate.keyPlaceholder')}
                value={licenseKey}
                onChange={(e) => setLicenseKey(e.target.value)}
                disabled={activating}
                className="font-mono min-w-0 flex-1 basis-56 min-h-[80px] px-3 py-2 text-sm border border-input bg-background rounded-md shadow-sm resize-y focus:outline-none focus:ring-2 focus:ring-ring focus:border-ring disabled:cursor-not-allowed disabled:opacity-50"
              />

              <ProfessionalButton
                onClick={() => handleActivateLicense()}
                disabled={activating || !licenseKey.trim()}
                loading={activating}
                className="flex-none"
              >
                {t('settings.license.activate.button')}
              </ProfessionalButton>
            </div>
          </ProfessionalCardContent>
        </ProfessionalCard>
      )}

      {/* Features Card */}
      <ProfessionalCard variant="default">
        <ProfessionalCardHeader>
          <ProfessionalCardTitle className="flex items-center">
            <List className="h-5 w-5 mr-2 text-primary" />
            {t('settings.license.features.title')}
          </ProfessionalCardTitle>
          <p className="text-muted-foreground mt-1 ml-7">
            {t('settings.license.features.description')}
          </p>
        </ProfessionalCardHeader>
        <ProfessionalCardContent>
          <div className="space-y-8">
            {Object.entries(groupedFeatures).map(([category, categoryFeatures]) => (
              <div key={category} className="space-y-4">
                <h3 className="text-xs font-semibold text-muted-foreground uppercase tracking-wider flex items-center gap-2 border-b border-border/50 pb-2">
                  <div className="h-1.5 w-1.5 rounded-full bg-primary/50" />
                  {category}
                </h3>
                <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                  {categoryFeatures.map((feature) => (
                    <div
                      key={feature.id}
                      className={cn(
                        "flex items-start gap-3 p-4 rounded-xl border transition-[color,background-color,border-color,box-shadow,transform] motion-reduce:transition-none duration-200",
                        feature.enabled
                          ? "bg-card border-border/50 shadow-sm hover:shadow-md hover:border-primary/20"
                          : "bg-muted/30 border-transparent opacity-80"
                      )}
                    >
                      {feature.enabled ? (
                        <div className="mt-0.5 p-1 bg-success/10 text-success rounded-full">
                          <CheckCircle2 className="h-4 w-4" />
                        </div>
                      ) : (
                        <div className="mt-0.5 p-1 bg-muted text-muted-foreground rounded-full">
                          <XCircle className="h-4 w-4" />
                        </div>
                      )}
                      <div className="flex-1 min-w-0">
                        <div className="flex items-center gap-2">
                          <p className={`text-sm font-semibold ${feature.enabled ? 'text-foreground' : 'text-muted-foreground'}`}>
                            {feature.name}
                          </p>
                          {feature.enabled && (
                            <Badge variant="secondary" className="text-[10px] h-5 bg-primary/5 text-primary border-primary/10">{t('settings.license.features.enabled')}</Badge>
                          )}
                        </div>
                        <p className="text-xs text-muted-foreground mt-1 leading-relaxed">{feature.description}</p>
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            ))}
          </div>
        </ProfessionalCardContent>
      </ProfessionalCard>

      {/* Help Card */}
      <ProfessionalCard variant="minimal" className="bg-muted/10 border border-border/40">
        <ProfessionalCardContent className="p-6">
          <div className="flex flex-col md:flex-row items-center justify-between gap-6">
            <div className="flex items-start gap-4">
              <div className="p-3 bg-primary/10 text-primary rounded-xl">
                <Info className="h-6 w-6" />
              </div>
              <div>
                <h3 className="font-semibold text-base mb-1">{t('settings.license.help.title')}</h3>
                <p className="text-sm text-muted-foreground max-w-lg">
                  {t('settings.license.help.description')}
                </p>
              </div>
            </div>
            <div className="flex gap-3 w-full md:w-auto">
              <ProfessionalButton variant="outline" size="sm" asChild className="flex-1 md:flex-none">
                <a href="mailto:support@example.com">
                  {t('settings.license.help.contactSupport')}
                </a>
              </ProfessionalButton>
              <ProfessionalButton variant="outline" size="sm" asChild className="flex-1 md:flex-none">
                <a href="https://github.com/snowsky/yourfinanceworks/blob/main/docs/README.md" target="_blank" rel="noopener noreferrer">
                  <ExternalLink className="mr-2 h-4 w-4" />
                  {t('settings.license.help.documentation')}
                </a>
              </ProfessionalButton>
            </div>
          </div>
        </ProfessionalCardContent>
      </ProfessionalCard>
    </div>
  );
};
