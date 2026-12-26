import { act, fireEvent, render, screen } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { CookieConsentBanner } from '../CookieConsentBanner';
import { trackPageView } from '../utils/pagePath';
import { CookieSettingsTab } from '@/components/settings/CookieSettingsTab';

vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn(), info: vi.fn() } }));

// The shared test setup stores nothing; consent has to be remembered.
const stored = new Map<string, string>();
const working = {
  getItem: (key: string) => stored.get(key) ?? null,
  setItem: (key: string, value: string) => { stored.set(key, value); },
  removeItem: (key: string) => { stored.delete(key); },
};
const refuse = () => { throw new Error('storage unavailable'); };
const broken = { getItem: refuse, setItem: refuse, removeItem: refuse };
const useStorage = (storage: object) =>
  Object.defineProperty(window, 'localStorage', { value: storage, writable: true, configurable: true });

const analytics = { googleAnalytics: { trackingId: 'GA_TEST', enabled: true } };
const banner = () => screen.queryByTestId('consent-banner');
const modal = () => screen.queryByRole('dialog', { name: 'Cookie Preferences' });
const analyticsScript = () => document.querySelector('script[src*="googletagmanager"]');
const wait = (ms: number) => act(() => { vi.advanceTimersByTime(ms); });
const press = (name: RegExp | string) => fireEvent.click(screen.getByRole('button', { name }));
const visit = () => render(<CookieConsentBanner analyticsConfig={analytics} />);
const openPreferences = () => { press(/Open cookie preferences/); wait(100); };

beforeEach(() => {
  window.matchMedia = vi.fn().mockReturnValue({ matches: false, addEventListener: vi.fn(), removeEventListener: vi.fn() });
  vi.useFakeTimers();
  stored.clear();
  useStorage(working);
});

afterEach(() => {
  document.querySelectorAll('script[src*="googletagmanager"]').forEach((script) => script.remove());
  delete (window as any).dataLayer;
  delete (window as any).gtag;
  vi.useRealTimers();
});

describe('cookie consent', () => {
  it('stores nothing and loads no analytics before an answer', () => {
    visit();

    expect(banner()).toBeInTheDocument();
    expect(stored.size).toBe(0);
    expect(analyticsScript()).toBeNull();
  });

  it('remembers "Accept All", loads analytics and does not ask again', () => {
    vi.setSystemTime(new Date('2026-03-01T12:00:00Z'));
    const first = visit();

    press(/Accept all cookies/);
    wait(300);

    expect(banner()).toBeNull();
    expect(analyticsScript()).not.toBeNull();
    expect(Object.fromEntries(stored)).toEqual({
      cookieConsent: 'accepted',
      cookieConsent_analytics: 'true',
      cookieConsent_marketing: 'true',
      cookieConsent_timestamp: String(Date.parse('2026-03-01T12:00:00Z')),
      cookieConsent_version: '1.0.0',
    });
    first.unmount();
    visit();
    expect(banner()).toBeNull();
  });

  it('remembers "Reject All", loads no analytics and does not ask again', () => {
    const first = visit();

    press(/Reject all optional cookies/);
    wait(300);

    expect(banner()).toBeNull();
    expect(analyticsScript()).toBeNull();
    expect(stored.get('cookieConsent')).toBe('custom');
    expect(stored.get('cookieConsent_analytics')).toBe('false');
    expect(stored.get('cookieConsent_marketing')).toBe('false');
    first.unmount();
    visit();
    expect(banner()).toBeNull();
    expect(analyticsScript()).toBeNull();
  });

  it('makes rejecting as prominent as accepting', () => {
    visit();

    expect(screen.getByRole('button', { name: /Reject all optional cookies/ }).className)
      .toBe(screen.getByRole('button', { name: /Accept all cookies/ }).className);
  });

  it('starts with optional cookies off and essential ones locked on', () => {
    visit();
    openPreferences();

    expect(screen.getByRole('checkbox', { name: /Enable analytics/ })).not.toBeChecked();
    expect(screen.getByRole('checkbox', { name: /Enable marketing/ })).not.toBeChecked();
    const essential = screen.getByRole('checkbox', { name: /Essential/ });
    expect(essential).toBeChecked();
    expect(essential).toBeDisabled();
  });

  it('saves each choice separately', () => {
    visit();
    openPreferences();
    fireEvent.click(screen.getByRole('checkbox', { name: /Enable marketing/ }));
    press('Save Preferences');
    wait(300);

    expect(stored.get('cookieConsent')).toBe('custom');
    expect(stored.get('cookieConsent_marketing')).toBe('true');
    expect(stored.get('cookieConsent_analytics')).toBe('false');
    expect(analyticsScript()).toBeNull();
    expect(modal()).toBeNull();
    expect(banner()).toBeNull();
  });

  it('forgets unsaved choices when cancelled', () => {
    visit();
    openPreferences();
    fireEvent.click(screen.getByRole('checkbox', { name: /Enable analytics/ }));
    press('Cancel');

    expect(stored.size).toBe(0);
    expect(banner()).toBeInTheDocument();
    openPreferences();
    expect(screen.getByRole('checkbox', { name: /Enable analytics/ })).not.toBeChecked();
  });

  it('removes analytics when consent is withdrawn', () => {
    visit();
    press(/Accept all cookies/);
    wait(300);
    act(() => { analyticsScript()!.dispatchEvent(new Event('load')); });
    const sent = () => ((window as any).dataLayer as unknown[][]).map((args) => Array.from(args));
    expect(sent()).toContainEqual(['consent', 'default', { analytics_storage: 'granted', ad_storage: 'denied' }]);

    act(() => { window.dispatchEvent(new CustomEvent('openCookiePreferences')); });
    fireEvent.click(screen.getByRole('checkbox', { name: /Disable analytics/ }));
    press('Save Preferences');

    expect(analyticsScript()).toBeNull();
    expect(stored.get('cookieConsent_analytics')).toBe('false');
    expect(sent()).toContainEqual(['consent', 'update', { analytics_storage: 'denied' }]);
    const before = sent().length;
    trackPageView('/invoices');
    expect(sent()).toHaveLength(before);
  });

  it('keeps keyboard focus inside the dialog and closes on Escape', () => {
    visit();
    openPreferences();
    const close = screen.getByRole('button', { name: 'Close cookie preferences' });
    const save = screen.getByRole('button', { name: 'Save Preferences' });

    expect(close).toHaveFocus();
    fireEvent.keyDown(close, { key: 'Tab', shiftKey: true });
    expect(save).toHaveFocus();
    fireEvent.keyDown(save, { key: 'Tab' });
    expect(close).toHaveFocus();
    fireEvent.keyDown(close, { key: 'Escape' });
    expect(modal()).toBeNull();
  });

  it('does not take the keyboard away from a dialog opened straight away', () => {
    visit();
    openPreferences();
    wait(500);

    expect(modal()).toContainElement(document.activeElement as HTMLElement);
  });

  it('still takes an answer when the browser refuses to store it', () => {
    useStorage(broken);
    visit();

    press(/Accept all cookies/);
    wait(300);

    expect(banner()).toBeNull();
    expect(analyticsScript()).not.toBeNull();
  });

  it('does not ask again after choices were saved in Settings', async () => {
    vi.useRealTimers();
    const settings = render(
      <QueryClientProvider client={new QueryClient()}><CookieSettingsTab /></QueryClientProvider>
    );
    fireEvent.click((await screen.findAllByRole('switch')).find((s) => !(s as HTMLButtonElement).disabled)!);
    fireEvent.click(screen.getByRole('button', { name: /Save Changes/ }));
    await vi.waitFor(() => expect(stored.get('cookieConsent_analytics')).toBe('true'));
    settings.unmount();

    visit();

    expect(banner()).toBeNull();
    expect(stored.get('cookieConsent')).toBe('custom');
  });
});
