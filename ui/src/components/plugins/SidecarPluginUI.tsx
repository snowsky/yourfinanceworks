import React, { useEffect, useRef } from 'react';
import { apiRequest } from '@/lib/api';
import { PLUGIN_FRAME_SANDBOX, replyOrigin } from '@/lib/plugin-frame';

interface SidecarPluginUIProps {
  pluginId: string;
  uiEntry: string;
  title?: string;
}

/**
 * SidecarPluginUI handles the secure authentication handshake for sidecar plugins
 * embedded in the main dashboard.
 * 
 * It listens for the 'PLUGIN_READY' message from the plugin iframe and fetches
 * an authentication token from the host API to securely identify the current user
 * to the sidecar.
 */
export function SidecarPluginUI({ pluginId, uiEntry, title }: SidecarPluginUIProps) {
  const iframeRef = useRef<HTMLIFrameElement>(null);

  useEffect(() => {
    const handleMessage = async (event: MessageEvent) => {
      // Only respond to messages from our own iframe, not arbitrary origins
      if (event.source !== iframeRef.current?.contentWindow) return;

      if (event.data?.type === 'PLUGIN_READY' && iframeRef.current) {
        try {
          const response = await apiRequest<{ token: string }>(`/plugins/token/${pluginId}`, {
            method: 'POST'
          });

          const target = replyOrigin(event.origin, uiEntry);
          if (response && response.token && target) {
            iframeRef.current.contentWindow?.postMessage(
              { type: 'AUTH_TOKEN', token: response.token },
              target
            );
          }
        } catch (err) {
          console.error(`[SidecarPluginUI] Failed to generate auth token for ${pluginId}:`, err);
        }
      }
    };

    window.addEventListener('message', handleMessage);
    return () => window.removeEventListener('message', handleMessage);
  }, [pluginId, uiEntry]);

  return (
    <div style={{ width: '100%', height: 'calc(100vh - 4rem)', overflow: 'hidden' }}>
      <iframe
        ref={iframeRef}
        src={uiEntry}
        style={{ width: '100%', height: '100%', border: 'none' }}
        title={title || pluginId}
        // Sandbox restricts a sidecar to a small, well-understood capability
        // set. Sidecars are cross-origin services so dropping
        // ``allow-same-origin`` is safe — the auth handshake passes the token
        // explicitly via postMessage, the sidecar never needs to read the
        // host's cookies. ``allow-scripts`` is required (the sidecar runs JS),
        // ``allow-forms`` and ``allow-popups`` cover the realistic interaction
        // surface. A compromised sidecar can no longer navigate the top frame
        // or open arbitrary windows with ``window.opener``.
        sandbox={PLUGIN_FRAME_SANDBOX}
      />
    </div>
  );
}
