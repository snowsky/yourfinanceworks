import React from "react";
import { useTranslation } from "react-i18next";
import { useSearchParams } from "react-router-dom";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Badge } from "@/components/ui/badge";
import { cn } from "@/lib/utils";
import {
  Building2, FileText, Percent, Cpu, Bell, Coins, Receipt, Search,
  Database, User, Lock, Mail, Shield, ExternalLink, ShieldCheck, Terminal, Trophy, Puzzle, Settings2, Palette, CreditCard, Landmark, Share2
} from "lucide-react";
import { getCurrentUser } from "@/utils/auth";
import { usePermissionChecker } from "@/hooks/usePermissions";
import {
  CompanyInfoTab, InvoiceSettingsTab, UserProfileTab, DiscountRulesTab, AIConfigTab,
  NotificationsTab, DataManagementTab, CurrenciesTab, SearchSettingsTab,
  CookieSettingsTab, ExportDestinationsTab, EmailIntegrationSettingsTab,
  APIClientManagementTab, LicenseManagementTab, GamificationTab, PluginsTab,
  AppearanceTab, PaymentSettingsTab, ExpensesSettingsTab, CashFlowSettingsTab,
  SharingSettingsTab
} from "@/components/settings";
import PromptManagement from "./PromptManagement";

const NavItem = ({ value, icon: Icon, label, activeTab }: {
  value: string; icon: React.ElementType; label: string; activeTab: string;
}) => (
  <TabsTrigger
    value={value}
    className={cn(
      "w-full h-auto justify-start whitespace-normal flex items-center gap-2 px-3 py-2.5 rounded-lg text-sm font-medium border border-transparent transition-colors duration-150 motion-reduce:transition-none text-left",
      activeTab === value
        ? "data-[state=active]:bg-primary data-[state=active]:text-primary-foreground data-[state=active]:border-transparent data-[state=active]:shadow-none"
        : "text-muted-foreground hover:bg-muted/60 hover:text-foreground"
    )}
  >
    <Icon className="w-4 h-4 flex-shrink-0" />
    <span>{label}</span>
  </TabsTrigger>
);

const Settings = () => {
  const { t } = useTranslation();

  const currentUser = getCurrentUser();
  // Per-component grants can demote a tenant admin below admin on Settings.
  // While the permission request is loading we leave the role-based decision
  // alone so admins don't flash a disabled UI on first paint.
  const permissionChecker = usePermissionChecker();
  const isAdmin =
    currentUser?.role === 'admin' &&
    (permissionChecker.isLoading ||
      permissionChecker.hasPermission('settings', 'admin'));

  const [searchParams, setSearchParams] = useSearchParams();

  const activeTabLabelMap: Record<string, string> = {
    profile: t('settings.tabs.profile'),
    appearance: t('settings.tabs.appearance'),
    cookies: t('settings.tabs.cookies'),
    company: t('settings.tabs.company'),
    invoices: t('settings.tabs.invoices'),
    expenses: t('settings.tabs.expenses'),
    cashflow: t('settings.tabs.cashflow'),
    sharing: t('settings.tabs.sharing'),
    'discount-rules': t('settings.tabs.discount_rules'),
    'ai-config': t('settings.tabs.ai_config'),
    gamification: t('settings.tabs.gamification'),
    plugins: t('settings.tabs.plugins'),
    search: t('settings.tabs.search'),
    export: t('settings.tabs.export_destinations'),
    notifications: t('settings.tabs.email_notifications'),
    currencies: t('settings.tabs.currencies'),
    payments: t('settings.tabs.payments'),
    'api-integrations': t('settings.tabs.email'),
    'api-clients': t('settings.tabs.api_keys'),
    prompts: t('settings.tabs.prompts'),
    license: t('settings.license.tabTitle'),
    data: t('settings.tabs.export'),
  };

  const availableTabs = Object.keys(activeTabLabelMap).filter(
    (tab) => isAdmin || ['profile', 'appearance', 'cookies'].includes(tab),
  );
  const requestedTab = searchParams.get('tab');
  const activeTab = requestedTab && availableTabs.includes(requestedTab) ? requestedTab : 'profile';
  const setActiveTab = (tab: string) => {
    const next = new URLSearchParams(searchParams);
    next.set('tab', tab);
    setSearchParams(next, { replace: true });
  };

  const activeTabLabel = activeTabLabelMap[activeTab] || t('settings.title');
  const activeTabDescriptionMap: Record<string, string> = {
    expenses: t(
      'settings.expenses.description',
      'Manage mobile expense settings, expense digest delivery, policy thresholds, validation rules, defaults, and approval notifications.'
    ),
  };

  return (
    <div className="h-full space-y-6 dashboard-highlight-mode dashboard-shell pb-12">
      {/* Hero Header */}
      <div className="dashboard-highlight-block dashboard-highlight-block-primary dashboard-hero bg-gradient-to-r from-primary/10 via-primary/5 to-transparent rounded-2xl border border-primary/20 p-6 md:p-7 backdrop-blur-sm">
        <div className="flex flex-col gap-5 xl:flex-row xl:items-center xl:justify-between">
          <div className="space-y-2 flex-1">
            <h1 className="text-balance text-3xl md:text-4xl font-bold tracking-tight leading-tight">{t('settings.title')}</h1>
            <p className="text-muted-foreground text-sm md:text-base">{t('settings.description')}</p>
            <div className="flex flex-wrap items-center gap-2 pt-1">
              <Badge variant="secondary" className="bg-primary/10 text-primary border-primary/20">
                <User className="w-3 h-3 mr-1" />
                {isAdmin ? t('common.admin') : t('common.user')}
              </Badge>
            </div>
          </div>
          <Settings2 className="w-16 h-16 text-primary/15 flex-shrink-0 hidden sm:block" />
        </div>
      </div>

      <div className="space-y-2 md:hidden">
        <label htmlFor="settings-section" className="block text-sm font-medium">
          {t('settings.section', 'Settings section')}
        </label>
        <select
          id="settings-section"
          value={activeTab}
          onChange={(event) => setActiveTab(event.target.value)}
          className="min-h-11 w-full rounded-md border border-input bg-background px-3 text-sm"
        >
          {availableTabs.map((tab) => <option key={tab} value={tab}>{activeTabLabelMap[tab]}</option>)}
        </select>
      </div>

      {/* Sidebar + Content */}
      <Tabs value={activeTab} onValueChange={setActiveTab} orientation="vertical" className="w-full">
        <div className="flex flex-col md:flex-row gap-6 items-start">

          {/* Vertical Sidebar */}
          <div className="hidden md:sticky md:top-6 md:block md:w-[220px] md:shrink-0 md:max-h-[calc(100dvh-7rem)] md:overflow-y-auto md:overscroll-contain">
            <TabsList aria-label={t('settings.title')} className="w-full h-auto items-stretch justify-start flex flex-col gap-0.5 bg-none bg-muted/20 p-2 rounded-xl border border-border shadow-none">

              {/* Personal */}
              <p className="px-3 py-1.5 text-xs font-semibold text-muted-foreground">
                {t('settings.categories.personal')}
              </p>
              <NavItem value="profile" icon={User} label={t('settings.tabs.profile')} activeTab={activeTab} />
              <NavItem value="appearance" icon={Palette} label={t('settings.tabs.appearance')} activeTab={activeTab} />
              <NavItem value="cookies" icon={Lock} label={t('settings.tabs.cookies')} activeTab={activeTab} />

              {isAdmin && (
                <>
                  {/* Company */}
                  <div className="border-t border-border/30 my-1" />
                  <p className="px-3 py-1.5 text-xs font-semibold text-muted-foreground">
                    {t('settings.categories.company')}
                  </p>
                  <NavItem value="company" icon={Building2} label={t('settings.tabs.company')} activeTab={activeTab} />
                  <NavItem value="invoices" icon={FileText} label={t('settings.tabs.invoices')} activeTab={activeTab} />
                  <NavItem value="expenses" icon={Receipt} label={t('settings.tabs.expenses')} activeTab={activeTab} />
                  <NavItem value="cashflow" icon={Landmark} label={t('settings.tabs.cashflow')} activeTab={activeTab} />
                  <NavItem value="sharing" icon={Share2} label={t('settings.tabs.sharing')} activeTab={activeTab} />
                  <NavItem value="discount-rules" icon={Percent} label={t('settings.tabs.discount_rules')} activeTab={activeTab} />

                  {/* Features */}
                  <div className="border-t border-border/30 my-1" />
                  <p className="px-3 py-1.5 text-xs font-semibold text-muted-foreground">
                    {t('settings.categories.features')}
                  </p>
                  <NavItem value="ai-config" icon={Cpu} label={t('settings.tabs.ai_config')} activeTab={activeTab} />
                  <NavItem value="gamification" icon={Trophy} label={t('settings.tabs.gamification')} activeTab={activeTab} />
                  <NavItem value="plugins" icon={Puzzle} label={t('settings.tabs.plugins')} activeTab={activeTab} />
                  <NavItem value="search" icon={Search} label={t('settings.tabs.search')} activeTab={activeTab} />
                  <NavItem value="export" icon={ExternalLink} label={t('settings.tabs.export_destinations')} activeTab={activeTab} />

                  {/* Integrations */}
                  <div className="border-t border-border/30 my-1" />
                  <p className="px-3 py-1.5 text-xs font-semibold text-muted-foreground">
                    {t('settings.categories.integrations')}
                  </p>
                  <NavItem value="notifications" icon={Bell} label={t('settings.tabs.email_notifications')} activeTab={activeTab} />
                  <NavItem value="currencies" icon={Coins} label={t('settings.tabs.currencies')} activeTab={activeTab} />
                  <NavItem value="payments" icon={CreditCard} label={t('settings.tabs.payments')} activeTab={activeTab} />
                  <NavItem value="api-integrations" icon={Mail} label={t('settings.tabs.email')} activeTab={activeTab} />
                  <NavItem value="api-clients" icon={ShieldCheck} label={t('settings.tabs.api_keys')} activeTab={activeTab} />

                  {/* System */}
                  <div className="border-t border-border/30 my-1" />
                  <p className="px-3 py-1.5 text-xs font-semibold text-muted-foreground">
                    {t('settings.categories.system')}
                  </p>
                  <NavItem value="prompts" icon={Terminal} label={t('settings.tabs.prompts')} activeTab={activeTab} />
                  <NavItem value="license" icon={Shield} label={t('settings.license.tabTitle')} activeTab={activeTab} />
                  <NavItem value="data" icon={Database} label={t('settings.tabs.export')} activeTab={activeTab} />
                </>
              )}
            </TabsList>
          </div>

          {/* Content Area */}
          <div className="w-full md:w-auto flex-1 min-w-0 rounded-2xl border border-border bg-card p-4 md:p-5">
            <div className="pb-4 mb-4 border-b border-border/40">
              <h2 className="text-lg md:text-xl font-semibold tracking-tight">{activeTabLabel}</h2>
              {activeTabDescriptionMap[activeTab] && (
                <p className="text-pretty text-sm text-muted-foreground">{activeTabDescriptionMap[activeTab]}</p>
              )}
            </div>
            <TabsContent value="profile" className="m-0 !animate-none">
              <UserProfileTab />
            </TabsContent>

            <TabsContent value="appearance" className="m-0 !animate-none">
              <AppearanceTab />
            </TabsContent>

            <TabsContent value="cookies" className="m-0 !animate-none">
              <CookieSettingsTab />
            </TabsContent>

            {isAdmin && (
              <>
                <TabsContent value="company" className="m-0 !animate-none">
                  <CompanyInfoTab isAdmin={isAdmin} />
                </TabsContent>

                <TabsContent value="invoices" className="m-0 !animate-none">
                  <InvoiceSettingsTab isAdmin={isAdmin} />
                </TabsContent>

                <TabsContent value="expenses" className="m-0 !animate-none">
                  <ExpensesSettingsTab isAdmin={isAdmin} />
                </TabsContent>

                <TabsContent value="cashflow" className="m-0 !animate-none">
                  <CashFlowSettingsTab />
                </TabsContent>

                <TabsContent value="sharing" className="m-0 !animate-none">
                  <SharingSettingsTab isAdmin={isAdmin} />
                </TabsContent>

                <TabsContent value="discount-rules" className="m-0 !animate-none">
                  <DiscountRulesTab isAdmin={isAdmin} />
                </TabsContent>

                <TabsContent value="ai-config" className="m-0 !animate-none">
                  <AIConfigTab isAdmin={isAdmin} />
                </TabsContent>

                <TabsContent value="gamification" className="m-0 !animate-none">
                  <GamificationTab isAdmin={isAdmin} />
                </TabsContent>

                <TabsContent value="plugins" className="m-0 !animate-none">
                  <PluginsTab isAdmin={isAdmin} />
                </TabsContent>

                <TabsContent value="notifications" className="m-0 !animate-none">
                  <NotificationsTab isAdmin={isAdmin} />
                </TabsContent>

                <TabsContent value="currencies" className="m-0 !animate-none">
                  <CurrenciesTab isAdmin={isAdmin} />
                </TabsContent>

                <TabsContent value="payments" className="m-0 !animate-none">
                  <PaymentSettingsTab />
                </TabsContent>

                <TabsContent value="search" className="m-0 !animate-none">
                  <SearchSettingsTab isAdmin={isAdmin} />
                </TabsContent>

                <TabsContent value="export" className="m-0 !animate-none">
                  <ExportDestinationsTab isAdmin={isAdmin} />
                </TabsContent>

                <TabsContent value="api-integrations" className="m-0 !animate-none">
                  <EmailIntegrationSettingsTab />
                </TabsContent>

                <TabsContent value="api-clients" className="m-0 !animate-none">
                  <APIClientManagementTab />
                </TabsContent>

                <TabsContent value="prompts" className="m-0 !animate-none">
                  <PromptManagement />
                </TabsContent>

                <TabsContent value="license" className="m-0 !animate-none">
                  <LicenseManagementTab />
                </TabsContent>

                <TabsContent value="data" className="m-0 !animate-none">
                  <DataManagementTab isAdmin={isAdmin} />
                </TabsContent>
              </>
            )}
          </div>
        </div>
      </Tabs>
    </div>
  );
};

export default Settings;
