import React, { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { SettingsSectionContext, useUnsavedSections } from '@/hooks/useSettingsDraft';
import { useUnsavedChanges } from '@/hooks/useUnsavedChanges';
import { useTranslation } from "react-i18next";
import { useSearchParams } from "react-router-dom";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Badge } from "@/components/ui/badge";
import { cn } from "@/lib/utils";
import {
  ChevronDown, ChevronUp, Building2, FileText, Percent, Cpu, Bell, Coins, Receipt, Search,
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

// Same cue as the main sidebar: a fade plus a button when more items are out of view.
const NavScrollButton = ({ direction, visible, label, onClick }: {
  direction: 'up' | 'down'; visible: boolean; label: string; onClick: () => void;
}) => {
  const Icon = direction === 'up' ? ChevronUp : ChevronDown;
  return (
    <div
      className={cn(
        "pointer-events-none absolute inset-x-0 z-10 flex h-10 justify-center from-background via-background/80 to-transparent transition-[opacity,visibility] duration-300 motion-reduce:transition-none",
        direction === 'up' ? "top-0 items-start bg-gradient-to-b pt-1" : "bottom-0 items-end bg-gradient-to-t pb-1",
        visible ? "visible opacity-100" : "invisible opacity-0",
      )}
    >
      <button
        type="button"
        aria-label={label}
        onClick={onClick}
        className="pointer-events-auto flex h-6 w-6 items-center justify-center rounded-full border border-border bg-background text-foreground shadow-sm transition-colors hover:bg-muted focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
      >
        <Icon className="h-3 w-3" />
      </button>
    </div>
  );
};

// Opened sections stay mounted while hidden, so switching sections keeps unsaved edits.
const SectionPanel = ({ value, activeTab, opened, reportUnsaved, children }: {
  value: string; activeTab: string; opened: ReadonlySet<string>; children: React.ReactNode;
  reportUnsaved: ReturnType<typeof useUnsavedSections>['reportUnsaved'];
}) => {
  const context = useMemo(() => ({ section: value, reportUnsaved }), [value, reportUnsaved]);
  return (
    <TabsContent value={value} forceMount={opened.has(value) || undefined} hidden={value !== activeTab} className="m-0 !animate-none">
      <SettingsSectionContext.Provider value={context}>{children}</SettingsSectionContext.Provider>
    </TabsContent>
  );
};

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

  const [opened, setOpened] = useState<ReadonlySet<string>>(() => new Set([activeTab]));
  useEffect(() => {
    setOpened((prev) => (prev.has(activeTab) ? prev : new Set(prev).add(activeTab)));
  }, [activeTab]);

  const { unsavedSections, reportUnsaved } = useUnsavedSections();
  const { unsavedDialog } = useUnsavedChanges(
    unsavedSections.length > 0,
    t('settings.unsaved_description', { sections: unsavedSections.map((section) => activeTabLabelMap[section]).join(', ') }),
  );

  const heroRef = useRef<HTMLDivElement>(null);
  const [heroHidden, setHeroHidden] = useState(false);
  useEffect(() => {
    const update = () => {
      const hero = heroRef.current;
      const header = document.querySelector('header');
      if (hero) setHeroHidden(hero.getBoundingClientRect().bottom < (header?.offsetHeight ?? 0));
    };
    update();
    window.addEventListener('scroll', update, { passive: true });
    window.addEventListener('resize', update);
    return () => {
      window.removeEventListener('scroll', update);
      window.removeEventListener('resize', update);
    };
  }, []);

  const navRef = useRef<HTMLDivElement>(null);
  const [canScroll, setCanScroll] = useState({ up: false, down: false });
  const updateNavScroll = useCallback(() => {
    const nav = navRef.current;
    if (!nav) return;
    const up = nav.scrollTop > 2;
    const down = nav.scrollTop + nav.clientHeight < nav.scrollHeight - 2;
    setCanScroll((prev) => (prev.up === up && prev.down === down ? prev : { up, down }));
  }, []);

  useEffect(() => {
    const nav = navRef.current;
    if (!nav) return;
    const observer = new ResizeObserver(updateNavScroll);
    observer.observe(nav);
    return () => observer.disconnect();
  }, [updateNavScroll]);

  // Bring the active section into view inside the menu without moving the page.
  useLayoutEffect(() => {
    const nav = navRef.current;
    const item = nav?.querySelector<HTMLElement>('[role="tab"][data-state="active"]');
    if (nav && item) {
      const navBox = nav.getBoundingClientRect();
      const itemBox = item.getBoundingClientRect();
      const margin = 40;
      if (itemBox.top < navBox.top + margin) {
        nav.scrollTop -= navBox.top + margin - itemBox.top;
      } else if (itemBox.bottom > navBox.bottom - margin) {
        nav.scrollTop += itemBox.bottom - navBox.bottom + margin;
      }
    }
    updateNavScroll();
  }, [activeTab, isAdmin, updateNavScroll]);

  const scrollNav = (direction: 'up' | 'down') => {
    const reduceMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    navRef.current?.scrollBy({
      top: direction === 'down' ? 200 : -200,
      behavior: reduceMotion ? 'auto' : 'smooth',
    });
  };

  const activeTabLabel = activeTabLabelMap[activeTab] || t('settings.title');
  const activeTabDescriptionMap: Record<string, string> = {
    expenses: t(
      'settings.expenses.description',
      'Manage mobile expense settings, expense digest delivery, policy thresholds, validation rules, defaults, and approval notifications.'
    ),
  };

  return (
    <div>
      {unsavedDialog}
      {/* Stands in for the hero once it has scrolled away. Zero height, so it never shifts the page. */}
      <div aria-hidden="true" className="pointer-events-none sticky top-[var(--app-header-h,65px)] z-[9] -mx-4 h-0 md:-mx-8">
        <div
          className={cn(
            "flex h-14 items-center gap-3 border-b border-border bg-background px-4 transition-opacity duration-150 motion-reduce:transition-none md:px-8",
            heroHidden ? "opacity-100" : "opacity-0",
          )}
        >
          <span className="shrink-0 text-xl font-bold tracking-tight">{t('settings.title')}</span>
          <span className="text-muted-foreground">/</span>
          <span className="min-w-0 truncate text-sm font-medium text-muted-foreground">{activeTabLabel}</span>
        </div>
      </div>

      <div className="space-y-6 dashboard-highlight-mode dashboard-shell">
      {/* Hero Header */}
      <div ref={heroRef} className="dashboard-highlight-block dashboard-highlight-block-primary dashboard-hero bg-gradient-to-r from-primary/10 via-primary/5 to-transparent rounded-2xl border border-primary/20 p-6 md:p-7 backdrop-blur-sm">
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
          {t('settings.section')}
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
          <div className="relative hidden overflow-hidden rounded-xl border border-border bg-background md:sticky md:top-[calc(var(--app-header-h,65px)_+_5rem)] md:block md:w-[220px] md:shrink-0">
            <NavScrollButton direction="up" visible={canScroll.up} label={t('settings.scroll_up')} onClick={() => scrollNav('up')} />
            <div
              ref={navRef}
              onScroll={updateNavScroll}
              className="scrollbar-hide max-h-[calc(100dvh_-_var(--app-header-h,65px)_-_15.25rem)] overflow-y-auto overscroll-contain"
            >
            <TabsList aria-label={t('settings.title')} className="w-full h-auto items-stretch justify-start flex flex-col gap-0.5 bg-none bg-transparent p-2 rounded-none border-0 shadow-none backdrop-blur-none">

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
            <NavScrollButton direction="down" visible={canScroll.down} label={t('settings.scroll_down')} onClick={() => scrollNav('down')} />
          </div>

          {/* Content Area */}
          <div className="w-full md:w-auto flex-1 min-w-0 rounded-2xl border border-border bg-card p-4 md:p-5">
            <div className="pb-4 mb-4 border-b border-border/40">
              <h2 className="text-lg md:text-xl font-semibold tracking-tight">{activeTabLabel}</h2>
              {activeTabDescriptionMap[activeTab] && (
                <p className="text-pretty text-sm text-muted-foreground">{activeTabDescriptionMap[activeTab]}</p>
              )}
            </div>
            <SectionPanel value="profile" activeTab={activeTab} opened={opened} reportUnsaved={reportUnsaved}>
              <UserProfileTab />
            </SectionPanel>

            <SectionPanel value="appearance" activeTab={activeTab} opened={opened} reportUnsaved={reportUnsaved}>
              <AppearanceTab />
            </SectionPanel>

            <SectionPanel value="cookies" activeTab={activeTab} opened={opened} reportUnsaved={reportUnsaved}>
              <CookieSettingsTab />
            </SectionPanel>

            {isAdmin && (
              <>
                <SectionPanel value="company" activeTab={activeTab} opened={opened} reportUnsaved={reportUnsaved}>
                  <CompanyInfoTab isAdmin={isAdmin} />
                </SectionPanel>

                <SectionPanel value="invoices" activeTab={activeTab} opened={opened} reportUnsaved={reportUnsaved}>
                  <InvoiceSettingsTab isAdmin={isAdmin} />
                </SectionPanel>

                <SectionPanel value="expenses" activeTab={activeTab} opened={opened} reportUnsaved={reportUnsaved}>
                  <ExpensesSettingsTab isAdmin={isAdmin} />
                </SectionPanel>

                <SectionPanel value="cashflow" activeTab={activeTab} opened={opened} reportUnsaved={reportUnsaved}>
                  <CashFlowSettingsTab />
                </SectionPanel>

                <SectionPanel value="sharing" activeTab={activeTab} opened={opened} reportUnsaved={reportUnsaved}>
                  <SharingSettingsTab isAdmin={isAdmin} />
                </SectionPanel>

                <SectionPanel value="discount-rules" activeTab={activeTab} opened={opened} reportUnsaved={reportUnsaved}>
                  <DiscountRulesTab isAdmin={isAdmin} />
                </SectionPanel>

                <SectionPanel value="ai-config" activeTab={activeTab} opened={opened} reportUnsaved={reportUnsaved}>
                  <AIConfigTab isAdmin={isAdmin} />
                </SectionPanel>

                <SectionPanel value="gamification" activeTab={activeTab} opened={opened} reportUnsaved={reportUnsaved}>
                  <GamificationTab isAdmin={isAdmin} />
                </SectionPanel>

                <SectionPanel value="plugins" activeTab={activeTab} opened={opened} reportUnsaved={reportUnsaved}>
                  <PluginsTab isAdmin={isAdmin} />
                </SectionPanel>

                <SectionPanel value="notifications" activeTab={activeTab} opened={opened} reportUnsaved={reportUnsaved}>
                  <NotificationsTab isAdmin={isAdmin} />
                </SectionPanel>

                <SectionPanel value="currencies" activeTab={activeTab} opened={opened} reportUnsaved={reportUnsaved}>
                  <CurrenciesTab isAdmin={isAdmin} />
                </SectionPanel>

                <SectionPanel value="payments" activeTab={activeTab} opened={opened} reportUnsaved={reportUnsaved}>
                  <PaymentSettingsTab />
                </SectionPanel>

                <SectionPanel value="search" activeTab={activeTab} opened={opened} reportUnsaved={reportUnsaved}>
                  <SearchSettingsTab isAdmin={isAdmin} />
                </SectionPanel>

                <SectionPanel value="export" activeTab={activeTab} opened={opened} reportUnsaved={reportUnsaved}>
                  <ExportDestinationsTab isAdmin={isAdmin} />
                </SectionPanel>

                <SectionPanel value="api-integrations" activeTab={activeTab} opened={opened} reportUnsaved={reportUnsaved}>
                  <EmailIntegrationSettingsTab />
                </SectionPanel>

                <SectionPanel value="api-clients" activeTab={activeTab} opened={opened} reportUnsaved={reportUnsaved}>
                  <APIClientManagementTab />
                </SectionPanel>

                <SectionPanel value="prompts" activeTab={activeTab} opened={opened} reportUnsaved={reportUnsaved}>
                  <PromptManagement />
                </SectionPanel>

                <SectionPanel value="license" activeTab={activeTab} opened={opened} reportUnsaved={reportUnsaved}>
                  <LicenseManagementTab />
                </SectionPanel>

                <SectionPanel value="data" activeTab={activeTab} opened={opened} reportUnsaved={reportUnsaved}>
                  <DataManagementTab isAdmin={isAdmin} />
                </SectionPanel>
              </>
            )}
          </div>
        </div>
      </Tabs>
      </div>
    </div>
  );
};

export default Settings;
