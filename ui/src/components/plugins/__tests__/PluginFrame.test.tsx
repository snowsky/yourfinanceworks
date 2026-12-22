import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, waitFor } from '@testing-library/react';

const mocks = vi.hoisted(() => ({ apiRequest: vi.fn() }));
vi.mock('@/lib/api', () => ({ apiRequest: mocks.apiRequest }));

import { SidecarPluginUI } from '../SidecarPluginUI';
import { PluginRouteErrorBoundary } from '../PluginRouteErrorBoundary';

const URL_ = 'https://sidecar.example.test/ui';

/** Say "ready" as if from the given window and origin, and record what is sent back. */
const ready = (origin: string, { fromFrame = true, withPort = false, nonce = 'own' } = {}) => {
  const { container } = render(<SidecarPluginUI pluginId="p" uiEntry={URL_} />);
  const frame = container.querySelector('iframe')!;
  const post = vi.spyOn(frame.contentWindow!, 'postMessage').mockImplementation(() => {});
  const port = { postMessage: vi.fn() };
  const event = new MessageEvent('message', {
    data: {
      type: 'PLUGIN_READY',
      nonce: nonce === 'own' ? frame.src.split('#yfw_nonce=')[1] : nonce,
    }, origin, source: fromFrame ? frame.contentWindow : window,
  });
  Object.defineProperty(event, 'ports', { value: withPort ? [port] : [] });
  window.dispatchEvent(event);
  return { post, port, frame };
};

const settle = () => new Promise((r) => setTimeout(r, 0));

describe('plugin frame sign-in', () => {
  beforeEach(() => {
    mocks.apiRequest.mockReset();
    mocks.apiRequest.mockResolvedValue({ token: 't' });
    vi.spyOn(console, 'warn').mockImplementation(() => {});
  });

  it('answers a sandboxed frame on the port it sent, never with a wildcard', async () => {
    const { post, port, frame } = ready('null', { withPort: true });
    await waitFor(() => expect(port.postMessage).toHaveBeenCalledWith({ type: 'AUTH_TOKEN', token: 't' }));
    expect(post).not.toHaveBeenCalled();
    expect(frame.getAttribute('sandbox')).not.toContain('allow-same-origin');
  });

  it('sends nothing to an opaque frame that gave no port', async () => {
    const { post } = ready('null');
    await settle();
    expect(post).not.toHaveBeenCalled();
  });

  it.each(['', 'guessed'])('refuses an opaque frame that does not know the nonce (%j)', async (nonce) => {
    const { post, port } = ready('null', { withPort: true, nonce });
    await settle();
    expect(port.postMessage).not.toHaveBeenCalled();
    expect(post).not.toHaveBeenCalled();
  });

  it('refuses a page from another site, port or not', async () => {
    const { post, port } = ready('https://other.example.test', { withPort: true });
    await settle();
    expect(port.postMessage).not.toHaveBeenCalled();
    expect(post).not.toHaveBeenCalled();
  });

  it('names the exact origin when the frame has one', async () => {
    const { post } = ready('https://sidecar.example.test');
    await waitFor(() => expect(post).toHaveBeenCalledWith(
      { type: 'AUTH_TOKEN', token: 't' }, 'https://sidecar.example.test'));
  });

  it('ignores a message from somewhere else', async () => {
    const { post, port } = ready('null', { fromFrame: false, withPort: true });
    await settle();
    expect(mocks.apiRequest).not.toHaveBeenCalled();
    expect(post).not.toHaveBeenCalled();
    expect(port.postMessage).not.toHaveBeenCalled();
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
