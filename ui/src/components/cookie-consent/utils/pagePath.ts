// Page paths sent to analytics: what screen, never which record or which secret link.
//
// A raw URL can hold a record id (/invoices/123), a share or login token
// (/shared/<token>, /portal/verify/<token>) or a query string with a reset token. Analytics
// only needs to know the screen, so ids and tokens are masked and the query string, hash and
// page title (which can hold a client or invoice name) are never sent.

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const OPAQUE = /^[A-Za-z0-9_-]{16,}$/; // long random-looking segment

// A segment that follows one of these is a secret link token
const TOKEN_AFTER = new Set(['shared', 'verify']);
// /portal/<slug> is a client's portal name; these portal words are real screens
const PORTAL_SCREENS = new Set(['dashboard', 'verify']);

export function sanitizePagePath(pathname: string): string {
  const path = (pathname || '/').split(/[?#]/)[0];
  const segments = path.split('/').filter(Boolean);
  const out: string[] = [];

  segments.forEach((segment, i) => {
    const previous = i > 0 ? segments[i - 1].toLowerCase() : '';
    if (TOKEN_AFTER.has(previous)) {
      out.push(':token');
    } else if (previous === 'portal' && !PORTAL_SCREENS.has(segment.toLowerCase())) {
      out.push(':slug');
    } else if (/^\d+$/.test(segment) || UUID.test(segment) || OPAQUE.test(segment)) {
      out.push(':id');
    } else {
      out.push(segment);
    }
  });

  return '/' + out.join('/');
}

// True only while analytics is loaded AND the visitor currently consents. The existence of
// window.gtag is not proof of consent: it stays defined after consent is withdrawn.
let pageViewsAllowed = false;

export function setPageViewsAllowed(allowed: boolean): void {
  pageViewsAllowed = allowed;
}

/** Send one page view with a sanitized path. Does nothing unless analytics is loaded and consented. */
export function trackPageView(pathname: string): void {
  if (!pageViewsAllowed) return;
  const gtag = (window as unknown as { gtag?: (...args: unknown[]) => void }).gtag;
  if (typeof gtag !== 'function') return;

  const page = sanitizePagePath(pathname);
  const location = (window.location?.origin ?? '') + page;
  // 'set' makes automatic events (scroll, downloads) reuse the sanitized values too
  gtag('set', { page_location: location, page_title: page, page_referrer: '' });
  gtag('event', 'page_view', { page_path: page, page_location: location, page_title: page });
}
