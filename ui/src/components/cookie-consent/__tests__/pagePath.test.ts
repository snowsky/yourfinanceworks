import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { sanitizePagePath, setPageViewsAllowed, trackPageView } from '../utils/pagePath';

describe('sanitizePagePath', () => {
  it('keeps screens that name no record', () => {
    expect(sanitizePagePath('/')).toBe('/');
    expect(sanitizePagePath('/invoices')).toBe('/invoices');
    expect(sanitizePagePath('/reports/expense')).toBe('/reports/expense');
    expect(sanitizePagePath('/settings')).toBe('/settings');
  });

  it('masks record ids', () => {
    expect(sanitizePagePath('/invoices/123')).toBe('/invoices/:id');
    expect(sanitizePagePath('/invoices/edit/123')).toBe('/invoices/edit/:id');
    expect(sanitizePagePath('/clients/45')).toBe('/clients/:id');
    expect(sanitizePagePath('/expenses/view/7')).toBe('/expenses/view/:id');
    expect(sanitizePagePath('/subscriptions/3f2504e0-4f89-41d3-9a0c-0305e82c3301')).toBe('/subscriptions/:id');
  });

  it('masks the token in a share link or login link', () => {
    expect(sanitizePagePath('/shared/abcDEF123_secret-token')).toBe('/shared/:token');
    expect(sanitizePagePath('/shared/x')).toBe('/shared/:token');
    expect(sanitizePagePath('/portal/verify/k3Yz9-secretvalue')).toBe('/portal/verify/:token');
  });

  it('masks a portal name but keeps the portal screens', () => {
    expect(sanitizePagePath('/portal/acme-corp')).toBe('/portal/:slug');
    expect(sanitizePagePath('/portal/dashboard')).toBe('/portal/dashboard');
  });

  it('never keeps a query string or hash', () => {
    expect(sanitizePagePath('/reset-password?token=abc123')).toBe('/reset-password');
    expect(sanitizePagePath('/invoices/9?client=Acme#notes')).toBe('/invoices/:id');
  });

  it('masks any long random-looking segment', () => {
    expect(sanitizePagePath('/something/AbCdEfGhIjKlMnOp1234')).toBe('/something/:id');
  });

  it('handles empty and trailing slashes', () => {
    expect(sanitizePagePath('')).toBe('/');
    expect(sanitizePagePath('/invoices/')).toBe('/invoices');
  });
});

describe('trackPageView', () => {
  beforeEach(() => {
    setPageViewsAllowed(true);
  });

  afterEach(() => {
    setPageViewsAllowed(false);
    delete (window as unknown as { gtag?: unknown }).gtag;
  });

  it('does nothing until analytics has been loaded', () => {
    expect(() => trackPageView('/invoices/1')).not.toThrow();
  });

  it('sends the sanitized path, with no title, referrer or query', () => {
    const gtag = vi.fn();
    (window as unknown as { gtag: unknown }).gtag = gtag;
    trackPageView('/shared/abcDEF123_secret-token?x=1');

    const sent = JSON.stringify(gtag.mock.calls);
    expect(sent).not.toContain('secret-token');
    expect(sent).not.toContain('x=1');
    const event = gtag.mock.calls.find((c) => c[0] === 'event');
    expect(event?.[1]).toBe('page_view');
    expect(event?.[2]).toMatchObject({ page_path: '/shared/:token', page_title: '/shared/:token' });
    const set = gtag.mock.calls.find((c) => c[0] === 'set');
    expect(set?.[1]).toMatchObject({ page_referrer: '' });
  });

  it('sends nothing once consent is withdrawn, even though gtag is still defined', () => {
    const gtag = vi.fn();
    (window as unknown as { gtag: unknown }).gtag = gtag;
    trackPageView('/invoices');
    expect(gtag).toHaveBeenCalled();

    gtag.mockClear();
    setPageViewsAllowed(false); // what removeAnalyticsScripts does on withdrawal
    trackPageView('/invoices/2');
    expect(gtag).not.toHaveBeenCalled();

    setPageViewsAllowed(true); // consent given again and analytics reloaded
    trackPageView('/invoices/3');
    expect(gtag).toHaveBeenCalled();
  });

  it('sends nothing before analytics has been loaded with consent', () => {
    setPageViewsAllowed(false);
    const gtag = vi.fn();
    (window as unknown as { gtag: unknown }).gtag = gtag;
    trackPageView('/invoices');
    expect(gtag).not.toHaveBeenCalled();
  });
});
