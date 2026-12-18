import { afterEach, describe, expect, it, vi } from 'vitest';
import { inertBlob, tenantHeaders } from '../_base';
import { inventoryApi } from '../inventory';

describe('inertBlob', () => {
  it.each(['image/png', 'image/jpeg', 'application/pdf'])('keeps %s renderable', (type) => {
    expect(inertBlob(new Blob(['x']), type).type).toBe(type);
  });
  it.each(['image/svg+xml', 'text/html', 'application/xhtml+xml', 'text/xml', '', 'TEXT/HTML; charset=utf-8'])(
    'turns %s into a download-only blob', (type) => {
      expect(inertBlob(new Blob(['<svg onload=alert(1)>'], { type }), type).type).toBe('application/octet-stream');
    });
  it('uses the blob type when no content type is given', () => {
    expect(inertBlob(new Blob(['<svg/>'], { type: 'image/svg+xml' })).type).toBe('application/octet-stream');
  });
});

describe('organization header for raw fetches', () => {
  // the test setup stubs localStorage; answer for the selected organization
  const selectOrg = (id: string) =>
    vi.spyOn(window.localStorage, 'getItem').mockImplementation((key: string) => (key === 'selected_tenant_id' ? id : null));

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('tenantHeaders sends the selected organization', () => {
    selectOrg('7');
    expect(tenantHeaders()).toEqual({ 'X-Tenant-ID': '7' });
  });

  it('inventory attachment fetch sends it and returns an inert blob', async () => {
    selectOrg('7');
    const fetchMock = vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      new Response('<svg onload=alert(1)>', { status: 200, headers: { 'Content-Type': 'image/svg+xml' } }),
    );
    const { blob, contentType } = await inventoryApi.fetchAttachmentFile(3, 9);
    const [url, init] = fetchMock.mock.calls[0];
    expect(String(url)).toMatch(/\/inventory\/3\/attachments\/9\/download$/);
    expect((init as RequestInit).headers).toEqual({ 'X-Tenant-ID': '7' });
    expect(contentType).toBe('image/svg+xml');
    expect(blob.type).toBe('application/octet-stream');
  });
});
