/** Sandbox for plugin frames: scripts, forms and popups, but no access to this site. */
export const PLUGIN_FRAME_SANDBOX = 'allow-scripts allow-forms allow-popups';

/**
 * Hand a sign-in token to the plugin page that asked for it.
 *
 * A sandboxed frame has an opaque origin, which no target origin can name, and a
 * wildcard would deliver the token to whatever page the frame holds by then. So a
 * sandboxed plugin sends a MessagePort with its request: only the page that made
 * the channel can read what comes back on it.
 *
 * A request without a port is answered only if it has a real origin that matches
 * the frame's address. Callers must have checked that it came from their own frame.
 */
export function sendPluginToken(event: MessageEvent, frame: HTMLIFrameElement, token: string): boolean {
  const message = { type: 'AUTH_TOKEN', token };
  const port = event.ports?.[0];
  if (port) {
    port.postMessage(message);
    return true;
  }
  const expected = new URL(frame.src, window.location.href).origin;
  if (event.origin === expected) {
    frame.contentWindow?.postMessage(message, expected);
    return true;
  }
  console.warn('Plugin frame asked to sign in without a message port; see the sidecar plugin guide.');
  return false;
}
