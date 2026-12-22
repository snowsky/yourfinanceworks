import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, waitFor } from '@testing-library/react';

const mocks = vi.hoisted(() => ({ apiRequest: vi.fn() }));
vi.mock('@/lib/api', () => ({ apiRequest: mocks.apiRequest }));

import { SidecarPluginUI } from '../SidecarPluginUI';
import { PluginRouteErrorBoundary } from '../PluginRouteErrorBoundary';
import { replyOrigin } from '@/lib/plugin-frame';

const URL_ = 'https://sidecar.example.test/ui';

/** Say "ready" as if from the given window and origin, and record what is sent back. */
const ready = (origin: string, fromFrame = true) => {
  const { container } = render(<SidecarPluginUI pluginId="p" uiEntry={URL_} />);
  const frame = container.querySelector('iframe')!;
  const post = vi.spyOn(frame.contentWindow!, 'postMessage').mockImplementation(() => {});
  window.dispatchEvent(new MessageEvent('message', {
    data: { type: 'PLUGIN_READY' }, origin, source: fromFrame ? frame.contentWindow : window,
  }));
  return { post, frame };
};

describe('plugin frame sign-in', () => {
  beforeEach(() => {
    mocks.apiRequest.mockReset();
    mocks.apiRequest.mockResolvedValue({ token: 't' });
  });

  it('reaches a sandboxed frame, whose origin is opaque', async () => {
    const { post, frame } = ready('null');
    await waitFor(() => expect(post).toHaveBeenCalledWith({ type: 'AUTH_TOKEN', token: 't' }, '*'));
    expect(frame.getAttribute('sandbox')).not.toContain('allow-same-origin');
  });

  it('is not sent for a message from somewhere else', async () => {
    const { post } = ready('null', false);
    await new Promise((r) => setTimeout(r, 0));
    expect(mocks.apiRequest).not.toHaveBeenCalled();
    expect(post).not.toHaveBeenCalled();
  });

  it('names the origin when the frame has one, and refuses a different one', () => {
    expect(replyOrigin('https://sidecar.example.test', URL_)).toBe('https://sidecar.example.test');
    expect(replyOrigin('https://other.example.test', URL_)).toBeNull();
  });
});

describe('a crash in a plugin page', () => {
  it('shows the error and does not disable the plugin', () => {
    const disabled = vi.fn();
    window.addEventListener('plugin-error-disable', disabled);
    vi.spyOn(console, 'error').mockImplementation(() => {});
    const Broken = (): JSX.Element => { throw new Error('boom'); };
    const { container } = render(
      <PluginRouteErrorBoundary pluginId="p" pluginName="Thing"><Broken /></PluginRouteErrorBoundary>,
    );
    expect(container.textContent).toContain('Thing Plugin Error');
    expect(disabled).not.toHaveBeenCalled();
    window.removeEventListener('plugin-error-disable', disabled);
  });
});
