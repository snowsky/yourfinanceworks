/**
 * Where to send a message to a sandboxed plugin frame.
 *
 * A frame sandboxed without `allow-same-origin` has an opaque origin ("null"), which
 * no target origin can name: a message addressed to its URL is silently dropped.
 * Callers must already have checked that the message came from their own frame.
 */
export function replyOrigin(messageOrigin: string, frameUrl: string): string | null {
  if (messageOrigin === 'null') return '*';
  const expected = new URL(frameUrl, window.location.href).origin;
  return messageOrigin === expected ? expected : null;
}

/** Sandbox for plugin frames: scripts, forms and popups, but no access to this site. */
export const PLUGIN_FRAME_SANDBOX = 'allow-scripts allow-forms allow-popups';
