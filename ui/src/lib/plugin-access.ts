import { apiRequest } from '@/lib/api';

export type PluginAccessType = 'read' | 'write';

export interface PluginAccessRequestRecord {
  id: string;
  source_plugin: string;
  target_plugin: string;
  access_type: PluginAccessType;
  status: 'pending' | 'approved' | 'denied';
  requested_by_user_id: number;
  requested_at: string;
  resolved_by_user_id?: number;
  resolved_at?: string;
  reason?: string;
  requested_path?: string;
  grant_id?: string;
}

export interface PluginAccessGrantRecord {
  id: string;
  source_plugin: string;
  target_plugin: string;
  access_type: PluginAccessType | '*';
  granted_to_user_id: number;
  granted_by_user_id?: number;
  granted_at: string;
  request_id?: string;
  allowed_paths?: string[];
}

export interface PluginAccessCheckResponse {
  granted: boolean;
  requires_approval: boolean;
  request?: PluginAccessRequestRecord;
  grant?: PluginAccessGrantRecord | Record<string, unknown>;
}

export const pluginAccessApi = {
  check: (params: {
    source_plugin: string;
    target_plugin: string;
    access_type: PluginAccessType;
    reason?: string;
    requested_path?: string;
  }) =>
    apiRequest<PluginAccessCheckResponse>(
      '/plugins/access/check',
      {
        method: 'POST',
        body: JSON.stringify(params),
      }
    ),

  listPendingMine: () =>
    apiRequest<{ requests: PluginAccessRequestRecord[] }>(
      '/plugins/access-requests?status=pending&mine_only=true',
      { method: 'GET' }
    ),

  listGrantsMine: () =>
    apiRequest<{ grants: PluginAccessGrantRecord[] }>(
      '/plugins/access-grants?mine_only=true',
      { method: 'GET' }
    ),

  approve: (requestId: string) =>
    apiRequest<{
      message: string;
      request: PluginAccessRequestRecord;
      grant: Record<string, unknown>;
    }>(`/plugins/access-requests/${requestId}/approve`, { method: 'POST' }),

  deny: (requestId: string) =>
    apiRequest<{
      message: string;
      request: PluginAccessRequestRecord;
    }>(`/plugins/access-requests/${requestId}/deny`, { method: 'POST' }),

  revoke: (grantId: string) =>
    apiRequest<{ message: string }>(`/plugins/access-grants/${grantId}`, { method: 'DELETE' }),
};
