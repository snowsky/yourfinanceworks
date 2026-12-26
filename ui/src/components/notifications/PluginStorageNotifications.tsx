import React, { useEffect } from 'react';
import { isAdmin } from '@/utils/auth';

const PLUGIN_SETTINGS = '/settings?tab=plugins';

type Notice = { title: string; message: string; link: string };

/** Turns the plugin events the app sends into notices; null when there is nothing to tell this person. */
const NOTICES: Record<string, (detail: any) => Notice | null> = {
  'plugin-storage-warning': ({ error }) => ({
    title: 'Plugin settings not loaded', message: error, link: PLUGIN_SETTINGS,
  }),
  'plugin-storage-error': ({ pluginId, enabled, error }) => ({
    title: 'Plugin change not saved',
    message: `Failed to ${enabled ? 'enable' : 'disable'} plugin "${pluginId}": ${error}`,
    link: PLUGIN_SETTINGS,
  }),
  'plugin-storage-mode': ({ reason }) => ({
    title: 'Plugins unavailable', message: reason, link: PLUGIN_SETTINGS,
  }),
  // Only an administrator can act on this one.
  'plugin-discovery-warnings': ({ errors }) => (errors?.length && isAdmin() ? {
    title: 'Plugin problem', message: `${errors.length} plugin(s) could not be loaded properly`, link: PLUGIN_SETTINGS,
  } : null),
  'plugin-initialization-failed': ({ pluginId, error }) => ({
    title: 'Plugin did not start', message: `Plugin "${pluginId}" failed to start: ${error}`, link: PLUGIN_SETTINGS,
  }),
  'plugin-route-error': ({ pluginId, pluginName, routePath, error }) => ({
    title: 'Plugin page error', message: `${pluginName || pluginId} could not open ${routePath}: ${error}`, link: PLUGIN_SETTINGS,
  }),
};

/** Shows plugin problems in the notification bell. */
export const PluginStorageNotifications: React.FC = () => {
  useEffect(() => {
    const show = (event: Event) => {
      const notice = NOTICES[event.type]((event as CustomEvent).detail);
      // The bell belongs to App, which shares it this way.
      if (notice) (window as any).addAINotification?.('error', notice.title, notice.message, notice.link);
    };

    const names = Object.keys(NOTICES);
    names.forEach((name) => window.addEventListener(name, show));
    return () => names.forEach((name) => window.removeEventListener(name, show));
  }, []);

  return null;
};
