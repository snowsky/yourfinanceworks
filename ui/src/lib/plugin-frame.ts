/** Sandbox for plugin frames: scripts, forms and popups, but no access to this site. */
export const PLUGIN_FRAME_SANDBOX = 'allow-scripts allow-forms allow-popups';

/** A value only the page we load into the frame is given (works without HTTPS). */
export function frameNonce(): string {
  return Array.from(crypto.getRandomValues(new Uint8Array(16)), (b) => b.toString(16).padStart(2, '0')).join('');
}

/** The frame address carrying the nonce in its fragment, which is never sent to a server. */
export function withNonce(url: string, nonce: string): string {
  return `${url.split('#')[0]}#yfw_nonce=${nonce}`;
}

/**
 * Hand a sign-in token to the plugin page that asked for it.
 *
 * Callers must have checked that the message came from their own frame. That is not
 * enough, since the frame may have moved to another site, so:
 * - a page with a real origin must be at the frame's address;
 * - a sandboxed page has an opaque origin ("null"), which proves nothing and which no
 *   target origin can name. It must repeat the nonce it was loaded with and send a
 *   MessagePort, and the token goes back on that port. A wildcard is never used.
 */
export function sendPluginToken(
  event: MessageEvent,
  frame: HTMLIFrameElement,
  token: string,
  nonce?: string,
): boolean {
  const message = { type: 'AUTH_TOKEN', token };
  const port = event.ports?.[0];
  const expected = new URL(frame.src, window.location.href).origin;

  if (event.origin === expected) {
    if (port) port.postMessage(message);
    else frame.contentWindow?.postMessage(message, expected);
    return true;
  }
  if (event.origin === 'null' && port && nonce && event.data?.nonce === nonce) {
    port.postMessage(message);
    return true;
  }
  console.warn('Plugin frame sign-in refused; see the sidecar plugin guide.');
  return false;
}
