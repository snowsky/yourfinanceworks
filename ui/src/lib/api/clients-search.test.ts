import { describe, expect, it, vi } from 'vitest';
import { clientApi } from './clients';
import { apiRequest } from './_base';

vi.mock('./_base', () => ({ apiRequest: vi.fn().mockResolvedValue({ items: [], total: 0 }) }));

describe('client search', () => {
  it('sends pagination, label and escaped search together', async () => {
    await clientApi.getClients(10, 10, 'new clients', 'A&B');
    expect(apiRequest).toHaveBeenCalledWith('/clients/?skip=10&limit=10&label_filter=new%20clients&search=A%26B');
  });
});
