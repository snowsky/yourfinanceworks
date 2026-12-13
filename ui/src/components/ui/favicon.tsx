import { useEffect } from 'react';
import { useLocation, matchPath } from 'react-router-dom';
import { useTranslation } from 'react-i18next';
import { API_BASE_URL } from '@/lib/api';
import { APP_NAME } from '@/constants/app';

interface FaviconProps {
  logoUrl?: string;
  companyName?: string;
  pluginTitle?: string;
}

// Titles use route labels only. Never include record names, shared tokens or query values.
const pageLabels: Record<string, [string, string]> = {
  '/': ['navigation.dashboard', 'Dashboard'],
  '/login': ['auth.login', 'Sign in'],
  '/signup': ['signup.title', 'Sign up'],
  '/oauth-callback': ['auth.login', 'Sign in'],
  '/forgot-password': ['auth.forgot_password', 'Forgot password'],
  '/reset-password': ['auth.reset_password', 'Reset password'],
  '/shared/:token': ['sharing.title', 'Shared record'],
  '/portal/dashboard': ['portal.dashboard.yourInvoices', 'Your invoices'],
  '/portal/verify/:token': ['portal.verify.title', 'Verify sign-in'],
  '/portal/:slug': ['portal.defaultName', 'Client portal'],
  '/p/:pluginId/*': ['plugins.title', 'Public tools'],
  '/expenses/import': ['expenses.page.title', 'Import expenses'],
  '/expenses/recycle-bin': ['expenseRecycleBin.title', 'Expense recycle bin'],
  '/statements/recycle-bin': ['statementRecycleBin.title', 'Statement recycle bin'],
  '/recycle-bin': ['recycleBin.title', 'Invoice recycle bin'],
  '/statements': ['navigation.bank_statements', 'Bank statements'],
  '/approvals/reports': ['approvalReports.title', 'Approval reports'],
  '/reports/accounting-tax-export': ['reports.accounting_tax_export', 'Accounting and tax export'],
  '/reports/:reportType': ['reports.details', 'Report details'],
  '/subscriptions/:id': ['subscriptions.details', 'Subscription details'],
  '/inventory/new-inventory': ['inventory.new_invoice', 'New inventory invoice'],
  '/invoices/new-manual': ['invoices.new_manual', 'New manual invoice'],
  '/organization-join-requests': ['organization.join_requests', 'Organization join requests'],
  '/projects': ['projects.title', 'Projects'],
  '/time': ['timeTracking.title', 'Time tracking'],
  '/cashflow': ['finances.cashflow', 'Cash flow'],
  '/prompts': ['prompts.title', 'Prompts'],
  '/attachments': ['attachments.title', 'Attachments'],
  '/activity': ['activity.title', 'Activity'],
};

export function Favicon({ logoUrl, companyName, pluginTitle }: FaviconProps) {
  const { pathname } = useLocation();
  const { t } = useTranslation();

  useEffect(() => {
    const path = pathname.toLowerCase().replace(/\/$/, '') || '/';
    const match = Object.keys(pageLabels).find(pattern => matchPath(pattern, path));
    const [, section, action] = path.split('/');
    const label = match && pageLabels[match];
    // Unmatched paths may be valid (plugin routes still loading, new routes); the
    // NotFound page sets its own title, so fall back to just company and app name.
    let title = pluginTitle;
    // NotFound marks the body, because this component loads lazily and can run
    // after NotFound has already set its own title.
    if (document.body.dataset.notFound === pathname) title = t('notFound.title', 'Page not found');
    if (label) {
      title = t(label[0], label[1]);
    } else if (/^(dashboard|invoices|clients|expenses|payments|anomalies|reminders|workflows|finances|subscriptions|approvals|settings|users|super-admin|audit-log|analytics|reports|inventory)$/.test(section)) {
      const name = t('navigation.' + section.replace(/-/g, '_'));
      title = ['view', 'edit', 'new'].includes(action) ? [t('common.' + action), name].join(' · ') : name;
    }
    document.title = [title, companyName, APP_NAME].filter(Boolean).join(' – ');
  }, [pathname, t, companyName, pluginTitle]);


  useEffect(() => {
    const updateFavicon = () => {
      if (logoUrl) {
        // Remove all existing favicon links when using company logo
        const existingLinks = document.querySelectorAll('link[rel*="icon"]');
        existingLinks.forEach(link => link.remove());

        // Use company logo as favicon
        const link = document.createElement('link');
        link.rel = 'icon';
        link.type = 'image/x-icon';
        link.href = `${API_BASE_URL}${logoUrl}`;
        document.head.appendChild(link);

        // Also add apple-touch-icon for mobile
        const appleLink = document.createElement('link');
        appleLink.rel = 'apple-touch-icon';
        appleLink.href = `${API_BASE_URL}${logoUrl}`;
        document.head.appendChild(appleLink);
      }
      // If no logoUrl, leave the favicon from index.html alone (no flash)
    };

    updateFavicon();
  }, [logoUrl]);

  return null; // This component doesn't render anything
}