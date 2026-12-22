import React, { useEffect, useState, useCallback, useRef } from 'react';
import { useLocation } from 'react-router-dom';
import { useTranslation } from 'react-i18next';
import { pluginApi } from '@/lib/api/plugins';
import { PluginAuth } from '@/pages/PluginAuth';
import { PluginPaywall } from '@/pages/PluginPaywall';
import { apiRequest } from '@/lib/api/_base';
import { PLUGIN_FRAME_SANDBOX, replyOrigin } from '@/lib/plugin-frame';
import { toast } from 'sonner';
import { LogOut, User, Settings as SettingsIcon, Menu } from 'lucide-react';
import { Button } from '@/components/ui/button';
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";

interface UserMenuProps {
  email: string | undefined;
  pluginId: string;
  onSettings: () => void;
  onLogout: () => void;
}

function UserMenu({ email, pluginId, onSettings, onLogout }: UserMenuProps) {
  const { t } = useTranslation();
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button variant="ghost" size="icon" aria-label={t('common.user_menu')} className="rounded-full">
          <User className="h-5 w-5" />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="w-56">
        <DropdownMenuLabel>
          <div className="flex flex-col space-y-1">
            <p className="text-sm font-medium leading-none">{email || 'Plugin User'}</p>
            <p className="text-xs leading-none text-muted-foreground">
              {pluginId} access
            </p>
          </div>
        </DropdownMenuLabel>
        <DropdownMenuSeparator />
        <DropdownMenuItem onClick={onSettings}>
          <SettingsIcon className="mr-2 h-4 w-4" />
          <span>Payment Settings</span>
        </DropdownMenuItem>
        <DropdownMenuSeparator />
        <DropdownMenuItem onClick={onLogout} className="text-destructive focus:text-destructive">
          <LogOut className="mr-2 h-4 w-4" />
          <span>Log out</span>
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

interface PublicAccessConfig {
  enabled: boolean;
  require_login: boolean;
  // ``has_paywall`` is a boolean signal sent by the unauthenticated
  // ``/public-config`` endpoint in place of the actual ``stripe_price_id``.
  // The price ID itself is admin-only data — the public portal only needs
  // to know whether a paywall is configured.
  has_paywall: boolean;
  free_clicks: number;
  show_sidebar: boolean;
  show_header: boolean;
  manual_usage_tracking: boolean;
  public_page: { path: string; label: string; ui_entry?: string } | null;
}

interface PaywallStatus {
  is_paid: boolean;
  usage_count: number;
  free_clicks: number;
  trial_limit_reached: boolean;
}

interface Props {
  pluginId: string;
  /** For in-process plugins: pass children. */
  children?: React.ReactNode;
  /** For sidecar plugins: pass the iframe URL directly. */
  iframeUrl?: string;
}

export function PublicPluginWrapper({ pluginId, children, iframeUrl }: Props) {
  const location = useLocation();
  const [config, setConfig] = useState<PublicAccessConfig | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [needsAuth, setNeedsAuth] = useState(false);
  const [status, setStatus] = useState<PaywallStatus | null>(null);
  const [incrementing, setIncrementing] = useState(false);
  const [pluginUserData, setPluginUserData] = useState<any>(null);
  
  const searchParams = new URLSearchParams(location.search);
  const explicitTenantId = searchParams.get('t') || undefined;
  
  const iframeRef = useRef<HTMLIFrameElement>(null);

  useEffect(() => {
    pluginApi
      .getPluginPublicConfig(pluginId, explicitTenantId)
      .then((data) => {
        setConfig(data);
        checkAccess(data);
      })
      .catch((err) => {
        console.error("Failed to load plugin config", err);
        setError('Could not load page configuration.');
        setLoading(false);
      });
  }, [pluginId, explicitTenantId]);

  /** The server refused the stored plugin token (expired, or the account's credentials changed). */
  const isSessionRejected = (err: unknown) =>
    err instanceof Error && /plugin (access )?token/i.test(err.message);

  /** Forget the rejected session and ask the visitor to sign in again. */
  const endRejectedSession = () => {
    localStorage.removeItem(`plugin_token_${pluginId}`);
    setPluginUserData(null);
    setStatus(null);
    setNeedsAuth(true);
  };

  const checkAccess = async (cfg: PublicAccessConfig) => {
    if (!cfg.enabled) {
      setLoading(false);
      return;
    }

    if (cfg.require_login) {
      const tokenKey = `plugin_token_${pluginId}`;
      const tokenStr = localStorage.getItem(tokenKey);
      if (!tokenStr) {
        setNeedsAuth(true);
        setLoading(false);
        return;
      }
      
      let tokenData: any;
      try {
        tokenData = JSON.parse(tokenStr);
        if (!tokenData?.user) throw new Error('incomplete session');
      } catch {
        endRejectedSession();
        setLoading(false);
        return;
      }
      setPluginUserData(tokenData.user);

      if (cfg.has_paywall) {
        try {
          const res = await apiRequest<PaywallStatus>(`/plugins/${pluginId}/public-paywall/status`, {
            method: 'POST',
            body: JSON.stringify({
               tenant_id: parseInt(explicitTenantId || String(tokenData.tenant_id), 10),
               plugin_user_id: tokenData.user.id,
               access_token: tokenData.access_token,
            })
          });
          setStatus(res);
        } catch (err) {
          if (isSessionRejected(err)) {
            endRejectedSession();
          } else {
            console.error("Paywall check failed", err);
          }
        }
      }
    }
    setLoading(false);
  };

  const handleLogout = () => {
    const tokenKey = `plugin_token_${pluginId}`;
    localStorage.removeItem(tokenKey);
    window.location.reload();
  };

  const handleIncrementUsage = useCallback(async (amount: number = 1) => {
    if (!status || status.is_paid || incrementing) return;
    
    const tokenKey = `plugin_token_${pluginId}`;
    const tokenStr = localStorage.getItem(tokenKey);
    if (!tokenStr) return;
    const tokenData = JSON.parse(tokenStr);

    setIncrementing(true);
    try {
      const res = await apiRequest<{ usage_count: number }>(`/plugins/${pluginId}/public-paywall/increment-usage`, {
        method: 'POST',
        body: JSON.stringify({
          tenant_id: parseInt(explicitTenantId || String(tokenData.tenant_id), 10),
          plugin_user_id: tokenData.user.id,
          access_token: tokenData.access_token,
          amount
        })
      });
      
      const newUsage = res.usage_count;
      setStatus(prev => prev ? ({
        ...prev, 
        usage_count: newUsage,
        trial_limit_reached: prev.free_clicks > 0 && newUsage >= prev.free_clicks
      }) : null);
    } catch (err) {
      if (isSessionRejected(err)) {
        endRejectedSession();
      } else {
        console.error("Failed to increment usage", err);
      }
    } finally {
      // Small debounce
      setTimeout(() => setIncrementing(false), 500);
    }
  }, [pluginId, explicitTenantId, status, incrementing]);

  /** 
   * Listen for custom interaction signals from the plugin.
   * Example: window.parent.postMessage({ type: 'plugin-public-usage', quantity: 5 }, '*')
   */
  useEffect(() => {
    const handleMessage = (event: MessageEvent) => {
      // Reject ALL messages that don't originate from this plugin's iframe.
      // Without this gate, any page that opens the public plugin portal in
      // another window (or that's loaded as a top-level frame on a malicious
      // site) can post {type: 'PLUGIN_INTERACTION', amount: 999} and drain a
      // user's free-click quota or trigger billing increments at will. The
      // event.source check is the same one PLUGIN_READY already relied on;
      // we hoist it to gate every branch.
      if (!iframeRef.current || event.source !== iframeRef.current.contentWindow) {
        return;
      }

      // 1. Handle Usage Tracking
      if (event.data?.type === 'PLUGIN_INTERACTION' || event.data?.type === 'plugin-public-usage') {
        const amount = typeof event.data.amount === 'number'
          ? event.data.amount
          : (typeof event.data.quantity === 'number' ? event.data.quantity : 1);
        handleIncrementUsage(amount);
      }

      // 2. Handle Auth Handshake (Securely pass token to iframe)
      if (event.data?.type === 'PLUGIN_READY') {
        const tokenKey = `plugin_token_${pluginId}`;
        const tokenStr = localStorage.getItem(tokenKey);
        if (tokenStr) {
          try {
            const tokenData = JSON.parse(tokenStr);
            const token = tokenData.access_token || tokenData.token;
            if (token) {
              const target = replyOrigin(event.origin, iframeRef.current.src);
              if (target) {
                iframeRef.current.contentWindow?.postMessage({ type: 'AUTH_TOKEN', token }, target);
              }
            }
          } catch (parseErr) {
            console.error('[PublicPluginWrapper] Failed to parse plugin token from localStorage:', parseErr);
            localStorage.removeItem(tokenKey);
          }
        }
      }
    };
    window.addEventListener('message', handleMessage);
    return () => window.removeEventListener('message', handleMessage);
  }, [handleIncrementUsage, pluginId]);

  // Handle clicks on In-process plugins (if not manual)
  const handleWrapperClick = () => {
    if (!config?.manual_usage_tracking) {
      handleIncrementUsage();
    }
  };

  // Handle Focus (clicks) on Sidecar iframes (if not manual)
  useEffect(() => {
    if (config?.manual_usage_tracking) return;

    const handleBlur = () => {
      if (document.activeElement === iframeRef.current) {
        handleIncrementUsage();
      }
    };
    window.addEventListener('blur', handleBlur);
    return () => window.removeEventListener('blur', handleBlur);
  }, [handleIncrementUsage, config?.manual_usage_tracking]);

  const handleAuthenticated = () => {
     setNeedsAuth(false);
     setLoading(true);
     if (config) {
       checkAccess(config);
     }
  };

  const handleModalOpenChange = (open: boolean) => {
    // Prevent closing if limit reached and not paid
    if (!open && status?.trial_limit_reached && !status?.is_paid) {
       toast.error("Please upgrade to continue using this plugin.");
       return;
    }
  };

  if (loading) {
    return (
      <div className="flex items-center justify-center h-screen bg-background">
        <div className="text-sm text-muted-foreground animate-pulse">Loading plugin...</div>
      </div>
    );
  }

  if (error) {
    return <UnavailableMessage message={error} />;
  }

  if (!config?.enabled) {
    return <UnavailableMessage message="This page is not publicly available." />;
  }

  if (needsAuth) {
    return <PluginAuth pluginId={pluginId} tenantId={explicitTenantId} onAuthenticated={handleAuthenticated} />;
  }

  const resolvedIframeUrl = iframeUrl ?? config.public_page?.ui_entry ?? undefined;
  
  const handleOpenSettings = async () => {
    const tokenKey = `plugin_token_${pluginId}`;
    const tokenStr = localStorage.getItem(tokenKey);
    if (!tokenStr) return;
    let tokenData: any;
    try {
      tokenData = JSON.parse(tokenStr);
    } catch {
      localStorage.removeItem(tokenKey);
      return;
    }

    const loadingToast = toast.loading("Opening payment settings...");
    try {
      const res = await apiRequest<{ portal_url: string }>(`/plugins/${pluginId}/public-paywall/portal`, {
        method: 'POST',
        body: JSON.stringify({
          tenant_id: parseInt(explicitTenantId || String(tokenData.tenant_id), 10),
          plugin_user_id: tokenData.user.id,
          access_token: tokenData.access_token,
          return_url: window.location.href,
        })
      });
      toast.dismiss(loadingToast);
      window.location.href = res.portal_url;
    } catch (err: any) {
      toast.dismiss(loadingToast);
      toast.error(err.message || "Failed to open payment settings. Make sure you have an active subscription.");
    }
  };

  return (
    <div className="flex h-screen bg-background overflow-hidden">
      {/* Sidebar */}
      {config.show_sidebar && (
        <aside className="w-64 border-r bg-muted/30 flex flex-col p-4 shrink-0 transition-all duration-300">
          <div className="flex items-center gap-2 mb-8 px-2 font-bold text-lg">
             <div className="w-8 h-8 rounded-lg bg-primary flex items-center justify-center text-primary-foreground">
                {pluginId.charAt(0).toUpperCase()}
             </div>
             <span className="truncate capitalize">{pluginId.replace('-', ' ')}</span>
          </div>
          
          <nav className="flex-1 space-y-1">
             <div className="px-3 py-2 text-xs font-semibold text-muted-foreground uppercase tracking-wider">
               Menu
             </div>
             <Button variant="ghost" className="w-full justify-start gap-3 bg-muted/50 border-l-2 border-primary rounded-none h-10 px-3">
                <Menu className="h-4 w-4" />
                Main Page
             </Button>
          </nav>
          
          <div className="mt-auto border-t pt-4 space-y-2">
             {status && (
                <div className="px-2 py-2 mb-2 bg-primary/5 rounded-lg border border-primary/10">
                   <div className="flex justify-between text-[10px] font-medium text-muted-foreground mb-1.5 px-0.5">
                      <span>Usage</span>
                      <span>{status.usage_count} / {status.free_clicks || '∞'}</span>
                   </div>
                   <div className="w-full h-1.5 bg-muted rounded-full overflow-hidden">
                      <div 
                         className="h-full bg-primary/60 transition-all duration-500 ease-out" 
                         style={{ width: `${status.free_clicks > 0 ? Math.min(100, (status.usage_count / status.free_clicks) * 100) : 0}%` }}
                      />
                   </div>
                </div>
             )}

             <div className="flex items-center gap-3 px-2 py-1">
                <div className="w-8 h-8 rounded-full bg-muted flex items-center justify-center border">
                   <User className="h-4 w-4 text-muted-foreground" />
                </div>
                <div className="flex-1 min-w-0">
                   <p className="text-xs font-medium truncate">{pluginUserData?.email || 'User'}</p>
                   <p className="text-[10px] text-muted-foreground">Plugin access</p>
                </div>
             </div>
             
             <Button 
                variant="ghost" 
                className="w-full justify-start gap-3 h-9 px-2 text-muted-foreground hover:text-foreground" 
                onClick={handleOpenSettings}
              >
                <SettingsIcon className="h-4 w-4" />
                <span className="text-xs">Payment Settings</span>
             </Button>
             
             <Button variant="ghost" className="w-full justify-start gap-3 h-9 px-2 text-destructive hover:text-destructive hover:bg-destructive/10" onClick={handleLogout}>
                <LogOut className="h-4 w-4" />
                <span className="text-xs font-medium">Log out</span>
             </Button>
          </div>
        </aside>
      )}

      <div className="flex flex-col flex-1 min-w-0">
        {/* Header */}
        {config.show_header && (
          <header className="h-14 border-b bg-background/80 backdrop-blur-sm flex items-center justify-between px-6 shrink-0 z-10 transition-all duration-300">
            <div className="flex items-center gap-2 font-semibold">
               {!config.show_sidebar && (
                 <div className="w-6 h-6 rounded bg-primary/20 flex items-center justify-center text-primary mr-1">
                    {pluginId.charAt(0).toUpperCase()}
                 </div>
               )}
               <span className="truncate">{config.public_page?.label || pluginId}</span>
            </div>
            
            <div className="flex items-center gap-4">
               {status && (
                 <div className="hidden sm:block text-[11px] text-muted-foreground">
                    Usage: {status.usage_count} / {status.free_clicks || '∞'}
                 </div>
               )}
               <UserMenu
                 email={pluginUserData?.email}
                 pluginId={pluginId}
                 onSettings={handleOpenSettings}
                 onLogout={handleLogout}
               />
            </div>
          </header>
        )}

        <main 
          className="flex-1 relative overflow-auto"
          onClickCapture={handleWrapperClick}
        >
          {resolvedIframeUrl ? (
            <iframe
              ref={iframeRef}
              src={resolvedIframeUrl}
              className="w-full h-full border-none bg-background"
              title={pluginId}
              sandbox={PLUGIN_FRAME_SANDBOX}
            />
          ) : (
            <div className="w-full h-full">
              {children}
            </div>
          )}

          {/* Paywall Modal */}
          {status && config?.has_paywall && (
            <PluginPaywall 
              pluginId={pluginId} 
              tenantId={explicitTenantId} 
              open={status.trial_limit_reached && !status.is_paid}
              onOpenChange={handleModalOpenChange}
            />
          )}
        </main>
      </div>
    </div>
  );
}

function UnavailableMessage({ message }: { message: string }) {
  return (
    <div className="flex flex-col items-center justify-center h-screen gap-4 text-muted-foreground">
      <div className="text-4xl" aria-hidden="true">🔒</div>
      <div className="text-lg font-medium">{message}</div>
    </div>
  );
}
