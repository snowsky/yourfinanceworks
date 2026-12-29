import { useNavigate } from 'react-router-dom';
import React, { useState, useEffect } from 'react';
import { useTranslation } from 'react-i18next';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import {
  ProfessionalCard,
  ProfessionalCardContent,
  ProfessionalCardHeader,
  ProfessionalCardTitle,
  ProfessionalCardFooter,
  MetricCard
} from '@/components/ui/professional-card';
import { ProfessionalButton } from '@/components/ui/professional-button';
import { ProfessionalInput } from '@/components/ui/professional-input';
import { ProfessionalTextarea } from '@/components/ui/professional-textarea';
import { Label } from '@/components/ui/label';
import { Badge } from '@/components/ui/badge';
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogTrigger, DialogFooter, DialogDescription } from '@/components/ui/dialog';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Switch } from '@/components/ui/switch';
import { Copy, Key, Trash2, RotateCcw, Shield, Plus, Lock, Globe, Database, Activity, Calendar, Clock, LockKeyhole, CheckCircle2 } from 'lucide-react';
import { toast } from 'sonner';
import { api } from '@/lib/api';
import { FeatureGate } from '@/components/FeatureGate';
import { cn } from '@/lib/utils';

interface APIClient {
  id: number;
  client_id: string;
  client_name: string;
  client_description?: string;
  user_id: number;
  api_key_prefix: string;
  allowed_document_types: string[];
  max_transaction_amount?: number;
  rate_limit_per_minute: number;
  rate_limit_per_hour: number;
  rate_limit_per_day: number;
  allowed_ip_addresses?: string[];
  webhook_url?: string;
  has_webhook_secret?: boolean;
  is_active: boolean;
  is_sandbox: boolean;
  total_requests: number;
  total_transactions_submitted: number;
  last_used_at?: string;
  created_at: string;
  updated_at: string;
  custom_quotas?: {
    allowed_domains?: string[];
    rate_limit_per_minute?: number;
    rate_limit_per_hour?: number;
    rate_limit_per_day?: number;
  };
}

interface APIKeyCreateRequest {
  client_name: string;
  client_description?: string;
  allowed_document_types: string[];
  max_transaction_amount?: number;
  rate_limit_per_minute: number;
  rate_limit_per_hour: number;
  rate_limit_per_day: number;
  allowed_ip_addresses?: string[];
  webhook_url?: string;
  is_sandbox: boolean;
  expires_in_days?: number;
}

interface WebhookSecretResponse {
  client_id: string;
  webhook_secret: string;
}

interface APIKeyResponse {
  client_id: string;
  api_key: string;
  webhook_secret?: string;
  api_key_prefix: string;
  client_name: string;
  allowed_document_types: string[];
  rate_limits: {
    per_minute: number;
    per_hour: number;
    per_day: number;
  };
  expires_at?: string;
  created_at: string;
}

const DOCUMENT_TYPES = [
  { value: 'invoice', label: 'Invoices' },
  { value: 'expense', label: 'Expenses' },
  { value: 'statement', label: 'Statements' },
  { value: 'portfolio', label: 'Portfolio' },
];

const getDocumentTypes = (t: any) => [
  { value: 'invoice', label: t('settings.api_keys.invoice') },
  { value: 'expense', label: t('settings.api_keys.expense') },
  { value: 'statement', label: t('settings.api_keys.statement') },
  { value: 'portfolio', label: 'Portfolio' },
];

export const APIClientManagementTab: React.FC = () => {
  const navigate = useNavigate();
  const { t } = useTranslation();
  return (
    <FeatureGate
      feature="external_api"
      fallback={
        <ProfessionalCard variant="elevated" className="border-primary/30 bg-primary/10">
          <ProfessionalCardContent className="p-12 text-center">
            <div className="w-16 h-16 bg-primary/10 rounded-full flex items-center justify-center mx-auto mb-6 shadow-sm">
              <Key className="w-8 h-8 text-primary" />
            </div>
            <h3 className="text-2xl font-bold text-foreground mb-3">{t('settings.api_keys.business_license_required')}</h3>
            <p className="text-muted-foreground mb-8 max-w-lg mx-auto leading-relaxed">
              {t('settings.api_keys.business_license_description')}
            </p>
            <div className="bg-background/80 backdrop-blur-sm rounded-xl p-6 mb-8 max-w-lg mx-auto shadow-sm border border-border/50">
              <h4 className="font-semibold text-foreground mb-4 flex items-center gap-2">
                <Shield className="h-4 w-4 text-primary" />
                {t('settings.api_keys.with_business_license_you_get')}
              </h4>
              <ul className="text-left space-y-3 text-sm text-foreground/80">
                <li className="flex items-start">
                  <div className="mr-3 p-0.5 bg-success/10 rounded-full mt-0.5"><div className="w-2 h-2 bg-success rounded-full" /></div>
                  <span>{t('settings.api_keys.create_up_to_2_api_keys')}</span>
                </li>
                <li className="flex items-start">
                  <div className="mr-3 p-0.5 bg-success/10 rounded-full mt-0.5"><div className="w-2 h-2 bg-success rounded-full" /></div>
                  <span>{t('settings.api_keys.configurable_rate_limits')}</span>
                </li>
                <li className="flex items-start">
                  <div className="mr-3 p-0.5 bg-success/10 rounded-full mt-0.5"><div className="w-2 h-2 bg-success rounded-full" /></div>
                  <span>{t('settings.api_keys.webhook_notifications')}</span>
                </li>
                <li className="flex items-start">
                  <div className="mr-3 p-0.5 bg-success/10 rounded-full mt-0.5"><div className="w-2 h-2 bg-success rounded-full" /></div>
                  <span>{t('settings.api_keys.ip_whitelisting')}</span>
                </li>
              </ul>
            </div>
            <div className="flex justify-center gap-4">
              <ProfessionalButton
                variant="gradient"
                onClick={() => navigate('/settings?tab=license')}
                size="lg"
              >
                {t('settings.api_keys.activate_business_license')}
              </ProfessionalButton>
            </div>
          </ProfessionalCardContent>
        </ProfessionalCard>
      }
    >
      <APIClientManagementContent />
    </FeatureGate>
  );
};

const APIClientManagementContent: React.FC = () => {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const [showCreateDialog, setShowCreateDialog] = useState(false);
  const [showApiKey, setShowApiKey] = useState<APIKeyResponse | null>(null);
  const [showWebhookSecret, setShowWebhookSecret] = useState<WebhookSecretResponse | null>(null);
  const [showRevokeConfirm, setShowRevokeConfirm] = useState<{ clientId: string, clientName: string } | null>(null);
  const [showRegenerateConfirm, setShowRegenerateConfirm] = useState<{ clientId: string, clientName: string } | null>(null);

  // Create API key form state
  const [createForm, setCreateForm] = useState<APIKeyCreateRequest>({
    client_name: '',
    client_description: '',
    allowed_document_types: [],
    max_transaction_amount: undefined,
    rate_limit_per_minute: 60,
    rate_limit_per_hour: 1000,
    rate_limit_per_day: 10000,
    allowed_ip_addresses: [],
    webhook_url: '',
    is_sandbox: false,
    expires_in_days: undefined
  });

  // Form helpers
  const [ipAddressInput, setIpAddressInput] = useState('');

  // Fetch license features to determine tier
  const { data: licenseData } = useQuery<{ features: string[] }>({
    queryKey: ['license-status'],
    queryFn: () => api.get('/license/status'),
  });
  const licenseFeatures: string[] = licenseData?.features || [];

  // Fetch clients
  const { data: clientsData, isLoading: loading, isError, refetch } = useQuery<APIClient[]>({
    queryKey: ['api-clients'],
    queryFn: () => api.get('/external-auth/api-keys'),
  });

  const clients = clientsData || [];

  // Mutations
  const createApiKeyMutation = useMutation({
    mutationFn: (data: APIKeyCreateRequest) => api.post('/external-auth/api-keys', data),
    onSuccess: (data: APIKeyResponse) => {
      setShowCreateDialog(false);
      setShowApiKey(data);
      setCreateForm({
        client_name: '',
        client_description: '',
        allowed_document_types: [],
        max_transaction_amount: undefined,
        rate_limit_per_minute: 60,
        rate_limit_per_hour: 1000,
        rate_limit_per_day: 10000,
        allowed_ip_addresses: [],
        webhook_url: '',
        is_sandbox: false,
        expires_in_days: undefined
      });
      queryClient.invalidateQueries({ queryKey: ['api-clients'] });
      toast.success(t('settings.api_keys.ui.created'));
    },
    onError: (error) => {
      console.error('Failed to create API key:', error);
      toast.error(t('settings.api_keys.ui.create_failed'));
    }
  });

  const revokeApiKeyMutation = useMutation({
    mutationFn: (clientId: string) => api.delete(`/external-auth/api-keys/${clientId}`),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['api-clients'] });
      toast.success(t('settings.api_keys.ui.revoked'));
      setShowRevokeConfirm(null);
    },
    onError: (error) => {
      console.error('Failed to revoke API key:', error);
      toast.error(t('settings.api_keys.ui.revoke_failed'));
    }
  });

  const regenerateApiKeyMutation = useMutation({
    mutationFn: (clientId: string) => api.post(`/external-auth/api-keys/${clientId}/regenerate`),
    onSuccess: (data: APIKeyResponse) => {
      setShowApiKey(data);
      queryClient.invalidateQueries({ queryKey: ['api-clients'] });
      toast.success(t('settings.api_keys.ui.regenerated'));
      setShowRegenerateConfirm(null);
    },
    onError: (error) => {
      console.error('Failed to regenerate API key:', error);
      toast.error(t('settings.api_keys.ui.regenerate_failed'));
    }
  });

  const rotateWebhookSecretMutation = useMutation({
    mutationFn: (clientId: string) =>
      api.post<WebhookSecretResponse>(`/external-auth/api-keys/${clientId}/webhook-secret`),
    onSuccess: (data: WebhookSecretResponse) => {
      setShowWebhookSecret(data);
      queryClient.invalidateQueries({ queryKey: ['api-clients'] });
      toast.success(t('settings.api_keys.webhook_secret_rotated'));
    },
    onError: (error) => {
      console.error('Failed to rotate webhook secret:', error);
      toast.error(t('settings.api_keys.webhook_secret_failed'));
    }
  });

  const createApiKey = () => {
    if (clients.length >= 2) {
      toast.error(t('settings.api_keys.ui.max_keys'));
      return;
    }

    if (!createForm.client_name.trim()) {
      toast.error(t('settings.api_keys.ui.name_required'));
      return;
    }

    if (createForm.allowed_document_types.length === 0) {
      toast.error(t('settings.api_keys.ui.type_required'));
      return;
    }

    createApiKeyMutation.mutate(createForm);
  };

  const handleRevokeClick = (clientId: string, clientName: string) => {
    setShowRevokeConfirm({ clientId, clientName });
  };

  const confirmRevokeApiKey = () => {
    if (!showRevokeConfirm) return;
    revokeApiKeyMutation.mutate(showRevokeConfirm.clientId);
  };

  const handleRegenerateClick = (clientId: string, clientName: string) => {
    setShowRegenerateConfirm({ clientId, clientName });
  };

  const confirmRegenerateApiKey = () => {
    if (!showRegenerateConfirm) return;
    regenerateApiKeyMutation.mutate(showRegenerateConfirm.clientId);
  };

  const copyToClipboard = async (text: string) => {
    try {
      await navigator.clipboard.writeText(text);
      toast.success(t('settings.api_keys.ui.copied'));
    } catch (error) {
      toast.error(t('settings.api_keys.ui.copy_failed'));
    }
  };

  const addIpAddress = () => {
    if (ipAddressInput.trim() && !createForm.allowed_ip_addresses?.includes(ipAddressInput.trim())) {
      setCreateForm({
        ...createForm,
        allowed_ip_addresses: [...(createForm.allowed_ip_addresses || []), ipAddressInput.trim()]
      });
      setIpAddressInput('');
    }
  };

  const removeIpAddress = (ip: string) => {
    setCreateForm({
      ...createForm,
      allowed_ip_addresses: createForm.allowed_ip_addresses?.filter(addr => addr !== ip)
    });
  };

  const handleDocumentTypeToggle = (type: string, checked: boolean) => {
    if (checked) {
      setCreateForm({
        ...createForm,
        allowed_document_types: [...createForm.allowed_document_types, type]
      });
    } else {
      setCreateForm({
        ...createForm,
        allowed_document_types: createForm.allowed_document_types.filter(t => t !== type)
      });
    }
  };

  if (isError) {
    return (
      <div className="space-y-3 py-4">
        <p role="alert">{t('settings.api_keys.load_failed', 'Could not load API clients.')}</p>
        <ProfessionalButton variant="outline" onClick={() => refetch()}>{t("common.retry", "Try again")}</ProfessionalButton>
      </div>
    );
  }

  if (loading) {
    return (
      <ProfessionalCard variant="elevated">
        <ProfessionalCardHeader>
          <ProfessionalCardTitle>{t('settings.api_keys.api_clients')}</ProfessionalCardTitle>
        </ProfessionalCardHeader>
        <ProfessionalCardContent>
          <div className="flex flex-col items-center justify-center p-12 text-muted-foreground">
            <RotateCcw className="h-6 w-6 animate-spin mb-4 text-primary" />
            <h3 className="text-lg font-semibold text-foreground mb-1">{t('settings.api_keys.loading_api_clients')}</h3>
            <p>{t('settings.api_keys.please_wait_load_api_clients')}</p>
          </div>
        </ProfessionalCardContent>
      </ProfessionalCard>
    );
  }

  return (
    <div className="space-y-8 animate-in fade-in slide-in-from-bottom-2 duration-300">
      {/* Header */}
      <div className="flex flex-col md:flex-row items-center justify-between gap-4">
          <div className="flex items-center gap-3">
            <div className="w-9 h-9 rounded-lg bg-primary/10 flex items-center justify-center flex-shrink-0">
              <Key className="w-5 h-5 text-primary" />
            </div>
            <div>
              <h3 className="font-semibold text-foreground">{t('settings.api_keys.api_clients')}</h3>
              <div className="flex items-center gap-3 text-muted-foreground mt-0.5">
                <p>{t('settings.api_keys.manage_api_keys_oauth')}</p>
                <Badge variant={clients.length >= 2 ? "destructive" : clients.length > 0 ? "secondary" : "outline"}>
                  {clients.length}/2 {t('settings.api_keys.used')}
                </Badge>
              </div>
            </div>
          </div>

          <div className="flex space-x-3 w-full md:w-auto">
            <Dialog open={showCreateDialog} onOpenChange={setShowCreateDialog}>
              <DialogTrigger asChild>
                <ProfessionalButton
                  variant="gradient"
                  disabled={clients.length >= 2}
                  className={cn("w-full md:w-auto", clients.length >= 2 && "opacity-50 cursor-not-allowed")}
                >
                  <Plus className="w-4 h-4 mr-2" />
                  {t('settings.api_keys.create_api_key')}
                </ProfessionalButton>
              </DialogTrigger>
                <DialogContent className="max-w-2xl max-h-[90vh] overflow-y-auto">
                  <DialogHeader>
                    <DialogTitle className="text-xl">{t('settings.api_keys.create_new_api_key')}</DialogTitle>
                    <DialogDescription>
                      {t('settings.api_keys.create_api_key_description')}
                    </DialogDescription>
                  </DialogHeader>

                  {clients.length === 1 && (
                    <Alert className="bg-primary/10 border-primary/30">
                      <AlertDescription className="text-primary">
                        <strong>{t('settings.api_keys.note_can_create_1_more')}</strong>
                      </AlertDescription>
                    </Alert>
                  )}

                  <div className="space-y-6 py-4">
                    <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                      <ProfessionalInput
                        label={t('settings.api_keys.client_name')}
                        value={createForm.client_name}
                        onChange={(e) => setCreateForm({ ...createForm, client_name: e.target.value })}
                        placeholder={t('settings.api_keys.ui.name_example')}
                      />

                      <div className="flex flex-col justify-end pb-2">
                        <div className="flex items-center gap-3 p-3 bg-muted/50 rounded-lg border border-border/50">
                          <Switch
                            checked={createForm.is_sandbox}
                            onCheckedChange={(checked) => setCreateForm({ ...createForm, is_sandbox: checked })}
                          />
                          <Label className="text-base font-medium">{t('settings.api_keys.sandbox_mode')}</Label>
                        </div>
                      </div>
                    </div>

                    <ProfessionalTextarea
                      label={t('settings.api_keys.description')}
                      value={createForm.client_description}
                      onChange={(e) => setCreateForm({ ...createForm, client_description: e.target.value })}
                      placeholder={t('settings.api_keys.ui.description_example')}
                      rows={2}
                    />

                    <div>
                      <Label className="text-sm font-medium mb-3 block">{t('settings.api_keys.allowed_document_types')}</Label>
                      <div className="flex flex-wrap gap-4">
                        {getDocumentTypes(t).map((type) => {
                          return (
                            <div key={type.value} className="flex items-center space-x-2 bg-card p-3 rounded-lg border border-border/50 shadow-sm">
                              <Switch
                                id={type.value}
                                checked={createForm.allowed_document_types.includes(type.value)}
                                onCheckedChange={(checked) => handleDocumentTypeToggle(type.value, checked)}
                              />
                              <Label htmlFor={type.value} className="text-sm cursor-pointer">
                                {type.label}
                              </Label>
                            </div>
                          );
                        })}
                      </div>
                    </div>

                    <div className="grid grid-cols-1 sm:grid-cols-3 gap-4">
                      <ProfessionalInput
                        label={t('settings.api_keys.rate_limit_per_minute')}
                        type="number"
                        value={createForm.rate_limit_per_minute}
                        onChange={(e) => setCreateForm({ ...createForm, rate_limit_per_minute: parseInt(e.target.value) })}
                      />
                      <ProfessionalInput
                        label={t('settings.api_keys.rate_limit_per_hour')}
                        type="number"
                        value={createForm.rate_limit_per_hour}
                        onChange={(e) => setCreateForm({ ...createForm, rate_limit_per_hour: parseInt(e.target.value) })}
                      />
                      <ProfessionalInput
                        label={t('settings.api_keys.rate_limit_per_day')}
                        type="number"
                        value={createForm.rate_limit_per_day}
                        onChange={(e) => setCreateForm({ ...createForm, rate_limit_per_day: parseInt(e.target.value) })}
                      />
                    </div>

                    <div className="grid grid-cols-2 gap-4">
                      <ProfessionalInput
                        label={t('settings.api_keys.max_transaction_amount')}
                        type="number"
                        step="0.01"
                        value={createForm.max_transaction_amount || ''}
                        onChange={(e) => setCreateForm({
                          ...createForm,
                          max_transaction_amount: e.target.value ? parseFloat(e.target.value) : undefined
                        })}
                        placeholder={t('settings.api_keys.no_limit')}
                        leftIcon={<span className="text-muted-foreground">$</span>}
                      />
                      <ProfessionalInput
                        label={t('settings.api_keys.expires_in_days')}
                        type="number"
                        value={createForm.expires_in_days || ''}
                        onChange={(e) => setCreateForm({
                          ...createForm,
                          expires_in_days: e.target.value ? parseInt(e.target.value) : undefined
                        })}
                        placeholder={t('settings.api_keys.never')}
                      />
                    </div>

                    <ProfessionalInput
                      label={t('settings.api_keys.webhook_url')}
                      value={createForm.webhook_url}
                      onChange={(e) => setCreateForm({ ...createForm, webhook_url: e.target.value })}
                      placeholder="https://your-app.com/webhooks/invoice-system"
                      leftIcon={<Globe className="w-4 h-4 text-muted-foreground" />}
                    />

                    <div>
                      <Label className="text-sm font-medium mb-2 block">{t('settings.api_keys.allowed_ip_addresses')}</Label>
                      <div className="flex gap-2">
                        <ProfessionalInput
                          value={ipAddressInput}
                          onChange={(e) => setIpAddressInput(e.target.value)}
                          placeholder="192.168.1.100 or 10.0.0.0/24"
                          className="flex-1"
                        />
                        <ProfessionalButton type="button" onClick={addIpAddress} variant="outline">
                          {t('settings.api_keys.add')}
                        </ProfessionalButton>
                      </div>
                      {createForm.allowed_ip_addresses && createForm.allowed_ip_addresses.length > 0 && (
                        <div className="flex flex-wrap gap-2 mt-3">
                          {createForm.allowed_ip_addresses.map((ip) => (
                            <Badge key={ip} variant="secondary" className="cursor-pointer hover:bg-destructive/10 hover:text-destructive transition-colors pr-1" onClick={() => removeIpAddress(ip)}>
                              {ip} <span className="ml-1 text-xs">✕</span>
                            </Badge>
                          ))}
                        </div>
                      )}
                    </div>

                    <DialogFooter>
                      <ProfessionalButton variant="ghost" onClick={() => setShowCreateDialog(false)}>
                        {t('settings.api_keys.cancel')}
                      </ProfessionalButton>
                      <ProfessionalButton variant="gradient" onClick={createApiKey}>
                        {t('settings.api_keys.create_api_key')}
                      </ProfessionalButton>
                    </DialogFooter>
                  </div>
                </DialogContent>
              </Dialog>

            </div>
          </div>

      {/* API Key Display Dialog */}
      {showApiKey && (
        <Dialog open={!!showApiKey} onOpenChange={() => setShowApiKey(null)}>
          <DialogContent className="max-w-2xl">
            <DialogHeader>
              <DialogTitle className="flex items-center gap-2 text-success">
                <CheckCircle2 className="h-6 w-6" />
                {t('settings.api_keys.api_key_generated_successfully')}
              </DialogTitle>
              <DialogDescription>
                {t('settings.api_keys.api_key_generated_description')}
              </DialogDescription>
            </DialogHeader>
            <div className="space-y-6 pt-4">
              <Alert className="bg-warning/10 border-warning/30">
                <LockKeyhole className="h-4 w-4 text-warning" />
                <AlertDescription className="text-warning font-medium">
                  {t('settings.api_keys.copy_and_save_securely')}
                </AlertDescription>
              </Alert>

              <div className="space-y-4">
                <div className="flex items-end gap-2">
                  <div className="min-w-0 flex-1">
                    <ProfessionalInput
                      label={t('settings.api_keys.client_id')}
                      value={showApiKey.client_id}
                      readOnly
                    />
                  </div>
                  <ProfessionalButton
                    size="icon-lg"
                    variant="ghost"
                    className="size-11 shrink-0"
                    aria-label={t("settings.api_keys.copy_client_id", "Copy client ID")}
                    onClick={() => copyToClipboard(showApiKey.client_id)}
                  >
                    <Copy className="h-4 w-4" />
                  </ProfessionalButton>
                </div>

                <div className="space-y-2">
                  <Label>{t('settings.api_keys.api_key')}</Label>
                  <div className="flex gap-2">
                    <code className="flex-1 bg-muted p-3 rounded-lg border font-mono text-sm break-all">
                      {showApiKey.api_key}
                    </code>
                    <ProfessionalButton
                      size="icon-lg"
                      variant="outline"
                      aria-label={t("settings.api_keys.copy_key", "Copy API key")}
                      onClick={() => copyToClipboard(showApiKey.api_key)}
                    >
                      <Copy className="h-4 w-4" />
                    </ProfessionalButton>
                  </div>
                </div>

                {showApiKey.webhook_secret && (
                  <div className="space-y-2">
                    <Label>{t('settings.api_keys.webhook_secret')}</Label>
                    <div className="flex gap-2">
                      <code className="flex-1 bg-muted p-3 rounded-lg border font-mono text-sm break-all">
                        {showApiKey.webhook_secret}
                      </code>
                      <ProfessionalButton
                        size="icon-lg"
                        variant="outline"
                        aria-label={t("settings.api_keys.copy_webhook_secret")}
                        onClick={() => copyToClipboard(showApiKey.webhook_secret!)}
                      >
                        <Copy className="h-4 w-4" />
                      </ProfessionalButton>
                    </div>
                    <p className="text-xs text-muted-foreground">{t('settings.api_keys.webhook_secret_hint')}</p>
                  </div>
                )}

                <div className="grid grid-cols-2 gap-4 p-4 bg-muted/30 rounded-lg border border-border/50">
                  <div>
                    <span className="text-sm font-semibold block mb-2">{t('settings.api_keys.rate_limits')}</span>
                    <ul className="space-y-1.5 text-sm text-muted-foreground">
                      <li className="flex justify-between"><span>{t('settings.api_keys.per_minute')}</span> <span className="font-mono text-foreground">{showApiKey.rate_limits.per_minute}</span></li>
                      <li className="flex justify-between"><span>{t('settings.api_keys.per_hour')}</span> <span className="font-mono text-foreground">{showApiKey.rate_limits.per_hour}</span></li>
                      <li className="flex justify-between"><span>{t('settings.api_keys.per_day')}</span> <span className="font-mono text-foreground">{showApiKey.rate_limits.per_day}</span></li>
                    </ul>
                  </div>
                  <div>
                    <span className="text-sm font-semibold block mb-2">{t('settings.api_keys.document_types')}</span>
                    <div className="flex flex-wrap gap-1.5">
                      {showApiKey.allowed_document_types.map((type) => (
                        <Badge key={type} variant="secondary" className="text-xs">
                          {t(`settings.api_keys.${type}`)}
                        </Badge>
                      ))}
                    </div>
                  </div>
                </div>
              </div>

              <DialogFooter>
                <ProfessionalButton onClick={() => setShowApiKey(null)} variant="gradient" className="w-full sm:w-auto">
                  {t('settings.api_keys.ive_saved_the_key')}
                </ProfessionalButton>
              </DialogFooter>
            </div>
          </DialogContent>
        </Dialog>
      )}

      {/* New webhook signing secret (shown once) */}
      {showWebhookSecret && (
        <Dialog open={!!showWebhookSecret} onOpenChange={() => setShowWebhookSecret(null)}>
          <DialogContent className="max-w-lg">
            <DialogHeader>
              <DialogTitle className="flex items-center gap-2">
                <LockKeyhole className="w-5 h-5" />
                {t('settings.api_keys.webhook_secret')}
              </DialogTitle>
              <DialogDescription>{t('settings.api_keys.webhook_secret_hint')}</DialogDescription>
            </DialogHeader>
            <div className="flex gap-2 py-2">
              <code className="flex-1 bg-muted p-3 rounded-lg border font-mono text-sm break-all">
                {showWebhookSecret.webhook_secret}
              </code>
              <ProfessionalButton
                size="icon-lg"
                variant="outline"
                aria-label={t("settings.api_keys.copy_webhook_secret")}
                onClick={() => copyToClipboard(showWebhookSecret.webhook_secret)}
              >
                <Copy className="h-4 w-4" />
              </ProfessionalButton>
            </div>
            <DialogFooter>
              <ProfessionalButton onClick={() => setShowWebhookSecret(null)} variant="gradient" className="w-full sm:w-auto">
                {t('settings.api_keys.ive_saved_the_key')}
              </ProfessionalButton>
            </DialogFooter>
          </DialogContent>
        </Dialog>
      )}

      {/* Revoke API Key Confirmation Dialog */}
      {showRevokeConfirm && (
        <Dialog open={!!showRevokeConfirm} onOpenChange={() => setShowRevokeConfirm(null)}>
          <DialogContent className="max-w-md">
            <DialogHeader>
              <DialogTitle className="flex items-center gap-2 text-destructive">
                <Trash2 className="w-5 h-5" />
                {t('settings.api_keys.ui.revoke_title')}
              </DialogTitle>
              <DialogDescription>
                {t('settings.api_keys.ui.revoke_description')}
              </DialogDescription>
            </DialogHeader>
            <div className="space-y-4 py-4">
              <Alert variant="destructive">
                <AlertDescription>
                  <strong>{t('settings.api_keys.ui.warning')}</strong> {t('settings.api_keys.ui.revoke_warning')}
                </AlertDescription>
              </Alert>

              <div className="bg-muted p-4 rounded-lg border">
                <p className="text-sm text-muted-foreground mb-1">{t('settings.api_keys.ui.revoking_for')}</p>
                <p className="font-bold text-lg">{showRevokeConfirm.clientName}</p>
                <p className="text-xs font-mono text-muted-foreground mt-1">{showRevokeConfirm.clientId}</p>
              </div>

              <DialogFooter>
                <ProfessionalButton
                  variant="ghost"
                  onClick={() => setShowRevokeConfirm(null)}
                >
                  {t('common.cancel')}
                </ProfessionalButton>
                <ProfessionalButton
                  variant="destructive"
                  onClick={confirmRevokeApiKey}
                >
                  {t('settings.api_keys.ui.revoke_title')}
                </ProfessionalButton>
              </DialogFooter>
            </div>
          </DialogContent>
        </Dialog>
      )}

      {/* Regenerate API Key Confirmation Dialog */}
      {showRegenerateConfirm && (
        <Dialog open={!!showRegenerateConfirm} onOpenChange={() => setShowRegenerateConfirm(null)}>
          <DialogContent className="max-w-md">
            <DialogHeader>
              <DialogTitle className="flex items-center gap-2 text-warning">
                <RotateCcw className="w-5 h-5" />
                {t('settings.api_keys.ui.regenerate_title')}
              </DialogTitle>
              <DialogDescription>
                {t('settings.api_keys.ui.regenerate_description')}
              </DialogDescription>
            </DialogHeader>
            <div className="space-y-4 py-4">
              <Alert className="bg-warning/10 border-warning/30 text-warning">
                <AlertDescription>
                  <strong>{t('settings.api_keys.ui.warning')}</strong> {t('settings.api_keys.ui.regenerate_warning')}
                </AlertDescription>
              </Alert>

              <div className="bg-muted p-4 rounded-lg border">
                <p className="text-sm text-muted-foreground mb-1">{t('settings.api_keys.ui.regenerating_for')}</p>
                <p className="font-bold text-lg">{showRegenerateConfirm.clientName}</p>
                <p className="text-xs font-mono text-muted-foreground mt-1">{showRegenerateConfirm.clientId}</p>
              </div>

              <DialogFooter>
                <ProfessionalButton
                  variant="ghost"
                  onClick={() => setShowRegenerateConfirm(null)}
                >
                  {t('common.cancel')}
                </ProfessionalButton>
                <ProfessionalButton
                  className="bg-warning hover:bg-warning/90 text-warning-foreground"
                  onClick={confirmRegenerateApiKey}
                >
                  {t('settings.api_keys.ui.regenerate_key')}
                </ProfessionalButton>
              </DialogFooter>
            </div>
          </DialogContent>
        </Dialog>
      )}

      {/* API Key Limit Warning */}
      {clients.length >= 2 && (
        <Alert className="bg-warning/10 border-warning/30">
          <Shield className="h-4 w-4 text-warning" />
          <AlertDescription className="text-warning">
            <strong>{t('settings.api_keys.ui.limit_title')}</strong> {t('settings.api_keys.ui.limit_description')}
          </AlertDescription>
        </Alert>
      )}

      {/* Professional API Clients List */}
      <div className="grid gap-6">
        {(!clients || clients.length === 0) ? (
          <ProfessionalCard variant="default" className="border-dashed">
            <ProfessionalCardContent className="flex flex-col items-center justify-center p-16 text-center">
              <div className="w-20 h-20 bg-muted rounded-full flex items-center justify-center mb-6">
                <Key className="w-10 h-10 text-muted-foreground/50" />
              </div>
              <h3 className="text-2xl font-bold text-foreground mb-3">{t('settings.api_keys.no_api_clients_found')}</h3>
              <p className="text-muted-foreground mb-8 max-w-md">
                {t('settings.api_keys.get_started_create_first_api_key')}
              </p>
              <ProfessionalButton
                onClick={() => setShowCreateDialog(true)}
                variant="gradient"
                size="lg"
                className="shadow-lg hover:shadow-xl transform hover:-translate-y-0.5 transition-[color,background-color,border-color,box-shadow,transform] motion-reduce:transition-none"
              >
                <Key className="w-5 h-5 mr-2" />
                {t('settings.api_keys.create_your_first_api_key')}
              </ProfessionalButton>
            </ProfessionalCardContent>
          </ProfessionalCard>
        ) : (
          (clients || []).map((client) => (
            <ProfessionalCard key={client.client_id} variant="elevated" className="overflow-hidden bg-gradient-to-br from-card to-muted/20">
              <div className="p-6 border-b border-border/50 bg-card/50 backdrop-blur-sm">
                <div className="flex flex-col md:flex-row justify-between md:items-start gap-4">
                  <div className="flex items-start space-x-4">
                    <div className="w-12 h-12 bg-primary/10 rounded-xl flex items-center justify-center shadow-sm flex-shrink-0">
                      <Key className="w-6 h-6 text-primary" />
                    </div>
                    <div>
                      <div className="flex items-center flex-wrap gap-2 mb-1">
                        <h3 className="text-xl font-bold">{client.client_name}</h3>
                        {client.is_sandbox && (
                          <Badge variant="secondary" className="bg-warning/10 text-warning hover:bg-warning/15 border-warning/20">
                            {t('settings.api_keys.ui.sandbox')}
                          </Badge>
                        )}
                        <Badge variant={client.is_active ? "default" : "destructive"} className={cn(client.is_active ? "bg-success hover:bg-success/90" : "")}>
                          {client.is_active ? t('common.active') : t('common.inactive')}
                        </Badge>
                      </div>
                      {client.client_description && (
                        <p className="text-muted-foreground mb-2 text-sm">{client.client_description}</p>
                      )}
                      <div className="flex items-center gap-2">
                        <code className="text-xs bg-muted px-2 py-1 rounded border font-mono text-muted-foreground">
                          ID: {client.client_id}
                        </code>
                      </div>
                    </div>
                  </div>

                  <div className="flex gap-2">
                    {client.is_active && (
                      <ProfessionalButton
                        size="sm"
                        variant="outline"
                        onClick={() => handleRegenerateClick(client.client_id, client.client_name)}
                      >
                        <RotateCcw className="w-3.5 h-3.5 mr-1.5" />
                        {t('settings.api_keys.ui.regenerate')}
                      </ProfessionalButton>
                    )}

                    <ProfessionalButton
                      size="sm"
                      variant="outline"
                      className="text-destructive hover:text-destructive hover:bg-destructive/10 border-destructive/20"
                      onClick={() => handleRevokeClick(client.client_id, client.client_name)}
                    >
                      <Trash2 className="w-3.5 h-3.5 mr-1.5" />
                      {t('settings.api_keys.ui.revoke')}
                    </ProfessionalButton>
                  </div>
                </div>
              </div>

              <ProfessionalCardContent className="p-6">
                {/* Client Statistics */}
                <div className="grid grid-cols-2 md:grid-cols-4 gap-4 mb-8">
                  <MetricCard
                    title={t('settings.api_keys.ui.prefix')}
                    value={client.api_key_prefix}
                    icon={Key}
                    variant="default"
                  />
                  <MetricCard
                    title={t('settings.api_keys.ui.total_requests')}
                    value={client.total_requests.toLocaleString()}
                    icon={Activity}
                    variant="default"
                  />
                  <MetricCard
                    title={t('settings.api_keys.ui.last_used')}
                    value={client.last_used_at ? new Date(client.last_used_at).toLocaleDateString() : t('settings.api_keys.ui.never')}
                    icon={Clock}
                    variant={client.last_used_at ? "success" : "default"}
                  />
                  <MetricCard
                    title={t('settings.api_keys.ui.created_on')}
                    value={new Date(client.created_at).toLocaleDateString()}
                    icon={Calendar}
                    variant="default"
                  />
                </div>

                <div className="grid grid-cols-1 md:grid-cols-3 gap-6 text-sm">
                  <div className="space-y-3">
                    <h4 className="font-semibold flex items-center gap-2 text-muted-foreground">
                      <Activity className="h-4 w-4" /> {t('settings.api_keys.ui.rate_limits')}
                    </h4>
                    <div className="bg-muted/40 rounded-lg p-3 border border-border/50 space-y-2">
                      <div className="flex justify-between"><span>{t('settings.api_keys.ui.per_minute')}</span> <span className="font-mono">{client.rate_limit_per_minute}</span></div>
                      <div className="flex justify-between"><span>{t('settings.api_keys.ui.per_hour')}</span> <span className="font-mono">{client.rate_limit_per_hour}</span></div>
                      <div className="flex justify-between"><span>{t('settings.api_keys.ui.per_day')}</span> <span className="font-mono">{client.rate_limit_per_day}</span></div>
                    </div>
                  </div>

                  <div className="space-y-3">
                    <h4 className="font-semibold flex items-center gap-2 text-muted-foreground">
                      <Database className="h-4 w-4" /> {t('settings.api_keys.ui.document_types')}
                    </h4>
                    <div className="flex flex-wrap gap-2">
                      {client.allowed_document_types.map((type) => (
                        <Badge key={type} variant="secondary" className="px-2.5 py-1">
                          {type}
                        </Badge>
                      ))}
                    </div>
                  </div>

                  <div className="space-y-3">
                    <h4 className="font-semibold flex items-center gap-2 text-muted-foreground">
                      <Shield className="h-4 w-4" /> {t('settings.api_keys.ui.security_limits')}
                    </h4>
                    <div className="space-y-2">
                      {client.max_transaction_amount && (
                        <div className="flex items-center justify-between text-muted-foreground">
                          <span>{t('settings.api_keys.ui.max_amount')}</span>
                          <span className="font-medium text-foreground">${client.max_transaction_amount.toLocaleString()}</span>
                        </div>
                      )}
                      {client.allowed_ip_addresses && client.allowed_ip_addresses.length > 0 && (
                        <div>
                          <span className="text-muted-foreground mb-1 block">{t('settings.api_keys.ui.allowed_ips')}</span>
                          <div className="flex flex-wrap gap-1">
                            {client.allowed_ip_addresses.map((ip) => (
                              <Badge key={ip} variant="outline" className="text-[10px] font-mono">
                                {ip}
                              </Badge>
                            ))}
                          </div>
                        </div>
                      )}
                      {client.webhook_url && (
                        <div>
                          <span className="text-muted-foreground mb-1 block">{t('settings.api_keys.ui.webhook')}</span>
                          <code className="text-xs bg-muted px-1.5 py-0.5 rounded break-all">{client.webhook_url}</code>
                          <div className="mt-2 flex flex-wrap items-center gap-2">
                            <Badge variant={client.has_webhook_secret ? 'secondary' : 'outline'} className="text-xs">
                              {client.has_webhook_secret ? t('settings.api_keys.webhook_signed') : t('settings.api_keys.webhook_unsigned')}
                            </Badge>
                            <ProfessionalButton
                              size="sm"
                              variant="outline"
                              title={t('settings.api_keys.rotate_webhook_secret_hint')}
                              disabled={rotateWebhookSecretMutation.isPending}
                              onClick={() => rotateWebhookSecretMutation.mutate(client.client_id)}
                            >
                              <RotateCcw className="w-3.5 h-3.5 mr-1.5" />
                              {t('settings.api_keys.rotate_webhook_secret')}
                            </ProfessionalButton>
                          </div>
                        </div>
                      )}
                    </div>
                  </div>
                </div>
              </ProfessionalCardContent>
            </ProfessionalCard>
          ))
        )}
      </div>
    </div>
  );
};
