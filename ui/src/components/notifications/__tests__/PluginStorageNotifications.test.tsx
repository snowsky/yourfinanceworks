import { render } from '@/test/test-utils';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { PluginStorageNotifications } from '../PluginStorageNotifications';

const role = vi.hoisted(() => ({ admin: true }));
vi.mock('@/utils/auth', () => ({ isAdmin: () => role.admin }));

const bell = vi.fn();
const send = (name: string, detail: object) => window.dispatchEvent(new CustomEvent(name, { detail }));

describe('PluginStorageNotifications', () => {
  beforeEach(() => {
    role.admin = true;
    bell.mockReset();
    (window as any).addAINotification = bell;
    render(<PluginStorageNotifications />);
  });
  afterEach(() => { delete (window as any).addAINotification; });

  it.each([
    ['plugin-storage-warning', { error: 'Failed to load plugin settings from server' }, /Failed to load plugin settings/],
    ['plugin-storage-error', { pluginId: 'investments', enabled: true, error: 'offline' }, /enable plugin "investments": offline/],
    ['plugin-storage-mode', { mode: 'disabled', reason: 'startup failed' }, /startup failed/],
    ['plugin-initialization-failed', { pluginId: 'investments', error: 'boom' }, /"investments" failed to start: boom/],
    ['plugin-route-error', { pluginId: 'x', pluginName: 'Payroll', routePath: '/payroll', error: 'boom' }, /Payroll.*\/payroll.*boom/],
    ['plugin-discovery-warnings', { errors: ['a', 'b'] }, /2 plugin\(s\)/],
  ])('shows %s in the bell', (name, detail, message) => {
    send(name, detail);

    expect(bell).toHaveBeenCalledTimes(1);
    expect(bell).toHaveBeenCalledWith('error', expect.any(String), expect.stringMatching(message), expect.any(String));
  });

  it('tells only administrators about plugins that could not be loaded', () => {
    role.admin = false;
    send('plugin-discovery-warnings', { errors: ['a'] });

    expect(bell).not.toHaveBeenCalled();
  });
});
